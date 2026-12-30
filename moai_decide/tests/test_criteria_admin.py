#----------------------------------------------------------------------
# MD-047 기준 관리 화면 시험 (진짜 HTTP 서버 + 가짜 문서 파서 · 가짜 모델, 문서 내용은 지어낸 것)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_criteria_admin -v
# - 문서 : 올리는 파일의 내용이 곧 파서 결과(JSON)이다. 파서 자체는 다른 시험에서 봄
#----------------------------------------------------------------------

import contextlib
import copy
import csv
import hashlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

import uvicorn
import yaml

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module                                                             # noqa: E402
import src.server.result_store as store_module                                                  # noqa: E402
from src.policy import active_criteria, policy_diff, retention_draft                            # noqa: E402
from src.policy.active_criteria import ActiveCriteriaError                                      # noqa: E402
from src.policy.criteria_draft import build                                                     # noqa: E402
from src.policy.criteria_draft.llm import ModelError                                            # noqa: E402
from src.policy.criteria_kind import guess_kind                                                 # noqa: E402
from src.policy.retention_rules import DEFAULT_ALLOWED_PERIODS, DEFAULT_DISPOSITIONS            # noqa: E402
from src.server.security import load_managers, manager_of_key                                   # noqa: E402
from tests.test_criteria_draft import FakeModel, HEADER, document, table, text_block            # noqa: E402

KEYS:dict = {"김하나": "key-one-for-test", "이두리": "key-two-for-test", "박세찬": "key-three-for-test"}
MANAGERS:list = [{"NAME": name, "KEY_SHA256": hashlib.sha256(key.encode()).hexdigest()} for name, key in KEYS.items()]
RETENTION_HEADER:list = ["처리과명", "단위과제코드", "단위과제", "단위과제 설명", "보존기간", "보존기간책정사유", "처리"]


#------------------------------------------------------------------
# 지어낸 문서들
#------------------------------------------------------------------
def agency_doc(extra_rows:list=()) -> dict:
    rows = [HEADER, ["감사과", "감사", "•불시 감사 계획", "제5호", "감사 목적 달성을 방해"], ["", "", "•감사 문답서 및 확인서", "", ""],
            ["총무과", "인사", "•징계 의결서 중 인적사항", "제6호", "사생활 침해"], *extra_rows]
    return document([text_block("시험시 비공개 세부기준", kind="heading"), table(rows)])


def retention_doc(rows:list) -> dict:
    return document([table([RETENTION_HEADER, *rows])])


FULL_ROWS:list = [["총무과", "A01", "사무분장", "설명", "5년", "사유", "폐기"], ["총무과", "A02", "인사발령", "설명", "30년", "사유", "이관"]]
BARE_ROWS:list = [["총무과", "", "사무분장", "설명", "5년", "사유", ""], ["총무과", "", "인사발령", "설명", "30년", "사유", ""],
                  ["기획과", "", "예산편성", "설명", "10년", "사유", ""]]


def law_doc(first:str="국가안보에 관한 사항으로서 이익을 현저히 해칠 우려가 있는 정보") -> dict:
    lines = ["정보공개 시험법", "[법률 제12345호, 2026. 1. 1.]", "제1조(목적) 이 법은 정보의 공개에 필요한 사항을 정한다.",
             "제9조(비공개 대상 정보) ① 공공기관은 다음 각 호의 정보를 공개하지 아니할 수 있다.", f"1. {first}", "2. 국방 등에 관한 사항"]
    return document([text_block(line) for line in lines])


def sha(path:str) -> str:
    return active_criteria.file_sha256(path)


#######################################################################################################
# 종류 추정 (FR-002) · 관리자 키 (FR-007) · 판 (FR-010)
#######################################################################################################
class KindTest(unittest.TestCase):

    def guess(self, doc:dict) -> dict:
        return guess_kind(doc=doc, periods=DEFAULT_ALLOWED_PERIODS, dispositions=DEFAULT_DISPOSITIONS)

    def test_three_kinds(self):
        many = [["과", "업무", f"•문서 {number}", "제5호", "사유"] for number in range(12)]
        self.assertEqual("agency", self.guess(agency_doc(many))["kind"])
        self.assertEqual("retention", self.guess(retention_doc(BARE_ROWS))["kind"])
        self.assertEqual("guideline", self.guess(law_doc())["kind"])

    def test_unsure_is_not_guessed(self):
        article = document([text_block(f"제{number}조(회의) 위원회는 회의를 연다.") for number in range(1, 20)])
        for doc in [article, document([text_block("오늘 점심은 국수입니다.")]), agency_doc()]:
            guess = self.guess(doc)
            self.assertEqual("", guess["kind"])
            self.assertTrue(guess["reason"])

    def test_empty_document(self):
        self.assertTrue(self.guess(document([]))["is_empty"])


