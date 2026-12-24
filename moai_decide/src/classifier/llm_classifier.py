#----------------------------------------------------------------------
# LLM C/S/O 분류기 — logits(logprob) 방식으로 3등급 분류
# - 설치 : pip install requests (또는 표준 라이브러리 urllib만 사용)
# - 실행 : from src.classifier.llm_classifier import LlmClassifier
# - 출처 : /project/Decide/decide_common.py + decide_multi.py
#         cli_decide/doc/design.md 6-1절 (LLM 분류)
#----------------------------------------------------------------------
# 분류 방식:
#   1) cso_policy.yaml의 QUESTION, OPTION_TEXT를 이용해 프롬프트 조립
#   2) LLM 서버에 max_tokens=1, logprobs=true, top_logprobs=11(settings CLASSIFIER.TOP_LOGPROBS)으로 요청  [bong][2026-12-09] 주석 수정 (L4)
#   3) 첫 토큰(A/B/C)의 logprob를 확률로 변환
#   4) 등급 + 확률 + 근거 반환
#
# 프롬프트 구조:
#   시스템: "You are a strict classifier..."
#   사용자:
#     Question: {QUESTION}
#     Options:
#     A. {critical OPTION_TEXT}
#     B. {secure OPTION_TEXT}
#     C. {open OPTION_TEXT}
#     Input: {문서 텍스트}
#     Answer with one letter (A/B/C):
#----------------------------------------------------------------------

import string
from typing import Dict, List, Optional, Tuple

from src.classifier.logits import (
    DEFAULT_BASE_URL,
    DEFAULT_BIAS,
    TOP_LOGPROBS,
    FirstToken,
    Scores,
    Vocab,
    build_bias,
    find_vocab,
    first_token,
    label_variants,
    loaded_model,
    score,
)
from src.policy.policy_loader import CsoPolicy
# [bong][2026-12-09] 근거 조문을 고정값 대신 등급별 범위로 만들기 위해 추가
from src.policy.policy_loader import build_policy_reason
# [bong][2026-12-09] 등급 설명 문장 공통 함수 (L3)
from src.policy.policy_loader import build_grade_detail
# [bong][2026-12-24] MD-028 정책 프로파일(영업비밀 등)의 근거 문장 · 낱말
from src.policy.policy_loader import active_profile
# [bong][2026-12-18] MD-019 텍스트 LLM 추론 백엔드 (mlx | vllm) — 모델 목록 · 라벨 토큰 번호 대조
from src.classifier.backends import (
    TOKENS_MISMATCH,
    TOKENS_OK,
    TOKENS_UNCHECKED,
    check_label_tokens,
    list_server_models,
)

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 시스템 프롬프트: "선택지 기호 한 글자로만 답하라"가 핵심
SYSTEM_PROMPT = (
    "You are a strict classifier. Read the question, the options and the input, "
    "then answer with exactly one option letter (for example: A). Do not explain."
)

# 등급 이름 → 기호 매핑 (A/B/C)
# 프롬프트의 보기 순서와 동일: A=critical, B=secure, C=open
GRADE_LETTERS = ["A", "B", "C"]

# 기호 → 등급 이름 매핑
LETTER_TO_GRADE = dict(zip(GRADE_LETTERS, ["critical", "secure", "open"]))

# [bong][2026-12-17] MD-014 : 근거 키워드 사전을 모듈 상수로 분리 (예전에는 _extract_keywords 안의 지역 변수)
#   => 텍스트 판정 API 가 같은 사전으로 키워드 위치(span)를 찾기 위해. 목록 · 순서는 예전과 똑같음 (동작 불변)
KEYWORD_LIST = [
    "비공개", "비밀", "대외비", "국가안보", "국방", "외교",
    "수사", "재판", "개인정보", "주민등록번호", "계좌",
    "영업비밀", "입찰", "감사", "인사", "부동산",
    "보도자료", "공고", "공개",
]

# [bong][2026-12-17] MD-014 : LLM 요청이 제한 시간을 넘겼을 때의 에러코드 (예전에는 5001 '서버 요청 실패'에 섞여 있었음)
ERROR_TIMEOUT = 5004

