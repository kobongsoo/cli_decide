#----------------------------------------------------------------------
# logits 기반 분류 공통 모듈 (moai_decide)
# - 설치 : pip install requests  (표준 라이브러리 urllib만 쓰면 설치 불필요)
# - 실행 : from src.classifier.logits import *  (다른 모듈에서 가져다 씀)
# - 출처 : /project/Decide/decide_common.py 를 moai_decide용으로 이식
#         원본 상세 설명: /project/Decide/doc/how-it-works.md
#----------------------------------------------------------------------
# 이식한 핵심 함수 목록:
#   _post()          — JSON POST 요청 (표준 라이브러리 urllib)
#   loaded_model()   — 서버에 로드된 모델 id 조회
#   FirstToken       — 첫 토큰 결과 담는 클래스
#   first_token()    — 첫 토큰 logprobs 요청 (핵심)
#   find_vocab()     — HF 캐시에서 vocab.json 경로 찾기
#   Vocab            — 토큰 문자열 → 번호 사전
#   label_variants() — 라벨 변형 토큰 목록 생성
#   build_bias()     — logit_bias 사전 생성
#   _logsumexp()     — logprob 합침 (overflow 방지)
#   Scores           — 라벨별 최종 판별 결과
#   score()          — top-N(기본 11) 후보 → 라벨 확률 변환 (핵심)  [bong][2026-12-09] 20 → 실제 11 로 주석 수정 (L4)
#----------------------------------------------------------------------

import glob
import json
import math
import os
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Sequence, Tuple
from src.policy.policy_version import note_model_call   # [bong][2026-12-16] MD-006 모델 호출 기록

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 서버 주소 기본값. 환경변수 DECIDE_BASE_URL로 바꿀 수 있다.
#   예) DECIDE_BASE_URL=http://192.168.0.10:8082 python3 ...
DEFAULT_BASE_URL:str = os.environ.get("DECIDE_BASE_URL", "http://localhost:8082")

# 라벨 토큰의 점수(logit)에 더할 값.
# 10 정도면 라벨들이 거의 항상 상위 후보(top-N) 안에 든다.
# 모든 라벨에 "똑같이" 더하므로 라벨끼리의 비율(=최종 확률)에는 영향이 없다.
DEFAULT_BIAS:float = 10.0

# 서버에 요청할 후보 개수.
# mlx-lm 서버는 top_logprobs를 11 이하로만 허용한다. (OpenAI 호환이지만 제한 있음)
# 11개면 A/B/C 라벨 3개 + 변형 토큰 enough coverage 확보 가능.
TOP_LOGPROBS:int = 11


#----------------------------------------------------------------------
# 1. 서버 통신
#----------------------------------------------------------------------

#------------------------------------------------------------------
# JSON을 POST로 보내고 JSON 응답을 dict로 돌려준다.
# -in : url = 'http://localhost:8082/v1/chat/completions'
# -in : body = {"model":"...", "messages":[...], ...}
# -in : timeout = 300.0
# -out: dict = JSON 응답을 파싱한 dict
# -에러: 서버가 4xx/5xx 오류 주면 RuntimeError 발생
#----------------------------------------------------------------------
def _post(url:str, body:dict, timeout:float) -> dict:
    """JSON을 POST로 보내고 JSON 응답을 dict로 돌려준다."""
    # 요청 본문: dict → JSON 문자열 → utf-8 바이트
    request_body:bytes = json.dumps(body).encode("utf-8")
    note_model_call(url, body.get("model"))   # [bong][2026-12-16] MD-006 : 이 요청이 부른 모델 기록 (결과의 models)

    # HTTP 요청 객체 생성: URL + 본문 + Content-Type 헤더
    req = urllib.request.Request(
        url,
        request_body,
        {"content-type": "application/json"},  # JSON 본문임을 서버에 알림
    )

    # 서버에 요청 보내고 응답 받기
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)  # 응답 본문을 JSON으로 파싱
    except urllib.error.HTTPError as e:
        # 서버 오류(4xx/5xx) 발생 시: 오류 코드 + 응답 본문 앞부분을 RuntimeError로 변환
        error_body:str = e.read().decode("utf-8", "replace")[:500]  # 앞 500자만
        raise RuntimeError(f"서버 오류 {e.code}: {error_body}")


