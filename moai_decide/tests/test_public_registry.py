#----------------------------------------------------------------------
# MD-034 공표 원문 등록부 시험 (예전 DB · 등록 · 승인 · 제안 · 트리아지 · 정책 지문 · 일괄 등록 · 통계)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_public_registry -v
# - 모델 서버 없이 돈다 (가짜 LLM). 준비 코드는 tests/test_fingerprint.py 의 것을 함께 쓴다
# - 글은 모두 지어낸 글 (tune 묶음 — 측정에 쓰는 eval 묶음은 건드리지 않음)
#----------------------------------------------------------------------

import datetime
import os
import sqlite3
import sys
import unittest
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from fastapi import HTTPException                                                              # noqa: E402

import src.server.app as app_module                                                            # noqa: E402
import src.server.result_store as store_module                                                 # noqa: E402
from src.policy import fingerprint as fp                                                       # noqa: E402
from src.server.fingerprint_store import CREATE_TABLE_SQL, FingerprintStore                    # noqa: E402
from src.server.schemas import FingerprintAction, FingerprintCreate, FingerprintTest           # noqa: E402
from src.server.triage import REASON_PUBLIC_MATCH, decide_review_status                        # noqa: E402
from tests import make_public_samples as public_samples                                        # noqa: E402
from tests.test_fingerprint import KEY_ENV, FingerprintServerBase, route                       # noqa: E402
from tools import public_registry_import as importer                                           # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
DOCS = {document["name"]: document for document in public_samples.build_public_split("tune")}
PUBLIC_TEXT = DOCS["공표_02"]["text"]
EDITED_TEXT = DOCS["공표_02_앞뒤덧붙임"]["text"]
SENSITIVE_TEXT = DOCS["공표_02_민감100"]["text"]
OTHER_PUBLIC_TEXT = DOCS["공표_05"]["text"]
UNRELATED_TEXT = DOCS["무관_050"]["text"]
JUDGE_S = "PROBS 0.02 0.96 0.02\n"        # 가짜 LLM 에게 S 로 판정하라는 줄
JUDGE_C = "PROBS 0.97 0.02 0.01\n"
JUDGE_S_WITH_C_RISK = "PROBS 0.15 0.80 0.05\n"
REF = "https://example.go.kr/news/1"


#######################################################################################################
# 공통 준비 : 공표 원문만 켠 서버 (기밀 원본 지문은 필요할 때 켬)
#######################################################################################################
class PublicServerBase(FingerprintServerBase):

    def setUp(self):
        super().setUp()
        self.set_enabled(source=False, public=True)

    def set_enabled(self, source:bool, public:bool, **public_values):
        self.settings["FINGERPRINT"]["ENABLED"] = source
        self.settings["PUBLIC_REGISTRY"] = {"ENABLED": public, **public_values}
        self.assertEqual(self.service.load(), "")

    def register_public(self, path:str, ref:str = REF, on:str = "2026-12-01", grade:str = "", name:str = "12월 보도자료"):
        body = FingerprintCreate(path=path, kind="public", reason="시험", registered_by="kim", name=name,
                                 published_ref=ref, published_on=on, grade=grade)
        return route("create_fingerprint")(body, x_reviewer=None)

    def public_active(self, name:str = "보도자료.txt", text:str = PUBLIC_TEXT) -> str:
        item = self.register_public(path=self.write(name, text))
        self.approve(item.id)
        return item.id

    def classify_text(self, text:str, name:str = "새문서.txt"):
        return self.classify(self.write(name, text)).result