# [bong][2026-12-18] MD-019 : 백엔드 시작 점검(모델 이름 · 라벨 토큰 번호) 실패로 판정을 막았을 때의 에러코드
#   => 서버(app)가 MODEL_ERROR 로 바꿔 돌려주고, 자가 점검도 '실패' 로 본다.
ERROR_BACKEND_CHECK = 5005

# [bong][2026-12-18] MD-019 : 백엔드 시작 점검 상태
BACKEND_CHECK_OK = "ok"                 # 점검 통과 (또는 점검이 필요 없는 백엔드 — mlx)
BACKEND_CHECK_UNCHECKED = "unchecked"   # 서버가 응답하지 않아 아직 못 함 → 다음 판정 요청 때 다시
BACKEND_CHECK_BLOCKED = "blocked"       # 모델 이름이 서버 목록에 없거나 라벨 토큰 번호가 다름 → 판정 막음


#==============================================================
# [bong][2026-12-09] '글 → A/B/C logits 분류' 공통 함수 (L3)
#   => 예전에는 이 로직이 llm_classifier.classify · vlm_classifier.classify_text ·
#      video_classifier._classify_text 세 곳에 따로 있었고, 서로 달랐다.
#        - 시스템 프롬프트 : 문서만 LoRA 학습 때 쓴 문장, 이미지·동영상은 다른 짧은 문장
#        - 글자 수 : 문서 1500(서버에서 자름) / 이미지 1500 고정 / 동영상 1500 고정 (M2 의 원인)
#        - bias · top_logprobs : 문서만 설정값, 나머지는 10.0 · 코드 상수
#   => 이제 세 곳 모두 아래 두 함수를 쓴다. 한 곳을 고치면 모두 고쳐진다.
#==============================================================

#==============================================================
# [bong][2026-12-17] MD-016 US2 : C/S/O 본 판정 보기 설명에 붙일 기관 세부기준 요약 (settings AGENCY_CRITERIA.INJECT_CSO, 기본 끔)
#   => 서버 시작 · POST /policy/reload 때 set_cso_agency_summary() 로 넣고, 끄면 None → 메시지 글자가 예전과 똑같다
#   => 문서 · 이미지 · 동영상이 모두 build_cso_messages() 를 쓰므로 한 곳에서 붙인다
#==============================================================
_g_cso_agency_summary:Optional[Dict[str, str]] = None   # {'critical': '[서울특별시 세부기준] 1호: …', 'secure': '…'} 또는 None


#------------------------------------------------------------------
# [bong][2026-12-17] MD-016 US2 본 판정 보기에 붙일 기관 요약을 정한다. (None 이면 붙이지 않음)
# -in : summary_by_grade:dict = {'critical': '…', 'secure': '…'} 또는 None
#------------------------------------------------------------------
def set_cso_agency_summary(summary_by_grade:Optional[Dict[str, str]]):
    global _g_cso_agency_summary
    if summary_by_grade:
        _g_cso_agency_summary = dict(summary_by_grade)
    else:
        _g_cso_agency_summary = None


#------------------------------------------------------------------
# 분류할 글을 채팅 메시지(시스템 + 사용자)로 조립한다.
# -in : policy:CsoPolicy = 정책 (question, option_text, label_order 사용)
# -in : text:str = 분류할 글
# -option : max_chars:int = 글을 앞에서부터 이 글자 수까지만 넣음 (0=자르지 않음, default=0)
# -option : agency_summary:dict = [bong][2026-12-17] MD-016 US2 등급별 기관 요약 (default=None → set_cso_agency_summary() 로 정한 값, 그것도 없으면 붙이지 않음)
# -out: messages:list = [{'role':'system',...}, {'role':'user',...}]
#------------------------------------------------------------------
def build_cso_messages(policy:CsoPolicy, text:str, max_chars:int=0,
                       agency_summary:Optional[Dict[str, str]]=None) -> List[dict]:
    assert policy is not None, f'policy is empty'
    # [bong][2026-12-17] MD-016 US2 : 인자가 없으면 모듈 설정값 (기본 None = 붙이지 않음)
    summary_by_grade = agency_summary
    if summary_by_grade is None:
        summary_by_grade = _g_cso_agency_summary

    # 1) 글 자르기
    input_text = text
    if max_chars > 0:
        input_text = text[:max_chars]

    # 2) 보기 텍스트 조립 (A=critical, B=secure, C=open)
    options_parts:list = []
    for letter, grade_name in zip(GRADE_LETTERS, policy.label_order):
        option_text = policy.get_option_text(grade_name)
        # [bong][2026-12-17] MD-016 US2 : 기관 요약이 있으면 그 등급 보기 뒤에 붙임 (open 은 요약 없음)
        if summary_by_grade and summary_by_grade.get(grade_name):
            option_text = f"{option_text} {summary_by_grade[grade_name]}"
        options_parts.append(f"{letter}. {option_text}")
    options_str = "\n".join(options_parts)

    # 3) 사용자 메시지 (마지막 줄에 기호를 다시 적어 첫 토큰이 기호가 되도록 유도)
    user_content = (
        f"Question: {policy.question}\n\n"
        f"Options:\n{options_str}\n\n"
        f"Input:\n{input_text}\n\n"
        f"Answer with one letter ({'/'.join(GRADE_LETTERS)}):"
    )

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