#------------------------------------------------------------------
# 서버에 현재 메모리에 올라가 있는(loaded=true) 모델 id를 돌려준다.
# -in : base_url = 'http://localhost:8082'
# -out: str = 로드된 모델 id (예: "mlx-community/Qwen3.5-4B-MLX-4bit")
# -에러: 서버에 모델이 없으면 RuntimeError
#----------------------------------------------------------------------
def loaded_model(base_url:str) -> str:
    """서버에 현재 로드된 모델 id를 돌려준다."""
    # /v1/models 엔드포인트로 모델 목록 요청
    with urllib.request.urlopen(base_url + "/v1/models", timeout=10) as resp:
        models:list = json.load(resp)["data"]  # 응답에서 data 리스트 추출

    # loaded=true인 모델을 찾는다. 없으면 목록의 첫 번째 모델을 쓴다.
    for m in models:
        if m.get("loaded"):
            return m["id"]

    # 모델이 하나도 없으면 에러
    if not models:
        raise RuntimeError("서버에 모델이 없습니다")

    # loaded 표시가 없으면 첫 번째 모델 반환
    return models[0]["id"]


#######################################################################################################
class FirstToken:
    """요청 1번의 결과: '답의 첫 토큰' 자리의 후보들과 걸린 시간.

    속성:
      token   : 서버가 실제로 고른 첫 토큰 (참고용)
      top     : [(토큰 문자열, logprob), ...] 확률이 높은 순서로 최대 20개
      elapsed : 요청 왕복 시간(초)
      usage   : 서버가 알려준 토큰 사용량 (prompt_tokens, cached_tokens 등)
    """

    def __init__(self, token:str, top:List[Tuple[str, float]], elapsed:float, usage:dict):
        self.token = token
        self.top = top
        self.elapsed = elapsed
        self.usage = usage
#######################################################################################################


#------------------------------------------------------------------
# 메시지를 보내고, 답의 '첫 토큰' 자리의 후보별 확률을 받아 온다.
# 이 함수가 이 프로젝트의 핵심 요청이다.
# -in : base_url = 'http://localhost:8082'
# -in : model = 'mlx-community/Qwen3.5-4B-MLX-4bit'
# -in : messages = [{"role":"system","content":"..."}, {"role":"user","content":"..."}]
# -option : logit_bias = None (Dict[int,float]이면 라벨 토큰에 보정 점수 추가)
# -option : timeout = 300.0
# -option : profile = [bong][2026-12-18] MD-019 BackendProfile (None 이면 예전 본문 그대로, default=None)
# -out: FirstToken = 첫 토큰 결과 (token, top, elapsed, usage)
# -에러: 응답에 logprobs가 없으면 RuntimeError
#----------------------------------------------------------------------
def first_token(
    base_url:str,
    model:str,
    messages:List[dict],
    logit_bias:Optional[Dict[int, float]] = None,
    timeout:float = 300.0,
    top_logprobs:int = TOP_LOGPROBS,   # [bong][2026-12-09] settings 의 CLASSIFIER.TOP_LOGPROBS 를 받을 수 있게 추가
    profile = None,                    # [bong][2026-12-18] MD-019 : BackendProfile (None 이면 예전 본문 그대로)
) -> FirstToken:
    """메시지를 보내고, 답의 '첫 토큰' 자리의 후보별 확률을 받아 온다.

    요청 옵션 설명:
      max_tokens=1     → 토큰을 딱 1개만 생성. 답을 문장으로 쓰게 하지 않으므로 빠름.
      temperature=0    → 무작위성 없음. 같은 입력이면 같은 결과.
      enable_thinking=False → thinking 모드 껐다. 이걸 빼면 첫 토큰이 "<think>"가 되어
                               확률을 읽을 수 없게 된다.
      logprobs=True    → 첫 토큰 자리에서 확률이 높은 후보 N개와 각각의 logprob를 요청.
      top_logprobs=11  → mlx-lm 서버 최대값 (OpenAI API 는 20). [bong][2026-12-09] 주석 20 → 11 (L4)
      stream=False     → 한 번에 응답 받음 (토큰 1개라 스트리밍할 필요 없음).
    """
    # 요청 본문 조립
    body:dict = {
        "model": model,
        "messages": messages,
        "max_tokens": 1,           # 토큰을 딱 1개만 생성
        "temperature": 0,          # 무작위성 제거
        "chat_template_kwargs": {"enable_thinking": False},  # mlx-lm은 chat_template_kwargs로만 인식
        "logprobs": True,          # logprob 요청
        "top_logprobs": top_logprobs,  # 후보 토큰 수 (mlx-lm 최대 11)
        "stream": False,           # 스트리밍 안 함
    }

    # logit_bias가 있으면 본문에 추가
    # JSON 키는 문자열이어야 해서 str()로 변환한다.
    if logit_bias:
        body["logit_bias"] = {str(k): v for k, v in logit_bias.items()}

    #==============================================================
    # [bong][2026-12-18] MD-019 백엔드별 본문 조정 (top_logprobs 상한 · chat_template_kwargs)
    #   => profile 이 None 이면 아무것도 바꾸지 않는다 (예전 동작, 시험이 바이트까지 확인)
    #==============================================================
    if profile is not None:
        body = profile.apply(body)

    # 응답시간 측정 시작: 요청 직전 시점 기록
    t0:float = time.perf_counter()

    # 서버에 요청 보내기
    data:dict = _post(base_url + "/v1/chat/completions", body, timeout)

    # 응답시간 측정 끝
    elapsed:float = time.perf_counter() - t0

    # 응답 구조 파싱:
    # choices[0].logprobs.content[0] 이 '첫 번째 생성 토큰' 정보다.
    #   예) {"token": "no", "logprob": 0.0, "top_logprobs": [{"token": "no", "logprob": 0.0}, ...]}
    choice:dict = data["choices"][0]
    content:list = (choice.get("logprobs") or {}).get("content") or []

    # logprobs가 없으면 에러
    if not content:
        raise RuntimeError(f"응답에 logprobs가 없습니다: {choice!r}")

    # 첫 번째 토큰 정보 추출
    first:dict = content[0]

    # top_logprobs 리스트에서 (토큰, logprob) 쌍을 뽑아냄
    top:List[Tuple[str, float]] = [
        (t["token"], float(t["logprob"]))
        for t in first.get("top_logprobs", [])
    ]

    # FirstToken 객체 만들어서 반환
    return FirstToken(first["token"], top, elapsed, data.get("usage") or {})


