#----------------------------------------------------------------------
# MD-006 2단계 시험 — 재분류 대상 고르기 · 작업 등록 · 등급 변경 이력 · 변경 리포트
# - 실행 : cd moai_decide && python3 -m unittest tests.test_reclassify -v
# - 모델 서버 없이 돈다 (가짜 LLM 분류기, 결과 행을 직접 저장)
#----------------------------------------------------------------------
# 시험하는 것 :
#   SC-001b  component_changed · model_changed 대상 선정이 정확함 (그 구성 요소 · 모델을 적용한 결과만)
#   Edge     지문 없는 옛 결과는 policy_version_not 에 걸리고 '지문 없음' 으로 따로 셈, doc_id 없는 결과는 '키 약함'
#   Edge     원본이 사라진 대상은 missing 으로 남기고 배치는 계속
#   US2-4    사람이 정한 등급(manual_override)은 재분류해도 그대로
#   US3      등급이 바뀌면 grade_history (원인 · 바뀐 구성 요소), GET /statistics/changes
#   SC-002   큐에 넣은 재분류는 저장소를 다시 열어도(서버 재시작) 이어서 끝남
#----------------------------------------------------------------------

import copy
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.policy_version import PolicyRegistry, note_model_call                      # noqa: E402
from src.server.job_queue import JobStore, JobWorker, compute_source_hash                   # noqa: E402
from src.server.reclassify import (validate_criteria, select_targets, enqueue_targets,       # noqa: E402
                                   split_reclassify_mark)
from src.server.result_store import ResultStore                                              # noqa: E402

CURRENT = {"cso_policy": "sha256:cso2", "triage": "sha256:tri1", "business_grades": "sha256:bg2",
           "taxonomy:empower": "sha256:tx1"}
CURRENT_MODELS = {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "mc-lora@new000000000", "vlm": "qwen4"}


def write_text(path:str, text:str) -> str:
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    return path


#------------------------------------------------------------------
# 결과 행 하나 저장 (분류 없이)
#------------------------------------------------------------------
def save_row(store:ResultStore, request_id:str, path:str, grade:str = "S", doc_id = None, components = None,
             models = None, policy_version = "sha256:v1", created_at:str = "2026-12-10T00:00:00+00:00",
             status:str = "success"):
    processing:dict = {}
    if components is not None:
        processing["policy_components"] = components
    if models is not None:
        processing["models"] = models
    result = None
    if status == "success":
        result = {"label": {"C": "critical", "S": "secure", "O": "open"}[grade], "code": grade, "confidence": 0.9,
                  "probs": {"critical": 0.05, "secure": 0.9, "open": 0.05}, "rationale": {}, "processing": processing}
    store.save_result({"request_id": request_id, "source_type": "document", "input_path": path, "status": status,
                       "result": result, "error": None, "elapsed_ms": 1, "timestamp": created_at},
                      doc_id=doc_id, policy_version=policy_version)


