#----------------------------------------------------------------------
# MD-050 등급별 보호 조치 시험 — 모델 서버 없이 돈다 (판정기 · 받는 쪽은 가짜)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_grade_actions
#----------------------------------------------------------------------

import base64
import contextlib
import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml                                                                            # noqa: E402
from fastapi import HTTPException                                                      # noqa: E402
from fastapi.testclient import TestClient                                              # noqa: E402

import src.server.app as app_module                                                    # noqa: E402
import src.server.result_store as store_module                                         # noqa: E402
from src.server.actions import facts as facts_module                                   # noqa: E402
from src.server.actions.local_encrypt import LocalEncryptError, decrypt_copy, encrypt_copy   # noqa: E402
from src.server.actions.rules import build_table, load_table, TableError               # noqa: E402
from src.server.callback import sign_body                                              # noqa: E402
from src.server.schemas import ApproveRequest, ClassifyRequest, ReviewRequest          # noqa: E402
from tests.test_doc_markings import FixedClassifier                                    # noqa: E402

SECRET_WORD = "봄꽃축제"                       # 문서 글에만 있는 말 (조치 본문 · 기록에 나오면 안 됨)
KEY_TEXT = base64.b64encode(bytes(range(32))).decode("ascii")
ENVIRON = {"TEST_ACTION_SECRET": "비밀k", "TEST_POC_KEY": KEY_TEXT}
WEBHOOK = {"type": "webhook", "url": "http://127.0.0.1:1/protect", "secret_env": "TEST_ACTION_SECRET"}
S_RULE = {"id": "s-encrypt", "when": {"grade": ["S"]}, "do": [{"target": "dms", "action": "encrypt", "params": {"export": "deny"}}]}
C_RULE = {"id": "c-noexport", "when": {"grade": "C"}, "do": [{"target": "dms", "action": "export_deny"}]}


def settings_of(work_dir:str = "/tmp", **actions) -> dict:
    return {"GRADE_ACTIONS": {"ENABLED": True, "ALLOW_HOSTS": ["127.0.0.1"], "REQUIRE_DRY_RUN": False, "BACKOFF_SEC": 0, **actions},
            "SECURITY": {"ALLOWED_LOCAL_DIRS": [work_dir]}, "TRIAGE": {"SAMPLE_RATE": 0}}


def facts_of(grade:str = "S", **more) -> dict:
    return {"request_id": "r", "doc_id": "D", "doc_key": "D", "path": "", "grade": grade, "item_no": None, "is_review_pending": False, "doc_types": [],
            "system_id": None, "repository": None, "zone_violation": False, "content_sha256": "", "policy_version": None, **more}


