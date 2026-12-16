#----------------------------------------------------------------------
# MD-006 1단계 시험 — 판정 구성 요소 지문 · 정책 묶음 지문 · 결과의 정책 · 모델 기록
# - 실행 : cd moai_decide && python3 -m unittest tests.test_policy_version -v
# - 모델 서버 없이 돈다 (가짜 LLM 분류기가 모델 호출 기록만 남김)
#----------------------------------------------------------------------
# 시험하는 것 :
#   SC-001a  구성 요소 하나만 바꾸면 그 지문 · 묶음 지문만 바뀜 (cso_policy · triage · business_grades · taxonomy · synonyms 5종)
#   결정 5   설정 절 지문은 키 순서와 상관없음
#   FR-001a  결과에는 실제로 적용된 구성 요소만 (taxonomy 옵션 없으면 taxonomy:* 없음)
#   FR-002   실제로 부른 모델 · LoRA 어댑터 이름@지문 · 엔진 판
#   US1-2    업무 매핑만 바꾸고 POST /policy/reload → 묶음 · business_grades 지문만 바뀜 (재시작 없이)
#   US1-4    GET /statistics 의 묶음 지문별 · 구성 요소별 수
#----------------------------------------------------------------------

import copy
import os
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.policy_version import (PolicyRegistry, bundle_version, settings_sha256, lora_label,   # noqa: E402
                                       models_from_calls, note_model_call, start_call_trace, finish_call_trace)

ITSEC_PATH = os.path.join(ROOT_DIR, "tests", "samples", "taxonomy", "doc_classification_export.itsec.json")
LLM_URL = "http://localhost:8082"
VLM_URL = "http://localhost:8085"


def write_text(path:str, text:str) -> str:
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    return path


