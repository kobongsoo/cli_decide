#----------------------------------------------------------------------
# MD-027 원본 지문 시험 (계산 · 저장 · 관리 API · 분류 상속 · 트리아지 · 정책 지문)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_fingerprint -v
# - 모델 서버 없이 돈다 (가짜 LLM). 라우트 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_detectors 와 같은 방식)
# - 글은 모두 tests/make_fingerprint_samples.py 가 만드는 지어낸 글 (tune 묶음 — 측정에 쓰는 eval 묶음은 건드리지 않음)
#----------------------------------------------------------------------

import contextlib
import copy
import io
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
import unittest
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from fastapi import HTTPException                                                              # noqa: E402

import src.server.app as app_module                                                            # noqa: E402
import src.server.result_store as store_module                                                 # noqa: E402
from src.policy import fingerprint as fp                                                       # noqa: E402
from src.server.fingerprint_store import FingerprintStore, WARNING_MANY_MATCHES                # noqa: E402
from src.server.schemas import (ClassifyRequest, FingerprintAction, FingerprintApprove,        # noqa: E402
                                FingerprintCreate, FingerprintTest, Status)
from src.server.triage import decide_review_status, DEFAULT_TRIAGE_SETTINGS, REASON_FINGERPRINT_RAISE   # noqa: E402
from tests import make_fingerprint_samples as samples                                          # noqa: E402
from tests.test_triage import ProbFakeClassifier                                               # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
KEY = fp.derive_key("unit-test-secret-0123456789")
KEY_ENV = "MOAI_FINGERPRINT_KEY_UNITTEST"
SECRET = "unit-test-secret-abcdefghijkl"
TUNE_DOCS = {document["name"]: document for document in samples.build_split("tune")}   # 이름 → 문서
ORIGINAL_TEXT = TUNE_DOCS["원본_05"]["text"]          # 양식 없는 원본
DERIVED_TEXT = TUNE_DOCS["원본_05_표수정"]["text"]
EXCERPT_TEXT = TUNE_DOCS["원본_05_발췌"]["text"]
UNRELATED_TEXT = TUNE_DOCS["무관_050"]["text"]


#------------------------------------------------------------------
# 앱에 붙은 라우트 함수 찾기 (이름으로)
#------------------------------------------------------------------
def route(name:str):
    for app_route in app_module.app.routes:
        if getattr(app_route, "name", "") == name:
            return app_route.endpoint
    raise AssertionError(f"라우트 없음: {name}")