#######################################################################################################
# 대상 고르기 (T007 · SC-001b)
#######################################################################################################
class SelectTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_reclassify_select_")
        self.store = ResultStore(db_path=os.path.join(self.temp_dir, "r.db"))
        old_components = dict(CURRENT, business_grades="sha256:bg1")
        # d1 : 업무 매핑 옛 지문으로 판정 (대상)
        save_row(self.store, "r1", "/a/1.txt", doc_id="d1", components=old_components, models=CURRENT_MODELS)
        # d2 : 업무 매핑을 적용하지 않음 (component_changed 대상 아님)
        save_row(self.store, "r2", "/a/2.txt", doc_id="d2", components={"cso_policy": "sha256:cso2"}, models=CURRENT_MODELS,
                 policy_version="sha256:v2")
        # d3 : 지금 지문 그대로 (대상 아님), 그러나 옛 LoRA
        save_row(self.store, "r3", "/a/3.txt", grade="C", doc_id="d3", components=CURRENT,
                 models=dict(CURRENT_MODELS, lora="mc-lora@old000000000"), policy_version="sha256:v2")
        # d4 : 지문 없는 옛 결과 (MD-006 이전), doc_id 없음 → 키 약함
        save_row(self.store, "r4", "/a/4.txt", grade="O", policy_version=None, created_at="2026-11-01T00:00:00+00:00")
        # d5 : 옛 결과 뒤에 새 결과가 있음 → 문서마다 최근 것만 봄
        save_row(self.store, "r5-old", "/a/5.txt", doc_id="d5", components=old_components, models=CURRENT_MODELS)
        save_row(self.store, "r5-new", "/a/5.txt", doc_id="d5", components=CURRENT, models=CURRENT_MODELS,
                 policy_version="sha256:v2")
        # d6 : 분류 실패 (기본은 대상 아님)
        save_row(self.store, "r6", "/a/6.txt", doc_id="d6", status="error")
        self.rows = self.store.list_latest_results()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def select(self, **criteria):
        selection = select_targets(rows=self.rows, criteria=criteria, current_components=CURRENT,
                                   current_models=CURRENT_MODELS)
        ids = sorted(target["request_id"] for target in selection["targets"])   # 고른 결과 request_id 목록
        return ids, selection["summary"]

    def test_latest_per_document(self):
        ids = sorted(row["request_id"] for row in self.rows)
        self.assertEqual(ids, ["r1", "r2", "r3", "r4", "r5-new"])   # r5-old · 실패 r6 빠짐
        weak_rows = [row for row in self.rows if row["key_weak"]]
        self.assertEqual([(row["request_id"], row["doc_key"]) for row in weak_rows], [("r4", "/a/4.txt")])

    def test_component_changed(self):   # US2 수용 2, SC-001b
        ids, summary = self.select(component_changed=["business_grades"])
        self.assertEqual(ids, ["r1"])
        ids, _ = self.select(component_changed=["business_grades", "cso_policy"])
        self.assertEqual(ids, ["r1"])   # r2 의 cso_policy 는 지금과 같음
        ids, _ = self.select(component_changed=["taxonomy:empower"])
        self.assertEqual(ids, [])

    def test_model_changed(self):   # US2 수용 3
        ids, _ = self.select(model_changed=["lora"])
        self.assertEqual(ids, ["r3"])
        ids, _ = self.select(model_changed=["llm"])
        self.assertEqual(ids, [])

    def test_policy_version_not_counts_no_fingerprint(self):   # US2 수용 1, Edge
        ids, summary = self.select(policy_version_not="sha256:v2")
        self.assertEqual(ids, ["r1", "r4"])
        self.assertEqual((summary["total"], summary["no_fingerprint"], summary["key_weak"]), (2, 1, 1))
        self.assertEqual(summary["by_grade"], {"S": 1, "O": 1})
        # MD-002 시절 결과 (cso 해시만 있고 구성 요소 지문 없음) 도 '지문 없음'
        save_row(self.store, "r7", "/a/7.txt", doc_id="d7", policy_version="sha256:cso-only")
        self.rows = self.store.list_latest_results()
        ids, summary = self.select(policy_version_not="sha256:v2")
        self.assertEqual((ids, summary["no_fingerprint"]), (["r1", "r4", "r7"], 2))

    def test_other_conditions(self):
        self.assertEqual(self.select(grades=["C"])[0], ["r3"])
        self.assertEqual(self.select(since="2026-12-01")[0], ["r1", "r2", "r3", "r5-new"])
        self.assertEqual(self.select(until="2026-11-01")[0], ["r4"])   # 날짜만이면 그날 끝까지
        self.assertEqual(self.select(doc_ids=["d2", "/a/4.txt"])[0], ["r2", "r4"])
        self.assertEqual(self.select(policy_version_not="sha256:v2", grades=["S"])[0], ["r1"])   # AND

    def test_include_errors(self):
        rows = self.store.list_latest_results(include_errors=True)
        self.assertIn("r6", [row["request_id"] for row in rows])

    def test_validate_criteria(self):
        self.assertEqual(validate_criteria({"policy_version_not": "sha256:x"}), "")
        self.assertIn("조건이 하나도", validate_criteria({}))
        self.assertIn("알 수 없는", validate_criteria({"policy_hash": "x"}))
        self.assertIn("model_changed", validate_criteria({"model_changed": ["gpu"]}))
        self.assertIn("grades", validate_criteria({"grades": ["X"]}))
        self.assertIn("목록", validate_criteria({"doc_ids": "d1"}))