class ManagerKeyTest(unittest.TestCase):

    def test_find_manager(self):
        managers, error = load_managers({"CRITERIA_ADMIN": {"MANAGERS": MANAGERS}})
        self.assertEqual("", error)
        self.assertEqual("이두리", manager_of_key(KEYS["이두리"], managers))
        for wrong in ["", "x", KEYS["이두리"] + " ", MANAGERS[0]["KEY_SHA256"], None]:
            self.assertEqual("", manager_of_key(wrong, managers))

    def test_bad_settings(self):
        key_sha256 = MANAGERS[0]["KEY_SHA256"]
        bad = [[{"NAME": "가", "KEY_SHA256": "짧음"}], [{"NAME": "", "KEY_SHA256": key_sha256}], MANAGERS + [MANAGERS[0]],
               [{"NAME": "가", "KEY_SHA256": key_sha256}, {"NAME": "나", "KEY_SHA256": key_sha256}], "김하나", ["김하나"]]
        for entries in bad:
            self.assertTrue(load_managers({"CRITERIA_ADMIN": {"MANAGERS": entries}})[1], entries)


class VersionFileTest(unittest.TestCase):

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="md047_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.settings = {"CRITERIA_ADMIN": {"ENABLED": True, "DIR": self.root}, "AGENCY_CRITERIA": {"ENABLED": False, "DIR": "x"}, "RETENTION": {"FILE": "y"}}

    def test_versions_are_never_overwritten(self):
        self.assertEqual([1, 2], [active_criteria.write_version(self.root, "agency", "busan", text)[0] for text in ("가", "나")])
        with open(active_criteria.version_path(self.root, "agency", "busan", 1), encoding="utf-8") as first:
            self.assertEqual("가", first.read())

    def test_paths_outside_are_refused(self):
        for kind, key, version in [("agency", "../x", 1), ("agency", "a/b", 1), ("agency", "", 1), ("x", "a", 1), ("agency", "a", 0), ("agency", "a", "1"),
                                   ("agency", "a", True)]:
            with self.assertRaises(ActiveCriteriaError):
                active_criteria.version_path(self.root, kind, key, version)
        with tempfile.TemporaryDirectory() as outside:                       # 폴더 대신 링크
            os.makedirs(os.path.join(self.root, "versions"))
            os.symlink(outside, os.path.join(self.root, "versions", "agency"))
            with self.assertRaises(ActiveCriteriaError):
                active_criteria.version_path(self.root, "agency", "busan", 1)

    def overlay(self) -> dict:
        settings = copy.deepcopy(self.settings)
        self.messages = active_criteria.overlay_settings(settings, PROJECT_ROOT)
        return settings

    def test_overlay_uses_approved_version(self):
        version, sha256 = active_criteria.write_version(self.root, "agency", "busan", "가")
        entry = {"mode": "version", "key": "busan", "version": version, "sha256": sha256}
        active_criteria.write_active(self.root, {"agency": entry, "retention": {"mode": "off"}})
        settings = self.overlay()
        self.assertEqual((True, "busan"), (settings["AGENCY_CRITERIA"]["ENABLED"], settings["AGENCY_CRITERIA"]["DEFAULT"]))
        self.assertFalse(settings["RETENTION"]["ENABLED"])

        # 파일이 바뀌었거나 없으면 설정 파일 값으로 조용히 넘어가지 않고 끈다
        path = active_criteria.version_path(self.root, "agency", "busan", version)
        with open(path, "a", encoding="utf-8") as version_file:
            version_file.write("고침")
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = True
        self.assertFalse(self.overlay()["AGENCY_CRITERIA"]["ENABLED"])
        self.assertIn("[error]", self.messages[0])
        os.remove(path)
        self.assertFalse(self.overlay()["AGENCY_CRITERIA"]["ENABLED"])

    def test_broken_active_file_turns_both_off(self):
        with open(os.path.join(self.root, "active.json"), "w", encoding="utf-8") as active_file:
            active_file.write("{깨짐")
        settings = self.overlay()
        self.assertEqual({"agency", "retention"}, set(settings[active_criteria.ERROR_KEY]))

    def test_off_changes_nothing(self):                                       # SC-010
        self.settings["CRITERIA_ADMIN"]["ENABLED"] = False
        self.assertEqual((self.settings, []), (self.overlay(), self.messages))