#######################################################################################################
# 등록부 단위 시험 (T002 · T002a)
#######################################################################################################
class RegistryTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_policy_version_")
        self.cso_path = write_text(os.path.join(self.temp_dir, "cso_policy.yaml"), "GRADES: [C, S, O]\n")
        self.business_path = write_text(os.path.join(self.temp_dir, "business_grades.yaml"), 'BY_CODE:\n  "A1": S\n')
        self.taxonomy_path = write_text(os.path.join(self.temp_dir, "empower.json"), '{"nodes": []}')
        self.description_path = write_text(os.path.join(self.temp_dir, "empower.descriptions.yaml"), "DC_001: 설명\n")
        self.synonyms_dir = os.path.join(self.temp_dir, "synonyms")
        os.makedirs(self.synonyms_dir)
        write_text(os.path.join(self.synonyms_dir, "core.yaml"), "인사: [HR]\n")
        self.triage_values = {"ENABLED": True, "C_RISK_THRESHOLD": 0.1, "SAMPLE_RATE": 0.02}

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def build(self) -> PolicyRegistry:
        registry = PolicyRegistry()
        registry.register_file(name="cso_policy", path=self.cso_path)
        registry.register_settings(name="triage", values=self.triage_values)
        registry.register_file(name="business_grades", path=self.business_path)
        registry.register_files(name="taxonomy:empower", paths=[self.taxonomy_path, self.description_path])
        registry.register_dir(name="synonyms", folder=self.synonyms_dir)
        return registry

    #------------------------------------------------------------------
    # SC-001a : 5종 각각 하나만 바꿨을 때
    #------------------------------------------------------------------
    def test_single_component_change(self):
        changes = {
            "cso_policy": lambda: write_text(self.cso_path, "GRADES: [C, S, O]\n# 주석 한 줄\n"),
            "triage": lambda: self.triage_values.update({"C_RISK_THRESHOLD": 0.2}),
            "business_grades": lambda: write_text(self.business_path, 'BY_CODE:\n  "A1": C\n'),
            "taxonomy:empower": lambda: write_text(self.description_path, "DC_001: 설명 고침\n"),
            "synonyms": lambda: write_text(os.path.join(self.synonyms_dir, "local.yaml"), "결재: [품의]\n"),
        }
        for changed_name, change in changes.items():
            with self.subTest(component=changed_name):
                self.setUp()   # 매번 처음 상태에서
                before = self.build()
                before_prints = before.fingerprints()
                change()
                after = self.build()
                after_prints = after.fingerprints()
                self.assertNotEqual(before.version, after.version)                 # 묶음 지문은 바뀜
                for name in before_prints:
                    if name == changed_name:
                        self.assertNotEqual(before_prints[name], after_prints[name])
                    else:
                        self.assertEqual(before_prints[name], after_prints[name])   # 나머지는 그대로
                self.tearDown()

    def test_unchanged_is_stable(self):
        self.assertEqual(self.build().version, self.build().version)
        self.assertTrue(self.build().version.startswith("sha256:"))

    def test_settings_key_order_does_not_matter(self):   # plan 결정 5
        first = settings_sha256({"A": 1, "B": {"x": 1, "y": 2}})
        second = settings_sha256({"B": {"y": 2, "x": 1}, "A": 1})
        self.assertEqual(first, second)
        self.assertNotEqual(first, settings_sha256({"A": 1, "B": {"x": 1, "y": 3}}))

    def test_bundle_is_name_sorted_lines(self):   # plan 결정 6
        import hashlib
        expected = "sha256:" + hashlib.sha256("a=sha256:1\nb=sha256:2".encode("utf-8")).hexdigest()
        self.assertEqual(bundle_version({"b": "sha256:2", "a": "sha256:1"}), expected)
        self.assertEqual(bundle_version({}), "")

    def test_components_for_only_used_and_registered(self):   # FR-001a
        registry = self.build()
        used = registry.components_for(["cso_policy", "triage", "taxonomy:없는것"])
        self.assertEqual(sorted(used), ["cso_policy", "triage"])

    def test_missing_file_is_not_registered(self):
        registry = PolicyRegistry()
        self.assertEqual(registry.register_file(name="business_grades", path=os.path.join(self.temp_dir, "없음.yaml")), "")
        self.assertEqual(registry.fingerprints(), {})
        # 설명 파일이 없어도 분류체계 JSON 만으로 지문
        self.assertTrue(registry.register_files(name="taxonomy:x", paths=[self.taxonomy_path, "/없는/설명.yaml"]))

    def test_snapshot_has_paths_and_time(self):   # US1 수용 5
        snapshot = self.build().snapshot()
        names = [component["name"] for component in snapshot["components"]]
        self.assertEqual(names, ["business_grades", "cso_policy", "synonyms", "taxonomy:empower", "triage"])
        cso_component = snapshot["components"][1]
        self.assertEqual((cso_component["kind"], cso_component["source"]), ("file", self.cso_path))
        self.assertTrue(snapshot["policy_loaded_at"])

    def test_lora_label(self):   # plan 결정 2
        adapter_dir = os.path.join(self.temp_dir, "qwen35-4b-mc-lora")
        os.makedirs(adapter_dir)
        with open(os.path.join(adapter_dir, "adapters.safetensors"), "wb") as weights_file:
            weights_file.write(b"weights-1")
        first_label = lora_label(adapter_dir)
        self.assertRegex(first_label, r"^qwen35-4b-mc-lora@[0-9a-f]{12}$")
        with open(os.path.join(adapter_dir, "adapters.safetensors"), "wb") as weights_file:
            weights_file.write(b"weights-2")   # 같은 이름으로 다시 학습
        self.assertNotEqual(first_label, lora_label(adapter_dir))
        self.assertEqual(lora_label(""), "")
        self.assertEqual(lora_label(os.path.join(self.temp_dir, "없음")), "")

    def test_models_from_calls(self):   # FR-002
        start_call_trace()
        note_model_call(LLM_URL + "/v1/chat/completions", "/models/Qwen3.5-4B-MLX-4bit")
        note_model_call(VLM_URL + "/v1/chat/completions", "/model/qwen4-35b-a3b-reap25-ssd/")
        calls = finish_call_trace()
        models = models_from_calls(calls=calls, llm_base_url=LLM_URL, vlm_base_url=VLM_URL, lora="lora@abc")
        self.assertEqual(models, {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "lora@abc", "vlm": "qwen4-35b-a3b-reap25-ssd"})
        # VLM 만 부르면 llm · lora 없음
        self.assertEqual(models_from_calls(calls=[(VLM_URL + "/x", "v")], llm_base_url=LLM_URL, vlm_base_url=VLM_URL,
                                           lora="lora@abc"), {"vlm": "v"})
        # 기록 중이 아니면 무시
        note_model_call(LLM_URL, "m")
        self.assertEqual(finish_call_trace(), [])