#######################################################################################################
# 1) 계산
#######################################################################################################
class FingerprintCalcTest(unittest.TestCase):

    def test_same_text_same_sketch(self):
        self.assertEqual(fp.make_sketch(ORIGINAL_TEXT, KEY), fp.make_sketch(ORIGINAL_TEXT, KEY))

    # 띄어쓰기 · 줄바꿈 · 표 선 · 자모 분리(NFD) · 전각 숫자는 같은 글
    def test_normalize_ignores_layout(self):
        plain = "제1조 (목적) 단가 1,000 원"
        styled = unicodedata.normalize("NFD", "제１조\n(목적)\n| 단가 | 1,000 | 원 |")
        self.assertEqual(fp.normalize_text(plain), "제1조목적단가1000원")
        self.assertEqual(fp.normalize_text(styled), fp.normalize_text(plain))

    # 숫자는 그대로 남아야 함 (단가만 다른 표는 다른 글)
    def test_numbers_are_kept(self):
        self.assertNotEqual(fp.normalize_text("단가 1000"), fp.normalize_text("단가 2000"))

    # 다른 키면 겹치는 해시가 없음 → DB 만으로는 조각을 맞혀 볼 수 없음
    def test_other_key_gives_unrelated_hashes(self):
        other_key = fp.derive_key("another-secret-0123456789")
        first = set(fp.make_sketch(ORIGINAL_TEXT, KEY).hashes)
        second = set(fp.make_sketch(ORIGINAL_TEXT, other_key).hashes)
        self.assertEqual(len(first & second), 0)
        self.assertNotEqual(fp.key_check_value(KEY), fp.key_check_value(other_key))

    # 추정값이 정확 계산과 가까움 — 길이가 많이 다른 발췌본도 (T005 : 평균 ±0.05 안)
    def test_estimate_close_to_exact(self):
        errors:list = []
        for document in TUNE_DOCS.values():
            if document["kind"] != "derived":
                continue
            source_text = TUNE_DOCS[document["source"]]["text"]
            estimated = fp.compare_sketches(fp.make_sketch(document["text"], KEY), fp.make_sketch(source_text, KEY).hashes)
            exact = fp.exact_ratios(new_text=document["text"], source_text=source_text)
            errors.append(abs(estimated[0] - exact[0]))
            self.assertLess(abs(estimated[1] - exact[1]), 0.1, document["name"])
        self.assertLess(sum(errors) / len(errors), 0.05)
        self.assertLess(max(errors), 0.1)

    # 발췌본 : Jaccard 는 낮아도 포함률은 높음 (판정을 포함률로 하는 까닭)
    def test_excerpt_has_high_containment_low_jaccard(self):
        containment, jaccard = fp.compare_sketches(fp.make_sketch(EXCERPT_TEXT, KEY), fp.make_sketch(ORIGINAL_TEXT, KEY).hashes)
        self.assertGreater(containment, 0.6)
        self.assertLess(jaccard, 0.3)

    # 공통 문구만 같은 두 글 : 빼면 겹침이 거의 없음
    def test_boilerplate_removed(self):
        phrases = samples.form_phrases("tune")
        first = " ".join(phrases) + UNRELATED_TEXT[:600]
        second = " ".join(phrases) + ORIGINAL_TEXT[:600]
        excluded = fp.boilerplate_shingles(phrases)
        before = fp.exact_ratios(new_text=first, source_text=second)[0]
        after = fp.exact_ratios(new_text=first, source_text=second, boilerplate=excluded)[0]
        self.assertGreater(before, 0.3)
        self.assertLess(after, before / 2)
        sketch = fp.make_sketch(first, KEY, boilerplate=excluded)
        self.assertLess(sketch.body_count, sketch.char_count)

    # 색인 조회 = 하나씩 견준 값
    def test_index_matches_pairwise(self):
        originals = [document for document in TUNE_DOCS.values() if document["kind"] == "original"]
        index = fp.FingerprintIndex()
        for document in originals:
            index.add(document["name"], fp.make_sketch(document["text"], KEY).hashes)
        index.build()
        new_sketch = fp.make_sketch(DERIVED_TEXT, KEY)
        found = {match["id"]: match for match in index.query(new_sketch.hashes)}
        for document in originals:
            expected = fp.compare_sketches(new_sketch, fp.make_sketch(document["text"], KEY).hashes)
            match = found.get(document["name"], {"containment": 0.0, "jaccard": 0.0})
            self.assertAlmostEqual(match["containment"], expected[0])
            self.assertAlmostEqual(match["jaccard"], expected[1])
        self.assertEqual(index.query(new_sketch.hashes, min_containment=0.5)[0]["id"], "원본_05")

    def test_blob_round_trip_and_broken_blob(self):
        hashes = fp.make_sketch(ORIGINAL_TEXT, KEY).hashes
        self.assertEqual(fp.blob_to_hashes(fp.hashes_to_blob(hashes)), hashes)
        with self.assertRaises(ValueError):
            fp.blob_to_hashes(b"12345")

    def test_empty_and_broken_text(self):
        self.assertEqual(len(fp.make_sketch("", KEY).hashes), 0)
        self.assertEqual(len(fp.FingerprintIndex().query(fp.make_sketch("", KEY).hashes)), 0)
        fp.make_sketch("깨진 글자 \ud800 가 있어도 " * 20, KEY)   # 예외가 나지 않아야 함