#----------------------------------------------------------------------
# 2. 토큰 번호 찾기 (logit_bias 용)
#----------------------------------------------------------------------
# logit_bias는 "토큰 문자열"이 아니라 "토큰 번호"로 지정해야 한다.
# 예) "yes" → 9405,  " yes"(앞 공백) → 9542,  "no" → 2083
# 토큰 번호는 모델 폴더의 vocab.json (토큰 문자열 → 번호 사전)에서 찾는다.

#------------------------------------------------------------------
# HF 캐시에서 모델의 vocab.json 경로를 찾는다.
# -in : model = 'mlx-community/Qwen3.5-4B-MLX-4bit' 또는 로컬 폴더 경로
# -out: Optional[str] = vocab.json 경로. 없으면 None.
#----------------------------------------------------------------------
def find_vocab(model:str) -> Optional[str]:
    """HF 캐시에서 모델의 vocab.json 경로를 찾는다."""
    # 모델이 로컬 폴더 경로이면 그 폴더에서 바로 찾기
    if os.path.isdir(model):
        p:str = os.path.join(model, "vocab.json")
        return p if os.path.exists(p) else None

    # HF 허브 캐시 경로 구성
    hub:str = os.environ.get("HF_HUB_CACHE") or os.path.join(
        os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface")),
        "hub",
    )
    # "mlx-community/Qwen3.5-4B-MLX-4bit" → "models--mlx-community--Qwen3.5-4B-MLX-4bit"
    # glob 패턴: hub/models--{조직}--{이름}/snapshots/*/vocab.json
    pattern:str = os.path.join(
        hub,
        "models--" + model.replace("/", "--"),
        "snapshots", "*", "vocab.json",
    )
    hits:list = sorted(glob.glob(pattern))  # 일치하는 파일 목록 (정렬됨)
    return hits[-1] if hits else None  # 마지막(최신) 것 반환


#######################################################################################################
class Vocab:
    """vocab.json에서 '토큰 문자열 → 토큰 번호'를 찾아주는 작은 사전.

    Qwen은 byte-level BPE 토크나이저를 쓴다. 이 방식에서는 vocab.json 안에
    "앞에 공백이 붙은 토큰"이 공백 대신 'Ġ' 글자로 적혀 있다.
       " yes"  →  vocab.json에는 "Ġyes"로 저장
    그래서 앞 공백을 'Ġ'로 바꿔서 찾는다.
    """

    def __init__(self, path:Optional[str]):
        self.table:dict = {}
        if path:
            # vocab.json 파일을 열어 토큰→번호 사전 로드
            with open(path, encoding="utf-8") as f:
                self.table = json.load(f)

    def id_of(self, token:str) -> Optional[int]:
        """토큰 문자열의 번호. 사전에 없거나 한글 등 비ASCII면 None."""
        if not token.isascii():
            # 한글은 byte-level 표기로 바뀌어 저장돼서 단순 조회가 안 된다.
            # 라벨을 yes/no, A/B/C 같은 영어로 쓰는 이유 중 하나이기도 하다.
            return None

        # 앞 공백이 있는 토큰은 'Ġ'로 대체해서 찾음
        # 예) " yes" → "Ġyes"
        key:str = "Ġ" + token[1:] if token.startswith(" ") else token
        return self.table.get(key)
