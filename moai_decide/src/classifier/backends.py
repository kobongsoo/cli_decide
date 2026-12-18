#----------------------------------------------------------------------
# 텍스트 LLM 추론 백엔드 프로파일 (MD-019 1단계) — mlx(맥 mlx_vlm 서버) | vllm(리눅스 GPU)
# - 설치 : 없음 (표준 라이브러리 urllib 만 사용)
# - 실행 : from src.classifier.backends import load_profile
# - 출처 : specs/MD-019-inference-backend-vllm (spec · plan Phase 0 결정 1 · 4)
#          vLLM OpenAI 호환 서버 : https://docs.vllm.ai/en/latest/serving/openai_compatible_server.html
#----------------------------------------------------------------------
# 왜 '프로파일' 인가 :
#   mlx_vlm 서버도 vLLM 서버도 OpenAI 호환 /v1/chat/completions 에 logprobs · top_logprobs · logit_bias 를 받는다.
#   그래서 클라이언트 클래스를 백엔드마다 나누지 않고, 요청 본문에서 '백엔드마다 다른 부분'만 작은 표로 뺀다.
#     - top_logprobs 상한   : mlx_vlm 은 11, vLLM 은 서버 --max-logprobs (기본 20)
#     - 채팅 템플릿 인자     : chat_template_kwargs {enable_thinking: false} (빠지면 첫 토큰이 <think> 가 됨)
#     - 모델 이름 규칙       : mlx 는 모델 경로, vLLM 은 --lora-modules 에 준 LoRA 이름 (예: "mc")
#     - 라벨 토큰 번호 대조  : vLLM 은 /tokenize 가 있어서 logit_bias 대상 번호를 서버 토크나이저와 맞춰 볼 수 있다
#     - 받아쓰기(STT) 가능  : mlx_whisper 는 맥 전용 → 리눅스(vllm) 에서는 음성 · 동영상 경로를 막는다 (1단계)
#   기본값(mlx)은 지금까지의 요청 본문과 바이트까지 같다. (tests/test_backends.py 가 확인)
#----------------------------------------------------------------------
# 호출 예시
# from src.classifier.backends import load_profile
# profile = load_profile(settings)            # settings.yaml 전체 dict
# body = profile.apply(body)                  # first_token() 이 만든 요청 본문을 백엔드에 맞게 고침
# token_ids = tokenize_on_server('http://gpu-srv:8000', 'mc', ' A')   # vLLM /tokenize → [362]
#----------------------------------------------------------------------

import copy
import json
import urllib.error
import urllib.request
from typing import Dict, List, Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_BACKEND = "mlx"   # MODELS.LLM_BACKEND 가 없거나 비었을 때 (지금까지의 동작)

# 백엔드별 기본 프로파일. settings.yaml 의 BACKENDS.<이름> 에 적은 값이 있으면 그 값이 이긴다.
BUILTIN_PROFILES:Dict[str, dict] = {
    "mlx": {
        "TOP_LOGPROBS_MAX": 11,                            # mlx_vlm 서버는 top_logprobs 11 이하만 받는다
        "TEMPLATE_KWARGS": {"enable_thinking": False},     # thinking 끔 (첫 토큰이 답 기호가 되도록)
        "CHECK_TOKENIZE": False,                           # mlx_vlm 서버에는 /tokenize 가 없음 → HF 캐시 vocab.json 만 씀
        "MODEL_IS_LORA_NAME": False,                       # LLM_MODEL = 모델 경로 (비면 서버에 올라간 모델 자동 감지)
        "SUPPORTS_STT": True,                              # 맥이라 mlx_whisper 받아쓰기 가능
        "VOCAB_PATH": "",                                  # 비면 find_vocab(LLM_MODEL) 로 찾음
    },
    "vllm": {
        "TOP_LOGPROBS_MAX": 20,                            # vLLM 서버 --max-logprobs 기본값 (서버를 다르게 띄웠으면 settings 로 맞춤)
        "TEMPLATE_KWARGS": {"enable_thinking": False},     # vLLM 도 chat_template_kwargs 를 받는다
        "CHECK_TOKENIZE": True,                            # 시작 때 /tokenize 로 라벨 토큰 번호 대조 (FR-003)
        "MODEL_IS_LORA_NAME": True,                        # LLM_MODEL = --lora-modules 이름 (예: "mc") — 비면 시작 실패
        "SUPPORTS_STT": False,                             # 리눅스에는 mlx_whisper 가 없음 → 음성 · 동영상 막음 (1단계)
        "VOCAB_PATH": "",                                  # 원본 모델 vocab.json 경로 (있으면 서버 번호와 대조, 없으면 서버 번호를 그대로 씀)
    },
}