#------------------------------------------------------------------
# 글을 LLM 에 보내 첫 토큰 logprobs 로 C/S/O 확률을 계산한다.
# => 실패하면 예외(RuntimeError 등)를 그대로 올린다. 에러코드로 바꾸는 일은 호출자가 한다.
# -in : policy:CsoPolicy = 정책
# -in : text:str = 분류할 글
# -in : base_url:str = 'http://localhost:8082'
# -in : model:str = LLM 모델 id
# -in : variants:dict = {'A':['A',' A'], ...} (label_variants 결과)
# -option : logit_bias:dict = build_bias() 결과 (None 이면 보정 없음)
# -option : top_logprobs:int = 후보 토큰 수 (default=11)
# -option : max_chars:int = 글 최대 글자 수 (0=자르지 않음)
# -option : timeout:float = 요청 제한 시간(초) (default=300)
# -option : profile = [bong][2026-12-18] MD-019 BackendProfile (None 이면 예전 본문, default=None)
# -out: result:dict = {grade, code, letter, confidence, probs, first_token, elapsed_ms, usage, missing}
#------------------------------------------------------------------
def run_cso_logits(policy:CsoPolicy, text:str, base_url:str, model:str, variants:Dict[str, List[str]],
                   logit_bias:Optional[Dict[int, float]]=None, top_logprobs:int=TOP_LOGPROBS,
                   max_chars:int=0, timeout:float=300.0, profile=None) -> dict:
    assert text and text.strip(), f'text is empty'
    assert model, f'model is empty'

    # 1) 메시지 조립
    messages = build_cso_messages(policy=policy, text=text, max_chars=max_chars)

    # 2) LLM 서버에 요청 (첫 토큰 logprobs)
    # => 요청 단계의 실패는 모두 RuntimeError 로 바꿔 올린다.
    #    호출자(LlmClassifier.classify)가 RuntimeError=5001(서버 요청 실패), 그 외=5002(확률 계산 실패)로 구분하기 위해.
    #    (서버가 꺼져 있으면 urllib 의 URLError 가 나는데, 이것도 '서버 요청 실패'로 분류돼야 한다)
    # [bong][2026-12-18] MD-019 : 프로파일이 있을 때만 profile 인자를 넘긴다
    #   => 없으면 예전과 똑같은 호출 (first_token 을 바꿔 끼운 기존 시험 · 도구도 그대로 동작)
    first_token_kwargs:dict = {"logit_bias": logit_bias, "timeout": timeout, "top_logprobs": top_logprobs}
    if profile is not None:
        first_token_kwargs["profile"] = profile
    try:
        result:FirstToken = first_token(base_url, model, messages, **first_token_kwargs)
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"LLM 서버 요청 실패 ({base_url}): {e}") from e

    # 3) 후보 토큰 → 라벨(A/B/C) 확률
    scores:Scores = score(result.top, variants)

    # 4) 가장 높은 기호 → 등급
    best_letter = scores.best()
    best_grade = LETTER_TO_GRADE.get(best_letter, "unknown")
    best_code = policy.get_code(best_grade)

    # 등급별 확률 (등급 이름 → 확률)
    probs:Dict[str, float] = {}
    for letter, grade_name in zip(GRADE_LETTERS, policy.label_order):
        probs[grade_name] = round(scores.probs.get(letter, 0.0), 4)

    # 후보에 없어서 상한값(floor)으로 계산된 등급
    missing_grades:list = []
    for letter in scores.missing:
        missing_grades.append(LETTER_TO_GRADE.get(letter, letter))

    return {
        "grade": best_grade,                                        # "critical"|"secure"|"open"
        "code": best_code,                                          # "C"|"S"|"O"
        "letter": best_letter,                                      # "A"|"B"|"C"
        "confidence": round(scores.probs.get(best_letter, 0.0), 4),
        "probs": probs,
        "first_token": result.token,                                # 서버가 실제로 고른 첫 토큰
        "elapsed_ms": round(result.elapsed * 1000, 2),
        "usage": result.usage,
        "missing": missing_grades,
    }