#######################################################################################################


#------------------------------------------------------------------
# 라벨 하나가 토큰으로 나올 수 있는 모양(변형)들을 만든다.
# -in : word = 'yes' 또는 'A'
# -option : cases = True (False면 대소문자 변형 안 만듦. A/B/C 기호용)
# -out: List[str] = 변형 토큰 목록
# -예) label_variants("yes") → ["yes", " yes", "Yes", " Yes", "YES", " YES"]
# -예) label_variants("A", cases=False) → ["A", " A"]
#----------------------------------------------------------------------
def label_variants(word:str, cases:bool = True) -> List[str]:
    """라벨 하나가 토큰으로 나올 수 있는 모양(변형)들을 만든다."""
    forms:list = [word]  # 기본 형태

    if cases:
        # 대소문자 변형 추가: 소문자, 첫글자 대문자, 전부 대문자
        forms += [word.lower(), word.capitalize(), word.upper()]

    out:list = []
    for f in forms:
        # 공백 없는 버전과 앞 공백 붙인 버전 둘 다 추가
        # 예) "yes" → ["yes", " yes"], "Yes" → ["Yes", " Yes"]
        for v in (f, " " + f):
            if v not in out:  # 중복 제거 (word가 이미 소문자면 lower()와 같음)
                out.append(v)
    return out


#------------------------------------------------------------------
# 모든 라벨 변형 토큰에 같은 점수(bias)를 더하는 logit_bias 사전을 만든다.
# -in : vocab = Vocab 인스턴스
# -in : variants = {"A": ["A", " A"], "B": ["B", " B"], "C": ["C", " C"]}
# -in : bias = 10.0
# -out: Dict[int, float] = {토큰번호: 보정값} 예) {32: 10.0, 357: 10.0, ...}
#----------------------------------------------------------------------
def build_bias(vocab:Vocab, variants:Dict[str, List[str]], bias:float) -> Dict[int, float]:
    """모든 라벨 변형 토큰에 같은 점수(bias)를 더하는 logit_bias 사전을 만든다."""
    if bias == 0:
        return {}  # bias가 0이면 보정 안 함

    ids:Dict[int, float] = {}
    # 각 라벨의 모든 변형 토큰에 대해
    for forms in variants.values():
        for f in forms:
            i:Optional[int] = vocab.id_of(f)
            if i is not None:  # vocab에 없는 모양은 건너뜀
                ids[i] = bias  # 같은 bias 값을 모든 라벨 토큰에 부여
    return ids


#----------------------------------------------------------------------
# 3. 확률 계산 (이 방식의 핵심 계산)
#----------------------------------------------------------------------

#------------------------------------------------------------------
# log(e^x1 + e^x2 + ...)를 안전하게 계산한다.
# -in : xs = [logprob1, logprob2, ...]
# -out: float = 합산된 logprob
#----------------------------------------------------------------------
def _logsumexp(xs:Sequence[float]) -> float:
    """log(e^x1 + e^x2 + ...)를 안전하게 계산한다.

    logprob 여러 개를 '확률끼리 더한 값'의 logprob로 합칠 때 쓴다.
    가장 큰 값 m을 먼저 빼고 계산하는 건 e^큰수 가 넘치는(overflow) 것을 막는 표준 기법.
    """
    m:float = max(xs)  # 가장 큰 값
    # e^(x-m)을 더한 뒤 m을 다시 더함: log(Σ e^(x_i - m)) + m
    return m + math.log(sum(math.exp(x - m) for x in xs))


#######################################################################################################
class Scores:
    """라벨별 최종 판별 결과.

    속성:
      probs    : 라벨끼리 다시 정규화한 확률 (합 = 1)
      logprobs : 라벨별 원래 logprob (변형 토큰들을 합친 값, 정규화 전)
      missing  : top-N 에 없어서 'N등 값'으로 대신 채운 라벨 목록
      coverage : 첫 토큰 전체 확률 중 라벨들이 차지한 비율
    """

    def __init__(self, probs:Dict[str, float], logprobs:Dict[str, float],
                 missing:List[str], coverage:float):
        self.probs = probs
        self.logprobs = logprobs
        self.missing = missing
        self.coverage = coverage

    def best(self) -> str:
        """확률이 가장 높은 라벨."""
        return max(self.probs, key=self.probs.get)