#######################################################################################################
# 서버 (진짜 HTTP)
#######################################################################################################
class AdminServerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=0, lifespan="off", log_level="critical"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        while not cls.server.started:
            time.sleep(0.02)
        cls.port = cls.server.servers[0].sockets[0].getsockname()[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md047_"))
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.root = os.path.join(self.work_dir, "admin")
        original = app_module._load_settings()
        settings = copy.deepcopy(original)
        settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [self.work_dir], "API_KEY": "", "BLOCK_PRIVATE_URLS": False}
        settings["WEB_UI"] = {"ENABLED": True, "TMP_DIR": os.path.join(self.work_dir, "ui")}
        settings["AGENCY_CRITERIA"] = {**(settings.get("AGENCY_CRITERIA") or {}), "ENABLED": False}
        settings["RETENTION"] = {**(settings.get("RETENTION") or {}), "ENABLED": False}
        settings["CRITERIA_ADMIN"] = {"ENABLED": True, "DIR": self.root, "MANAGERS": copy.deepcopy(MANAGERS), "MAX_FILE_MB": 1}
        active_criteria.overlay_settings(settings, PROJECT_ROOT)
        self.settings = settings
        self.service = app_module._g_criteria_admin
        self.service.key_fails.clear()
        self.model = FakeModel()
        self.log = io.StringIO()
        results = store_module.ResultStore(db_path=os.path.join(self.work_dir, "results.db"))
        for patcher in [mock.patch.object(app_module, "_load_settings", lambda: self.settings), mock.patch.object(store_module, "_g_result_store", results),
                        mock.patch.object(self.service, "parse_fn", self.parse), mock.patch.object(self.service, "model_fn", lambda section, path: self.model)]:
            patcher.start()
            self.addCleanup(patcher.stop)
        quiet = contextlib.redirect_stdout(self.log)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.addCleanup(self.restore)
        self.fingerprint_before = app_module._g_policy_registry.version
        self.files_before = {path: sha(os.path.join(PROJECT_ROOT, "config", path)) for path in ("cso_policy.yaml", "settings.yaml")}

    # 다음 시험에 기준이 남지 않게
    def restore(self):
        for kind, section_name in active_criteria.SECTIONS.items():
            app_module._apply_criteria_section(kind, {**self.settings[active_criteria.BASE_KEY][kind], "ENABLED": False})
        self.assertEqual(self.fingerprint_before, app_module._g_policy_registry.version)
        self.assertEqual(self.files_before, {path: sha(os.path.join(PROJECT_ROOT, "config", path)) for path in self.files_before})

    def parse(self, path:str):
        try:
            with open(path, encoding="utf-8") as doc_file:
                return json.load(doc_file), None
        except ValueError as e:
            return None, str(e)

    # 도우미 --------------------------------------------------------
    def call(self, method:str, path:str, body=None, who:str="김하나", headers=None):
        send = {"X-Moai-Ui": "1", "X-Moai-Manager-Key": KEYS.get(who, who), "Content-Type": "application/json", **(headers or {})}
        send = {name: value for name, value in send.items() if value is not None}
        data = json.dumps(body) if isinstance(body, (dict, list)) else body
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, "/ui/criteria" + path, body=data, headers=send)
            response = connection.getresponse()
            raw = response.read()
            is_json = response.headers.get("Content-Type", "").startswith("application/json")
            return response.status, json.loads(raw) if is_json else raw
        finally:
            connection.close()

    def ok(self, *arguments, **options):
        status, answer = self.call(*arguments, **options)
        self.assertEqual(200, status, answer)
        return answer

    def fails(self, expected:int, *arguments, **options) -> str:
        status, answer = self.call(*arguments, **options)
        self.assertEqual(expected, status, answer)
        return answer["detail"]

    def receive(self, doc, name:str="기준.txt", who:str="김하나"):
        return self.call("POST", "/files", json.dumps(doc), who=who, headers={"X-File-Name": urllib.parse.quote(name), "Content-Type": "application/octet-stream"})

    def wait(self, draft_id:str, states:tuple=("editing",)) -> dict:
        for _attempt in range(300):
            draft = self.ok("GET", f"/drafts/{draft_id}")
            if draft["state"] in states:
                return draft
            time.sleep(0.02)
        self.fail(f"초안이 끝나지 않음: {draft}")

    def make(self, doc:dict, kind:str, name:str="시험시", edition:str="2026", who:str="김하나") -> str:
        status, draft = self.receive(doc, who=who)
        self.assertEqual(200, status, draft)
        self.ok("POST", f"/drafts/{draft['id']}/build", {"kind": kind, "name": name, "edition": edition}, who=who)
        self.wait(draft["id"])
        return draft["id"]

    def rows(self, draft_id:str, filter_name:str="all") -> list:
        return self.ok("GET", f"/drafts/{draft_id}/rows?filter={filter_name}")["rows"]

    def confirm_all(self, draft_id:str, who:str="김하나"):
        lines = [[row["no"], row["revision"]] for row in self.rows(draft_id, "todo")]
        if lines:
            self.ok("POST", f"/drafts/{draft_id}/confirm", {"rows": lines}, who=who)

    def submit(self, draft_id:str, who:str="김하나", skipped:int=0):
        return self.ok("POST", f"/drafts/{draft_id}/submit", {"accept_skipped": skipped}, who=who)

    def seen(self, draft_id:str) -> dict:
        diff = self.ok("GET", f"/drafts/{draft_id}/diff", who="이두리")
        return {"content_sha256": diff["content_sha256"], "active_token": diff["active_token"]}

    def apply(self, draft_id:str) -> dict:
        return self.ok("POST", f"/drafts/{draft_id}/approve", self.seen(draft_id), who="이두리")

    def applied_agency(self, doc:dict=None, edition:str="2026") -> str:
        draft_id = self.make(doc or agency_doc(), "agency", edition=edition)
        self.confirm_all(draft_id)
        self.submit(draft_id)
        self.apply(draft_id)
        return draft_id