#######################################################################################################
# 작업 등록 (원본 없음 · 멱등 · 우선순위 · 재시작)
#######################################################################################################
class EnqueueTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_reclassify_enqueue_"))
        self.db_path = os.path.join(self.temp_dir, "r.db")
        self.store = ResultStore(db_path=self.db_path)
        self.jobs = JobStore(db_path=self.db_path)
        self.path = write_text(os.path.join(self.temp_dir, "a.txt"), "본문")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def hash_func(self, path):
        return compute_source_hash(path=path)

    def test_missing_source_and_priority(self):
        targets = [
            {"request_id": "r1", "doc_id": "d1", "doc_key": "d1", "key_weak": False, "input_path": self.path,
             "source_type": "document", "options": {"business_code": "A1"}},
            {"request_id": "r2", "doc_id": None, "doc_key": "/없음/b.txt", "key_weak": True, "input_path": "/없음/b.txt",
             "source_type": "document", "options": None},
        ]
        batch_id, items = enqueue_targets(targets=targets, job_store=self.jobs, hash_func=self.hash_func, priority=1, max_queue=100)
        self.assertEqual([item["status"] for item in items], ["queued", "missing"])
        job = self.jobs.get_job(items[0]["job_id"])
        self.assertEqual((job["priority"], job["doc_id"]), (1, "d1"))
        options, mark = split_reclassify_mark(job["options"])
        self.assertEqual(options, {"business_code": "A1"})        # 원래 옵션 그대로
        self.assertEqual((mark["batch_id"], mark["source_request_id"]), (batch_id, "r1"))

        # 같은 문서를 다시 재분류해도 예전 작업과 묶이지 않음 (배치마다 새 작업)
        _batch2, items2 = enqueue_targets(targets=targets[:1], job_store=self.jobs, hash_func=self.hash_func, priority=1, max_queue=100)
        self.assertNotEqual(items2[0]["job_id"], items[0]["job_id"])

        # 배치 진행률 : 대기 1 · 원본 없음 1
        self.store.create_reclassify_batch(batch_id=batch_id, criteria={"grades": ["S"]}, policy_version="sha256:v", items=items)
        batch = self.store.get_reclassify_batch(batch_id)
        self.assertEqual((batch["total"], batch["progress"]["queued"], batch["progress"]["missing"], batch["finished"]),
                         (2, 1, 1, False))

    def test_restart_resumes(self):   # SC-002 (큐 기반) — 저장소를 다시 열어도 대기 · 처리 중 작업이 남아 있음
        targets = []
        for index in range(5):
            targets.append({"request_id": f"r{index}", "doc_id": f"d{index}", "doc_key": f"d{index}", "key_weak": False,
                            "input_path": self.path, "source_type": "document", "options": {}})
        _batch_id, items = enqueue_targets(targets=targets, job_store=self.jobs, hash_func=self.hash_func, priority=1, max_queue=100)
        running = self.jobs.claim_next()   # 하나는 처리 중에 서버가 꺼졌다고 침
        self.assertIsNotNone(running)

        restarted = JobStore(db_path=self.db_path)   # 서버 재시작
        self.assertEqual(restarted.recover_running(), 1)
        self.assertEqual(restarted.count_queued(), 5)
        done_ids = []

        # 분류 함수 대신 성공 응답을 돌려주는 가짜
        class FakeResponse:
            def model_dump(self, mode="json"):
                return {"status": "success", "request_id": "x"}

        worker = JobWorker(job_store=restarted, classify_func=lambda job: done_ids.append(job["job_id"]) or FakeResponse(),
                           settings_getter=lambda: {})
        while worker.process_one():
            pass
        self.assertEqual(sorted(done_ids), sorted(item["job_id"] for item in items))