#------------------------------------------------------------------
# [bong][2026-12-17] MD-014 : 원문에서 근거 키워드의 위치(span)를 모두 찾는다. (DLP 마스킹용)
# => 키워드마다 겹치지 않게 앞에서부터 모두 찾는다. (같은 키워드가 두 번 나오면 span 두 개)
# => 서로 다른 키워드끼리는 겹칠 수 있다. 예) '영업비밀' 안의 '비밀' — 호출 측이 합집합으로 가리면 됨
# => 위치는 파이썬 문자열 인덱스(코드 포인트) 기준이라 text[start:end] == keyword 가 늘 성립한다.
# -in : text:str = '주민등록번호와 계좌 정보가 포함된 영업비밀'
# -option : judged_len:int = 원문 앞에서 이 위치(코드 포인트)까지가 LLM 이 실제로 본 부분 (음수=전체, default=-1)
# -option : keyword_list:list = 찾을 키워드 목록 (None 이면 KEYWORD_LIST)
# -out: spans:list = [{'keyword':'주민등록번호', 'start':0, 'end':6, 'in_judged_part':True}, ...] (start 순)
#------------------------------------------------------------------
def find_keyword_spans(text:str, judged_len:int=-1, keyword_list:Optional[List[str]]=None) -> List[dict]:
    spans:List[dict] = []
    if not text:
        return spans   # 빈 글이면 찾을 것이 없음

    if keyword_list is None:
        keyword_list = KEYWORD_LIST

    # 1) 키워드마다 앞에서부터 겹치지 않게 모두 찾기
    for keyword in keyword_list:
        if not keyword:
            continue   # 빈 키워드는 무한 반복이 되므로 건너뜀
        search_from = 0
        while True:
            start = text.find(keyword, search_from)   # 못 찾으면 -1
            if start < 0:
                break
            end = start + len(keyword)

            # 판정 범위 안인지 : judged_len 이 음수면 전체가 판정 범위, 아니면 키워드 끝이 judged_len 이하일 때만
            in_judged_part = True
            if judged_len >= 0 and end > judged_len:
                in_judged_part = False

            spans.append({"keyword": keyword, "start": start, "end": end, "in_judged_part": in_judged_part})
            search_from = end   # 같은 키워드는 겹치지 않게 끝 다음부터 다시 찾음

    # 2) 시작 위치 순으로 정렬 (같은 시작이면 긴 키워드 먼저 — '영업비밀' 다음 '비밀' 이 아니라 시작이 다르므로 대부분 의미 없음)
    sorted_spans = sorted(spans, key=lambda span: (span["start"], -(span["end"] - span["start"])))
    return sorted_spans


#------------------------------------------------------------------
# [bong][2026-12-17] MD-014 : 예외가 '제한 시간 초과'로 생긴 것인지 확인한다.
# => run_cso_logits 는 요청 실패를 모두 RuntimeError 로 감싸 올리므로 원인 사슬(__cause__)을 따라가며 본다.
#    urllib 은 연결 단계 시간 초과를 URLError(reason=TimeoutError), 읽기 단계 시간 초과를 TimeoutError 로 올린다.
# -in : error:BaseException = 잡은 예외
# -out: is_timeout:bool = True 면 시간 초과
#------------------------------------------------------------------
def is_timeout_error(error:BaseException) -> bool:
    current = error
    depth = 0
    while current is not None and depth < 10:   # 사슬이 꼬여도 무한 반복하지 않게 10단계까지만
        if isinstance(current, TimeoutError):
            return True   # socket.timeout 은 3.10 부터 TimeoutError 의 별칭
        reason = getattr(current, "reason", None)   # URLError.reason
        if isinstance(reason, TimeoutError):
            return True
        current = current.__cause__
        depth = depth + 1
    return False