#######################################################################################################
# 1) 저장소 : 예전 DB · 종류 나누기
#######################################################################################################
class StoreTest(PublicServerBase):

    # 예전(MD-027) DB 를 열면 칸이 더해지고 기존 지문은 source. 두 번 열어도 같음 (T004 · FR-012)
    def test_old_db_gets_columns(self):
        old_path = os.path.join(self.work_dir, "old.db")
        connection = sqlite3.connect(old_path)
        for table_sql in CREATE_TABLE_SQL:
            connection.execute(table_sql)
        connection.execute("INSERT INTO fingerprints (id, name, grade, reason, status, sketch, shingle_count, char_count, shingle_chars, "
                           "sample_modulus, normalize_version, source_kind, registered_by, created_at, updated_at) "
                           "VALUES ('fp_old', 'n', 'C', 'r', 'active', x'', 1, 1, 7, 4, 1, 'text', 'k', 't', 't')")
        connection.commit()
        connection.close()
        for _ in range(2):
            row = FingerprintStore(db_path=old_path).get("fp_old")
            self.assertEqual((row["kind"], row["published_ref"], row["published_on"], row["grade"]), ("source", None, None, "C"))
        self.assertEqual(len(FingerprintStore(db_path=old_path).list_rows(kind="source")), 1)
        self.assertEqual(FingerprintStore(db_path=old_path).list_rows(kind="public"), [])

    # 공표 원문은 기밀 색인에, 기밀 원본은 공표 색인에 들어가지 않음 (FR-001)
    def test_indexes_are_separate(self):
        self.set_enabled(source=True, public=True)
        public_id = self.public_active()
        source_id = self.register_active("원본.txt", UNRELATED_TEXT, grade="S")
        self.assertEqual((self.service.state.index.ids, self.service.state.public_index.ids), ([source_id], [public_id]))
        rows = route("list_fingerprints")(kind="public")
        self.assertEqual([item.id for item in rows["fingerprints"]], [public_id])
        self.assertEqual(route("list_fingerprints")()["count"], 2)
        self.assert_http(400, route("list_fingerprints"), kind="x")

    # 0건 · 승인 전 · 끈 뒤에는 정책 판이 그대로 (T006 · FR-010)
    def test_policy_version_only_when_active(self):
        before = self.policy_version
        item = self.register_public(path=self.write("a.txt", PUBLIC_TEXT))
        self.assertEqual(self.policy_version, before)
        self.approve(item.id)
        with_one = self.policy_version
        self.assertNotEqual(with_one, before)
        self.set_enabled(source=False, public=True, MATCH_CONTAINMENT=0.9)   # 문턱도 판정 기준
        self.assertNotIn(self.policy_version, (before, with_one))
        self.set_enabled(source=False, public=True)
        self.assertEqual(self.policy_version, with_one)
        route("disable_fingerprint")(item.id, FingerprintAction(actor="lee"), x_reviewer=None)
        self.assertEqual(self.policy_version, before)