#######################################################################################################
# 2) 서버 공통 준비 : 임시 폴더 · DB · 설정 · 가짜 LLM
#######################################################################################################
class FingerprintServerBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md027_"))
        self.outside_dir = os.path.realpath(tempfile.mkdtemp(prefix="md027_out_"))
        self.db_path = os.path.join(self.work_dir, "fp.db")
        self.boilerplate_path = os.path.join(self.work_dir, "boilerplate.yaml")
        with open(self.boilerplate_path, "w", encoding="utf-8") as yaml_file:
            yaml_file.write("PHRASES:\n")
            for phrase in samples.form_phrases("tune"):
                yaml_file.write(f"  - '{phrase}'\n")
        os.environ[KEY_ENV] = SECRET

        self.saved_loader = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_loader())
        self.settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [self.work_dir], "API_KEY": ""}
        self.settings["TRIAGE"]["SAMPLE_RATE"] = 0.0
        self.settings["TRIAGE"]["ALWAYS_REVIEW_GRADES"] = []
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["DOC_TYPE"] = {"ENABLED": False}
        self.settings["ASYNC"] = {"ENABLED": False}
        self.settings["CONTAINER"]["TMP_DIR"] = os.path.join(self.work_dir, "container_tmp")
        self.settings["FINGERPRINT"] = {
            "ENABLED": True, "DB_PATH": self.db_path, "HASH_KEY": f"env:{KEY_ENV}",
            "BOILERPLATE_FILE": self.boilerplate_path,
        }
        app_module._load_settings = lambda: self.settings
        self.saved_store = store_module._g_result_store
        store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(self.work_dir, "results.db"))
        self.saved_globals = (app_module._g_classifier, app_module._g_item_estimator, app_module._g_llm_selfcheck,
                              app_module._g_policy_registry)
        app_module._g_classifier = ProbFakeClassifier()   # 'PROBS C S O' 줄이 없으면 O 0.97
        app_module._g_item_estimator = None
        app_module._g_llm_selfcheck = None
        app_module._g_policy_registry = app_module.PolicyRegistry()
        app_module._register_triage_component(settings=self.settings)
        self.service = app_module._g_fingerprint
        self.log = io.StringIO()   # 로그에 본문이 안 남는지 보려고 모음
        self.quiet = contextlib.redirect_stdout(self.log)
        self.quiet.__enter__()
        self.service.load()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        app_module._load_settings = self.saved_loader
        store_module._g_result_store = self.saved_store
        (app_module._g_classifier, app_module._g_item_estimator, app_module._g_llm_selfcheck,
         app_module._g_policy_registry) = self.saved_globals
        self.service.load()   # 원래 설정(꺼짐)으로
        os.environ.pop(KEY_ENV, None)
        shutil.rmtree(self.work_dir, ignore_errors=True)
        shutil.rmtree(self.outside_dir, ignore_errors=True)

    # 도우미 --------------------------------------------------------
    def write(self, name:str, text:str, folder:str = "") -> str:
        path = os.path.join(folder or self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(text)
        return path

    def register(self, path:str = "", grade:str = "C", request_id:str = "", name:str = "", registered_by:str = "kim"):
        body = FingerprintCreate(path=path, request_id=request_id, grade=grade, reason="시험 등록", name=name, registered_by=registered_by)
        return route("create_fingerprint")(body, x_reviewer=None)

    def approve(self, fingerprint_id:str, approver:str = "lee"):
        return route("approve_fingerprint")(fingerprint_id, FingerprintApprove(approver=approver), x_reviewer=None)

    def register_active(self, name:str, text:str, grade:str = "C") -> str:
        item = self.register(path=self.write(name, text), grade=grade)
        self.approve(item.id)
        return item.id

    def classify(self, path:str):
        response = app_module.classify(ClassifyRequest(source_type="document", path=path))
        self.assertEqual(response.status, Status.SUCCESS, response.error)
        return response

    def assert_http(self, status_code:int, func, *args, **kwargs) -> str:
        with self.assertRaises(HTTPException) as caught:
            func(*args, **kwargs)
        self.assertEqual(caught.exception.status_code, status_code, caught.exception.detail)
        return str(caught.exception.detail)

    @property
    def policy_version(self) -> str:
        return app_module._g_policy_registry.version


#######################################################################################################
# 3) 등록 · 승인 (US1)
#######################################################################################################
class RegisterApproveTest(FingerprintServerBase):

    def test_register_then_approve(self):
        path = self.write("사업계획.txt", ORIGINAL_TEXT)
        before = self.policy_version
        item = self.register(path=path)
        self.assertTrue(item.id.startswith("fp_"))
        self.assertEqual((item.status, item.name, item.source_kind), ("pending_approval", "사업계획.txt", "text"))
        self.assertGreater(item.shingle_count, 3000)   # 앞 1,500자가 아니라 전체 글
        self.assertEqual(self.policy_version, before)  # 승인 전에는 판정 기준이 아님
        self.assertFalse(self.service.is_active())

        approved = self.approve(item.id)
        self.assertEqual((approved.status, approved.approved_by), ("active", "lee"))
        self.assertNotEqual(self.policy_version, before)
        self.assertEqual(approved.policy_version, self.policy_version)
        history = route("get_fingerprint_history")(item.id)["history"]
        self.assertEqual([(line["action"], line["actor"]) for line in history], [("register", "kim"), ("approve", "lee")])

    # SC-004 : DB 파일 어디에도 본문이 없음 (글자 칸뿐 아니라 파일 바이트 전체, utf-8 · utf-16 · utf-32)
    def test_no_source_text_in_db_or_log(self):
        fingerprint_id = self.register_active("원본.txt", ORIGINAL_TEXT)
        self.classify(self.write("파생.txt", DERIVED_TEXT))
        with open(self.db_path, "rb") as db_file:
            db_bytes = db_file.read()
        normalized = fp.normalize_text(ORIGINAL_TEXT)
        words = {word for word in ORIGINAL_TEXT.split() if len(word) >= 5}
        pieces = {normalized[start:start + 7] for start in range(0, len(normalized) - 6, 5)}
        for piece in words | pieces:
            for encoding in ("utf-8", "utf-16-le", "utf-32-le"):
                self.assertNotIn(piece.encode(encoding), db_bytes)
            self.assertNotIn(piece, self.log.getvalue())
        # 칸 종류 : 글자 칸은 사람이 적은 값 · 경로 · 상태뿐이고 지문은 8바이트 정수의 나열
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        row = dict(connection.execute("SELECT * FROM fingerprints WHERE id = ?", (fingerprint_id,)).fetchone())
        connection.close()
        text_columns = {name for name, value in row.items() if isinstance(value, str)}
        self.assertEqual(text_columns, {"id", "name", "grade", "reason", "status", "source_path", "source_sha256", "source_kind",
                                        "kind",   # [bong][2026-12-24] MD-034 : 종류(source | public) 칸이 늘어남
                                        "registered_by", "approved_by", "created_at", "approved_at", "updated_at"})
        self.assertTrue(all(value < 2 ** 48 for value in fp.blob_to_hashes(row["sketch"])))
        self.assertNotIn(SECRET.encode(), db_bytes)

    def test_short_text_rejected(self):
        detail = self.assert_http(400, self.register, path=self.write("짧음.txt", ORIGINAL_TEXT[:250]))
        self.assertIn("글이 짧음", detail)
        # 양식 문구만 있는 긴 글도 거부 (빼고 나면 남는 것이 없음)
        form_only = "\n".join(samples.form_phrases("tune"))
        self.assertGreater(len(form_only), 300)
        self.assert_http(400, self.register, path=self.write("양식만.txt", form_only))

    def test_separate_approver(self):
        item = self.register(path=self.write("a.txt", ORIGINAL_TEXT), registered_by="Kim")
        self.assert_http(403, self.approve, item.id, approver=" kim ")
        self.settings["FINGERPRINT"]["REQUIRE_SEPARATE_APPROVER"] = False
        self.assertEqual(self.approve(item.id, approver="Kim").status, "active")
        self.assert_http(409, self.approve, item.id)   # 이미 승인함

    def test_actor_from_header_or_400(self):
        path = self.write("a.txt", ORIGINAL_TEXT)
        body = FingerprintCreate(path=path, grade="C", reason="r")
        self.assert_http(400, route("create_fingerprint"), body, x_reviewer=None)
        self.assertEqual(route("create_fingerprint")(body, x_reviewer="park").registered_by, "park")

    # 등록 경로도 /classify 와 같은 폴더 검사 (../ · 바깥 폴더 · 심볼릭 링크)
    def test_path_checks(self):
        outside_path = self.write("밖.txt", ORIGINAL_TEXT, folder=self.outside_dir)
        self.assert_http(403, self.register, path=outside_path)
        link_path = os.path.join(self.work_dir, "link.txt")
        os.symlink(outside_path, link_path)
        self.assert_http(403, self.register, path=link_path)
        self.assert_http(403, self.register, path=os.path.join(self.work_dir, "..", os.path.basename(self.outside_dir), "밖.txt"))
        self.assert_http(404, self.register, path=os.path.join(self.work_dir, "없음.txt"))

    def test_bad_input(self):
        path = self.write("a.txt", ORIGINAL_TEXT)
        self.assert_http(400, self.register, path=path, grade="O")
        self.assert_http(400, self.register)                                  # path · request_id 둘 다 없음
        self.assert_http(400, self.register, path=path, request_id="x")       # 둘 다 있음
        self.register(path=path)
        self.assert_http(409, self.register, path=path)                       # 같은 파일

    # request_id 등록 : 기록된 경로를 다시 읽고, 파일이 바뀌었으면 거부
    def test_register_by_request_id(self):
        path = self.write("분류한것.txt", ORIGINAL_TEXT)
        request_id = self.classify(path).request_id
        item = self.register(request_id=request_id)
        self.assertEqual((item.source_path, item.source_request_id), (path, request_id))
        self.write("분류한것.txt", UNRELATED_TEXT)
        self.assert_http(409, self.register, request_id=request_id)
        os.remove(path)
        self.assert_http(404, self.register, request_id=request_id)
        self.assert_http(404, self.register, request_id="없는-요청")

    # 추출 오류 메시지에 본문이 없음
    def test_error_has_no_text(self):
        detail = self.assert_http(400, self.register, path=self.write("a.txt", "비밀조각글자"))
        self.assertNotIn("비밀조각글자", detail)


#######################################################################################################
# 4) 파생본 탐지 · 등급 상속 (US2)
#######################################################################################################
class InheritTest(FingerprintServerBase):

    def test_derived_document_raised(self):
        fingerprint_id = self.register_active("원본.txt", ORIGINAL_TEXT)
        result = self.classify(self.write("파생.txt", DERIVED_TEXT)).result
        self.assertEqual((result.code, result.final_grade, result.grade_source), ("O", "C", "fingerprint"))
        self.assertEqual(result.probs, {"critical": 0.01, "secure": 0.02, "open": 0.97})
        self.assertEqual(result.confidence, 0.97)
        self.assertEqual((result.review_status, result.review_reason), ("needs_review", REASON_FINGERPRINT_RAISE))
        self.assertEqual((result.fingerprint["id"], result.fingerprint["others"]), (fingerprint_id, []))
        exact = fp.exact_ratios(new_text=DERIVED_TEXT, source_text=ORIGINAL_TEXT)
        self.assertAlmostEqual(result.fingerprint["containment"], exact[0], delta=0.05)
        self.assertIn(fingerprint_id, result.rationale.detail)
        self.assertIn("fingerprints", result.processing.policy_components)

        saved = store_module.get_result_store().list_results(review_status="needs_review", review_reason=REASON_FINGERPRINT_RAISE)
        self.assertEqual((saved[0]["final_grade"], saved[0]["grade_source"], saved[0]["code"]), ("C", "fingerprint", "O"))
        self.assertIn(fingerprint_id, saved[0]["rationale"]["detail"])   # 나중에 검토자도 어느 원본인지 볼 수 있음

    # 겹치는 부분이 앞 1,500자(LLM 이 보는 곳) 뒤에만 있어도 잡음
    def test_overlap_only_after_judged_part(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        text = UNRELATED_TEXT[:1600] + "\n" + ORIGINAL_TEXT[2000:]
        self.assertEqual(self.classify(self.write("뒤쪽.txt", text)).result.final_grade, "C")

    # [bong][2026-12-22] MD-026 구간 판정과 함께 켜도 지문 조회가 빠지지 않음
    # => 구간 판정이 추출 통계의 전체 글을 꺼내 지우므로, 합칠 때 지문 조회가 조용히 사라질 수 있었다
    def test_works_together_with_doc_chunks(self):
        self.settings["DOC_CHUNK"] = {"ENABLED": True}
        self.register_active("원본.txt", ORIGINAL_TEXT)
        text = UNRELATED_TEXT[:1600] + "\n" + ORIGINAL_TEXT[2000:]
        result = self.classify(self.write("둘다켬.txt", text)).result
        self.assertGreater(result.document["chunk_count"], 1)   # 구간 판정도 됨
        self.assertEqual((result.final_grade, result.grade_source), ("C", "fingerprint"))

    def test_excerpt_raised(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        self.assertEqual(self.classify(self.write("발췌.txt", EXCERPT_TEXT)).result.final_grade, "C")

    def test_unrelated_not_raised(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        result = self.classify(self.write("무관.txt", UNRELATED_TEXT)).result
        self.assertIsNone(result.fingerprint)
        self.assertEqual((result.final_grade, result.review_status), ("O", "auto_confirmed"))
        self.assertIn("fingerprints", result.processing.policy_components)   # 견줬으므로 지문 목록이 바뀌면 재분류 대상

    # 내용이 이미 C : 출처는 content, 지문은 참고로
    def test_content_already_c(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        result = self.classify(self.write("파생.txt", "PROBS 0.97 0.02 0.01\n" + DERIVED_TEXT)).result
        self.assertEqual((result.code, result.final_grade, result.grade_source), ("C", "C", "content"))
        self.assertIsNotNone(result.fingerprint)
        self.assertEqual(result.review_status, "auto_confirmed")

    # 올리기만 : 원본 S · 내용 C → C 유지 (Clarification 1)
    def test_never_lowers(self):
        self.register_active("원본.txt", ORIGINAL_TEXT, grade="S")
        result = self.classify(self.write("파생.txt", "PROBS 0.97 0.02 0.01\n" + DERIVED_TEXT)).result
        self.assertEqual(result.final_grade, "C")
        raised = self.classify(self.write("파생2.txt", DERIVED_TEXT)).result
        self.assertEqual((raised.final_grade, raised.grade_source), ("S", "fingerprint"))

    # 여러 지문 일치 : 등급 높은 것이 근거, 나머지는 others
    def test_many_matches_highest_grade_first(self):
        same_id = self.register_active("원본S.txt", ORIGINAL_TEXT, grade="S")                     # 더 많이 겹치지만 S
        half_id = self.register_active("원본C.txt", ORIGINAL_TEXT[:len(ORIGINAL_TEXT) // 2], grade="C")
        result = self.classify(self.write("파생.txt", ORIGINAL_TEXT + "덧붙임")).result
        self.assertEqual((result.fingerprint["id"], result.fingerprint["others"], result.final_grade), (half_id, [same_id], "C"))

    # 짧은 새 문서는 견주지 않음
    def test_short_document_skipped(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        self.assertIsNone(self.classify(self.write("짧음.txt", ORIGINAL_TEXT[100:350])).result.fingerprint)

    # 압축파일 : 하위 문서마다 견주고 겉 결과를 올림. code 는 그대로
    def test_container_child(self):
        fingerprint_id = self.register_active("원본.txt", ORIGINAL_TEXT)
        zip_path = os.path.join(self.work_dir, "묶음.zip")
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("plain.txt", UNRELATED_TEXT)
            archive.writestr("derived.txt", DERIVED_TEXT)
            archive.writestr("copy/derived.txt", DERIVED_TEXT)   # 같은 내용 → 결과 재사용
        result = self.classify(zip_path).result
        self.assertEqual((result.code, result.final_grade, result.grade_source), ("O", "C", "fingerprint"))
        self.assertEqual((result.fingerprint["id"], result.fingerprint["path_in_container"]), (fingerprint_id, "derived.txt"))
        self.assertEqual(result.review_reason, REASON_FINGERPRINT_RAISE)
        by_path = {child["path_in_container"]: child for child in result.children}
        self.assertNotIn("fingerprint", by_path["plain.txt"])
        self.assertEqual(by_path["copy/derived.txt"]["fingerprint"]["id"], fingerprint_id)
        self.assertIn("fingerprints", result.processing.policy_components)

    # SC-005 : 끔 · 지문 0 · 승인 전이면 응답이 같음 (요청마다 다른 값만 빼고 전부 비교)
    def test_off_or_empty_is_identical(self):
        path = self.write("문서.txt", DERIVED_TEXT)

        def snapshot() -> dict:
            data = self.classify(path).model_dump(mode="json")
            data.pop("request_id")
            data.pop("elapsed_ms")
            data.pop("timestamp")
            data["result"]["processing"].pop("policy_loaded_at")
            return data

        self.settings["FINGERPRINT"] = {"ENABLED": False}
        self.service.load()
        off = snapshot()
        self.assertIsNone(off["result"]["fingerprint"])
        self.settings["FINGERPRINT"] = {"ENABLED": True, "DB_PATH": self.db_path, "HASH_KEY": f"env:{KEY_ENV}",
                                        "BOILERPLATE_FILE": self.boilerplate_path}
        self.service.load()
        self.assertEqual(snapshot(), off)                       # 지문 0
        item = self.register(path=self.write("원본.txt", ORIGINAL_TEXT))
        self.assertEqual(snapshot(), off)                       # 승인 대기
        self.approve(item.id)
        self.assertNotEqual(snapshot(), off)
        route("disable_fingerprint")(item.id, FingerprintAction(actor="lee"), x_reviewer=None)
        self.assertEqual(snapshot(), off)                       # 끈 뒤

    # 꺼져 있으면 전체 글 추출도 요청하지 않음
    def test_off_does_not_extract_full_text(self):
        calls:list = []
        original_extract = app_module._extract_document_text

        def spy(**kwargs):
            calls.append(kwargs.get("keep_full"))
            return original_extract(**kwargs)

        app_module._extract_document_text = spy
        try:
            self.classify(self.write("문서.txt", DERIVED_TEXT))
        finally:
            app_module._extract_document_text = original_extract
        self.assertEqual(calls, [False])

    def test_triage_setting_off(self):
        args = {"code": "O", "probs": {"critical": 0.0, "secure": 0.01, "open": 0.99}, "request_id": "r", "final_code": "C",
                "fingerprint_raise": True}
        on = decide_review_status(triage_settings={"SAMPLE_RATE": 0}, **args)
        off = decide_review_status(triage_settings={"SAMPLE_RATE": 0, "REVIEW_FINGERPRINT_RAISE": False}, **args)
        self.assertEqual((on["review_reason"], off["review_status"]), (REASON_FINGERPRINT_RAISE, "auto_confirmed"))


#######################################################################################################
# 5) 시험 · 끄기 · 지우기 (US3) · 고장
#######################################################################################################
class ManageTest(FingerprintServerBase):

    def test_run_test_warns_many_matches(self):
        item = self.register(path=self.write("원본.txt", ORIGINAL_TEXT))
        unrelated_paths = [self.write(f"무관{number}.txt", TUNE_DOCS[f"무관_{number:03d}"]["text"]) for number in range(41, 60)]
        run = route("fingerprint_test")
        clean = run(item.id, FingerprintTest(paths=unrelated_paths), x_reviewer=None)
        self.assertEqual((clean["tested"], clean["over_count"], clean["warnings"]), (19, 0, []))

        derived_paths = [self.write(f"파생{number}.txt", TUNE_DOCS[f"원본_05_{variant}"]["text"]) for number, variant in enumerate(samples.VARIANTS)]
        outside_path = self.write("밖.txt", ORIGINAL_TEXT, folder=self.outside_dir)
        report = run(item.id, FingerprintTest(paths=unrelated_paths + derived_paths + [outside_path, item.source_path]), x_reviewer=None)
        self.assertEqual((report["tested"], report["over_count"], report["warnings"]), (23, 4, [WARNING_MANY_MATCHES]))
        self.assertTrue(all(line["over"] for line in report["files"][:4]))   # 포함률 큰 순
        self.assertEqual({line["path"] for line in report["errors"]}, {outside_path, item.source_path})
        self.assertEqual(route("list_fingerprints")(status="")["fingerprints"][0].status, "pending_approval")   # 상태 불변

    def test_run_test_with_past_results(self):
        self.classify(self.write("지난문서.txt", DERIVED_TEXT))
        item = self.register(path=self.write("원본.txt", ORIGINAL_TEXT))
        report = route("fingerprint_test")(item.id, FingerprintTest(sample=10), x_reviewer=None)
        self.assertEqual((report["tested"], report["over_count"]), (1, 1))
        self.assert_http(400, route("fingerprint_test"), item.id, FingerprintTest(), x_reviewer=None)
        self.assert_http(400, route("fingerprint_test"), item.id, FingerprintTest(sample=9999), x_reviewer=None)

    def test_disable_and_delete(self):
        empty_version = self.policy_version
        fingerprint_id = self.register_active("원본.txt", ORIGINAL_TEXT)
        active_version = self.policy_version
        derived_path = self.write("파생.txt", DERIVED_TEXT)
        action = FingerprintAction(actor="lee", reason="사업 끝남")

        disabled = route("disable_fingerprint")(fingerprint_id, action, x_reviewer=None)
        self.assertEqual(disabled.status, "disabled")
        self.assertNotEqual(self.policy_version, active_version)
        self.assertIsNone(self.classify(derived_path).result.fingerprint)
        self.assert_http(409, route("disable_fingerprint"), fingerprint_id, action, x_reviewer=None)

        sketch_blob = FingerprintStore(self.db_path).get(fingerprint_id)["sketch"]
        deleted = route("delete_fingerprint")(fingerprint_id, action, x_reviewer=None)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.policy_version, empty_version)
        self.assertEqual(route("list_fingerprints")(status="")["count"], 0)
        with open(self.db_path, "rb") as db_file:
            self.assertNotIn(sketch_blob[:64], db_file.read())   # 파일의 빈 곳에도 해시가 남지 않음 (secure_delete)
        history = route("get_fingerprint_history")(fingerprint_id)["history"]
        self.assertEqual([line["action"] for line in history], ["register", "approve", "disable", "delete"])
        self.assertEqual(history[-1]["reason"], "사업 끝남")
        self.assert_http(404, route("delete_fingerprint"), fingerprint_id, action, x_reviewer=None)

    def test_delete_active_stops_matching(self):
        fingerprint_id = self.register_active("원본.txt", ORIGINAL_TEXT)
        route("delete_fingerprint")(fingerprint_id, FingerprintAction(actor="lee"), x_reviewer=None)
        self.assertFalse(self.service.is_active())

    def test_list_filter(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        self.register(path=self.write("원본2.txt", UNRELATED_TEXT))
        self.assertEqual(route("list_fingerprints")(status="active")["count"], 1)
        self.assertEqual(route("list_fingerprints")(status="")["count"], 2)
        self.assertNotIn("sketch", route("list_fingerprints")(status="")["fingerprints"][0].model_dump())
        self.assert_http(400, route("list_fingerprints"), status="이상함")

    # 다시 시작해도 그대로
    def test_survives_reload(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        version = self.policy_version
        self.service.load()
        self.assertEqual(self.policy_version, version)
        self.assertEqual(self.classify(self.write("파생.txt", DERIVED_TEXT)).result.final_grade, "C")

    def test_disabled_feature_returns_503(self):
        self.settings["FINGERPRINT"]["ENABLED"] = False
        self.service.load()
        self.assert_http(503, route("list_fingerprints"), status="")
        self.assert_http(503, self.register, path=self.write("a.txt", ORIGINAL_TEXT))

    # 깨진 DB : 기능만 꺼지고 분류는 계속, 파일은 건드리지 않음
    def test_corrupt_db_only_disables_feature(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        broken = b"not a database " * 500
        with open(self.db_path, "wb") as db_file:
            db_file.write(broken)
        self.assertNotEqual(self.service.load(), "")
        self.assertIn("[warn]원본 지문 기능을 끕니다", self.log.getvalue())
        result = self.classify(self.write("파생.txt", DERIVED_TEXT)).result
        self.assertEqual((result.final_grade, result.fingerprint), ("O", None))
        self.assert_http(503, route("list_fingerprints"), status="")
        self.assertNotIn("fingerprints", app_module._g_policy_registry.fingerprints())
        with open(self.db_path, "rb") as db_file:
            self.assertEqual(db_file.read(), broken)

    # 지문 칸 하나가 깨져도 같음
    def test_corrupt_sketch_disables_feature(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        connection = sqlite3.connect(self.db_path)
        connection.execute("UPDATE fingerprints SET sketch = ?", (b"123",))
        connection.commit()
        connection.close()
        self.service.load()
        self.assertFalse(self.service.is_active())
        self.assertEqual(self.classify(self.write("파생.txt", DERIVED_TEXT)).result.final_grade, "O")

    # 비밀값이 없거나 바뀌면 조용히 놓치지 않고 알림
    def test_missing_or_changed_key(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        os.environ[KEY_ENV] = ""
        self.assertIn("HASH_KEY", self.service.load())
        os.environ[KEY_ENV] = "changed-secret-0123456789"
        self.assertIn("다름", self.service.load())
        self.assertIn("다름", self.assert_http(503, route("list_fingerprints"), status=""))
        os.environ[KEY_ENV] = SECRET
        self.assertEqual(self.service.load(), "")
        self.assertTrue(self.service.is_active())

    # 조각 크기를 바꾸면 옛 지문은 쓰지 않고 경고
    def test_changed_shingle_setting(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        self.settings["FINGERPRINT"]["SHINGLE_CHARS"] = 9
        self.service.load()
        self.assertFalse(self.service.is_active())
        self.assertIn("다시 등록 필요", self.log.getvalue())

    # 공통 문구가 바뀌면 정책 지문도 바뀜
    def test_boilerplate_change_changes_policy_version(self):
        self.register_active("원본.txt", ORIGINAL_TEXT)
        version = self.policy_version
        with open(self.boilerplate_path, "a", encoding="utf-8") as yaml_file:
            yaml_file.write("  - '새로 더한 양식 문구입니다'\n")
        self.service.load()
        self.assertNotEqual(self.policy_version, version)


#######################################################################################################
# 6) 설정 · 평가셋
#######################################################################################################
class ConfigAndSampleTest(unittest.TestCase):

    def test_default_settings(self):
        settings = app_module._load_settings()
        self.assertFalse(settings["FINGERPRINT"]["ENABLED"])   # 켜는 것은 사용자 확인 뒤
        self.assertTrue(settings["FINGERPRINT"]["REQUIRE_SEPARATE_APPROVER"])
        self.assertTrue(settings["TRIAGE"]["REVIEW_FINGERPRINT_RAISE"])
        phrases, error = fp.load_boilerplate(os.path.join(ROOT_DIR, settings["FINGERPRINT"]["BOILERPLATE_FILE"]))
        self.assertEqual(error, "")
        self.assertGreater(len(phrases), 5)

    # 새 트리아지 설정이 기본값이면 정책 지문에 안 들어감 (서버만 올려도 모든 결과가 재분류 대상이 되지 않게), 끄면 들어감
    def test_triage_component_unchanged_by_default(self):
        versions:list = []
        saved_registry = app_module._g_policy_registry
        try:
            for triage in [{}, {"REVIEW_FINGERPRINT_RAISE": True}, {"REVIEW_FINGERPRINT_RAISE": False}]:
                app_module._g_policy_registry = app_module.PolicyRegistry()
                app_module._register_triage_component(settings={"TRIAGE": triage})
                versions.append(app_module._g_policy_registry.version)
        finally:
            app_module._g_policy_registry = saved_registry
        old_values = {key: value for key, value in DEFAULT_TRIAGE_SETTINGS.items() if key != "REVIEW_FINGERPRINT_RAISE"}
        old_registry = app_module.PolicyRegistry()
        old_registry.register_settings(name="triage", values=old_values)
        self.assertEqual(versions[:2], [old_registry.version] * 2)
        self.assertNotEqual(versions[2], versions[0])

    # 평가셋 : 구성 · 재현성 · tune 과 eval 이 겹치지 않음
    def test_sample_sets(self):
        eval_docs = samples.build_split("eval")
        self.assertEqual([document["text"] for document in eval_docs], [document["text"] for document in samples.build_split("eval")])
        counts = [sum(1 for document in eval_docs if document["kind"] == kind) for kind in ("original", "derived", "unrelated")]
        self.assertEqual(counts, [10, 40, 100])
        self.assertEqual(sum(1 for document in eval_docs if document["variant"] == "양식공유"), 30)
        picked = random.Random(0).sample(eval_docs, 10)
        for document in picked:
            for tune_document in TUNE_DOCS.values():
                if tune_document["kind"] == "original":
                    self.assertLess(fp.exact_ratios(document["text"], tune_document["text"])[0], 0.05)


if __name__ == "__main__":
    unittest.main()