#######################################################################################################


#------------------------------------------------------------------
# 서버가 준 top-N 후보표를 라벨별 확률로 바꾼다.
# -in : top = [(토큰, logprob), ...] 확률 높은 순 최대 20개
# -in : variants = {"A": ["A", " A"], "B": ["B", " B"], "C": ["C", " C"]}
# -out: Scores = 라벨별 확률 (probs, logprobs, missing, coverage)
#
# 계산 과정:
#   ① 라벨 토큰만 골라 합치기 (라벨이 아닌 토큰은 버림)
#   ② 라벨끼리 다시 합이 1이 되도록 나누기 (정규화)
#----------------------------------------------------------------------
def score(top:List[Tuple[str, float]], variants:Dict[str, List[str]]) -> Scores:
    """서버가 준 top-N 후보표를 라벨별 확률로 바꾼다."""
    # ① 토큰 문자열 → logprob 조회표 만들기
    lookup:Dict[str, float] = {}
    for tok, lp in top:
        lookup.setdefault(tok, lp)  # 같은 문자열이 두 번 나오면 첫 값(더 높은 값)을 씀

    # top-N 중 가장 낮은 값 = N등 값. 라벨이 아예 없을 때 상한값으로 씀.
    floor:float = min(lp for _, lp in top) if top else -100.0

    # ② 라벨별로 변형 토큰들의 확률을 합친다 (logprob끼리는 logsumexp로 합침)
    raw:Dict[str, float] = {}    # 라벨별 합산 logprob
    missing:list = []            # top-N 에 없어서 floor로 대체한 라벨 목록

    for label, forms in variants.items():
        # 이 라벨의 변형 토큰 중 top-N 에 있는 것들의 logprob를 뽑음
        hits:list = [lookup[f] for f in forms if f in lookup]
        if hits:
            # logsumexp로 합침: log(e^lp1 + e^lp2 + ...)
            raw[label] = _logsumexp(hits)
        else:
            # top-N 에 없으면 N등 값을 상한값으로 사용
            raw[label] = floor
            missing.append(label)

    # ③ 라벨끼리 정규화: 각 라벨 확률 ÷ 라벨 확률 합계
    # log 공간에서는 "빼기"가 "나누기"다: e^(raw - total) = e^raw / e^total
    total:float = _logsumexp(list(raw.values()))  # 라벨 확률 합계의 logprob
    probs:Dict[str, float] = {k: math.exp(v - total) for k, v in raw.items()}

    # e^total = 라벨들이 차지한 확률 합계. 반올림 때문에 1을 살짝 넘을 수 있어서 1로 자른다.
    coverage:float = min(1.0, math.exp(total))

    return Scores(probs, raw, missing, coverage)


#----------------------------------------------------------------------
# 4. 응답속도 측정 / 출력 도우미
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 응답시간 목록(초)을 사람이 읽기 좋은 한 줄 통계로 만든다.
# -in : seconds = [0.266, 0.312, 0.289, ...]
# -out: str = "응답시간 n=100  평균 266.6 ms  중앙값 260.1 ms  ..."
#----------------------------------------------------------------------
def timing_summary(seconds:List[float]) -> str:
    """응답시간 목록을 한 줄 통계로 만든다."""
    import statistics

    ms:List[float] = sorted(s * 1000 for s in seconds)  # 초 → 밀리초, 작은 순 정렬
    n:int = len(ms)
    if n == 1:
        return f"응답시간 {ms[0]:.1f} ms"

    # p95: 정렬된 목록에서 95% 위치의 값 (올림해서 위치를 잡는 nearest-rank 방식)
    p95:float = ms[min(n - 1, int(math.ceil(0.95 * n)) - 1)]

    return (
        f"응답시간 n={n}  평균 {statistics.mean(ms):.1f} ms  "
        f"중앙값 {statistics.median(ms):.1f} ms  최소 {ms[0]:.1f} ms  "
        f"p95 {p95:.1f} ms  최대 {ms[-1]:.1f} ms  "
        f"({n / (sum(ms) / 1000):.2f} 건/초)"
    )


#------------------------------------------------------------------
# 확률 p(0~1)를 글자 막대로 그린다.
# -in : p = 0.5, width = 30
# -out: str = "██████████████···············"
#----------------------------------------------------------------------
def bar(p:float, width:int = 30) -> str:
    """확률 p를 글자 막대로 그린다."""
    n:int = int(round(p * width))  # 채워질 글자 수
    return "█" * n + "·" * (width - n)