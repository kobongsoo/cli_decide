#----------------------------------------------------------------------
# MD-028 기본(공공) 정책 스냅숏 만들기 — 고치기 전과 후의 프롬프트 · 근거 · 응답을 글자 단위로 견주는 데 씀
# - 실행 : cd moai_decide && .venv/bin/python -m tests.policy_profile_snapshot   (base_snapshot.json 을 다시 씀)
#   => 공공 기준 문구를 '일부러' 바꿨을 때만 다시 만든다. 까닭 없이 달라졌으면 고친 코드가 틀린 것이다.
# - 모델 서버 없이 돈다 : 첫 토큰 확률만 가짜로 바꿔 끼워 실제 판정기(LlmClassifier) 코드가 그대로 돈다.
#----------------------------------------------------------------------

import contextlib
import copy
import io
import json
import os
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import src.classifier.llm_classifier as llm_module                         # noqa: E402
import src.server.app as app_module                                       # noqa: E402
import src.server.result_store as store_module                            # noqa: E402
from src.classifier.logits import FirstToken, label_variants              # noqa: E402
from src.policy.policy_loader import load_policy                          # noqa: E402
from src.server.schemas import ClassifyRequest, TextClassifyRequest       # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SNAPSHOT_PATH = os.path.join(ROOT_DIR, "tests", "samples", "trade_secret", "base_snapshot.json")
BASE_POLICY_PATH = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
VOLATILE_KEYS = ["request_id", "elapsed_ms", "timestamp", "model_ms", "policy_loaded_at", "policy_version",
                 "policy_components", "models", "engine_version", "input_path"]   # 요청 · 장치마다 달라지는 칸
TEXTS = {   # 첫 줄의 글자로 가짜 확률을 정함 (A=critical · B=secure · C=open)
    "critical": "A 부대 배치 계획과 비밀 좌표를 적은 가상의 내부 보고서입니다.",
    "secure": "B 용역 입찰 평가와 인사 자료, 거래처 원가를 적은 가상의 문서입니다.",
    "open": "C 공원 개장을 알리는 가상의 보도자료입니다. 누구나 볼 수 있습니다.",
}


#------------------------------------------------------------------
# 첫 토큰 확률을 가짜로 : 'Input:' 다음 첫 글자(A · B · C)가 가장 높게 나옴
#------------------------------------------------------------------
def fake_first_token(base_url:str, model:str, messages:list, **_kwargs) -> FirstToken:
    letter = messages[1]["content"].split("Input:\n", 1)[1].strip()[0]
    top = [(name, -0.05 if name == letter else -4.0) for name in ["A", "B", "C"]]
    return FirstToken(letter, top, 0.001, {})


#------------------------------------------------------------------
# 서버를 부르지 않는 실제 판정기 (LlmClassifier 의 __init__ 만 건너뜀)
#------------------------------------------------------------------
def make_classifier(policy):
    classifier = llm_module.LlmClassifier.__new__(llm_module.LlmClassifier)
    classifier.policy = policy
    classifier.base_url = "http://fake"
    classifier.model = "fake-model"
    classifier.profile = None
    classifier.variants = {letter: label_variants(letter, cases=False) for letter in llm_module.GRADE_LETTERS}
    classifier.bias = {}
    classifier.top_logprobs = 11
    return classifier


# 요청마다 달라지는 칸을 뺀 dict
def drop_volatile(value):
    if isinstance(value, dict):
        return {key: drop_volatile(item) for key, item in value.items() if key not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [drop_volatile(item) for item in value]
    return value


#------------------------------------------------------------------
# 임시 폴더 · 가짜 확률로 서버 함수를 준비하고 끝나면 되돌린다.
# -in : policy = 판정기에 넣을 정책
# -out: (work_dir, settings)
#------------------------------------------------------------------
@contextlib.contextmanager
def fake_server(policy):
    saved = (app_module._load_settings, app_module._g_classifier, app_module._g_item_estimator, app_module._g_llm_selfcheck,
             app_module._g_policy, store_module._g_result_store, llm_module.first_token)
    settings = copy.deepcopy(app_module._load_settings())
    with tempfile.TemporaryDirectory(prefix="md028_") as temp_dir, contextlib.redirect_stdout(io.StringIO()):
        work_dir = os.path.realpath(temp_dir)
        settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [work_dir], "API_KEY": ""}
        settings["TRIAGE"]["SAMPLE_RATE"] = 0.0
        for section in ["ITEM_ESTIMATE", "BUSINESS_GRADE", "DOC_TYPE", "ASYNC", "RETENTION", "FINGERPRINT", "PUBLIC_REGISTRY"]:
            settings[section] = {"ENABLED": False}
        try:
            app_module._load_settings = lambda: settings
            app_module._g_classifier = make_classifier(policy)
            app_module._g_item_estimator = None
            app_module._g_llm_selfcheck = None
            app_module._g_policy = policy
            store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(work_dir, "results.db"))
            llm_module.first_token = fake_first_token
            app_module._reset_text_api_state()
            yield work_dir, settings
        finally:
            (app_module._load_settings, app_module._g_classifier, app_module._g_item_estimator, app_module._g_llm_selfcheck,
             app_module._g_policy, store_module._g_result_store, llm_module.first_token) = saved
            app_module._reset_text_api_state()


# 문서 · 짧은 글을 한 번씩 판정한 응답 {'document': {...}, 'text': {...}}
def classify_both(work_dir:str, text:str) -> dict:
    path = os.path.join(work_dir, "sample.txt")
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    document = app_module.classify(ClassifyRequest(source_type="document", path=path)).model_dump(mode="json")
    text_response = app_module.classify_text(TextClassifyRequest(text=text, include_spans=True))
    if hasattr(text_response, "body"):
        text_value = json.loads(text_response.body)
    else:
        text_value = text_response.model_dump(mode="json")
    return {"document": drop_volatile(document), "text": drop_volatile(text_value)}


def build_snapshot() -> dict:
    with contextlib.redirect_stdout(io.StringIO()):
        policy, error = load_policy(BASE_POLICY_PATH)
    assert error == 0, f'load_policy failed: {error}'
    snapshot:dict = {}
    with fake_server(policy) as (work_dir, _settings):
        for grade, text in TEXTS.items():
            snapshot[grade] = {"messages": llm_module.build_cso_messages(policy=policy, text=text), **classify_both(work_dir, text)}
    return snapshot


if __name__ == "__main__":
    snapshot_value = build_snapshot()
    with open(SNAPSHOT_PATH, "w", encoding="utf-8") as json_file:
        json.dump(snapshot_value, json_file, ensure_ascii=False, indent=1, sort_keys=True)
    print(f"*스냅숏 저장: {SNAPSHOT_PATH}")
