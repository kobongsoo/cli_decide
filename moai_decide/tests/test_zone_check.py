#----------------------------------------------------------------------
# MD-043 저장소 망 등급 상한 위반 시험 — 모델 서버 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_zone_check
#----------------------------------------------------------------------

import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import HTTPException                                                      # noqa: E402

import src.server.app as app_module                                                    # noqa: E402
import src.server.result_store as store_module                                         # noqa: E402
from src.server import zone_check                                                      # noqa: E402
from src.server.callback import sign_body                                              # noqa: E402
from src.server.schemas import ClassifyRequest                                         # noqa: E402
from src.server.security import validate_zone_settings                                 # noqa: E402
from src.server.triage import apply_zone_review                                        # noqa: E402
from tests.test_doc_markings import FixedClassifier                                    # noqa: E402

SECRET_WORD = "봄꽃축제"          # 문서 글 · 근거에만 있는 말 (경보 · 목록에 나오면 안 됨)


def settings_of(**zone):
    return {"ZONE_CHECK": {"ENABLED": True, "LIMITS": [{"system_id": "PR-01", "max_grade": "O"}], **zone}}


class RuleTest(unittest.TestCase):

    def test_wrong_settings_are_rejected(self):
        for limits in ([{"system_id": "A", "max_grade": "X"}], [{"max_grade": "O"}], [{"system_id": "A"}], ["A"], {"A": "O"},
                       [{"system_id": "A", "max_grade": "O"}, {"system_id": "A", "max_grade": "S"}]):
            with self.assertRaises(ValueError, msg=str(limits)):
                validate_zone_settings(settings_of(LIMITS=limits))
        with self.assertRaises(ValueError):
            validate_zone_settings({"ZONE_CHECK": {"ENABLED": True}, "REPO_SCAN": {"ROOTS": [{"name": "홍보팀", "path": "/x", "max_grade": "O"}]}})
        with self.assertRaises(ValueError):
            validate_zone_settings(settings_of(ALERT_MAX_PER_MIN="많이"))
        self.assertEqual("", validate_zone_settings({"ZONE_CHECK": {"ENABLED": False, "LIMITS": "틀림"}}))   # 꺼져 있으면 보지 않음

    def test_alert_target_only_warns(self):                         # US2-4
        self.assertIn("허용", validate_zone_settings(settings_of(ALERT_URL="http://evil.example/x")))
        allowed = {**settings_of(ALERT_URL="http://siem.test/x"), "ASYNC": {"CALLBACK_ALLOW_HOSTS": ["siem.test"]}}
        self.assertIn("비밀값", validate_zone_settings(allowed))
        allowed["ASYNC"]["CALLBACK_SECRET"] = "k"
        self.assertEqual("", validate_zone_settings(allowed))

    def test_repository_rule_first(self):
        settings = settings_of(LIMITS=[{"system_id": "HR-01", "max_grade": "S"}, {"system_id": "HR-01", "repository": "nas1", "max_grade": "o"}])
        settings["REPO_SCAN"] = {"ROOTS": [{"path": "/a", "system_id": "PR-01", "max_grade": "O"}, {"path": "/b", "system_id": "X"}]}
        rules = zone_check.build_zone_rules(settings)
        self.assertEqual(3, len(rules))
        self.assertEqual("O", zone_check.find_limit(rules, "HR-01", "nas1")["max_grade"])
        self.assertEqual("S", zone_check.find_limit(rules, "HR-01", "nas2")["max_grade"])
        self.assertIsNone(zone_check.find_limit(rules, "X", None))
        self.assertIsNone(zone_check.find_limit(rules, None, "nas1"))

    def test_review_reason_order(self):                             # US1-4
        zone = {"violated": True}
        def merge(status, reason, **more):
            review = apply_zone_review({"review_status": status, "review_reason": reason, "provisional_grade": None, "final_grade": "C", **more}, zone, {})
            return review["review_status"], review["review_reason"]
        self.assertEqual(("needs_review", "underclass_risk_c"), merge("needs_review", "underclass_risk_c"))
        self.assertEqual(("needs_review", "zone_violation"), merge("needs_review", "low_confidence"))
        self.assertEqual(("needs_review", "zone_violation"), merge("auto_confirmed", None))
        self.assertEqual(("reviewed", "manual_override_kept"), merge("reviewed", "manual_override_kept", manual_override=True))
        self.assertEqual("auto_confirmed", apply_zone_review({"review_status": "auto_confirmed"}, zone, {"REVIEW_ZONE_VIOLATION": False})["review_status"])

    def test_mask_path(self):
        self.assertEqual("계약.hwp", zone_check.shown_path("/nas/홍보팀/계약.hwp", True))
        self.assertEqual("계약.hwp", zone_check.shown_doc_id("scan:/nas/홍보팀/계약.hwp", True))
        self.assertEqual("DOC-1", zone_check.shown_doc_id("DOC-1", True))