#######################################################################################################
# 2) 등록 · 승인 (US1)
#######################################################################################################
class RegisterTest(PublicServerBase):

    def test_register_then_approve(self):
        path = self.write("보도자료.txt", PUBLIC_TEXT)
        item = self.register_public(path=path)
        self.assertTrue(item.id.startswith("pub_"))
        self.assertEqual((item.kind, item.grade, item.status, item.published_ref, item.published_on),
                         ("public", "O", "pending_approval", REF, "2026-12-01"))
        self.assertFalse(self.service.is_active())                      # 승인 전에는 안 쓰임
        self.assert_http(403, self.approve, item.id, approver="kim")    # 같은 사람
        self.assertEqual(self.approve(item.id).status, "active")
        self.assertTrue(self.service.is_active())

    def test_bad_input(self):
        path = self.write("a.txt", PUBLIC_TEXT)
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.assertIn("공표처", self.assert_http(400, self.register_public, path=path, ref="  "))
        for bad_date in ["", "2026-13-01", "20261201", "2026-1-1", "어제"]:
            self.assert_http(400, self.register_public, path=path, on=bad_date)
        self.assertIn("오늘보다 뒤", self.assert_http(400, self.register_public, path=path, on=tomorrow))
        self.assert_http(400, self.register_public, path=path, grade="S")
        create = route("create_fingerprint")
        self.assert_http(400, create, FingerprintCreate(path=path, kind="x", reason="r", registered_by="k"), x_reviewer=None)
        self.assertEqual(self.register_public(path=path, grade="O", on=datetime.date.today().isoformat()).grade, "O")

    # 기밀 원본에는 공표처를 적을 수 없고, 등급이 여전히 필요함
    def test_source_rules_unchanged(self):
        self.set_enabled(source=True, public=True)
        path = self.write("a.txt", PUBLIC_TEXT)
        create = route("create_fingerprint")
        self.assert_http(400, create, FingerprintCreate(path=path, reason="r", registered_by="k"), x_reviewer=None)
        self.assert_http(400, create, FingerprintCreate(path=path, grade="C", published_ref=REF, reason="r", registered_by="k"), x_reviewer=None)

    # 같은 파일은 기밀이면서 공표일 수 없음 (양쪽 방향, 승인 대기 중이어도)
    def test_same_file_as_source(self):
        self.set_enabled(source=True, public=True)
        path = self.write("a.txt", PUBLIC_TEXT)
        source_id = self.register(path=path).id
        self.assertIn(source_id, self.assert_http(409, self.register_public, path=path))
        other_path = self.write("b.txt", OTHER_PUBLIC_TEXT)
        public_id = self.register_public(path=other_path).id
        self.assertIn(public_id, self.assert_http(409, self.register, path=other_path))

    # 고친 글이 기밀 원본과 겹치면 승인 거부 — 원본 지문 기능을 꺼 두었어도
    def test_approve_rejected_when_overlaps_source(self):
        self.set_enabled(source=True, public=True)
        source_id = self.register_active("원본.txt", PUBLIC_TEXT)
        item = self.register_public(path=self.write("고친것.txt", EDITED_TEXT))
        self.assertIn(source_id, self.assert_http(409, self.approve, item.id))
        self.set_enabled(source=False, public=True)
        self.assert_http(409, self.approve, item.id)
        self.assertFalse(self.service.is_active())
        # 다른 글은 승인됨
        self.assertEqual(self.approve(self.register_public(path=self.write("c.txt", OTHER_PUBLIC_TEXT)).id).status, "active")

    # 긴 공표 원문 속에 짧은 기밀 원본이 통째로 : 공표 원문 기준 비율은 낮지만 거부해야 함
    def test_approve_rejected_when_source_is_inside(self):
        self.set_enabled(source=True, public=True)
        secret_text = UNRELATED_TEXT[:500]
        self.register_active("짧은기밀.txt", secret_text)
        long_text = PUBLIC_TEXT + OTHER_PUBLIC_TEXT + DOCS["공표_08"]["text"] + secret_text
        self.assertLess(fp.exact_ratios(new_text=long_text, source_text=secret_text)[0], 0.3)
        item = self.register_public(path=self.write("긴것.txt", long_text))
        self.assert_http(409, self.approve, item.id)

    def test_no_text_in_db(self):
        self.public_active()
        with open(self.db_path, "rb") as db_file:
            db_bytes = db_file.read()
        for word in {word for word in PUBLIC_TEXT.split() if len(word) >= 5}:
            self.assertNotIn(word.encode("utf-8"), db_bytes)
            self.assertNotIn(word, self.log.getvalue())

    # 켜진 종류만 등록 · 승인할 수 있음
    def test_each_feature_switch(self):
        path = self.write("a.txt", PUBLIC_TEXT)
        self.assertIn("FINGERPRINT", self.assert_http(503, self.register, path=path))
        item = self.register_public(path=path)
        self.set_enabled(source=True, public=False)
        self.assertIn("PUBLIC_REGISTRY", self.assert_http(503, self.register_public, path=path))
        self.assert_http(503, self.approve, item.id)
        self.assertEqual(route("list_fingerprints")(kind="public")["count"], 1)   # 목록은 보임
        self.set_enabled(source=False, public=False)
        self.assert_http(503, route("list_fingerprints"))

    # 등록 전 시험은 공표 원문 문턱(0.8)으로
    def test_run_test_uses_public_threshold(self):
        item = self.register_public(path=self.write("a.txt", PUBLIC_TEXT))
        report = route("fingerprint_test")(item.id, FingerprintTest(paths=[self.write("b.txt", EDITED_TEXT)]), x_reviewer=None)
        self.assertEqual((report["threshold"], report["over_count"]), (0.8, 1))

    def test_wrong_settings_stop_server(self):
        for values in [{"MODE": "confirm"}, {"MATCH_CONTAINMENT": 0}, {"MATCH_CONTAINMENT": 1.5}]:
            self.settings["PUBLIC_REGISTRY"] = {"ENABLED": True, **values}
            with self.assertRaises(ValueError):
                self.service.check_public_settings()
        self.settings["PUBLIC_REGISTRY"] = {}
        self.service.check_public_settings()