#######################################################################################################
# 서버 흐름 : 재분류 API → 작업 처리 → 등급 이력 · 리포트, 사람 확정 보호, 검토 이력
#######################################################################################################
class FakeLlmClassifier:
    model = "Qwen3.5-4B-MLX-4bit"

    def classify_with_rationale(self, text:str):
        note_model_call("http://localhost:8082/v1/chat/completions", self.model)
        probs = {"critical": 0.02, "secure": 0.03, "open": 0.95}
        result = {"grade": "open", "code": "O", "confidence": 0.95, "probs": probs,
                  "rationale": {"primary_reason": "공개 안내문", "detail": "d", "policy_item": "O", "keywords": []}}
        return result, 0


class ServerFlowTest(unittest.TestCase):

    def setUp(self):
        import src.server.app as app_module
        import src.server.result_store as store_module
        self.app = app_module
        self.store_module = store_module
        self.temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_reclassify_flow_"))
        self.business_path = write_text(os.path.join(self.temp_dir, "business_grades.yaml"), 'BY_CODE:\n  "A1": S\n')

        self.saved_loader = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_loader())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.temp_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = {"ENABLED": True, "SAMPLE_RATE": 0.0}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": True, "PATH": self.business_path, "TAXONOMY": "", "INFER": False}
        self.settings["TAXONOMY"] = {"ENABLED": False}
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["ASYNC"] = {"ENABLED": True, "MAX_QUEUE": 100, "MAX_ATTEMPTS": 1}
        self.settings["RECLASSIFY"] = {"MAX_BATCH": 10, "PRIORITY": 1}
        app_module._load_settings = lambda: self.settings

        self.saved = (app_module._g_policy_registry, app_module._g_lora_label, app_module._g_classifier,
                      store_module._g_result_store, app_module._g_job_store, app_module._g_job_worker)
        self.saved_secret_rules = app_module._g_secret_rules
        app_module._g_policy_registry = PolicyRegistry()
        app_module._g_policy_registry.register_file(name="cso_policy", path=os.path.join(ROOT_DIR, "config", "cso_policy.yaml"))
        app_module._register_triage_component(settings=self.settings)
        app_module._g_lora_label = "mc-lora@aaaaaaaaaaaa"
        app_module._g_classifier = FakeLlmClassifier()
        app_module._load_business_grades(settings=self.settings)
        # [bong][2026-12-29] MD-044 가 기본 켜짐 : 서버 시작 때처럼 비밀값 규칙도 먼저 읽어 둠 (안 읽으면 reload 때 규칙이 새로 생긴 것으로 보임)
        app_module._load_secret_rules(settings=self.settings, raw_rules=None)
        db_path = os.path.join(self.temp_dir, "results.db")
        store_module._g_result_store = ResultStore(db_path=db_path)
        app_module._g_job_store = JobStore(db_path=db_path)
        app_module._g_job_worker = None   # 시험에서는 작업을 직접 처리
        self.worker = JobWorker(job_store=app_module._g_job_store, classify_func=app_module._run_async_job,
                                settings_getter=lambda: self.settings)
        self.doc_a = write_text(os.path.join(self.temp_dir, "a.txt"), "사내 체육대회 일정을 안내합니다. 모두 참석 바랍니다. 장소는 본관 운동장입니다.")
        self.doc_b = write_text(os.path.join(self.temp_dir, "b.txt"), "사내 동호회 회원 모집을 안내합니다. 관심 있는 분은 신청 바랍니다. 마감은 금요일입니다.")

    def tearDown(self):
        app_module = self.app
        app_module._load_settings = self.saved_loader
        (app_module._g_policy_registry, app_module._g_lora_label, app_module._g_classifier,
         self.store_module._g_result_store, app_module._g_job_store, app_module._g_job_worker) = self.saved
        app_module._g_business_table = None
        app_module._g_secret_rules = self.saved_secret_rules
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def classify(self, path:str, doc_id:str, **options):
        from src.server.schemas import ClassifyRequest
        request = ClassifyRequest(source_type="document", path=path, options=options)
        return self.app._classify_and_save(request=request, doc_id=doc_id)

    def run_jobs(self) -> int:
        count = 0
        while self.worker.process_one():
            count += 1
        return count

    def test_business_change_reclassify_and_history(self):   # US2 수용 2 · US3
        from src.server.schemas import ReclassifyRequest
        self.classify(self.doc_a, "DOC-A", business_code="A1")   # 업무 S → 최종 S
        self.classify(self.doc_b, "DOC-B")                       # 업무 정보 없음 → O (업무 매핑 적용 안 함)

        # 매핑만 바꿈 (A1 : S → C) + reload
        write_text(self.business_path, 'BY_CODE:\n  "A1": C\n')
        self.app.reload_business_grades()

        preview = self.app.preview_reclassify(component_changed="business_grades")
        self.assertEqual((preview["total"], [row["doc_key"] for row in preview["sample"]]), (1, ["DOC-A"]))

        created = self.app.create_reclassify(ReclassifyRequest(component_changed=["business_grades"]))
        self.assertEqual((created["total"], created["queued"], created["missing"]), (1, 1, 0))
        self.assertEqual(self.run_jobs(), 1)

        batch = self.app.get_reclassify(created["batch_id"])
        self.assertEqual((batch["progress"]["done"], batch["finished"], batch["grade_changes"]), (1, True, 1))

        report = self.app.get_change_statistics()
        self.assertEqual((report["total"], report["by_cause"], report["by_transition"], report["raised"]),
                         (1, {"reclassify": 1}, {"S→C": 1}, 1))
        self.assertEqual(report["by_component"], {"business_grades": 1})   # 무엇이 바뀌어서인지
        self.assertEqual(report["items"][0]["doc_key"], "DOC-A")

        # 다시 고르면 대상 없음 (최근 결과는 지금 지문)
        self.assertEqual(self.app.preview_reclassify(component_changed="business_grades")["total"], 0)

    def test_policy_change_cause_without_batch(self):   # 재분류 배치 없이 같은 문서를 다시 보냈을 때
        self.classify(self.doc_a, "DOC-A", business_code="A1")
        write_text(self.business_path, 'BY_CODE:\n  "A1": C\n')
        self.app.reload_business_grades()
        self.classify(self.doc_a, "DOC-A", business_code="A1")
        report = self.app.get_change_statistics(cause="policy_change")
        self.assertEqual((report["total"], report["items"][0]["changed_components"]), (1, ["business_grades"]))

    def test_manual_override_is_kept(self):   # US2 수용 4
        from src.server.schemas import ReviewRequest, ReclassifyRequest
        first = self.classify(self.doc_a, "DOC-A", business_code="A1")
        self.app.review_result(first.request_id, ReviewRequest(action="change", new_grade="C", reason="확인", reviewer="kim"),
                               x_reviewer=None)
        review_report = self.app.get_change_statistics(cause="review")
        self.assertEqual((review_report["total"], review_report["by_transition"]), (1, {"S→C": 1}))

        write_text(self.business_path, 'BY_CODE:\n  "A1": O\n')
        self.app.reload_business_grades()
        created = self.app.create_reclassify(ReclassifyRequest(doc_ids=["DOC-A"]))
        self.assertEqual(created["summary"]["manual_override"], 1)
        self.run_jobs()

        latest = self.store_module._g_result_store.list_latest_results()[0]
        self.assertEqual((latest["grade"], latest["manual_override"]), ("C", True))   # 사람이 정한 C 유지
        new_result = self.store_module._g_result_store.get_result(latest["request_id"])
        self.assertEqual(new_result["code"], "O")                                      # 새 자동 판정은 참고로 남음
        self.assertEqual(self.app.get_change_statistics(cause="reclassify")["total"], 0)

    def test_missing_source_and_limits(self):   # Edge : 원본 없음, 상한, 조건 없음
        from fastapi import HTTPException
        from src.server.schemas import ReclassifyRequest
        self.classify(self.doc_a, "DOC-A")
        self.classify(self.doc_b, "DOC-B")
        os.remove(self.doc_b)
        created = self.app.create_reclassify(ReclassifyRequest(grades=["O"]))
        self.assertEqual((created["total"], created["queued"], created["missing"]), (2, 1, 1))
        self.run_jobs()
        batch = self.app.get_reclassify(created["batch_id"])
        self.assertEqual((batch["progress"]["done"], batch["progress"]["missing"], batch["finished"]), (1, 1, True))

        with self.assertRaises(HTTPException) as no_condition:
            self.app.create_reclassify(ReclassifyRequest())
        self.assertEqual(no_condition.exception.status_code, 400)
        self.settings["RECLASSIFY"]["MAX_BATCH"] = 1
        with self.assertRaises(HTTPException) as too_many:
            self.app.create_reclassify(ReclassifyRequest(grades=["O"]))
        self.assertEqual(too_many.exception.status_code, 400)
        with self.assertRaises(HTTPException) as unknown_batch:
            self.app.get_reclassify("rc_없음")
        self.assertEqual(unknown_batch.exception.status_code, 404)

    def test_model_changed_via_api(self):   # US2 수용 3 (LoRA 교체)
        from src.server.schemas import ReclassifyRequest
        self.classify(self.doc_a, "DOC-A")
        self.app._g_lora_label = "mc-lora@bbbbbbbbbbbb"   # 어댑터를 다시 학습해 바꿨다고 침
        preview = self.app.preview_reclassify(model_changed="lora")
        self.assertEqual(preview["total"], 1)
        self.assertEqual(self.app.preview_reclassify(model_changed="llm")["total"], 0)
        created = self.app.create_reclassify(ReclassifyRequest(model_changed=["lora"]))
        self.run_jobs()
        latest = self.store_module._g_result_store.get_result(self.app.get_reclassify(created["batch_id"])["items"][0]["new_request_id"])
        self.assertEqual(latest["models"]["lora"], "mc-lora@bbbbbbbbbbbb")
        self.assertEqual(latest["doc_id"], "DOC-A")

    def test_weak_key_keeps_doc_id_empty(self):   # Edge : doc_id 없는 결과
        from src.server.schemas import ClassifyRequest, ReclassifyRequest
        self.app._classify_and_save(request=ClassifyRequest(source_type="document", path=self.doc_a))   # 동기 요청 (doc_id 없음)
        created = self.app.create_reclassify(ReclassifyRequest(policy_version_not="sha256:옛것"))
        self.assertEqual(created["summary"]["key_weak"], 1)
        self.run_jobs()
        rows = self.store_module._g_result_store.list_latest_results()
        self.assertEqual(len(rows), 1)                    # 같은 경로 = 같은 문서로 이어짐
        self.assertEqual((rows[0]["doc_id"], rows[0]["key_weak"]), (None, True))