@mock.patch.dict(os.environ, ENVIRON)
class RuleTest(unittest.TestCase):

    def table(self, rules, targets=None, settings=None, **more):
        return build_table(raw={"version": 1, "targets": {"dms": WEBHOOK} if targets is None else targets, "rules": rules, **more},
                           settings=settings or settings_of(), base_dir="/tmp")

    def test_wrong_tables_are_refused(self):
        for rules in ([{**S_RULE, "when": {}}], [{**S_RULE, "when": {"grade": ["X"]}}], [{**S_RULE, "when": {"글자수": 3}}], [{**S_RULE, "do": []}],
                      [{**S_RULE, "do": [{"target": "없음", "action": "a"}]}], [{**S_RULE, "on_review": "later"}], [{**S_RULE, "on_error": "send"}],
                      [S_RULE, S_RULE], [{**S_RULE, "id": ""}], [{**S_RULE, "모름": 1}], ["글"], [{**S_RULE, "when": {"zone_violation": "yes"}}]):
            with self.assertRaises(TableError, msg=str(rules)):
                self.table(rules)
        with self.assertRaises(TableError):
            self.table([], conflict="weakest")

    def test_unusable_targets_drop_only_their_rules(self):
        cases = {"host": {**WEBHOOK, "url": "http://evil.example/x"}, "scheme": {**WEBHOOK, "url": "file:///etc/passwd"}, "command": {"type": "command", "url": "rm"},
                 "secret": {**WEBHOOK, "secret_env": "NO_SUCH_ENV"}, "demo": {"type": "local_encrypt"}, "typo": {"type": "webhok"}}
        for name, target in cases.items():
            with self.subTest(name):
                bad_rule = {**S_RULE, "id": "bad", "do": [{"target": "bad", "action": "a"}]}
                table = self.table([bad_rule, C_RULE], targets={"dms": WEBHOOK, "bad": target})
                self.assertEqual(["c-noexport"], [rule["id"] for rule in table.rules])
                self.assertEqual("bad", table.rejected[0]["id"])
                self.assertTrue(table.rejected[0]["reason"])

    def test_broken_file_gives_reason_not_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "grade_actions.yaml")
            for content in ("rules: [", "- 1", "rules: 3"):
                with open(path, "w", encoding="utf-8") as table_file:
                    table_file.write(content)
                self.assertTrue(load_table(path, settings_of(), folder).error, content)
            self.assertIn("읽지 못", load_table(path + "x", settings_of(), folder).error)

    def test_shipped_table_is_empty_and_valid(self):
        table = load_table(os.path.join(app_module.MOAI_DECIDE_DIR, "config/grade_actions.yaml"), settings_of(), app_module.MOAI_DECIDE_DIR)
        self.assertEqual(("", [], []), (table.error, table.rules, table.rejected))

    def test_when_conditions(self):
        rule = {**S_RULE, "when": {"grade": ["S", "C"], "repository": ["설계"], "doc_type": ["도면"], "zone_violation": True}}
        table = self.table([rule])
        fits = {"repository": "설계", "doc_types": ["t1", "도면", None], "zone_violation": True}
        self.assertEqual(1, len(table.resolve(facts_of(**fits))[0]))
        for change in ({"repository": "인사"}, {"doc_types": []}, {"zone_violation": False}, {"grade": "O"}):
            self.assertEqual([], table.resolve(facts_of(**{**fits, **change}))[0], change)

    def test_review_wait_and_send(self):
        table = self.table([S_RULE, {**S_RULE, "id": "now", "on_review": "send", "do": [{"target": "dms", "action": "mark"}]}])
        self.assertEqual(["mark"], [action["action"] for action in table.resolve(facts_of(is_review_pending=True))[0]])
        self.assertEqual(2, len(table.resolve(facts_of())[0]))

    def test_conflict(self):
        weak = {**S_RULE, "id": "weak", "priority": 5, "do": [{"target": "dms", "action": "encrypt", "params": {"export": "allow", "print": "deny"}}]}
        mark = {**S_RULE, "id": "mark", "do": [{"target": "dms", "action": "mark"}]}
        actions, rule_ids = self.table([S_RULE, weak, mark]).resolve(facts_of())
        self.assertEqual({"encrypt": {"export": "deny", "print": "deny"}, "mark": {}}, {action["action"]: action["params"] for action in actions})
        self.assertEqual("weak", rule_ids[0])
        first, _ids = self.table([S_RULE, weak, mark], conflict="first").resolve(facts_of())
        self.assertEqual([{"export": "allow", "print": "deny"}], [action["params"] for action in first])

    def test_version_follows_content(self):
        base = self.table([S_RULE, C_RULE]).version
        self.assertEqual(base, self.table([dict(S_RULE), dict(C_RULE)]).version)
        self.assertNotEqual(base, self.table([S_RULE]).version)
        self.assertNotEqual(base, self.table([S_RULE, C_RULE], targets={"dms": {**WEBHOOK, "url": "http://127.0.0.1:2/x"}}).version)