#######################################################################################################
# 3) 분류 : 제안 (US2)
#######################################################################################################
class SuggestTest(PublicServerBase):

    # S · 겹침 → 등급 · 확률은 그대로, 사유와 제안만
    def test_suggest_for_s(self):
        public_id = self.public_active()
        path = self.write("보고서.txt", JUDGE_S + EDITED_TEXT)
        response = self.classify(path)
        result = response.result
        self.assertEqual((result.code, result.final_grade, result.confidence), ("S", "S", 0.96))
        self.assertEqual(result.probs, {"critical": 0.02, "secure": 0.96, "open": 0.02})
        self.assertEqual((result.review_status, result.review_reason, result.provisional_grade), ("needs_review", REASON_PUBLIC_MATCH, "S"))
        match = result.public_match
        self.assertEqual((match["id"], match["name"], match["published_ref"], match["suggested_grade"], match["note"]),
                         (public_id, "12월 보도자료", REF, "O", None))
        self.assertNotIn("is_cut", match)
        # 겹치지 않은 글자 수 : 어림값이 정확 계산과 비슷
        exact_ratio = fp.exact_ratios(new_text=JUDGE_S + EDITED_TEXT, source_text=PUBLIC_TEXT)[0]
        exact_rest = len(fp.normalize_text(JUDGE_S + EDITED_TEXT)) * (1 - exact_ratio)
        self.assertAlmostEqual(match["rest_chars"], exact_rest, delta=60)
        self.assertIn(f"겹치지 않은 글 약 {match['rest_chars']}자", result.rationale.detail)
        self.assertIn("제안 등급 O", result.rationale.detail)
        self.assertIn("public_fingerprints", result.processing.policy_components)
        self.assertNotIn("fingerprints", result.processing.policy_components)   # 꺼진 기밀 원본과는 견주지 않음
        # 검토자가 나중에 봐도 같은 정보
        saved = store_module.get_result_store().get_result(response.request_id)
        self.assertEqual(saved["processing"]["public_match"], match)
        self.assertEqual(saved["final_grade"], "S")

    # 민감 문단을 끼운 문서 : 등급은 안 내려가고 겹치지 않은 글이 드러남
    def test_sensitive_paragraph(self):
        self.public_active()
        result = self.classify_text(JUDGE_S + SENSITIVE_TEXT)
        self.assertEqual(result.final_grade, "S")
        if result.public_match is not None:
            self.assertGreater(result.public_match["rest_chars"], 40)

    def test_no_suggest_for_c(self):
        self.public_active()
        result = self.classify_text(JUDGE_C + EDITED_TEXT)
        self.assertEqual((result.final_grade, result.review_status), ("C", "auto_confirmed"))
        self.assertIsNone(result.public_match["suggested_grade"])
        self.assertIn("최종 등급 C", result.public_match["note"])
        self.assertNotIn("제안 등급 O", result.rationale.detail)

    # 이미 O : 근거만, 검토 상태는 그대로
    def test_already_open(self):
        self.public_active()
        result = self.classify_text(EDITED_TEXT)
        self.assertEqual((result.final_grade, result.review_status, result.public_match["suggested_grade"]), ("O", "auto_confirmed", None))
        self.assertIn("공표 원문", result.rationale.detail)

    # C 일 가능성이 문턱 이상 : 과소 분류 위험 사유가 먼저이고 제안도 하지 않음
    def test_c_risk_first(self):
        self.public_active()
        result = self.classify_text(JUDGE_S_WITH_C_RISK + EDITED_TEXT)
        self.assertEqual(result.review_reason, "underclass_risk_c")
        self.assertIsNone(result.public_match["suggested_grade"])

    # 기밀 원본과도 겹치면 기밀이 이김
    def test_source_wins(self):
        self.set_enabled(source=True, public=True)
        self.public_active()
        self.register_active("기밀.txt", UNRELATED_TEXT[:1500], grade="S")
        text = JUDGE_S + PUBLIC_TEXT * 1 + UNRELATED_TEXT[:350]
        self.settings["FINGERPRINT"]["MATCH_CONTAINMENT"] = 0.05   # 기밀이 조금만 섞여도 일치로 보게
        result = self.classify_text(text)
        self.assertIsNotNone(result.fingerprint)
        self.assertIsNotNone(result.public_match)
        self.assertIsNone(result.public_match["suggested_grade"])
        self.assertIn("기밀 원본", result.public_match["note"])
        self.assertNotEqual(result.review_reason, REASON_PUBLIC_MATCH)

    # 업무 · 탐지기 때문에 S 인 결과에는 제안하지 않음
    def test_no_suggest_when_grade_was_raised(self):
        self.public_active()
        result = self.classify_text(JUDGE_S + EDITED_TEXT)

        def note_of(**changes) -> str:
            changed = result.model_copy(update={"fingerprint": None, **changes})
            return self.service._no_suggest_reason(result=changed)

        self.assertEqual(note_of(), "")
        self.assertIn("올라간 등급", note_of(code="O"))
        self.assertIn("업무 기본등급", note_of(business_default="S"))
        self.assertEqual(note_of(business_default="O"), "")
        self.assertIn("탐지기", note_of(taxonomy_result={"detector": {"applied": True, "default_grade": "S"}}))
        self.assertEqual(note_of(taxonomy_result={"detector": {"applied": False, "default_grade": "S"}}), "")
        self.assertIn("쪽 상한", note_of(public_match={**result.public_match, "is_cut": True}))

    def test_unrelated_and_short(self):
        self.public_active()
        self.assertIsNone(self.classify_text(JUDGE_S + UNRELATED_TEXT).public_match)
        self.assertIsNone(self.classify_text(JUDGE_S + PUBLIC_TEXT[:200]).public_match)

    # 많이 겹치는 것 하나를 근거로, 나머지는 others
    def test_best_public_first(self):
        whole_id = self.public_active("전체.txt", PUBLIC_TEXT + "\n" + OTHER_PUBLIC_TEXT)
        part_id = self.public_active("하나.txt", PUBLIC_TEXT)
        result = self.classify_text(JUDGE_S + PUBLIC_TEXT + OTHER_PUBLIC_TEXT[:100])
        self.assertEqual((result.public_match["id"], result.public_match["others"]), (whole_id, [part_id]))

    # 압축 : 하위 항목에만 보이고 겉 결과에는 제안 · 사유가 없음
    def test_container(self):
        self.public_active()
        zip_path = os.path.join(self.work_dir, "묶음.zip")
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("press.txt", JUDGE_S + EDITED_TEXT)
            archive.writestr("copy/press.txt", JUDGE_S + EDITED_TEXT)
            archive.writestr("plain.txt", UNRELATED_TEXT)
        result = self.classify(zip_path).result
        self.assertIsNone(result.public_match)
        self.assertNotEqual(result.review_reason, REASON_PUBLIC_MATCH)
        by_path = {child["path_in_container"]: child for child in result.children}
        for path in ["press.txt", "copy/press.txt"]:
            self.assertEqual(by_path[path]["public_match"]["suggested_grade"], "O")
            self.assertNotEqual(by_path[path]["review_reason"], REASON_PUBLIC_MATCH)
        self.assertNotIn("public_match", by_path["plain.txt"])
        self.assertIn("public_fingerprints", result.processing.policy_components)

    # 사람이 이미 정한 등급이 있으면 제안을 거둠
    def test_withdrawn_when_person_decided(self):
        self.public_active()
        path = self.write("보고서.txt", JUDGE_S + EDITED_TEXT)
        first = self.classify(path)
        review = route("review_result")
        review_body = app_module.ReviewRequest(action="confirm", reviewer="lee", reason="그대로")
        review(first.request_id, review_body, x_reviewer=None)
        second = self.classify(path)
        self.assertEqual(second.result.review_reason, "manual_override_kept")
        self.assertIsNone(second.result.public_match["suggested_grade"])
        self.assertNotIn("제안 등급 O", second.result.rationale.detail)
        saved = store_module.get_result_store().get_result(second.request_id)
        self.assertIsNone(saved["processing"]["public_match"]["suggested_grade"])
        self.assertNotIn("제안 등급 O", saved["rationale"]["detail"])

    # SC-004 : 끔 · 0건 · 승인 전 · 끈 뒤 응답 전체가 같음 (칸 이름까지)
    def test_off_or_empty_is_identical(self):
        path = self.write("문서.txt", JUDGE_S + EDITED_TEXT)

        def snapshot() -> dict:
            data = self.classify(path).model_dump(mode="json")
            for name in ["request_id", "elapsed_ms", "timestamp"]:
                data.pop(name)
            data["result"]["processing"].pop("policy_loaded_at")
            return data

        self.set_enabled(source=False, public=False)
        off = snapshot()
        self.assertNotIn("public_match", off["result"])
        self.set_enabled(source=False, public=True)
        self.assertEqual(snapshot(), off)
        item = self.register_public(path=self.write("원문.txt", PUBLIC_TEXT))
        self.assertEqual(snapshot(), off)
        self.approve(item.id)
        self.assertIn("public_match", snapshot()["result"])
        route("disable_fingerprint")(item.id, FingerprintAction(actor="lee"), x_reviewer=None)
        self.assertEqual(snapshot(), off)

    # 조회가 실패해도 분류는 됨
    def test_lookup_error_keeps_classification(self):
        self.public_active()
        self.service.state.public_sources = {}
        result = self.classify_text(JUDGE_S + EDITED_TEXT)
        self.assertEqual((result.final_grade, result.public_match), ("S", None))