#######################################################################################################
class LlmClassifier:
    """LLM logits 기반 C/S/O 분류기.

    사용법:
      classifier = LlmClassifier(policy, base_url="http://localhost:8082")
      result = classifier.classify("문서 텍스트")
      # result = {"grade": "secure", "code": "S", "probs": {...}, "confidence": 0.87, ...}
    """

    def __init__(
        self,
        policy:CsoPolicy,
        base_url:str = DEFAULT_BASE_URL,
        model:Optional[str] = None,
        bias:float = DEFAULT_BIAS,
        top_logprobs:int = TOP_LOGPROBS,
        profile = None,   # [bong][2026-12-18] MD-019 BackendProfile (None = 예전 mlx 동작 그대로)
    ):
        # 정책 객체 저장
        self.policy = policy

        # 서버 주소 (끝의 / 제거)
        self.base_url = base_url.rstrip("/")

        #==============================================================
        # [bong][2026-12-18] MD-019 추론 백엔드
        #   => vllm 은 LLM_MODEL 에 --lora-modules 이름을 적어야 한다.
        #      비워 두면 loaded_model() 이 목록 첫 모델(= LoRA 없는 원본)을 골라 조용히 원본으로 판정하므로 시작을 막는다.
        #==============================================================
        self.profile = profile
        self.backend:str = "mlx"
        if profile is not None:
            self.backend = profile.name
        needs_lora_name = profile is not None and profile.model_is_lora_name
        if needs_lora_name and not model:
            raise ValueError(f"{self.backend} 백엔드는 MODELS.LLM_MODEL 에 LoRA 이름(vllm serve --lora-modules 의 이름, 예: mc)을 적어야 합니다")

        # 모델 지정: 없으면 서버에 지금 로드된 모델을 씀
        if model:
            self.model = model
        else:
            self.model = loaded_model(self.base_url)

        # vocab.json 로드 (logit_bias용)
        # [bong][2026-12-18] MD-019 : 프로파일에 VOCAB_PATH 가 있으면 그 파일 (vllm 은 모델 이름이 LoRA 이름이라 HF 캐시에서 못 찾음)
        vocab_path = find_vocab(self.model)
        if profile is not None and profile.vocab_path:
            vocab_path = profile.vocab_path
        self.vocab = Vocab(vocab_path)

        # 기호(A/B/C) 변형 토큰 목록 생성
        # A/B/C는 대소문자 변형을 쓰지 않음 (소문자 'a'는 영어 관사와 겹침)
        self.variants = {
            letter: label_variants(letter, cases=False)
            for letter in GRADE_LETTERS
        }

        # logit_bias 사전 생성
        self.bias = build_bias(self.vocab, self.variants, bias)

        # 요청 파라미터
        self.top_logprobs = top_logprobs
        self._bias_value = bias
        # [bong][2026-12-18] MD-019 : 백엔드 상한으로 미리 잘라 둠 (예: mlx 에 20 을 적으면 11)
        if profile is not None:
            self.top_logprobs = profile.clamp_top_logprobs(top_logprobs)

        # [bong][2026-12-18] MD-019 : 백엔드 시작 점검 (vllm = 모델 이름이 서버 목록에 있는지 + 라벨 토큰 번호 대조)
        #   => 서버가 꺼져 있어도 예외를 올리지 않고 'unchecked' 로 두었다가 첫 판정 요청 때 다시 점검한다.
        self.backend_status:str = BACKEND_CHECK_OK
        self.backend_message:str = ""
        needs_backend_check = profile is not None and profile.check_tokenize
        if needs_backend_check:
            self.backend_status = BACKEND_CHECK_UNCHECKED
            self.check_backend()

    #------------------------------------------------------------------
    # [bong][2026-12-18] MD-019 백엔드 시작 점검 (T007, FR-003)
    #   1) MODEL_IS_LORA_NAME 이면 LLM_MODEL 이 서버 /v1/models 목록에 있는지 (LoRA 가 안 붙었거나 이름이 틀림)
    #   2) 라벨 토큰(A/B/C) 번호를 서버 /tokenize 로 다시 구해 로컬 vocab.json 번호와 대조
    #      => 다르면 막음. 로컬 vocab 이 없으면 서버 번호로 logit_bias 를 새로 만든다.
    # -out: status:str = 'ok' | 'unchecked' | 'blocked'  (self.backend_status 도 같이 바뀜)
    # -out: message:str = 사람이 읽을 설명 (self.backend_message)
    #------------------------------------------------------------------
    def check_backend(self) -> Tuple[str, str]:
        profile = self.profile
        if profile is None or not profile.check_tokenize:
            self.backend_status, self.backend_message = BACKEND_CHECK_OK, ""
            return self.backend_status, self.backend_message

        # 1) 모델(LoRA) 이름이 서버 목록에 있는지
        if profile.model_is_lora_name:
            try:
                server_models = list_server_models(base_url=self.base_url)
            except Exception as e:
                self.backend_status = BACKEND_CHECK_UNCHECKED
                self.backend_message = f"{self.backend} 서버 모델 목록 조회 실패 ({self.base_url}): {e}"
                print(f"[warn]LlmClassifier.check_backend=>{self.backend_message}")
                return self.backend_status, self.backend_message
            if self.model not in server_models:
                self.backend_status = BACKEND_CHECK_BLOCKED
                self.backend_message = (f"LLM_MODEL='{self.model}' 가 {self.backend} 서버 모델 목록 {server_models} 에 없습니다 — "
                                        f"vllm serve --enable-lora --lora-modules {self.model}=<PEFT 폴더> 로 띄웠는지 확인하세요.")
                print(f"[error]LlmClassifier.check_backend=>{self.backend_message}")
                return self.backend_status, self.backend_message

        # 2) 라벨 토큰 번호 대조
        report = check_label_tokens(base_url=self.base_url, model=self.model,
                                    variants=self.variants, local_id_of=self.vocab.id_of)
        token_status = report["status"]
        #-------------------------------------------------------------------
        if token_status == TOKENS_MISMATCH:
            self.backend_status = BACKEND_CHECK_BLOCKED
            self.backend_message = report["message"]
            print("=" * 80)
            print(f"[error]LlmClassifier.check_backend=>{self.backend_message}")
            print("=" * 80)
        #-------------------------------------------------------------------
        elif token_status == TOKENS_UNCHECKED:
            self.backend_status = BACKEND_CHECK_UNCHECKED
            self.backend_message = report["message"]
            print(f"[warn]LlmClassifier.check_backend=>{self.backend_message}")
        #-------------------------------------------------------------------
        elif token_status == TOKENS_OK:
            self.backend_status = BACKEND_CHECK_OK
            self.backend_message = report["message"]
            # 로컬 vocab 이 없어 bias 가 비었으면 서버 번호로 만든다 (모든 라벨 모양에 같은 값)
            if not self.bias and self._bias_value != 0:
                server_bias:Dict[int, float] = {}
                for token_id in report["server_ids"].values():
                    server_bias[int(token_id)] = float(self._bias_value)
                self.bias = server_bias
                self.backend_message = self.backend_message + f" — 로컬 vocab 없음, 서버 번호로 logit_bias {len(server_bias)}개"
            print(f"*LLM 백엔드 점검 통과: {self.backend_message}")
        #-------------------------------------------------------------------
        else:
            # /tokenize 없음 (404) : 대조는 못 하지만 판정은 막지 않음 (로컬 vocab 기준 bias 그대로)
            self.backend_status = BACKEND_CHECK_OK
            self.backend_message = report["message"]
            print(f"[warn]LlmClassifier.check_backend=>{self.backend_message}")

        return self.backend_status, self.backend_message

    def build_messages(self, text:str) -> List[dict]:
        """분류할 텍스트를 채팅 메시지로 조립한다.

        [bong][2026-12-09] 모듈 공통 함수 build_cso_messages() 로 위임 (L3)
        """
        return build_cso_messages(policy=self.policy, text=text)

    def classify(self, text:str, timeout:float=300.0, max_chars:int=0) -> Tuple[dict, int]:
        """텍스트를 C/S/O로 분류한다.

        -in : text = 분류할 문서 텍스트
        -option : timeout = LLM 요청 제한 시간(초) (default=300 — 예전 동작) [bong][2026-12-17] MD-014 추가
        -option : max_chars = 글을 앞에서 이 글자 수까지만 넣음 (0=자르지 않음 — 예전 동작) [bong][2026-12-17] MD-014 추가
        -out: Tuple[dict, int] = (분류 결과 dict, 에러코드)
               에러코드: 0=성공, 5001=서버 요청 실패, 5002=logprob 파싱 실패, 5003=빈 글 ([bong][2026-12-09] 추가)
                        5004=제한 시간 초과 ([bong][2026-12-17] MD-014 추가 — 예전에는 5001 에 섞여 있었음)
                        5005=백엔드 시작 점검 실패 ([bong][2026-12-18] MD-019 — 모델 이름 · 라벨 토큰 번호)

        분류 결과 dict:
          {
            "grade": "critical"|"secure"|"open",
            "code": "C"|"S"|"O",
            "letter": "A"|"B"|"C",
            "confidence": 0.87,
            "probs": {"critical": 0.04, "secure": 0.87, "open": 0.09},
            "first_token": "B",
            "elapsed_ms": 266.6,
            "usage": {...},
            "missing": [],  # top-N 에 없어서 상한값으로 계산된 등급 목록
          }
        """
        # [bong][2026-12-09] 빈 글은 assert 대신 에러코드 5003 반환
        #   => assert 는 서버 요청 하나를 HTTP 500 으로 죽이므로, 호출자가 오류 응답을 만들 수 있게 에러코드로 돌려준다.
        if not text or not text.strip():
            print(f"[error]LlmClassifier.classify=>분류할 글이 비어 있습니다")
            return {}, 5003

        #==============================================================
        # [bong][2026-12-18] MD-019 백엔드 시작 점검 : 아직 못 했으면 다시, 실패(blocked)면 판정하지 않음 (5005)
        #   => mlx(프로파일 없음 포함)는 늘 'ok' 라 예전과 같다.
        #==============================================================
        #   => getattr 기본값 : __init__ 을 거치지 않고 만든 분류기(시험의 가짜 등)는 예전처럼 점검 없이 판정
        backend_status = getattr(self, "backend_status", BACKEND_CHECK_OK)
        if backend_status == BACKEND_CHECK_UNCHECKED:
            self.check_backend()
        if getattr(self, "backend_status", BACKEND_CHECK_OK) == BACKEND_CHECK_BLOCKED:
            print(f"[error]LlmClassifier.classify=>백엔드 점검 실패로 판정하지 않음: {self.backend_message}")
            return {}, ERROR_BACKEND_CHECK

        # [bong][2026-12-09] 공통 함수 run_cso_logits() 로 교체 (L3) — 에러코드 구분은 그대로 유지
        try:
            classify_result = run_cso_logits(
                policy=self.policy, text=text,
                base_url=self.base_url, model=self.model, variants=self.variants,
                logit_bias=self.bias, top_logprobs=self.top_logprobs,
                max_chars=max_chars, timeout=timeout,   # [bong][2026-12-17] MD-014 : 기본값이면 예전과 같음
                profile=getattr(self, "profile", None),  # [bong][2026-12-18] MD-019 : None 이면 예전 본문
            )
        except RuntimeError as e:
            # [bong][2026-12-17] MD-014 : 시간 초과는 따로 5004 로 (텍스트 판정 API 가 MODEL_TIMEOUT 으로 구분)
            if is_timeout_error(e):
                print(f"[error]LlmClassifier.classify=>제한 시간 초과 ({timeout}초)")
                return {}, ERROR_TIMEOUT
            print(f"[error]LlmClassifier.classify=>서버 요청 실패: {e}")
            return {}, 5001
        except Exception as e:
            print(f"[error]LlmClassifier.classify=>{e}")
            return {}, 5002

        return classify_result, 0

    def classify_with_rationale(self, text:str, timeout:float=300.0, max_chars:int=0) -> Tuple[dict, int]:
        """텍스트를 분류하고 근거도 생성한다.

        logits 분류만으로는 상세 근거를 알 수 없으므로,
        분류 결과에 확률 기반으로 등급별 근거 조문 호수를 매핑한다.

        -option : timeout · max_chars = classify() 와 같음 (기본값이면 예전 동작) [bong][2026-12-17] MD-014 추가
        -out: Tuple[dict, int] = (분류 결과 + 근거 dict, 에러코드)
        """
        # 기본 분류 실행
        result, error = self.classify(text, timeout=timeout, max_chars=max_chars)   # [bong][2026-12-17] MD-014 : 인자 전달
        if error != 0:
            return {}, error

        # 근거 생성: 확률이 가장 높은 등급의 조문 호수 추출
        grade = result["grade"]
        probs = result["probs"]

        # 등급별 확률이 높은 순으로 정렬
        sorted_grades = sorted(probs.items(), key=lambda x: -x[1])

        # 주 근거: 확률 1위 등급
        primary_grade = sorted_grades[0][0]
        primary_confidence = sorted_grades[0][1]

        #==============================================================
        # [bong][2026-12-09] 조문 호수 고정값(critical=3호, secure=6호) 제거
        #   => 실제로 몇 호인지 판정하지 않으면서 '3호' '6호' 로 적어 근거를 지어냈다.
        #   => 확인된 정보인 호수 '범위'(1~4 / 5~8 / O)만 적고, 세부 호수는 판정하지 않았음을 밝힌다.
        #==============================================================
        policy_item, primary_reason = build_policy_reason(grade=primary_grade)
        profile_policy = active_profile(self.policy)   # [bong][2026-12-24] MD-028 : 정책 프로파일이면 그 문장
        if profile_policy is not None:
            policy_item, primary_reason = profile_policy.reason_of(grade=primary_grade)

        # 근거 텍스트 생성
        rationale = {
            "primary_reason": primary_reason,
            "detail": self._generate_rationale_detail(primary_grade, probs),
            "policy_item": policy_item,
            "keywords": self._extract_keywords(self._judged_part(text=text, max_chars=max_chars)),   # [bong][2026-12-17] MD-014 : 판정한 부분에서만
        }

        # 결과에 근거 추가
        result["rationale"] = rationale
        return result, 0

    def _generate_rationale_detail(self, grade:str, probs:dict) -> str:
        """등급과 확률 분포로 근거 상세 텍스트를 생성한다.

        [bong][2026-12-09] 공통 함수 build_grade_detail() 로 위임 (L3)
        """
        profile_policy = active_profile(self.policy)   # [bong][2026-12-24] MD-028
        if profile_policy is not None:
            return profile_policy.detail_of(grade=grade, probs=probs)
        return build_grade_detail(grade=grade, probs=probs)

    def _extract_keywords(self, text:str) -> List[str]:
        """텍스트에서 핵심 키워드를 추출한다.

        Phase 1에서는 간단한 키워드 매칭만 사용.
        Phase 6에서 파인튜닝으로 개선 예정.
        """
        # 기본 키워드 목록 (cso_policy.yaml의 조문 내용에서 추출)
        # [bong][2026-12-17] MD-014 : 모듈 상수 KEYWORD_LIST 로 옮김 (목록 · 순서 그대로)
        keyword_list = KEYWORD_LIST
        profile_policy = active_profile(self.policy)   # [bong][2026-12-24] MD-028 : 정책 프로파일의 근거 낱말
        if profile_policy is not None:
            keyword_list = profile_policy.keywords

        found = []
        text_lower = text.lower()
        for kw in keyword_list:
            if kw in text_lower:
                found.append(kw)

        # 최대 10개만 반환
        return found[:10]

    #------------------------------------------------------------------
    # [bong][2026-12-17] MD-014 : LLM 에 실제로 넣은 부분(앞 max_chars 글자)을 돌려준다.
    # => 키워드도 판정한 부분에서만 뽑아야 '근거'가 맞는다. max_chars=0 이면 전체 (예전 동작)
    # -in : text:str = 분류할 글, max_chars:int = 1500
    # -out: judged_text:str = 앞부분 (또는 전체)
    #------------------------------------------------------------------
    def _judged_part(self, text:str, max_chars:int) -> str:
        if max_chars > 0:
            return text[:max_chars]
        return text
