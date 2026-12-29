#----------------------------------------------------------------------
# MD-044 인증정보 · 암호키 노출 탐지 시험 — 모델 서버 없이 돈다 (값은 돌릴 때마다 지어냄)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_secret_detector
#----------------------------------------------------------------------

import contextlib
import io
import json
import os
import random
import re
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml                                                                            # noqa: E402
from fastapi import HTTPException                                                      # noqa: E402

import src.server.app as app_module                                                    # noqa: E402
import src.server.result_store as store_module                                         # noqa: E402
from src.classifier.secret_detector import (build_secret_rules, find_secrets, highest_grade, mask_values,   # noqa: E402
                                            merge_secret_settings, merge_summaries, summarize)
from src.policy.policy_version import PolicyRegistry                                   # noqa: E402
from src.server.schemas import ClassifyRequest                                         # noqa: E402
from src.server.triage import decide_review_status                                     # noqa: E402
from tests import test_text_api                                                        # noqa: E402
from tests.make_doc_marking_samples import write_docx, write_hwpx                      # noqa: E402
from tests.make_secret_samples import TYPE_COUNTS, lines_of, make_samples, make_secret  # noqa: E402
from tests.test_doc_markings import FixedClassifier                                    # noqa: E402

DETECT = merge_secret_settings({"SECRET_DETECT": {"ENABLED": True}})
RULES = build_secret_rules(raw_rules=None, detect_settings=DETECT)
RNG = random.Random()


def find(text:str, rules=RULES, max_chars=200000):
    return find_secrets(text=text, rules=rules, max_chars=max_chars)


# 값의 어느 여섯 글자도 dumped 에 없는지 (일부만 새는 것도 잡음). 개인키 머리줄처럼 누구나 아는 글은 뺌
def leaked_pieces(value:str, dumped:str) -> list:
    secret_part = re.sub(r"-----[A-Z ]+-----|Proc-Type.*|DEK-Info.*", "\n", value).replace("\\n", "\n")
    pieces:list = []
    for line in secret_part.split("\n"):
        pieces += [line[start:start + 6] for start in range(0, max(len(line) - 5, 0))]
    return [piece for piece in pieces if piece in dumped]