# 라벨 토큰 대조 결과 상태
TOKENS_OK = "ok"                     # 대조 통과 (또는 대조할 필요 없는 백엔드)
TOKENS_MISMATCH = "mismatch"         # 로컬 vocab.json 번호와 서버 토크나이저 번호가 다름 → 판정 막음
TOKENS_UNCHECKED = "unchecked"       # 서버가 응답하지 않아 아직 대조 못 함 → 다음 요청 때 다시
TOKENS_UNSUPPORTED = "unsupported"   # 서버에 /tokenize 가 없음 (404) → 경고만, 로컬 vocab 그대로 씀


#######################################################################################################
# 백엔드 프로파일 — 요청 본문에서 백엔드마다 다른 부분
#######################################################################################################
class BackendProfile:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : name:str = 'mlx' | 'vllm'
    # -in : values:dict = BUILTIN_PROFILES[name] 에 settings BACKENDS.<name> 을 덮어쓴 값
    #------------------------------------------------------------------
    def __init__(self, name:str, values:dict):
        assert name, f'name is empty'
        assert isinstance(values, dict), f'values must be dict'
        self.name:str = name                                                        # 백엔드 이름 (결과 processing.models.llm_backend 에 남음)
        self.top_logprobs_max:int = int(values.get("TOP_LOGPROBS_MAX", 11))         # top_logprobs 상한
        self.template_kwargs:dict = dict(values.get("TEMPLATE_KWARGS") or {})       # chat_template_kwargs (비면 본문에서 뺌)
        self.check_tokenize:bool = bool(values.get("CHECK_TOKENIZE", False))        # 라벨 토큰 번호를 /tokenize 로 대조할지
        self.model_is_lora_name:bool = bool(values.get("MODEL_IS_LORA_NAME", False))  # LLM_MODEL 이 LoRA 이름이어야 하는지
        self.supports_stt:bool = bool(values.get("SUPPORTS_STT", True))             # 음성 받아쓰기(mlx_whisper) 경로를 쓸 수 있는지
        self.vocab_path:str = str(values.get("VOCAB_PATH") or "")                   # 로컬 vocab.json 경로 (선택)
        self._warned_clamp:bool = False                                             # 상한 자르기 경고를 한 번만 찍으려고

    #------------------------------------------------------------------
    # 요청한 top_logprobs 를 이 백엔드의 상한으로 자른다. (처음 한 번만 경고)
    # -in : requested:int = 20
    # -out: allowed:int = 11 (mlx) / 20 (vllm)
    #------------------------------------------------------------------
    def clamp_top_logprobs(self, requested:int) -> int:
        requested_count = int(requested)
        if requested_count <= self.top_logprobs_max:
            return requested_count   # 상한 안이면 그대로

        # 상한을 넘으면 서버가 400 오류를 내므로 잘라서 보낸다
        if not self._warned_clamp:
            print(f"[warn]BackendProfile.clamp_top_logprobs=>{self.name} 백엔드는 top_logprobs {self.top_logprobs_max} 까지만 "
                  f"받습니다. 요청 {requested_count} → {self.top_logprobs_max} 로 자름 (settings CLASSIFIER.TOP_LOGPROBS 확인)")
            self._warned_clamp = True
        return self.top_logprobs_max

    #------------------------------------------------------------------
    # first_token() 이 만든 /v1/chat/completions 본문을 이 백엔드에 맞게 고친 사본을 돌려준다.
    # => 원본 dict 는 바꾸지 않는다. 키 순서도 그대로 둔다 (mlx 기본값이면 JSON 바이트가 예전과 같음).
    # -in : body:dict = {"model":..., "messages":[...], "max_tokens":1, "chat_template_kwargs":{...}, "top_logprobs":11, ...}
    # -out: adjusted:dict = 상한을 자르고 템플릿 인자를 바꾼 사본
    #------------------------------------------------------------------
    def apply(self, body:dict) -> dict:
        assert isinstance(body, dict), f'body must be dict'
        adjusted = copy.deepcopy(body)   # 호출자 dict 를 건드리지 않음

        # 1) top_logprobs 상한
        if "top_logprobs" in adjusted:
            adjusted["top_logprobs"] = self.clamp_top_logprobs(adjusted["top_logprobs"])

        # 2) 채팅 템플릿 인자 (비어 있으면 키를 빼서 서버 기본 템플릿을 쓰게 함)
        if self.template_kwargs:
            adjusted["chat_template_kwargs"] = dict(self.template_kwargs)
        else:
            adjusted.pop("chat_template_kwargs", None)
        return adjusted

    #------------------------------------------------------------------
    # 시작 로그용 한 줄 설명
    # -out: str = 'vllm (top_logprobs≤20, template={'enable_thinking': False}, tokenize 대조, STT 없음)'
    #------------------------------------------------------------------
    def describe(self) -> str:
        parts:list = [f"top_logprobs≤{self.top_logprobs_max}", f"template={self.template_kwargs}"]
        if self.check_tokenize:
            parts.append("tokenize 대조")
        if self.model_is_lora_name:
            parts.append("모델=LoRA 이름")
        if not self.supports_stt:
            parts.append("STT 없음")
        return f"{self.name} ({', '.join(parts)})"