class ReceiverHandler(http.server.BaseHTTPRequestHandler):
    received:list = []
    statuses:list = []                         # 앞에서부터 하나씩 답함, 비면 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        status = self.statuses.pop(0) if self.statuses else 200
        self.received.append({"status": status, "body": json.loads(body), "raw": body, "sign": self.headers["X-Moai-Signature"], "key": self.headers["X-Moai-Action-Key"]})
        self.send_response(status)
        self.end_headers()

    def log_message(self, *args):
        pass


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp())
        self.receiver = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ReceiverHandler)
        threading.Thread(target=self.receiver.serve_forever, daemon=True).start()
        self.addCleanup(self.receiver.server_close)
        self.addCleanup(self.receiver.shutdown)
        ReceiverHandler.received, ReceiverHandler.statuses = [], []
        self.webhook = {**WEBHOOK, "url": f"http://127.0.0.1:{self.receiver.server_port}/protect"}
        self.table_path = os.path.join(self.work_dir, "grade_actions.yaml")
        self.settings = settings_of(self.work_dir, ACTIONS_FILE=self.table_path)
        self.classifier = FixedClassifier()
        self.store = store_module.ResultStore(os.path.join(self.work_dir, "results.db"))
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None,
                            "_g_item_estimator": None, "get_result_store": lambda: self.store}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        environ = mock.patch.dict(os.environ, ENVIRON)
        environ.start()
        self.addCleanup(environ.stop)
        self.service = app_module._g_actions
        self.addCleanup(setattr, self.service, "table", None)
        self.client = TestClient(app_module.app)
        self.use_rules([S_RULE, C_RULE])

    def use_rules(self, rules:list, **targets):
        with open(self.table_path, "w", encoding="utf-8") as table_file:
            yaml.safe_dump({"version": 1, "targets": {"dms": self.webhook, **targets}, "rules": rules}, table_file, allow_unicode=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.service.start()

    def use_demo(self, rules:list = None):
        self.settings["GRADE_ACTIONS"]["LOCAL_ENCRYPT"] = {"ENABLED": True, "OUTPUT_DIR": os.path.join(self.work_dir, "poc"), "KEY_ENV": "TEST_POC_KEY"}
        self.use_rules(rules or [{"id": "demo", "when": {"grade": ["S", "C"]}, "do": [{"target": "poc", "action": "encrypt_copy"}]}], poc={"type": "local_encrypt"})

    def write(self, name:str, text:str = SECRET_WORD) -> str:
        path = os.path.join(self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(f"{text} 행사 준비 계획을 정리한 문서입니다. {name}\n" * 5)
        return path

    def classify(self, name:str, grade:str = "S", doc_id:str = ""):
        self.classifier.code = grade
        response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=self.write(name)), doc_id=doc_id or None)
        self.assertIsNone(response.error)
        self.service.wait_idle()
        return response

    def mark_review(self, request_id:str, grade:str = "S"):
        with facts_module.open_db(self.store.db_path) as connection:
            connection.execute("UPDATE classify_results SET review_status = 'needs_review', provisional_grade = ? WHERE request_id = ?", [grade, request_id])

    def log(self, **query) -> list:
        return self.client.get("/actions/log", params=query).json()["items"]

    # US1 ---------------------------------------------------------------

    def test_sends_signed_request_by_grade(self):                   # US1-1
        response = self.classify("설계.txt", "S", "DOC-1")
        self.classify("계약.txt", "C", "DOC-2")
        self.classify("홍보.txt", "O", "DOC-3")
        self.assertEqual([("DOC-1", "S", "encrypt"), ("DOC-2", "C", "export_deny")],
                         sorted((item["body"]["doc_id"], item["body"]["grade"], item["body"]["action"]) for item in ReceiverHandler.received))
        first = next(item for item in ReceiverHandler.received if item["body"]["doc_id"] == "DOC-1")
        self.assertEqual(sign_body(body=first["raw"], secret=ENVIRON["TEST_ACTION_SECRET"]), first["sign"])
        self.assertEqual((response.request_id, {"export": "deny"}, "s-encrypt"), (first["body"]["request_id"], first["body"]["params"], first["body"]["rule_id"]))
        self.assertEqual({"doc_id", "request_id", "grade", "item_no", "action", "params", "rule_id", "policy_version", "actions_version", "sent_at"}, set(first["body"]))
        for text in (first["raw"].decode("utf-8"), json.dumps(self.log(), ensure_ascii=False)):      # FR-010
            self.assertNotIn(SECRET_WORD, text)
            self.assertNotIn(self.work_dir, text)
            self.assertNotIn("설계.txt", text)

    def test_disabled_is_same_as_before(self):                      # US1-5
        self.settings["GRADE_ACTIONS"]["ENABLED"] = False
        self.classify("a.txt", "S", "DOC-1")
        self.assertEqual([], ReceiverHandler.received)
        for method, path in (("GET", "/actions/rules"), ("GET", "/actions/log"), ("POST", "/actions/dry-run")):
            self.assertEqual(404, self.client.request(method, path, json={} if method == "POST" else None).status_code)

    def test_retry_then_success_once(self):                         # SC-003
        ReceiverHandler.statuses = [500, 500, 500]
        self.classify("a.txt", "S", "DOC-1")
        self.assertEqual([500, 500, 500, 200], [item["status"] for item in ReceiverHandler.received])
        self.assertEqual(1, len({item["key"] for item in ReceiverHandler.received}))
        self.assertEqual([("sent", 4)], [(item["status"], item["attempts"]) for item in self.log()])

    def test_failure_is_recorded_and_tried_again_next_time(self):   # US1-2
        ReceiverHandler.statuses = [500] * 4
        self.classify("a.txt", "S", "DOC-1")
        failed = self.log(status="failed")
        self.assertEqual(1, len(failed))
        self.assertTrue(failed[0]["last_error"])
        self.classify("a.txt", "S", "DOC-1")
        self.assertEqual([("sent", 5)], [(item["status"], item["attempts"]) for item in self.log()])

    def test_same_action_is_not_sent_twice(self):                   # FR-006
        for _count in range(3):
            self.classify("a.txt", "S", "DOC-1")
        self.assertEqual(1, len(ReceiverHandler.received))

    def test_path_only_document_is_not_sent(self):
        self.classify("a.txt", "S")
        self.classify("b.txt", "S", "scan:" + self.work_dir)
        self.assertEqual(([], []), (ReceiverHandler.received, self.log()))

    def test_waits_for_review_then_uses_confirmed_grade(self):      # US1-3, US1-4
        with mock.patch.object(app_module, "_send_zone_alert", side_effect=lambda response, **_more: self.mark_review(response.request_id)):
            response = self.classify("a.txt", "S", "DOC-1")
        self.assertEqual([], ReceiverHandler.received)
        app_module.review_result(response.request_id, ReviewRequest(action="change", new_grade="C", reason="상향", reviewer="kim"), x_reviewer=None)
        self.service.wait_idle()
        self.assertEqual([("C", "export_deny")], [(item["body"]["grade"], item["body"]["action"]) for item in ReceiverHandler.received])

    def test_wrong_table_stops_only_actions(self):
        self.use_rules([{**S_RULE, "when": {}}])
        self.classify("a.txt", "S", "DOC-1")
        self.assertEqual([], ReceiverHandler.received)
        self.assertIn("when", self.client.get("/actions/rules").json()["error"])
        self.assertEqual(409, self.client.post("/actions/dry-run", json={}).status_code)

    def test_old_result_does_not_override_newer(self):
        old = self.classify("a.txt", "S", "DOC-1")
        self.classify("a.txt", "O", "DOC-1")
        self.assertIsNone(facts_module.facts_of_request(self.store.db_path, old.request_id))

    # 처음 켤 때 -----------------------------------------------------------

    def test_nothing_is_sent_until_activated(self):
        self.settings["GRADE_ACTIONS"]["REQUIRE_DRY_RUN"] = True
        self.classify("a.txt", "S", "DOC-1")
        self.assertFalse(self.client.get("/actions/rules").json()["is_sending"])
        partial = self.client.post("/actions/dry-run", json={"system_id": "HR"}).json()
        self.assertEqual(409, self.client.post("/actions/activate", json={"dry_run_id": partial["dry_run_id"], "actor": "kim"}).status_code)
        report = self.client.post("/actions/dry-run", json={}).json()
        self.assertEqual(400, self.client.post("/actions/activate", json={"dry_run_id": report["dry_run_id"]}).status_code)
        self.assertEqual([], ReceiverHandler.received)
        self.assertTrue(self.client.post("/actions/activate", json={"dry_run_id": report["dry_run_id"], "actor": "kim"}).json()["is_sending"])
        self.classify("b.txt", "S", "DOC-2")
        self.assertEqual(["DOC-2"], [item["body"]["doc_id"] for item in ReceiverHandler.received])
        self.use_rules([S_RULE])                                    # 규칙표가 바뀌면 다시 멈춤
        self.classify("c.txt", "S", "DOC-3")
        self.assertEqual(1, len(ReceiverHandler.received))

    # US2 ---------------------------------------------------------------

    def test_dry_run_counts_and_sends_nothing(self):                # US2-1, US2-2
        self.settings["GRADE_ACTIONS"]["ENABLED"] = False
        for index, grade in enumerate("SSSCCOO"):
            self.classify(f"{index}.txt", grade, f"DOC-{index}")
        self.classify("경로만.txt", "S")
        self.mark_review(self.classify("대기.txt", "S", "DOC-W").request_id)
        self.settings["GRADE_ACTIONS"]["ENABLED"] = True
        self.use_rules([S_RULE, {**S_RULE, "id": "s-mark", "do": [{"target": "dms", "action": "mark"}]}])
        report = self.client.post("/actions/dry-run", json={}).json()
        counts = report["counts"]
        self.assertEqual({"S · dms · encrypt": 3, "S · dms · mark": 3}, counts["by_action"])
        self.assertEqual((9, 3, 1, 2, 1), tuple(counts[name] for name in ("documents", "with_action", "waiting_review", "uncovered_cs", "not_applicable")))
        self.assertEqual({"DOC-3", "DOC-4"}, {item["doc_id"] for item in report["uncovered"]})
        self.assertEqual(4, counts["conflicts"])                    # DOC 3건 + 경로만 있는 1건
        self.assertIn("아직 아무것도 보내지 않았습니다", report["report_md"])
        self.assertNotIn(self.work_dir, json.dumps(report, ensure_ascii=False))
        self.assertEqual(([], []), (ReceiverHandler.received, self.log()))

    def test_dry_run_file_name_is_limited(self):
        for name in ("settings.yaml", "../config/grade_actions.yaml", "grade_actions/../settings.yaml"):
            self.assertEqual(400, self.client.post("/actions/dry-run", json={"actions_file": name}).status_code, name)
        self.assertEqual(0, self.client.post("/actions/dry-run", json={"actions_file": "grade_actions.yaml"}).json()["counts"]["with_action"])

    # US3 ---------------------------------------------------------------

    def plan(self) -> dict:
        dry_run_id = self.client.post("/actions/dry-run", json={}).json()["dry_run_id"]
        return self.client.post("/actions/reapply/plan", json={"dry_run_id": dry_run_id}).json()

    def test_reapply_only_changed_documents(self):                  # US3-1, US3-3
        for index, grade in enumerate("SSCCO"):
            self.classify(f"{index}.txt", grade, f"DOC-{index}")
        self.assertEqual(0, self.plan()["total"])
        old_dry_run = self.client.post("/actions/dry-run", json={}).json()["dry_run_id"]
        ReceiverHandler.received = []
        self.use_rules([S_RULE, {**C_RULE, "do": C_RULE["do"] + [{"target": "dms", "action": "watermark"}]}])
        self.assertEqual(409, self.client.post("/actions/reapply/plan", json={"dry_run_id": old_dry_run}).status_code)
        plan = self.plan()
        self.assertEqual([("DOC-2", "add", "watermark"), ("DOC-3", "add", "watermark")],
                         sorted((item["doc_id"], item["kind"], item["action"]) for item in plan["items"]))
        self.assertEqual([], ReceiverHandler.received)
        self.assertEqual(202, self.client.post("/actions/reapply", json={"plan_id": plan["plan_id"]}).status_code)
        self.service.wait_idle()
        self.assertEqual({"DOC-2", "DOC-3"}, {item["body"]["doc_id"] for item in ReceiverHandler.received})
        run = self.client.get(f"/actions/runs/{plan['plan_id']}").json()
        self.assertEqual(("done", {"sent": 2}), (run["status"], run["progress"]))
        self.assertEqual(409, self.client.post("/actions/reapply", json={"plan_id": plan["plan_id"]}).status_code)
        self.assertEqual(0, self.plan()["total"])

    def test_changed_params_are_a_change(self):
        self.classify("a.txt", "S", "DOC-1")
        self.use_rules([{**S_RULE, "do": [{"target": "dms", "action": "encrypt", "params": {"export": "allow"}}]}])
        plan = self.plan()
        self.assertEqual({"change": 1}, plan["counts"])
        self.client.post("/actions/reapply", json={"plan_id": plan["plan_id"]})
        self.service.wait_idle()
        self.assertEqual(0, self.plan()["total"])
        self.assertEqual(["", "replaced"], sorted(item["ended_reason"] or "" for item in self.log()))

    def test_lowered_grade_is_left_to_a_person(self):               # US3-2
        self.classify("a.txt", "S", "DOC-1")
        self.classify("a.txt", "O", "DOC-1")
        self.assertEqual(1, len(ReceiverHandler.received))          # 자동으로 풀지 않음
        plan = self.plan()
        self.assertEqual({"manual": 1}, plan["counts"])
        self.client.post("/actions/reapply", json={"plan_id": plan["plan_id"]})
        self.assertEqual("done", self.client.get(f"/actions/runs/{plan['plan_id']}").json()["status"])
        self.assertEqual(1, len(ReceiverHandler.received))
        # 사람이 푼 뒤 알려 주면 계획에서 빠지고, 다시 S 가 되면 새 키로 보냄
        self.assertEqual(1, self.client.post("/actions/released", json={"doc_id": "DOC-1", "actor": "kim"}).json()["ended"])
        self.assertEqual(404, self.client.post("/actions/released", json={"doc_id": "DOC-1", "actor": "kim"}).status_code)
        self.assertEqual(0, self.plan()["total"])
        self.classify("a.txt", "S", "DOC-1")
        self.assertEqual(2, len({item["key"] for item in ReceiverHandler.received}))

    def test_plan_item_is_checked_again_before_sending(self):
        self.settings["GRADE_ACTIONS"]["ENABLED"] = False
        self.classify("a.txt", "S", "DOC-1")
        self.settings["GRADE_ACTIONS"]["ENABLED"] = True
        plan = self.plan()
        self.settings["GRADE_ACTIONS"]["ENABLED"] = False
        self.classify("a.txt", "O", "DOC-1")
        self.settings["GRADE_ACTIONS"]["ENABLED"] = True
        self.client.post("/actions/reapply", json={"plan_id": plan["plan_id"]})
        self.service.wait_idle()
        self.assertEqual([], ReceiverHandler.received)
        self.assertEqual({"skipped": 1}, self.client.get(f"/actions/runs/{plan['plan_id']}").json()["progress"])

    def test_restart_marks_unfinished_as_failed(self):
        store = self.service.get_store()
        store.reserve(facts=facts_of(), action={"target": "dms", "type": "webhook", "action": "encrypt", "params": {}, "rule_id": "x"}, actions_version="v")
        self.use_rules([S_RULE])
        self.assertEqual(1, len(self.log(status="failed")))

    # US5 ---------------------------------------------------------------

    def test_demo_copies_only_protected_grades(self):               # SC-006
        self.use_demo()
        before:dict = {}
        for name, grade in (("설계.txt", "S"), ("계약.txt", "C"), ("홍보.txt", "O")):
            path = self.write(name)
            with open(path, "rb") as source_file:
                before[name] = (os.stat(path).st_mtime_ns, source_file.read())
            with mock.patch.object(self, "write", return_value=path):
                self.classify(name, grade)
        copies = sorted(os.listdir(os.path.join(self.work_dir, "poc")))
        self.assertEqual(sorted(["설계.txt.moaienc", "계약.txt.moaienc"]), copies)
        for name in copies:
            content, header = decrypt_copy(os.path.join(self.work_dir, "poc", name), bytes(range(32)))
            self.assertEqual(before[name.removesuffix(".moaienc")][1], content)
            self.assertEqual({"format", "note", "source_sha256", "grade", "rule_id"}, set(header))
            self.assertIn("PoC 데모용", header["note"])
        for name, (mtime, content) in before.items():
            path = os.path.join(self.work_dir, name)
            with open(path, "rb") as source_file:
                self.assertEqual((mtime, content), (os.stat(path).st_mtime_ns, source_file.read()))
        self.assertIn("PoC 데모용", self.client.get("/actions/rules").json()["note"])

    def test_demo_skips_file_it_cannot_read(self):                  # US5-3
        self.use_demo()
        response = self.classify("a.txt", "S", "DOC-1")
        with facts_module.open_db(self.store.db_path) as connection:
            connection.execute("UPDATE classify_results SET input_path = 'https://dms.example/doc?id=1', doc_id = 'DOC-9' WHERE request_id = ?", [response.request_id])
        self.service.on_result_saved(request_id=response.request_id, doc_key="DOC-9")
        self.service.wait_idle()
        self.assertEqual(["skipped"], [item["status"] for item in self.log(doc_id="DOC-9")])

    def test_demo_ignores_uploaded_temp_files(self):
        self.use_demo()
        self.settings["WEB_UI"] = {"TMP_DIR": self.work_dir}
        self.classify("a.txt", "S")
        self.assertEqual(["skipped"], [item["status"] for item in self.log()])

    def test_demo_needs_switch_and_key(self):                       # US5-4, FR-014
        self.use_demo()
        self.settings["GRADE_ACTIONS"]["LOCAL_ENCRYPT"]["ENABLED"] = False
        self.use_demo_again()
        self.assertIn("꺼져", self.client.get("/actions/rules").json()["rejected"][0]["reason"])
        self.settings["GRADE_ACTIONS"]["LOCAL_ENCRYPT"]["ENABLED"] = True
        for value in ("", "짧음", base64.b64encode(b"short").decode("ascii")):
            with mock.patch.dict(os.environ, {"TEST_POC_KEY": value}):
                self.use_demo_again()
                reason = self.client.get("/actions/rules").json()["rejected"][0]["reason"]
                self.assertIn("TEST_POC_KEY", reason)
        self.settings["GRADE_ACTIONS"]["LOCAL_ENCRYPT"]["OUTPUT_DIR"] = "/etc/poc"
        self.use_demo_again()
        self.assertIn("OUTPUT_DIR", self.client.get("/actions/rules").json()["rejected"][0]["reason"])

    def use_demo_again(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.service.start()

    def test_demo_key_never_leaves(self):                           # SC-007
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.use_demo()
            self.classify("a.txt", "S")
            texts = [self.client.get(path).text for path in ("/actions/rules", "/actions/log")] + [self.client.post("/actions/dry-run", json={}).text]
        with open(self.store.db_path, "rb") as db_file:
            db_bytes = db_file.read()
        self.assertNotIn(KEY_TEXT, output.getvalue() + "".join(texts))
        self.assertNotIn(KEY_TEXT.encode("ascii"), db_bytes)
        self.assertNotIn(bytes(range(32)), db_bytes)

    def test_demo_copy_rules(self):
        key, folder = bytes(range(32)), os.path.join(self.work_dir, "out")
        path = self.write("a.txt")
        copy_path = encrypt_copy(path, folder, key, "S", "r")
        self.assertEqual(copy_path, encrypt_copy(path, folder, key, "S", "r"))       # 같은 문서는 같은 사본
        os.makedirs(os.path.join(self.work_dir, "b"))
        other = encrypt_copy(self.write("b/a.txt", "다른 글"), folder, key, "S", "r")   # 이름만 같은 다른 문서
        self.assertNotEqual(copy_path, other)
        with self.assertRaises(LocalEncryptError):
            encrypt_copy(path, folder, key, "S", "r", expected_sha256="0" * 64)
        with self.assertRaises(LocalEncryptError):
            decrypt_copy(copy_path, bytes(32))
        with open(copy_path, "rb") as copy_file:
            content = copy_file.read()
        with open(copy_path, "wb") as copy_file:                                       # 머리의 등급만 바꿔도 안 풀림
            copy_file.write(content.replace(b'"grade": "S"', b'"grade": "O"'))
        with self.assertRaises(LocalEncryptError):
            decrypt_copy(copy_path, key)

    def test_decrypt_tool(self):                                    # US5-2
        self.use_demo()
        self.classify("a.txt", "S")
        out_dir = os.path.join(self.work_dir, "풀림")
        command = [sys.executable, os.path.join(app_module.MOAI_DECIDE_DIR, "tools/demo_decrypt.py"), os.path.join(self.work_dir, "poc/a.txt.moaienc"),
                   "--out", out_dir, "--key-env", "TEST_POC_KEY"]
        done = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        digests = []
        for path in (os.path.join(self.work_dir, "a.txt"), os.path.join(out_dir, "a.txt")):
            with open(path, "rb") as opened:
                digests.append(hashlib.sha256(opened.read()).hexdigest())
        self.assertEqual(digests[0], digests[1])
        self.assertNotIn(KEY_TEXT, done.stdout)
        self.assertEqual(1, subprocess.run(command, capture_output=True).returncode)   # 있는 파일은 안 덮음

    # 다시 읽기 -----------------------------------------------------------

    def test_reload_keeps_old_table_when_broken(self):
        before = self.service.table.version
        with open(self.table_path, "w", encoding="utf-8") as table_file:
            table_file.write("rules: 3")
        self.assertTrue(self.service.reload())
        self.assertEqual(before, self.service.table.version)


if __name__ == "__main__":
    unittest.main()