class RuleTest(unittest.TestCase):

    def test_samples(self):                                         # SC-001 · SC-002
        missed, wrong = [], []
        for sample in make_samples():
            found_types = {finding.type for finding in find("\n".join(lines_of(sample)))[0]}
            if sample["type"] and found_types != {sample["type"]}:
                missed.append((sample["type"], found_types))
            if not sample["type"] and found_types:
                wrong.append((sample["text"][:40], found_types))
        self.assertLessEqual(len(missed), 10, missed)
        self.assertLessEqual(len(wrong), 6, wrong)

    def test_ftp_reply_is_not_password(self):                       # [bong][2026-12-29] 실제 매뉴얼에서 나온 헛검출
        for text in ("331 Password required for batch.\nPassword:\n230-Last unsuccessful login: Tue Jul 22", "Password: 230-Last unsuccessful login",
                     "Password:\n530-Login incorrect"):
            self.assertEqual([], find(text)[0], text)
        for text in ("Password:\n230-Last7x", "Password: 987-Zebra", "비밀번호: 230-kR8!m"):   # 비슷하게 생긴 진짜 값은 계속 찾음
            self.assertEqual(1, len(find(text)[0]), text)

    def test_count_unique_and_no_value(self):
        text, value = make_secret(RNG, "password_assignment", 1)
        other_text, _value = make_secret(RNG, "password_assignment", 1)
        findings, _is_cut = find(f"{text}\n{text}\n{other_text}")
        self.assertEqual(3, len(findings))
        self.assertNotIn(value, repr(findings))
        summary = summarize(findings, RULES, spans=[{"start": 0, "end": 5, "page": 0}, {"start": 5, "end": 900, "page": 1}])
        self.assertEqual([{"type": "password_assignment", "label_ko": "비밀번호 패턴", "count": 2, "grade": "S",
                           "first_offset": findings[0].start, "page": 2}], summary)
        self.assertEqual(4, merge_summaries([summary, summary, None])[0]["count"])
        self.assertIsNone(highest_grade([]))

    def test_masking(self):
        for kind in TYPE_COUNTS:
            text, value = make_secret(RNG, kind, 1)
            findings, _is_cut = find(text)
            half = value[len(value) // 2:]
            masked = mask_values({"keywords": [value, value[:7], "일반 낱말"], "detail": f"앞 {text} 뒤", "cut": f"{value[:len(value) // 2]}…",
                                  "tail": f"…{half} 접속", "n": 3}, findings)
            self.assertEqual([], leaked_pieces(value, json.dumps(masked, ensure_ascii=False)), kind)
            self.assertEqual(("일반 낱말", 3), (masked["keywords"][2], masked["n"]))
            self.assertIn("****(", masked["detail"])

    def test_limit_and_speed(self):                                 # FR-010, SC-004
        text, _value = make_secret(RNG, "jwt", 0)
        self.assertEqual(([], True), find("가" * 100 + text, max_chars=100))
        long_text = ("서버 이관 작업은 토요일에 한다. password 정책과 암호: 규정 key=abc eyJhbGciOi AKIA 12-34\n" * 4000)[:199000] + "\n" + text
        elapsed:list = []
        for _count in range(20):
            started = time.perf_counter()
            findings, _is_cut = find(long_text)
            elapsed.append((time.perf_counter() - started) * 1000)
        self.assertEqual(1, len(findings))
        self.assertLess(sorted(elapsed)[18], 150)                   # 목표 50ms 는 보고서에서 잼. 시험은 다른 시험과 함께 돌아 넉넉하게

    def test_policy(self):                                          # US3, FR-009
        pem, _value = make_secret(RNG, "private_key_pem", 1)
        jwt, _value = make_secret(RNG, "jwt", 0)
        rules = build_secret_rules({"private_key_pem": {"grade": "c"}, "jwt": {"enabled": False}, "ALLOW_PATTERNS": ["^demo-"],
                                    "password_assignment": {"keywords": ["접속번호"]}}, DETECT)
        findings, _is_cut = find(f"{pem}\n{jwt}\n접속번호: demo-Ab12\n접속번호: Zx9!kk2\npassword: Zx9!kk2", rules=rules)
        self.assertEqual(["private_key_pem", "password_assignment"], [finding.type for finding in findings])
        self.assertEqual("C", highest_grade(summarize(findings, rules)))
        for wrong in ({"jwt": {"grade": "X"}}, {"모르는유형": {}}, {"ALLOW_PATTERNS": ["("]}, {"jwt": {"enabled": "no"}}, ["jwt"], {"jwt": "S"},
                      {"password_assignment": {"keywords": []}}):
            with self.assertRaises(ValueError, msg=str(wrong)):
                build_secret_rules(wrong, DETECT)
        with self.assertRaises(ValueError):
            merge_secret_settings({"SECRET_DETECT": {"ENABLED": True, "MAX_SCAN_CHARS": 0}})


class TriageTest(unittest.TestCase):                                # FR-004

    def decide(self, c, s, o, secret_grade="S", settings=None, **more):
        probs = {"critical": c, "secure": s, "open": o}
        code = max({"C": c, "S": s, "O": o}.items(), key=lambda item: item[1])[0]
        decided = decide_review_status(code=code, probs=probs, request_id="r", triage_settings={"SAMPLE_RATE": 0, **(settings or {})},
                                       secret_grade=secret_grade, **more)
        return decided["review_reason"], decided["provisional_grade"]

    def test_reason_and_provisional(self):
        self.assertEqual(("secret_detected", "S"), self.decide(0.01, 0.01, 0.98))
        self.assertEqual("secret_detected", self.decide(0.2, 0.0, 0.8)[0])                         # 과소 분류 위험보다 먼저
        self.assertEqual("C", self.decide(0.98, 0.01, 0.01)[1])                                     # 낮추지 않음
        self.assertEqual(("marking_mismatch_over", "C"), self.decide(0.01, 0.01, 0.98, text_marking_grade="C"))   # 문서 표시가 먼저
        self.assertEqual((None, None), self.decide(0.01, 0.01, 0.98, settings={"REVIEW_SECRET_DETECTED": False}))
        self.assertEqual((None, None), self.decide(0.01, 0.01, 0.98, secret_grade=None))


# 비밀값을 근거로 그대로 돌려주는 가짜 판정기 (US1-4)
class LeakyClassifier(FixedClassifier):

    def __init__(self):
        super().__init__()
        self.secret = ""

    def classify_with_rationale(self, text:str, **_options):
        result, error = super().classify_with_rationale(text)
        if "축제" not in text:   # 비밀값이 없는 글에는 근거로도 나오지 않음
            result["rationale"].update(primary_reason=f"{self.secret} 이 있음", detail=f"근거 {self.secret}", keywords=[self.secret, self.secret[:8]])
        return result, error


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp())
        self.settings = {"SECRET_DETECT": {"ENABLED": True}, "TRIAGE": {"SAMPLE_RATE": 0}, "SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir]},
                         "CONTAINER": {"ENABLED": True}}
        self.classifier = LeakyClassifier()
        self.db_path = os.path.join(self.work_dir, "results.db")
        self.store = store_module.ResultStore(self.db_path)
        self.registry = PolicyRegistry()
        self.registry._register(name="cso_policy", kind="file", source="test", sha256="sha256:" + "7" * 64)
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None,
                            "_g_item_estimator": None, "get_result_store": lambda: self.store, "_g_policy_registry": self.registry,
                            "_g_secret_rules": None}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app_module._load_secret_rules(settings=self.settings, raw_rules=None)

    def write(self, name:str, *lines) -> str:
        path = os.path.join(self.work_dir, name)
        if name.endswith("txt"):
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write("\n".join(lines))
        else:
            (write_docx if name.endswith("docx") else write_hwpx)(path, "", "\n".join(lines).split("\n"), "")
        return path

    # 분류하고, 나간 것(응답 · 로그 · DB)에 값이 없는지까지 본다
    def classify(self, path:str, value:str=""):
        self.classifier.secret = value
        log_buffer = io.StringIO()
        with contextlib.redirect_stdout(log_buffer), contextlib.redirect_stderr(log_buffer):
            response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=path))
        self.assertIsNone(response.error)
        if value:
            dumped = response.model_dump_json() + log_buffer.getvalue() + json.dumps(self.store.get_result(response.request_id), ensure_ascii=False, default=str)
            for suffix in ("", "-wal"):
                if os.path.exists(self.db_path + suffix):
                    with open(self.db_path + suffix, "rb") as db_file:
                        dumped += db_file.read().decode("utf-8", errors="ignore")
            self.assertEqual([], leaked_pieces(value, dumped))
        return response

    def test_every_type_and_format(self):                           # US1-1 · 1-2 · 1-4, SC-003
        for number, kind in enumerate(TYPE_COUNTS):
            text, value = make_secret(RNG, kind, 1)
            for extension in ("txt", "docx", "hwpx"):
                with self.subTest(kind=kind, extension=extension):
                    response = self.classify(self.write(f"{number}.{extension}", "서버 이관 작업 메모", text), value=value)
                    result = response.result
                    self.assertEqual(("O", "S", "secret"), (result.code, result.final_grade, result.grade_source))
                    self.assertEqual(("needs_review", "secret_detected", "S"), (result.review_status, result.review_reason, result.provisional_grade))
                    self.assertEqual([(kind, 1, "S")], [(item["type"], item["count"], item["grade"]) for item in result.secrets])
                    self.assertIn("1건", result.rationale.detail)
                    stored = self.store.get_result(response.request_id)
                    self.assertEqual((kind, "S"), (stored["processing"]["secrets"][0]["type"], stored["final_grade"]))
        self.assertIn("secret_rules", result.processing.policy_components)

    def test_critical_stays(self):                                  # US1-3
        text, value = make_secret(RNG, "jwt", 1)
        self.classifier.code = "C"
        result = self.classify(self.write("c.txt", "작전 계획", text), value=value).result
        self.assertEqual(("C", "C"), (result.code, result.final_grade))
        self.assertEqual("jwt", result.secrets[0]["type"])

    def test_off_is_same_as_before(self):                           # US1-5, SC-005
        text, _value = make_secret(RNG, "password_assignment", 1)
        before = self.registry.version
        self.settings["SECRET_DETECT"]["ENABLED"] = False
        app_module._load_secret_rules(settings=self.settings, raw_rules={"jwt": {"grade": "틀림"}})   # 꺼져 있으면 보지 않음
        self.assertNotEqual(before, self.registry.version)
        only_policy = PolicyRegistry()
        only_policy._register(name="cso_policy", kind="file", source="test", sha256="sha256:" + "7" * 64)
        self.assertEqual(only_policy.version, self.registry.version)
        response = self.classify(self.write("a.txt", "서버 이관 작업 메모이다.", text))
        self.assertEqual(("O", "auto_confirmed"), (response.result.final_grade, response.result.review_status))
        dumped = response.model_dump(mode="json")["result"]
        self.assertFalse({"secrets", "secrets_note"} & set(dumped))
        self.assertNotIn("secrets", self.store.get_result(response.request_id)["processing"])

    def test_nothing_found(self):
        result = self.classify(self.write("a.txt", "비밀번호를 변경하세요. 봄꽃 축제는 4월 첫째 주에 열린다.")).result
        self.assertEqual(([], "O", "auto_confirmed"), (result.secrets, result.final_grade, result.review_status))

    def test_apply_grade_off(self):
        self.settings["SECRET_DETECT"]["APPLY_GRADE"] = False
        text, value = make_secret(RNG, "gcp_api_key", 1)
        result = self.classify(self.write("a.txt", text), value=value).result
        self.assertEqual(("O", "secret_detected"), (result.final_grade, result.review_reason))

    def test_secret_after_judged_part(self):                        # 판정은 앞부분만 봐도 전체를 훑음
        text, value = make_secret(RNG, "jwt", 0)
        filler = "\n".join(f"{number}. 추진 일정은 부서 협의로 정한다." for number in range(400))
        for name in ("a.txt", "a.docx"):
            self.assertEqual("S", self.classify(self.write(name, filler, text), value=value).result.final_grade, name)
        self.settings["SECRET_DETECT"]["MAX_SCAN_CHARS"] = 500
        result = self.classify(self.write("b.txt", filler, text)).result
        self.assertEqual(([], "truncated"), (result.secrets, result.secrets_note))

    def test_detector_error_still_saves(self):
        with mock.patch.object(app_module, "find_secrets", side_effect=RuntimeError("비밀")):
            response = self.classify(self.write("a.txt", "봄꽃 축제는 4월 첫째 주에 열리고 누구나 온다."))
        self.assertEqual(("O", "error"), (response.result.final_grade, response.result.secrets_note))
        self.assertEqual("error", self.store.get_result(response.request_id)["processing"]["secrets_note"])

    def test_zip(self):                                             # 하위 항목 · 겉 결과
        text, value = make_secret(RNG, "password_assignment", 1)
        path = os.path.join(self.work_dir, "b.zip")
        with zipfile.ZipFile(path, "w") as package:
            for name in ("one.txt", "same.txt"):
                package.writestr(name, f"메모\n{text}")
            package.writestr("plain.txt", "봄꽃 축제는 4월 첫째 주에 열리고 누구나 온다.")
        result = self.classify(path, value=value).result
        self.assertEqual(("O", "S", "secret"), (result.code, result.final_grade, result.grade_source))
        self.assertEqual((1, "needs_review"), (result.secrets[0]["count"], result.review_status))
        self.assertEqual("secret_detected", result.children[0]["review_reason"])
        self.assertEqual([1, 1, 0], [len(child["secrets"]) for child in result.children])

    def test_reload(self):                                          # US3-1, 틀리면 이전 규칙 유지
        policy_path = os.path.join(self.work_dir, "policy.yaml")
        self.settings["POLICY"] = {"PATH": policy_path}
        with open(os.path.join(os.path.dirname(app_module.SETTINGS_PATH), "cso_policy.yaml"), encoding="utf-8") as policy_file:
            policy = yaml.safe_load(policy_file)
        def reload_with(rules):
            with open(policy_path, "w", encoding="utf-8") as policy_file:
                yaml.safe_dump({**policy, "SECRET_RULES": rules}, policy_file, allow_unicode=True)
            with mock.patch.object(app_module, "select_policy_path", return_value=(policy_path, "")):
                return app_module._reload_secret_rules(settings=self.settings)
        before = self.registry.version
        self.assertEqual("", reload_with({"private_key_pem": {"grade": "C"}}))
        self.assertNotEqual(before, self.registry.version)
        text, value = make_secret(RNG, "private_key_pem", 1)
        self.assertEqual("C", self.classify(self.write("a.txt", text), value=value).result.final_grade)
        self.assertIn("모르는 유형", reload_with({"pem": {"grade": "S"}}))
        self.assertEqual("C", app_module._g_secret_rules["private_key_pem"].grade)
        with mock.patch.object(app_module, "_reload_secret_rules", return_value="틀림"), self.assertRaises(HTTPException) as raised:
            app_module.reload_business_grades()
        self.assertEqual(409, raised.exception.status_code)