#######################################################################################################
# 적용 구성 요소 판단 (택소노미 · 업무 dc_id 상속)
#######################################################################################################
class UsedComponentTest(unittest.TestCase):

    def test_taxonomy_and_business_taxonomy(self):
        import src.server.app as app_module
        from src.server.schemas import ClassifyResponse, ClassifyResult, Rationale, Status
        saved_loader = app_module._load_settings
        app_module._load_settings = lambda: {"BUSINESS_GRADE": {"TAXONOMY": "itsec"}}
        try:
            def make(taxonomy_result=None, business_key=None):
                result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0, "secure": 0.1, "open": 0.9},
                                        rationale=Rationale(primary_reason="r"), taxonomy_result=taxonomy_result)
                result.business_key = business_key
                return ClassifyResponse(request_id="r", source_type="document", input_path="/a", status=Status.SUCCESS,
                                        result=result, error=None, elapsed_ms=1)
            names = app_module._used_component_names(make({"status": "success", "taxonomy": "empower"}), review=None, business_used=False)
            self.assertEqual(names, ["cso_policy", "taxonomy:empower", "synonyms"])
            names = app_module._used_component_names(make({"status": "skipped", "taxonomy": "empower"}), review=None, business_used=False)
            self.assertEqual(names, ["cso_policy"])
            names = app_module._used_component_names(make(business_key={"kind": "dc_id", "value": "DC_004_001"}), review={}, business_used=True)
            self.assertEqual(names, ["cso_policy", "triage", "business_grades", "taxonomy:itsec"])
            names = app_module._used_component_names(make(business_key={"kind": "code", "value": "A1"}), review=None, business_used=True)
            self.assertEqual(names, ["cso_policy", "business_grades"])
        finally:
            app_module._load_settings = saved_loader


if __name__ == "__main__":
    unittest.main()