#######################################################################################################
# 4) 트리아지 순서 · 설정 (T014 · T015)
#######################################################################################################
class TriageOrderTest(unittest.TestCase):

    def decide(self, **changes) -> str:
        args = {"code": "S", "probs": {"critical": 0.01, "secure": 0.98, "open": 0.01}, "request_id": "r",
                "triage_settings": {"SAMPLE_RATE": 0.0}, "public_suggested": True}
        args.update(changes)
        return decide_review_status(**args)["review_reason"]

    def test_order(self):
        self.assertEqual(self.decide(), REASON_PUBLIC_MATCH)
        self.assertEqual(self.decide(probs={"critical": 0.2, "secure": 0.7, "open": 0.1}), "underclass_risk_c")
        self.assertEqual(self.decide(probs={"critical": 0.01, "secure": 0.6, "open": 0.39}), REASON_PUBLIC_MATCH)   # 확신 낮음보다 먼저
        self.assertEqual(self.decide(doc_chunks_truncated=True), "doc_chunks_truncated")
        self.assertIsNone(self.decide(public_suggested=False))
        self.assertIsNone(self.decide(triage_settings={"SAMPLE_RATE": 0.0, "REVIEW_PUBLIC_MATCH": False}))

    def test_default_settings_do_not_change_policy_version(self):
        settings = app_module._load_settings()
        self.assertFalse(settings["PUBLIC_REGISTRY"]["ENABLED"])
        versions:list = []
        saved_registry = app_module._g_policy_registry
        try:
            for triage in [{}, {"REVIEW_PUBLIC_MATCH": True}, {"REVIEW_PUBLIC_MATCH": False}]:
                app_module._g_policy_registry = app_module.PolicyRegistry()
                app_module._register_triage_component(settings={"TRIAGE": triage})
                versions.append(app_module._g_policy_registry.version)
        finally:
            app_module._g_policy_registry = saved_registry
        self.assertEqual(versions[0], versions[1])
        self.assertNotEqual(versions[0], versions[2])