class TextApiSecretTest(test_text_api.TextApiTestBase):             # US2

    def setUp(self):
        super().setUp()
        self.settings["SECRET_DETECT"] = {"ENABLED": True}
        self.leaky = LeakyClassifier()
        app_module._g_classifier = self.leaky
        app_module._load_secret_rules(settings=self.settings, raw_rules=None)
        self.addCleanup(setattr, app_module, "_g_secret_rules", None)
        self.text, self.value = make_secret(RNG, "jwt", 0)
        self.leaky.secret = self.value

    def post(self, text:str, **options) -> dict:
        self.log_buffer = io.StringIO()
        with contextlib.redirect_stdout(self.log_buffer):
            status_code, body, _headers = self._post(text, **options)
        self.assertEqual(200, status_code, body)
        self.assertEqual([], leaked_pieces(self.value, json.dumps(body, ensure_ascii=False) + self.log_buffer.getvalue()
                                           + json.dumps(app_module._g_text_cache.snapshot(), ensure_ascii=False)))
        return body

    def test_text_and_cache(self):
        first, second = self.post(self.text), self.post(self.text)
        self.assertEqual((False, True), (first["cached"], second["cached"]))
        for body in (first, second):
            result = body["result"]
            self.assertEqual(("O", "S", "secret", "secret_detected"),
                             (result["code"], result["final_grade"], result["grade_source"], result["review_reason"]))
            self.assertEqual([("jwt", 1)], [(item["type"], item["count"]) for item in result["secrets"]])
        self.assertIn("hash=- ", self.log_buffer.getvalue())

    def test_text_switch_off(self):
        self.settings["SECRET_DETECT"]["TEXT_API"] = False
        self.leaky.secret = ""
        _status, body, _headers = self._post(self.text)
        self.assertFalse({"secrets", "final_grade", "grade_source", "secrets_note"} & set(body["result"]))

    def test_save(self):
        self.settings["TEXT_API"]["SAVE_RESULTS"] = True
        body = self.post(self.text)
        saved = app_module.get_result_by_id(body["request_id"])
        self.assertEqual(("S", f"text:secret:{body['request_id']}"), (saved["final_grade"], saved["input_path"]))
        with open(self.db_path, "rb") as db_file:
            self.assertEqual([], leaked_pieces(self.value, db_file.read().decode("utf-8", errors="ignore")))

    def test_agent_guard(self):                                     # US2-3
        self.settings["AGENT_GUARD"] = {"ENABLED": True, "BLOCK_GRADES": ["S"]}
        app_module._reset_agent_guard_state()
        self.addCleanup(app_module._reset_agent_guard_state)
        body = self.post(self.text, agent={"name": "a1", "tool_name": "t1", "direction": "prompt"})
        self.assertTrue(body["guard"]["would_block"])
        store = app_module._agent_guard_state()[1]
        event = store.list_events(limit=10)[0]
        self.assertEqual(("S", "-", [{"type": "jwt", "count": 1}]), (event["code"], event["text_sha12"], json.loads(event["secrets"])))
        self.assertEqual([], leaked_pieces(self.value, json.dumps(event)))


if __name__ == "__main__":
    unittest.main()