#######################################################################################################


#------------------------------------------------------------------
# settings.yaml 에서 텍스트 LLM 백엔드 프로파일을 만든다.
# => MODELS.LLM_BACKEND 가 없거나 비면 'mlx' (지금까지의 동작, FR-001)
# => BACKENDS.<이름> 에 적은 키만 기본 프로파일을 덮어쓴다.
# -in : settings:dict = settings.yaml 전체
# -out: profile:BackendProfile
# -에러: 모르는 백엔드 이름이면 ValueError (잘못된 설정으로 조용히 mlx 로 돌지 않도록)
#------------------------------------------------------------------
def load_profile(settings:Optional[dict]) -> BackendProfile:
    settings_dict:dict = settings or {}
    model_settings:dict = settings_dict.get("MODELS") or {}

    # 1) 백엔드 이름 (대소문자 · 앞뒤 공백 무시)
    backend_name = str(model_settings.get("LLM_BACKEND") or "").strip().lower()
    if not backend_name:
        backend_name = DEFAULT_BACKEND

    if backend_name not in BUILTIN_PROFILES:
        supported = ", ".join(sorted(BUILTIN_PROFILES.keys()))
        raise ValueError(f"MODELS.LLM_BACKEND='{backend_name}' 는 모르는 백엔드입니다 (지원: {supported})")

    # 2) 기본 프로파일 + settings BACKENDS.<이름> 덮어쓰기
    values:dict = copy.deepcopy(BUILTIN_PROFILES[backend_name])
    all_overrides:dict = settings_dict.get("BACKENDS") or {}
    backend_overrides:dict = all_overrides.get(backend_name) or {}
    for key, value in backend_overrides.items():
        if value is not None:
            values[str(key).upper()] = value   # 키는 대문자로 맞춤 (top_logprobs_max 로 적어도 됨)

    return BackendProfile(name=backend_name, values=values)


#----------------------------------------------------------------------
# 서버 통신 도우미 (vLLM 전용 기능 — mlx_vlm 서버에는 /tokenize 가 없음)
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 서버에 올라간 모델 id 목록 (GET /v1/models)
# => vLLM 은 원본 모델과 --lora-modules 로 붙인 LoRA 이름을 모두 목록에 보여 준다.
# -in : base_url = 'http://gpu-srv:8000'
# -option : timeout = 10.0
# -out: model_ids:list = ['/models/Qwen3.5-4B', 'mc']
#------------------------------------------------------------------
def list_server_models(base_url:str, timeout:float=10.0) -> List[str]:
    assert base_url, f'base_url is empty'
    url = base_url.rstrip("/") + "/v1/models"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        data = json.load(response)

    model_ids:List[str] = []
    for model_entry in data.get("data") or []:
        model_id = str(model_entry.get("id") or "")
        if model_id:
            model_ids.append(model_id)
    return model_ids


#------------------------------------------------------------------
# 서버 토크나이저로 글자열을 토큰 번호 목록으로 바꾼다. (vLLM POST /tokenize)
# - 출처 : vLLM 'Tokenizer API' (/tokenize, /detokenize)
#          요청 {"model": "mc", "prompt": " A", "add_special_tokens": false}
#          => 출력 {"count": 1, "max_model_len": 32768, "tokens": [362]}
# -in : base_url = 'http://gpu-srv:8000'
# -in : model = 'mc' (LoRA 이름이어도 원본 토크나이저를 씀)
# -in : text = ' A'
# -option : timeout = 10.0
# -out: token_ids:list = [362]
# -에러: 서버가 4xx/5xx 면 urllib.error.HTTPError, 접속 실패면 URLError (호출자가 상태로 바꿈)
#------------------------------------------------------------------
def tokenize_on_server(base_url:str, model:str, text:str, timeout:float=10.0) -> List[int]:
    assert base_url, f'base_url is empty'
    assert text, f'text is empty'

    # 요청 데이터 설정 (특수 토큰을 붙이면 BOS 등이 섞여 번호가 하나가 아니게 되므로 끔)
    body = {"model": model, "prompt": text, "add_special_tokens": False}
    request_body:bytes = json.dumps(body).encode("utf-8")
    url = base_url.rstrip("/") + "/tokenize"
    request = urllib.request.Request(url, request_body, {"content-type": "application/json"})

    # POST 요청 보내기
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)

    token_ids:List[int] = []
    for token_id in data.get("tokens") or []:
        token_ids.append(int(token_id))
    return token_ids