#######################################################################################################
# 5) 일괄 등록 · 통계 (US3)
#######################################################################################################
class ImportAndStatsTest(PublicServerBase):

    # 서버 라우트를 바로 부르는 등록 함수 (HTTP 대신)
    def register_fn(self, body:dict):
        try:
            item = route("create_fingerprint")(FingerprintCreate(**body), x_reviewer=None)
            return item.model_dump(), ""
        except HTTPException as e:
            return {}, f"{e.status_code} {e.detail}"

    def test_import_reports_each_line(self):
        good_path = self.write("a.txt", PUBLIC_TEXT)
        outside_path = self.write("밖.txt", OTHER_PUBLIC_TEXT, folder=self.outside_dir)
        lines = ["path,published_ref,published_on,name", f"{good_path},{REF},2026-12-01,이름", f"{outside_path},{REF},2026-12-01,",
                 f"{good_path},,2026-12-01,", f"{good_path},{REF},2026-12-01,또"]
        for encoding in ["utf-8-sig", "cp949"]:
            csv_path = os.path.join(self.work_dir, f"{encoding}.csv")
            with open(csv_path, "w", encoding=encoding) as csv_file:
                csv_file.write("\n".join(lines))
            rows, error = importer.read_rows(csv_path=csv_path)
            self.assertEqual((error, [row["line"] for row in rows], rows[0]["name"]), ("", [2, 3, 4, 5], "이름"))
        results = importer.import_rows(rows=rows, registered_by="kim", register_fn=self.register_fn)
        self.assertEqual([result["ok"] for result in results], [True, False, False, False])
        self.assertIn("403", results[1]["error"])           # 허용 폴더 밖
        self.assertIn("published_ref", results[2]["error"])  # 빈 칸
        self.assertIn("409", results[3]["error"])           # 같은 파일
        listed = route("list_fingerprints")(kind="public")["fingerprints"]
        self.assertEqual([(item.status, item.name) for item in listed], [("pending_approval", "이름")])

    def test_import_missing_column(self):
        csv_path = self.write("bad.csv", "path,name\na,b\n")
        self.assertIn("published_ref", importer.read_rows(csv_path=csv_path)[1])
        self.assertNotEqual(importer.read_rows(csv_path=os.path.join(self.work_dir, "없음.csv"))[1], "")

    # 제안 4건 : 받아들임 1 · 그대로 1 · 승인 대기 1 · 안 봄 1. 제안하지 않은 겹침(O)은 세지 않음
    def test_stats(self):
        self.public_active()
        request_ids:list = []
        for number in range(4):
            path = self.write(f"보고{number}.txt", JUDGE_S + EDITED_TEXT + f" 번호{number}")
            request_ids.append(self.classify(path).request_id)
        self.classify_text(EDITED_TEXT)
        review = route("review_result")
        approve = route("approve_result")
        lower = app_module.ReviewRequest(action="change", new_grade="O", reason="공표 자료", reviewer="lee")
        review(request_ids[0], lower, x_reviewer=None)
        approve(request_ids[0], app_module.ApproveRequest(approve=True, approver="park"), x_reviewer=None)
        review(request_ids[1], app_module.ReviewRequest(action="confirm", reviewer="lee"), x_reviewer=None)
        review(request_ids[2], lower, x_reviewer=None)
        stats = store_module.get_result_store().get_triage_stats()["public_match"]
        self.assertEqual(stats, {"suggested": 4, "accepted": 1, "kept": 1, "raised": 0, "pending": 2, "accept_rate": 0.5})


# 표본 구성 · 재현성
class SampleTest(unittest.TestCase):

    def test_counts(self):
        for split in ["tune", "eval"]:
            documents = public_samples.build_public_split(split)
            self.assertEqual([document["text"] for document in documents],
                             [document["text"] for document in public_samples.build_public_split(split)])
            counts:dict = {}
            for document in documents:
                counts[document["kind"]] = counts.get(document["kind"], 0) + 1
            self.assertEqual(counts, {"public": 20, "edited": 40, "sensitive": 30, "unrelated": 100})


if __name__ == "__main__":
    unittest.main()