#######################################################################################################
# 서버 흐름 시험 (분류 → 응답 · 저장 · GET /policy/version · reload · statistics)
#######################################################################################################
class FakeLlmClassifier:
    model = "Qwen3.5-4B-MLX-4bit"

    def classify_with_rationale(self, text:str):
        note_model_call(LLM_URL + "/v1/chat/completions", self.model)   # 진짜 분류기가 _post 에서 남기는 기록 흉내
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
        self.temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_policy_flow_"))

        # 정책 · 매핑 파일 (실제 cso_policy.yaml 은 바꾸지 않으려고 사본)
        self.cso_path = os.path.join(self.temp_dir, "cso_policy.yaml")
        shutil.copy(os.path.join(ROOT_DIR, "config", "cso_policy.yaml"), self.cso_path)
        self.business_path = write_text(os.path.join(self.temp_dir, "business_grades.yaml"), 'BY_CODE:\n  "A1": S\n')

        # 설정 사본
        self.saved_loader = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_loader())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.temp_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = {"ENABLED": True, "SAMPLE_RATE": 0.0}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": True, "PATH": self.business_path, "TAXONOMY": "", "INFER": False}
        self.settings["TAXONOMY"] = {"ENABLED": True, "SETS": {"itsec": ITSEC_PATH}}
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        app_module._load_settings = lambda: self.settings

        # 새 등록부 · 가짜 분류기 · 임시 DB
        self.saved_registry = app_module._g_policy_registry
        self.saved_lora = app_module._g_lora_label
        self.saved_classifier = app_module._g_classifier
        self.saved_store = store_module._g_result_store
        app_module._g_policy_registry = PolicyRegistry()
        app_module._g_policy_registry.register_file(name="cso_policy", path=self.cso_path)
        app_module._register_triage_component(settings=self.settings)
        app_module._g_lora_label = "qwen35-4b-mc-lora@3f9a21c0b4de"
        app_module._g_classifier = FakeLlmClassifier()
        app_module._load_taxonomies(settings=self.settings)
        app_module._load_business_grades(settings=self.settings)
        store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

        self.doc_path = write_text(os.path.join(self.temp_dir, "안내문.txt"), "사내 체육대회 일정을 안내합니다. 모두 참석 바랍니다.")

    def tearDown(self):
        self.app._load_settings = self.saved_loader
        self.app._g_policy_registry = self.saved_registry
        self.app._g_lora_label = self.saved_lora
        self.app._g_classifier = self.saved_classifier
        self.app._g_taxonomy_classifiers = {}
        self.app._g_business_table = None
        self.store_module._g_result_store = self.saved_store
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def classify(self, **options):
        from src.server.schemas import ClassifyRequest
        return self.app.classify(ClassifyRequest(source_type="document", path=self.doc_path, options=options))

    def test_result_has_policy_and_models(self):   # US1 수용 1 · 3, SC-001
        response = self.classify()
        processing = response.result.processing
        version_info = self.app.get_policy_version()
        self.assertEqual(processing.policy_version, version_info["policy_version"])
        self.assertEqual(sorted(processing.policy_components), ["cso_policy", "triage"])   # 업무 정보 · 택소노미 없음
        cso_component = [component for component in version_info["components"] if component["name"] == "cso_policy"][0]
        self.assertEqual(processing.policy_components["cso_policy"], cso_component["sha256"])
        self.assertEqual(processing.models, {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "qwen35-4b-mc-lora@3f9a21c0b4de"})
        self.assertTrue(processing.engine_version.startswith("moai_decide "))
        self.assertTrue(processing.policy_loaded_at)

        # 저장도 같은 값
        saved = self.store_module._g_result_store.get_result(response.request_id)
        self.assertEqual(saved["policy_version"], processing.policy_version)
        self.assertEqual(saved["policy_components"], processing.policy_components)
        self.assertEqual(saved["models"]["lora"], "qwen35-4b-mc-lora@3f9a21c0b4de")
        self.assertEqual(saved["options"]["business_code"], None)

    def test_business_component_only_when_looked_up(self):   # FR-001a
        response = self.classify(business_code="A1")
        self.assertIn("business_grades", response.result.processing.policy_components)
        self.assertEqual(response.result.final_grade, "S")

    def test_inferred_lookup_counts_as_business(self):   # AI 추정 dc_id 로 매핑을 찾아봤으면 (못 찾아도) business_grades 적용
        from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status
        self.settings["BUSINESS_GRADE"].update({"INFER": True, "TAXONOMY": "itsec"})

        def make(taxonomy_result):
            result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0, "secure": 0.1, "open": 0.9},
                                    rationale=Rationale(primary_reason="r"), taxonomy_result=taxonomy_result)
            return ClassifyResponse(request_id="r", source_type="document", input_path="/a", status=Status.SUCCESS,
                                    result=result, error=None, elapsed_ms=1)
        request = ClassifyRequest(source_type="document", path=self.doc_path)
        used = self.app._apply_business_grade(request=request, response=make({"status": "success", "dc_id": "DC_001", "prob": 0.9}))
        self.assertTrue(used)
        used = self.app._apply_business_grade(request=request, response=make({"status": "success", "dc_id": None, "unassigned": True}))
        self.assertFalse(used)
        self.settings["BUSINESS_GRADE"]["INFER"] = False
        used = self.app._apply_business_grade(request=request, response=make({"status": "success", "dc_id": "DC_001", "prob": 0.9}))
        self.assertFalse(used)

    def test_version_endpoint_lists_components(self):   # US1 수용 5
        version_info = self.app.get_policy_version()
        names = [component["name"] for component in version_info["components"]]
        self.assertEqual(names, ["business_grades", "cso_policy", "taxonomy:itsec", "triage"])
        self.assertEqual(version_info["models"]["lora"], "qwen35-4b-mc-lora@3f9a21c0b4de")

    def test_reload_changes_only_business(self):   # US1 수용 2 (재시작 없이)
        before = self.classify(business_code="A1").result.processing
        write_text(self.business_path, 'BY_CODE:\n  "A1": C\n')
        reloaded = self.app.reload_business_grades()
        after = self.classify(business_code="A1").result.processing
        self.assertNotEqual(before.policy_version, after.policy_version)
        self.assertEqual(after.policy_version, reloaded["policy_version"])
        self.assertNotEqual(before.policy_components["business_grades"], after.policy_components["business_grades"])
        self.assertEqual(before.policy_components["cso_policy"], after.policy_components["cso_policy"])
        self.assertEqual(before.policy_components["triage"], after.policy_components["triage"])

    def test_statistics_by_version_and_component(self):   # US1 수용 4
        self.classify()
        self.classify(business_code="A1")
        statistics = self.app.get_statistics()
        version = self.app._g_policy_registry.version
        self.assertEqual(statistics["by_policy_version"], {version: 2})
        self.assertEqual(sum(statistics["by_policy_component"]["cso_policy"].values()), 2)
        self.assertEqual(sum(statistics["by_policy_component"]["business_grades"].values()), 1)
        self.assertEqual(statistics["no_policy_components"], 0)

    def test_triage_off_not_recorded(self):
        self.settings["TRIAGE"]["ENABLED"] = False
        response = self.classify()
        self.assertEqual(sorted(response.result.processing.policy_components), ["cso_policy"])

    def test_error_result_keeps_version_only(self):
        from src.server.schemas import ClassifyRequest
        response = self.app.classify(ClassifyRequest(source_type="document", path=os.path.join(self.temp_dir, "없음.txt")))
        self.assertEqual(response.status.value, "error")
        saved = self.store_module._g_result_store.get_result(response.request_id)
        self.assertEqual(saved["policy_version"], self.app._g_policy_registry.version)
        self.assertIsNone(saved["policy_components"])


if __name__ == "__main__":
    unittest.main()