#------------------------------------------------------------------
# 라벨 변형 토큰(A, " A", B, ...)의 번호를 서버 토크나이저로 다시 구해 로컬 vocab.json 번호와 대조한다. (FR-003)
# => 로컬 번호가 있는데 서버 번호와 다르면 'mismatch' — logit_bias 가 엉뚱한 토큰에 걸려 조용히 오판정하므로 판정을 막아야 한다.
# => 로컬 vocab 이 없으면(vLLM 은 LLM_MODEL 이 LoRA 이름이라 HF 캐시에서 못 찾음) 서버 번호를 그대로 bias 대상으로 쓴다.
# => 서버 토큰이 2개 이상으로 쪼개지는 모양은 첫 토큰 하나로 비교할 수 없으므로 건너뛴다.
# -in : base_url = 'http://gpu-srv:8000', model = 'mc'
# -in : variants = {'A': ['A', ' A'], 'B': [...], 'C': [...]}
# -in : local_id_of = 문자열 → 로컬 번호 함수 (Vocab.id_of). 로컬 vocab 이 비었으면 늘 None 을 돌려줌
# -option : timeout = 10.0
# -out: report:dict = {
#         'status': 'ok' | 'mismatch' | 'unchecked' | 'unsupported',
#         'message': 사람이 읽을 설명,
#         'server_ids': {' A': 362, ...}   # 서버 기준 한 토큰짜리 모양의 번호
#         'mismatches': [{'form': ' A', 'local': 330, 'server': 362}, ...],
#       }
#------------------------------------------------------------------
def check_label_tokens(base_url:str, model:str, variants:Dict[str, List[str]], local_id_of,
                       timeout:float=10.0) -> dict:
    report:dict = {"status": TOKENS_OK, "message": "", "server_ids": {}, "mismatches": []}

    # 1) 모든 라벨 모양을 서버에서 토크나이즈
    for forms in variants.values():
        for form in forms:
            try:
                token_ids = tokenize_on_server(base_url=base_url, model=model, text=form, timeout=timeout)
            except urllib.error.HTTPError as e:
                # 404 = 서버에 /tokenize 가 없음 (vLLM 이 아닌 OpenAI 호환 서버) → 대조 불가, 경고만
                if e.code == 404:
                    report["status"] = TOKENS_UNSUPPORTED
                    report["message"] = f"서버에 /tokenize 가 없어 라벨 토큰 번호를 대조하지 못함 ({base_url})"
                    return report
                # 그 밖의 HTTP 오류 (모델 이름 틀림 등) → 아직 대조 못 함
                report["status"] = TOKENS_UNCHECKED
                report["message"] = f"/tokenize 요청 실패 (HTTP {e.code}) — 다음 요청 때 다시 대조"
                return report
            except Exception as e:
                # 접속 실패 (서버 꺼짐) → 아직 대조 못 함
                report["status"] = TOKENS_UNCHECKED
                report["message"] = f"/tokenize 접속 실패 ({base_url}): {e}"
                return report

            if len(token_ids) != 1:
                continue   # 여러 토큰으로 쪼개지는 모양은 첫 토큰 확률로 셀 수 없음 → 대조 · bias 대상 아님
            server_id = token_ids[0]
            report["server_ids"][form] = server_id

            # 2) 로컬 vocab 번호와 대조 (로컬 번호가 없으면 대조 생략)
            local_id = local_id_of(form)
            has_local_id = local_id is not None
            if has_local_id and int(local_id) != server_id:
                report["mismatches"].append({"form": form, "local": int(local_id), "server": server_id})

    # 3) 결과 정리
    if report["mismatches"]:
        mismatch_texts:list = []
        for mismatch in report["mismatches"]:
            mismatch_texts.append(f"'{mismatch['form']}' 로컬 {mismatch['local']} ≠ 서버 {mismatch['server']}")
        report["status"] = TOKENS_MISMATCH
        report["message"] = ("라벨 토큰 번호가 서버 토크나이저와 다릅니다 — logit_bias 가 엉뚱한 토큰에 걸리므로 판정을 막습니다. "
                             "VOCAB_PATH 가 서버 원본 모델의 vocab.json 인지 확인하세요. 상세: " + "; ".join(mismatch_texts))
        return report

    if not report["server_ids"]:
        report["status"] = TOKENS_MISMATCH
        report["message"] = "라벨 기호(A/B/C)가 서버 토크나이저에서 한 토큰이 아닙니다 — 첫 토큰 확률로 판정할 수 없습니다."
        return report

    report["message"] = f"라벨 토큰 번호 대조 통과 ({len(report['server_ids'])}개 모양)"
    return report