class AccessTest(AdminServerTest):

    def test_who_can_enter(self):
        self.assertEqual("김하나", self.ok("GET", "")["me"])
        self.fails(403, "GET", "", headers={"X-Moai-Ui": None})
        self.fails(401, "GET", "", who="wrong")
        self.assertNotIn("wrong", self.log.getvalue())

    def test_block_after_five_wrong_keys(self):
        for _attempt in range(5):
            self.fails(401, "GET", "", who="wrong")
        self.fails(429, "GET", "")                                            # 맞는 키도 1분 동안 막힘

    def test_off_means_404(self):
        web = app_module._g_web_ui
        self.assertTrue(web.config()["criteria_admin"])
        cases = [("CRITERIA_ADMIN", {"ENABLED": False}), ("CRITERIA_ADMIN", {"ENABLED": True, "DIR": self.root, "MANAGERS": []}),
                 ("CRITERIA_ADMIN", {"ENABLED": True, "DIR": self.root, "MANAGERS": MANAGERS + MANAGERS}), ("POLICY", {"PROFILE": "trade_secret"})]
        for section, values in cases:
            with mock.patch.dict(self.settings, {section: values}):
                self.fails(404, "GET", "")
                self.assertNotIn("criteria_admin", web.config())

    def test_bad_files(self):
        self.assertEqual(415, self.receive(agency_doc(), name="기준.exe")[0])
        self.assertEqual(413, self.receive({"x": "가" * 1024 * 1024})[0])
        self.assertEqual(422, self.receive(document([]))[0])
        self.assertEqual(422, self.call("POST", "/files", "깨진 글".encode(), headers={"X-File-Name": "a.txt"})[0])
        self.assertEqual([], os.listdir(os.path.join(self.root, "uploads")))  # 거부한 파일은 남지 않음