class ReceiverHandler(http.server.BaseHTTPRequestHandler):
    received:list = []
    status = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.received.append((time.time(), self.headers["X-Moai-Signature"], body))
        self.send_response(self.status)
        self.end_headers()

    def log_message(self, *args):
        pass


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp()
        self.receiver = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ReceiverHandler)
        threading.Thread(target=self.receiver.serve_forever, daemon=True).start()
        self.addCleanup(self.receiver.server_close)
        self.addCleanup(self.receiver.shutdown)
        ReceiverHandler.received, ReceiverHandler.status = [], 200
        self.settings = {**settings_of(ALERT_URL=f"http://127.0.0.1:{self.receiver.server_port}/zone"), "TRIAGE": {"SAMPLE_RATE": 0},
                         "SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir]},
                         "ASYNC": {"CALLBACK_ALLOW_HOSTS": ["127.0.0.1"], "CALLBACK_SECRET": "k", "CALLBACK_BACKOFF_SEC": 0}}
        self.classifier = FixedClassifier()
        self.classifier.code = "C"
        self.store = store_module.ResultStore(os.path.join(self.work_dir, "results.db"))
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None,
                            "_g_item_estimator": None, "get_result_store": lambda: self.store}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def classify(self, name:str = "a.txt", system_id:str = "PR-01", doc_id:str = None, repository:str = None):
        path = os.path.join(self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(f"{SECRET_WORD} 는 4월 첫째 주에 열리고 누구나 참여할 수 있다.")
        response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=path,
                                                                 options={"system_id": system_id, "repository": repository}), doc_id=doc_id)
        self.assertIsNone(response.error)
        return response

    def wait_alerts(self):
        for thread in threading.enumerate():
            if thread.name == "zone-alert":
                thread.join(timeout=10)
        conn = sqlite3.connect(self.store.db_path)
        rows = conn.execute("SELECT status, attempts FROM zone_alerts ORDER BY id").fetchall()
        conn.close()
        return rows

    def test_violation(self):                                       # US1-1 · 1-3, US2-1
        response = self.classify(doc_id="DOC-1")
        result = response.result
        self.assertEqual({"max_grade": "O", "grade": "C", "violated": True, "rule": "PR-01"}, result.zone_check)
        self.assertEqual(("C", "C", "needs_review", "zone_violation", "C"),
                         (result.code, result.final_grade, result.review_status, result.review_reason, result.provisional_grade))
        report = app_module.get_zone_violations()
        self.assertEqual((1, {"C": 1}, "O"), (report.total, report.systems[0]["by_grade"], report.systems[0]["max_grade"]))
        self.assertEqual(("DOC-1", "C", "save"), tuple(report.files[0][key] for key in ("doc_id", "grade", "checked_by")))
        self.assertEqual([("sent", 1)], self.wait_alerts())
        _at, signature, body = ReceiverHandler.received[0]
        self.assertEqual(sign_body(body=body, secret="k"), signature)
        payload = json.loads(body)
        self.assertEqual(("zone_violation", "PR-01", "O", "C", "DOC-1"), tuple(payload[key] for key in ("type", "system_id", "max_grade", "grade", "doc_id")))
        for text in (body.decode("utf-8"), report.model_dump_json()):   # SC-006
            self.assertNotIn(SECRET_WORD, text)
            self.assertNotIn("primary_reason", text)
        self.assertEqual("needs_review", self.store.get_result(response.request_id)["review_status"])

    def test_allowed_grade_and_no_rule(self):                       # US1-2 · 1-5
        self.classifier.code = "O"
        result = self.classify().result
        self.assertFalse(result.zone_check["violated"])
        self.assertEqual("auto_confirmed", result.review_status)
        self.classifier.code = "C"
        self.assertNotIn("zone_check", self.classify(system_id="ETC").model_dump(mode="json")["result"])
        self.assertNotIn("zone_check", self.classify(system_id=None).model_dump(mode="json")["result"])
        self.assertEqual([], self.wait_alerts())

    def test_off_is_same_as_before(self):                           # SC-004
        self.settings["ZONE_CHECK"]["ENABLED"] = False
        response = self.classify()
        self.assertEqual("auto_confirmed", response.result.review_status)
        self.assertNotIn("zone_check", response.model_dump(mode="json")["result"])
        with self.assertRaises(HTTPException) as caught:
            app_module.get_zone_violations()
        self.assertEqual(503, caught.exception.status_code)
        self.assertNotIn("zone_violations", app_module.get_n2sf_report(system_id="PR-01").model_dump())
        self.assertNotIn("zone_max_grade", app_module.get_n2sf_report(system_id="PR-01", format="csv").body.decode("utf-8"))
        self.assertEqual([], self.wait_alerts())

    def test_mark_only_when_triage_switch_off(self):                # FR-004
        self.settings["TRIAGE"]["REVIEW_ZONE_VIOLATION"] = False
        result = self.classify().result
        self.assertEqual((True, "auto_confirmed"), (result.zone_check["violated"], result.review_status))
        self.settings["TRIAGE"] = {"ENABLED": False}
        self.assertTrue(self.classify().result.zone_check["violated"])

    def test_pending_provisional_grade(self):                       # 검토 중이면 잠정 등급까지
        self.classifier.code = "O"
        probs = {"critical": 0.4, "secure": 0.05, "open": 0.55}
        original = self.classifier.classify_with_rationale
        self.classifier.classify_with_rationale = lambda text: ({**original(text)[0], "probs": probs, "confidence": 0.55}, 0)
        result = self.classify().result
        self.assertEqual(("O", "underclass_risk_c"), (result.final_grade, result.review_reason))
        self.assertEqual((True, "C"), (result.zone_check["violated"], result.zone_check["grade"]))

    def test_same_violation_alerts_once(self):                      # SC-003
        for _turn in range(3):
            self.classify(doc_id="DOC-1")
        self.classify(name="b.txt", doc_id="DOC-2")
        self.assertEqual(2, len(self.wait_alerts()))
        self.assertEqual(2, len(ReceiverHandler.received))

    def test_receiver_down_then_retry_on_next_save(self):           # US2-3
        ReceiverHandler.status = 500
        self.assertTrue(self.classify(doc_id="DOC-1").result.zone_check["violated"])
        self.assertEqual([("failed", 3)], self.wait_alerts())
        ReceiverHandler.status = 200
        self.classify(doc_id="DOC-1")
        self.assertEqual([("sent", 4)], self.wait_alerts())

    def test_limit_per_minute(self):
        self.settings["ZONE_CHECK"]["ALERT_MAX_PER_MIN"] = 2
        for number in range(4):
            self.classify(name=f"{number}.txt")
        self.assertEqual(["sent", "sent", "suppressed", "suppressed"], [status for status, _tries in self.wait_alerts()])
        self.assertEqual(4, app_module.get_zone_violations().total)

    def test_not_allowed_host_sends_nothing(self):
        self.settings["ASYNC"]["CALLBACK_ALLOW_HOSTS"] = ["other.test"]
        self.assertTrue(self.classify().result.zone_check["violated"])
        self.assertEqual([], self.wait_alerts())

    def test_limit_added_later(self):                               # US3-1
        self.settings["ZONE_CHECK"].update({"LIMITS": [], "ALERT_URL": ""})
        for number in range(3):
            self.classify(name=f"{number}.txt")
        self.assertEqual(0, app_module.get_zone_violations().total)
        self.settings["ZONE_CHECK"].update({"LIMITS": [{"system_id": "PR-01", "max_grade": "O"}], "MASK_PATH": True})
        report = app_module.get_zone_violations(limit=2, offset=1)
        self.assertEqual((3, 2, "report"), (report.total, len(report.files), report.files[0]["checked_by"]))
        self.assertNotIn(self.work_dir, report.model_dump_json())
        for arguments in ({"limit": 0}, {"offset": -1}, {"system_id": "나쁨;"}):
            with self.assertRaises(HTTPException):
                app_module.get_zone_violations(**arguments)

    def test_n2sf_report_section(self):                             # US3-2
        self.classify(repository="nas1")
        report = app_module.get_n2sf_report(system_id="PR-01", samples=0)
        self.assertEqual((1, "C"), (report.zone_violations["count"], report.handling_grade))
        html_text = app_module.get_n2sf_report(system_id="PR-01", format="html").body.decode("utf-8")
        self.assertIn("망 등급 상한 위반", html_text)
        csv_text = app_module.get_n2sf_report(system_id="PR-01", format="csv").body.decode("utf-8")
        self.assertIn("zone_max_grade,zone_violation", csv_text)
        self.assertIn(",O,위반", csv_text)
        self.settings["REPORT_N2SF"] = {"MASK_C_SAMPLES": True}
        html_text = app_module.get_n2sf_report(system_id="PR-01", format="html").body.decode("utf-8")
        self.assertNotIn("a.txt", html_text)

    def test_failed_result_is_counted_apart(self):
        missing = os.path.join(self.work_dir, "none.txt")
        app_module._classify_and_save(ClassifyRequest(source_type="document", path=missing, options={"system_id": "PR-01"}))
        report = app_module.get_zone_violations()
        self.assertEqual((0, 1), (report.total, report.systems[0]["failed_unchecked"]))


if __name__ == "__main__":
    unittest.main()