#######################################################################################################
# US1 세부기준
#######################################################################################################
class AgencyFlowTest(AdminServerTest):

    def test_from_document_to_active(self):
        self.assertFalse(self.ok("GET", "")["active"]["agency"]["enabled"])
        draft_id = self.make(agency_doc(), "agency")
        self.assertEqual([], os.listdir(os.path.join(self.root, "uploads")))  # 초안이 끝나면 원본을 지움
        self.assertIn("확인할 것", self.fails(409, "POST", f"/drafts/{draft_id}/submit", {}))    # 모델이 지은 이름이 남음
        self.confirm_all(draft_id)
        self.submit(draft_id)
        diff = self.ok("GET", f"/drafts/{draft_id}/diff", who="이두리")
        self.assertEqual((0, 0), (diff["counts"]["removed"], diff["counts"]["changed"]))
        self.assertTrue(any("켜집니다" in note for note in diff["notes"]))
        version_before = app_module._g_policy_registry.version
        answer = self.apply(draft_id)
        self.assertEqual(("version", 1, "시험시"), (answer["active"]["mode"], answer["active"]["version"], answer["active"]["name"]))
        self.assertEqual("시험시", app_module._g_agency_criteria.name)         # 재시작 없이
        self.assertNotEqual(version_before, app_module._g_policy_registry.version)
        self.assertEqual("applied", self.ok("GET", f"/drafts/{draft_id}")["state"])

    def test_same_yaml_as_command_line(self):                                 # SC-002
        draft_id = self.make(agency_doc(), "agency")
        draft = self.service.store().get_draft(draft_id)
        section = self.service.draft_section()
        info = {"agency": draft["agency_key"], "name": "시험시", "source": "기준", "source_version": "2026", "source_file": "기준.txt",
                "source_sha256": draft["source_sha256"]}
        options = {"max_choices": self.service.max_choices(), "max_examples": section["MAX_EXAMPLES"], "min_prob": section["ASSIGN_MIN_PROB"],
                   "item_texts": build.read_item_texts(self.service.info_fn()["policy_path"])}
        self.assertEqual(build.build_draft(doc=agency_doc(), info=info, options=options, model=FakeModel()).yaml_text, draft["draft_yaml"])

    def test_missing_number_must_be_decided(self):
        self.model = FakeModel(choose=lambda prompt, numbers: ("0", 0.9))     # 모델도 모름
        doc = document([table([HEADER, ["민원과", "민원", "•민원 처리 대장", "", ""], ["감사과", "감사", "•불시 감사 계획", "제5호", "사유"]])])
        with mock.patch.dict(self.settings, {"CRITERIA_DRAFT": {**self.service.draft_section(), "ASSIGN_MODE": "rule_only"}}):
            draft_id = self.make(doc, "agency")
        row = next((row for row in self.rows(draft_id, "todo") if "no_number" in row["flags"]), None)
        self.assertIsNotNone(row, self.rows(draft_id))
        self.ok("POST", f"/drafts/{draft_id}/confirm", {"rows": [[row["no"], row["revision"]]]})
        self.fails(409, "POST", f"/drafts/{draft_id}/submit", {})             # 확인만으로는 안 되고 호를 정해야 함
        row = next(each for each in self.rows(draft_id) if each["no"] == row["no"])
        self.fails(400, "PATCH", f"/drafts/{draft_id}/rows/{row['no']}", {"revision": row["revision"], "number": "9"})
        self.ok("PATCH", f"/drafts/{draft_id}/rows/{row['no']}", {"revision": row["revision"], "number": "5"})
        self.confirm_all(draft_id)
        self.submit(draft_id)
        self.apply(draft_id)
        self.assertIn("5", {str(number) for number in app_module._g_agency_criteria.item_counts()})

    def test_two_people_editing_same_row(self):
        draft_id = self.make(agency_doc(), "agency")
        item = next(row for row in self.rows(draft_id) if row["values"]["kind"] == "item")
        path = f"/drafts/{draft_id}/rows/{item['no']}"
        self.ok("PATCH", path, {"revision": item["revision"], "values": {"name": "새 이름"}})
        self.fails(409, "PATCH", path, {"revision": item["revision"], "values": {"name": "다른 이름"}}, who="이두리")
        self.assertEqual("새 이름", next(row for row in self.rows(draft_id) if row["no"] == item["no"])["values"]["name"])
        for values in [{"evidence": "원문 고침"}, {"name": ""}, {"grade": "X"}, {"action": "지움"}, {"name": 3}]:
            self.fails(400, "PATCH", path, {"revision": item["revision"] + 1, "values": values})

    def test_csv_round_trip(self):
        draft_id = self.make(agency_doc(), "agency")
        path = f"/drafts/{draft_id}/review.csv"
        original = self.ok("GET", path)
        self.assertEqual({"changed": 0, "added": 0}, self.ok("POST", path, original)["counts"])
        lines = list(csv.DictReader(io.StringIO(original.decode("utf-8-sig"))))

        def dump(rows:list) -> bytes:
            text = io.StringIO()
            sheet = csv.DictWriter(text, fieldnames=list(lines[0]))
            sheet.writeheader()
            sheet.writerows(rows)
            return text.getvalue().encode("utf-8-sig")

        changed = copy.deepcopy(lines)
        changed[0]["name"] = "엑셀에서 고친 이름"
        original_text = {row["no"]: row["values"]["target_text"] for row in self.rows(draft_id)}
        changed[-1]["target_text"] = "원문을 바꿔치기"                          # 원문 칸은 고쳐도 무시
        self.assertEqual(1, self.ok("POST", path, dump(changed))["counts"]["changed"])
        self.assertEqual(original_text, {row["no"]: row["values"]["target_text"] for row in self.rows(draft_id)})
        self.assertIn("지워졌습니다", self.fails(400, "POST", path, dump(lines[:-1])))
        for line in lines:
            line["draft_sha12"] = "0" * 12
        self.fails(409, "POST", path, dump(lines))
        self.fails(400, "POST", path, "이름\n가".encode("cp949"))

    def test_model_down_then_resume(self):
        def down(prompt, numbers):
            raise ModelError("연결 안 됨")
        doc = agency_doc([["민원과", "민원", "•민원 처리 대장", "", ""]])
        good, self.model = self.model, FakeModel(choose=down)
        self.model.generate_json = lambda prompt, max_tokens=1500: down(prompt, [])
        _, draft = self.receive(doc)
        self.ok("POST", f"/drafts/{draft['id']}/build", {"kind": "agency", "name": "시험시"})
        self.assertIn("모델 서버", self.wait(draft["id"], ("stopped",))["message"])
        self.service.start()                                                  # 서버를 다시 켜도 원본이 남아 이어서 할 수 있음
        self.model = good
        self.ok("POST", f"/drafts/{draft['id']}/resume")
        self.wait(draft["id"])

    def test_cancel_while_building(self):
        gate = threading.Event()
        started = threading.Event()

        def slow(prompt, max_tokens=1500):
            started.set()
            gate.wait(10)
            return []
        self.model.generate_json = slow
        _, draft = self.receive(agency_doc())
        self.ok("POST", f"/drafts/{draft['id']}/build", {"kind": "agency", "name": "시험시"})
        self.assertTrue(started.wait(5))
        self.ok("POST", f"/drafts/{draft['id']}/cancel")
        gate.set()
        next_id = self.make(agency_doc(), "agency")                           # 일꾼이 살아 있어 다음 초안을 만듦
        self.assertEqual("cancelled", self.ok("GET", f"/drafts/{draft['id']}")["state"])
        self.assertEqual([], self.service.store().get_rows(draft["id"]))
        self.assertTrue(self.rows(next_id))

    def test_wrong_kind_can_be_chosen_again(self):
        _, draft = self.receive(agency_doc())
        self.ok("POST", f"/drafts/{draft['id']}/build", {"kind": "retention", "name": "시험시"})
        self.assertTrue(self.wait(draft["id"], ("received",))["message"])
        self.ok("POST", f"/drafts/{draft['id']}/build", {"kind": "agency", "name": "시험시"})
        self.wait(draft["id"])


#######################################################################################################
# 승인 우회 (SC-004) · 적용 실패 (SC-005)
#######################################################################################################
class ApprovalTest(AdminServerTest):

    def ready(self) -> tuple:
        draft_id = self.make(agency_doc(), "agency")
        self.confirm_all(draft_id)
        self.submit(draft_id)
        return draft_id, self.seen(draft_id)

    def assert_not_applied(self):
        self.assertIsNone(app_module._g_agency_criteria)
        self.assertEqual(self.fingerprint_before, app_module._g_policy_registry.version)
        self.assertFalse(os.path.exists(os.path.join(self.root, "active.json")))

    def test_bypass_attempts(self):
        draft_id, seen = self.ready()
        path = f"/drafts/{draft_id}/approve"
        self.fails(403, "POST", path, seen)                                   # 1) 만든 사람
        self.fails(401, "POST", path, seen, who="wrong")                      # 2) 틀린 키
        self.fails(403, "POST", path, seen, who="이두리", headers={"X-Moai-Ui": None})   # 3) 화면 밖에서
        self.fails(409, "POST", path, {**seen, "content_sha256": ""}, who="이두리")       # 4) 본 내용을 말하지 않음
        self.fails(409, "POST", path, {**seen, "content_sha256": "0" * 64}, who="이두리") # 5) 다른 내용
        self.fails(409, "POST", path, {**seen, "active_token": "x"}, who="이두리")        # 6) 지금 기준이 바뀜
        with mock.patch.dict(self.settings["CRITERIA_ADMIN"], {"MANAGERS": MANAGERS[1:2]}):
            self.fails(403, "POST", path, seen, who="이두리")                 # 7) 관리자가 한 명
        self.assert_not_applied()

        # 8) 요청한 뒤 고친 사람 : 요청이 풀리고, 고친 사람은 승인할 수 없음
        item = self.rows(draft_id)[0]
        self.ok("PATCH", f"/drafts/{draft_id}/rows/{item['no']}", {"revision": item["revision"], "values": {"name": "바꾼 이름"}}, who="이두리")
        self.fails(409, "POST", path, seen, who="박세찬")                     # 9) 요청이 풀린 초안
        self.submit(draft_id)
        self.fails(403, "POST", path, self.seen(draft_id), who="이두리")
        self.fails(409, "POST", path, seen, who="박세찬")                     # 10) 고치기 전에 본 지문
        # 11) 대신 요청한 사람도 승인할 수 없음
        self.ok("POST", f"/drafts/{draft_id}/return", {"reason": "다시"})
        self.submit(draft_id, who="박세찬")
        self.fails(403, "POST", path, self.seen(draft_id), who="박세찬")
        # 12) 승인한 적 없는 판을 바로 켜기
        self.fails(404, "POST", "/active", {"kind": "agency", "mode": "version", "key": "org_x", "version": 1, "reason": "그냥"}, who="이두리")
        self.fails(404, "POST", "/active", {"kind": "agency", "mode": "version", "key": "../../config", "version": 1, "reason": "그냥"}, who="이두리")
        self.assert_not_applied()

    def test_rows_changed_behind_the_screen(self):
        draft_id, seen = self.ready()
        with self.service.store().connect() as connection:
            connection.execute("UPDATE draft_rows SET values_json = replace(values_json, '감사', '검사') WHERE draft_id = ?", [draft_id])
        self.fails(409, "POST", f"/drafts/{draft_id}/approve", seen, who="이두리")
        self.assert_not_applied()

    def test_failures_keep_old_criteria(self):
        draft_id, seen = self.ready()
        path = f"/drafts/{draft_id}/approve"
        failures = [mock.patch.object(self.service, "apply_fn", lambda kind, section: "못 읽음"),
                    mock.patch.object(app_module, "_load_agency_criteria", side_effect=RuntimeError("뜻밖")),
                    mock.patch.object(active_criteria, "write_active", side_effect=OSError("디스크 가득")),
                    mock.patch.object(active_criteria, "section_for", side_effect=ActiveCriteriaError("지문 다름"))]
        for failure in failures:
            with failure:
                self.assertIn("전 기준을 그대로", self.fails(500, "POST", path, seen, who="이두리"))

            self.assert_not_applied()
            self.assertEqual("submitted", self.ok("GET", f"/drafts/{draft_id}")["state"])
            self.assertEqual([], self.ok("GET", "/versions?kind=agency")["versions"])
        with mock.patch.object(active_criteria, "write_version", side_effect=OSError("디스크 가득")):
            self.assertEqual(500, self.call("POST", path, seen, who="이두리")[0])
        self.assert_not_applied()
        self.apply(draft_id)                                                  # 문제가 없어지면 그대로 승인됨
        self.assertIsNotNone(app_module._g_agency_criteria)

    def test_approve_twice_at_once(self):
        draft_id, seen = self.ready()
        answers:list = []
        threads = [threading.Thread(target=lambda who=who: answers.append(self.call("POST", f"/drafts/{draft_id}/approve", seen, who=who)[0]))
                   for who in ("이두리", "박세찬")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([200, 409], sorted(answers))
        self.assertEqual(1, len(self.ok("GET", "/versions?kind=agency")["versions"]))


#######################################################################################################
# US4 이력 · 되돌리기 (SC-006)
#######################################################################################################
class HistoryTest(AdminServerTest):

    def activate(self, mode:str, version:int=0, reason:str="되돌림", expected:int=200):
        key = self.ok("GET", "/versions?kind=agency")["versions"][0]["key"]
        status, answer = self.call("POST", "/active", {"kind": "agency", "mode": mode, "key": key, "version": version, "reason": reason})
        self.assertEqual(expected, status, answer)
        return answer

    def test_back_to_old_version(self):
        self.applied_agency()
        first = app_module._g_policy_registry.version
        self.applied_agency(agency_doc([["민원과", "민원", "•민원인 연락처", "제6호", "사생활"]]), edition="2027")
        self.assertNotEqual(first, app_module._g_policy_registry.version)
        versions = self.ok("GET", "/versions?kind=agency")["versions"]
        self.assertEqual([(2, True), (1, False)], [(version["version"], version["in_use"]) for version in versions])
        self.activate("version", 1, reason="", expected=400)
        self.activate("version", 1)
        self.assertEqual(first, app_module._g_policy_registry.version)

        # 다시 켜도 같은 판
        restarted = {**self.settings, **copy.deepcopy(self.settings[active_criteria.BASE_KEY])}
        restarted = {name: value for name, value in restarted.items() if not name.startswith("_CRITERIA")}
        active_criteria.overlay_settings(restarted, PROJECT_ROOT)
        self.assertEqual(self.settings["AGENCY_CRITERIA"]["DIR"], restarted["AGENCY_CRITERIA"]["DIR"])

        self.activate("off")
        self.assertEqual(self.fingerprint_before, app_module._g_policy_registry.version)
        self.activate("version", 2)
        self.assertEqual("settings", self.activate("settings")["active"]["mode"])
        self.assertIsNone(app_module._g_agency_criteria)
        audit = self.ok("GET", "/versions?kind=agency")["audit"]
        self.assertEqual("되돌림", audit[0]["reason"])
        self.assertNotIn("불시 감사", json.dumps(audit, ensure_ascii=False))   # 이력에 문서 글이 없음

    def test_damaged_version_is_refused(self):
        self.applied_agency()
        self.applied_agency(edition="2027")
        path = active_criteria.version_path(self.root, "agency", app_module._g_agency_criteria.key, 1)
        with open(path, "a", encoding="utf-8") as version_file:
            version_file.write("# 몰래 고침\n")
        current = app_module._g_policy_registry.version
        self.activate("version", 1, expected=500)
        self.assertEqual(current, app_module._g_policy_registry.version)


#######################################################################################################
# US2 기록관리기준표
#######################################################################################################
class RetentionFlowTest(AdminServerTest):

    def test_full_table(self):
        draft_id = self.make(retention_doc(FULL_ROWS), "retention", "시험청")
        self.submit(draft_id)
        self.assertEqual(2, self.apply(draft_id)["active"]["count"])
        self.assertIsNotNone(app_module._g_retention.table)
        # 끄면 '오류' 가 아니라 '꺼짐' 으로
        self.ok("POST", "/active", {"kind": "retention", "mode": "off", "reason": "시험"})
        self.assertIsNone(app_module._g_retention.table)

    def test_failed_first_apply_stays_off(self):
        draft_id = self.make(retention_doc(FULL_ROWS), "retention", "시험청")
        self.submit(draft_id)
        seen = self.seen(draft_id)
        with mock.patch.object(app_module._g_retention, "reload", return_value="깨짐"):
            self.fails(500, "POST", f"/drafts/{draft_id}/approve", seen, who="이두리")
        self.assertIsNone(app_module._g_retention.table)
        self.assertEqual(self.fingerprint_before, app_module._g_policy_registry.version)

    def test_bare_table_needs_filling(self):
        draft_id = self.make(retention_doc(BARE_ROWS), "retention", "시험청")
        counts = self.ok("GET", f"/drafts/{draft_id}")["counts"]
        self.assertEqual((3, 0, 3), (counts["no_key"], counts["usable"], counts["no_disposition"]))
        self.assertIn("쓸 수 있는 줄이 없습니다", self.fails(409, "POST", f"/drafts/{draft_id}/submit", {}))

        # 업무 코드 표 → 한 줄은 직접 → 남은 처리는 원칙으로 (사람이 넣은 값은 바꾸지 않음)
        codes = {"X-File-Name": urllib.parse.quote("코드.csv"), "Content-Type": "application/octet-stream"}
        answer = self.ok("POST", f"/drafts/{draft_id}/fill", "업무명,업무코드\n사무분장,A01\n인사발령,A02\n".encode("cp949"), headers=codes)
        self.assertEqual(2, answer["counts"]["filled"])
        row = next(row for row in self.rows(draft_id) if row["values"]["name"] == "사무분장")
        self.assertTrue(row["blocking"])
        self.fails(400, "PATCH", f"/drafts/{draft_id}/rows/{row['no']}", {"revision": row["revision"], "values": {"disposition": "태움"}})
        self.ok("PATCH", f"/drafts/{draft_id}/rows/{row['no']}", {"revision": row["revision"], "values": {"disposition": "이관"}})
        self.assertEqual(2, self.ok("POST", f"/drafts/{draft_id}/fill", {"method": "rule"})["counts"]["filled"])
        origins = {row["values"]["name"]: (row["values"]["disposition"], row["origins"]["disposition"]) for row in self.rows(draft_id)}
        self.assertEqual({"사무분장": ("이관", "human"), "인사발령": ("이관", "rule"), "예산편성": ("폐기", "rule")}, origins)
        self.assertIn("1줄은 빠지고", self.fails(409, "POST", f"/drafts/{draft_id}/submit", {}))
        self.submit(draft_id, skipped=1)
        self.assertEqual(2, self.apply(draft_id)["active"]["count"])

    def test_next_edition_carries_and_marks(self):
        first = self.make(retention_doc(FULL_ROWS + [["총무과", "A03", "비품관리", "설명", "5년", "사유", "폐기"]]), "retention", "시험청", "2025")
        self.submit(first)
        self.apply(first)
        new_rows = [["총무과", "", "사무분장", "설명", "5년", "사유", ""], ["총무과", "", "인사발령", "설명", "10년", "사유", ""],
                    ["총무과", "", "새 업무", "설명", "5년", "사유", ""]]
        second = self.make(retention_doc(new_rows), "retention", "시험청", "2026")
        values = {row["values"]["name"]: row for row in self.rows(second)}
        self.assertEqual(("A01", "carried"), (values["사무분장"]["values"]["business_code"], values["사무분장"]["origins"]["business_code"]))
        self.assertEqual("", values["인사발령"]["values"]["business_code"])   # 기간이 바뀌면 이어받지 않음
        self.assertEqual("", values["새 업무"]["values"]["business_code"])
        self.assertEqual("인사발령", self.rows(second, "changed")[0]["values"]["name"])      # 짧아진 줄이 맨 위
        self.assertEqual(["비품관리"], self.ok("GET", f"/drafts/{second}")["info"]["removed"])

    def test_same_key_different_result_blocks(self):
        rows = [["총무과", "A01", "사무분장", "설명", "5년", "사유", "폐기"], ["기획과", "A01", "사무분장", "설명", "10년", "사유", "폐기"]]
        draft_id = self.make(retention_doc(rows), "retention", "시험청")
        todo = self.rows(draft_id, "todo")
        self.assertEqual(2, len(todo))
        self.confirm_all(draft_id)
        self.fails(409, "POST", f"/drafts/{draft_id}/submit", {})             # 확인만으로는 안 됨
        self.ok("PATCH", f"/drafts/{draft_id}/rows/{todo[1]['no']}", {"revision": todo[1]["revision"] + 1, "values": {"action": "drop"}})
        self.submit(draft_id)


#######################################################################################################
# US3 법 · 지침
#######################################################################################################
class GuidelineFlowTest(AdminServerTest):

    def test_compare_decide_request(self):
        draft_id = self.make(law_doc(), "guideline", "시험법", "2026")
        todo = self.rows(draft_id, "todo")
        self.assertTrue(todo)
        path = f"/drafts/{draft_id}/decisions/{todo[0]['no']}"
        self.fails(400, "PUT", path, {"decision": "바로 적용"})
        self.ok("PUT", path, {"decision": "change", "memo": "1호 글을 고쳐야 함"}, who="이두리")
        self.assertEqual(len(todo) - 1, len(self.rows(draft_id, "todo")))
        text = self.ok("GET", f"/drafts/{draft_id}/request.md").decode("utf-8")
        for word in ["시험법", "1호 글을 고쳐야 함", "이두리"]:
            self.assertIn(word, text)
        for suffix in ["submit", "approve"]:                                  # 지침은 적용하는 길이 없음
            self.assertIn(self.call("POST", f"/drafts/{draft_id}/{suffix}", {}, who="이두리")[0], (404, 409))
        self.assertEqual(self.fingerprint_before, app_module._g_policy_registry.version)

    def test_two_editions(self):
        self.make(law_doc(), "guideline", "시험법", "2025")
        draft_id = self.make(law_doc("국가안보에 관한 정보"), "guideline", "시험법", "2026")
        answer = self.ok("GET", f"/drafts/{draft_id}/editions")
        self.assertEqual("2025", answer["old"]["edition"])
        self.assertTrue(answer["changes"])


# 물려받은 시험이 없는 바탕 클래스는 돌리지 않음
def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for case in [KindTest, ManagerKeyTest, VersionFileTest, AccessTest, AgencyFlowTest, ApprovalTest, HistoryTest, RetentionFlowTest, GuidelineFlowTest]:
        suite.addTests(loader.loadTestsFromTestCase(case))
    return suite


if __name__ == "__main__":
    unittest.main()
