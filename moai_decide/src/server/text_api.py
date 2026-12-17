#----------------------------------------------------------------------
# moai_decide 짧은 텍스트 실시간 등급 판정 도우미 (MD-014) — 정규화 · 캐시 키 · LRU 캐시 · 동시 처리 한도 · 지표
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.server.text_api import normalize_text, cache_key, TextResultCache, TextGate, TextApiMetrics
# - 출처 : specs/MD-014-text-classify-api (spec.md · plan.md R4~R7)
# - 설정 : config/settings.yaml 의 TEXT_API 섹션 (없으면 DEFAULT_TEXT_API_SETTINGS)
#----------------------------------------------------------------------
# 원칙 (FR-007) :
#   - 캐시에는 원문을 두지 않는다. 키 = sha256 해시, 값 = 판정 결과(등급 · 확률 · 근거 요약 · 키워드)만.
#   - 키워드 위치(span)는 캐시하지 않는다 → 요청마다 원문으로 다시 계산 (span 으로 원문 일부를 되살릴 수 없게)
#   - 지표에는 숫자(건수 · 지연)만 남긴다.
#----------------------------------------------------------------------
# 호출 예시
# from src.server.text_api import normalize_text, cache_key, TextResultCache
# normalized = normalize_text('  국방 작전계획\x07 대외비  ')        # => '국방 작전계획  대외비'
# key = cache_key(normalized_text=normalized, policy_version='sha256:…', model='qwen', lora='cso@ab12', judge_max_chars=1500)
# cache = TextResultCache(max_entries=4096, ttl_sec=3600)
# cache.put(key, {'code': 'C', ...}); cache.get(key)               # => {'code': 'C', ...} (복사본)
#----------------------------------------------------------------------

import collections
import hashlib
import math
import threading
import time
import unicodedata
from typing import Optional

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# TEXT_API 기본값 (settings.yaml 에 섹션이 없거나 키가 빠졌을 때)
DEFAULT_TEXT_API_SETTINGS = {
    "ENABLED": True,            # false 면 POST /classify/text · GET /classify/text/stats 가 404
    "MIN_CHARS": 1,             # 정규화 후 최소 글자 수 (문서 경로의 MIN_DOC_CHARS 20 과 별개, "네" 같은 한 글자도 판정)
    "MAX_INPUT_CHARS": 20000,   # 이보다 길면 TEXT_TOO_LONG (모델 호출 없음)
    "JUDGE_MAX_CHARS": 0,       # LLM 에 넣는 최대 글자 (0 이면 LIMITS.MAX_DOC_CHARS — 문서 경로와 같은 값)
    "TIMEOUT_SEC": 3,           # LLM 요청 제한 시간(초) — 문서 경로 300초를 쓰지 않음
    "MAX_CONCURRENCY": 2,       # 동시에 LLM 을 부르는 텍스트 요청 수
    "QUEUE_WAIT_MS": 1500,      # 자리를 기다리는 최대 시간(밀리초), 넘으면 BUSY(503) — 2026-12-17 부하 시험으로 정함 (800 이면 동시 4건 BUSY 3.5%)
    "RETRY_AFTER_SEC": 1,       # BUSY 응답의 Retry-After 헤더 값(초)
    "CACHE_SIZE": 4096,         # 캐시 최대 항목 수 (0 이면 캐시 끔)
    "CACHE_TTL_SEC": 3600,      # 캐시 항목 유효 시간(초)
    "INCLUDE_SPANS": True,      # false 면 요청이 include_spans=true 여도 span 을 돌려주지 않음
    "APPLY_TRIAGE_HINT": True,  # true 면 review_status · review_reason 신호를 붙임 (검토 목록 등록 안 함)
    "SAVE_RESULTS": False,      # true 면 원문 없이 해시 키로 classify_results 에 저장
    "METRICS_WINDOW": 1000,     # 지연 분위수 계산에 쓰는 최근 표본 수
}

# 결과 저장 때 source_type 값 (문서 · 이미지 등과 구분)
SOURCE_TYPE_TEXT = "text"

# 정규화 때 공백으로 바꾸지 않고 그대로 두는 제어 문자 (탭 · 줄바꿈 · 캐리지 리턴)
KEEP_CONTROL_CHARS = ("\t", "\n", "\r")


#------------------------------------------------------------------
# settings.yaml 의 TEXT_API 섹션에 기본값을 채워 돌려준다.
# -in : settings:dict = settings.yaml 전체 (TEXT_API 가 없거나 None 이어도 됨)
# -out: text_settings:dict = 기본값 + 설정값 (JUDGE_MAX_CHARS 가 0 이면 LIMITS.MAX_DOC_CHARS 로 채움)
#------------------------------------------------------------------
def merge_text_api_settings(settings:Optional[dict]) -> dict:
    if settings is None:
        settings = {}

    # 1) 기본값 복사 후 설정값으로 덮어쓰기
    text_settings = dict(DEFAULT_TEXT_API_SETTINGS)
    section = settings.get("TEXT_API") or {}
    for key, value in section.items():
        text_settings[key] = value

    # 2) 판정 글자 수 상한 : 비었거나 0 이면 문서 경로와 같은 LIMITS.MAX_DOC_CHARS (기본 1500)
    judge_max_chars = int(text_settings.get("JUDGE_MAX_CHARS") or 0)
    if judge_max_chars <= 0:
        limits = settings.get("LIMITS") or {}
        judge_max_chars = int(limits.get("MAX_DOC_CHARS", 1500))
    text_settings["JUDGE_MAX_CHARS"] = judge_max_chars
    return text_settings


#------------------------------------------------------------------
# 판정에 넣을 글로 정규화한다. (plan R6)
# => NFC 정규화 → 탭 · 줄바꿈 외 제어 문자는 공백으로 → 앞뒤 공백 제거
# => NUL 은 여기서도 공백이 되지만, 그 전에 validate_text_input 이 TEXT_INVALID 로 거부한다.
# => 연속 공백은 접지 않는다 (문서 경로 .strip() 과 같은 글이 LLM 에 들어가게 — SC-005)
# -in : text:str = '  국방 작전계획\x07 대외비  '
# -out: normalized:str = '국방 작전계획  대외비'
#------------------------------------------------------------------
def normalize_text(text:str) -> str:
    if not text:
        return ""

    # 1) NFC : 한글 자모가 풀어 쓰인 글(NFD)을 완성형으로 합침 — 키워드 · 캐시 키가 같아지게
    nfc_text = unicodedata.normalize("NFC", text)

    # 2) 제어 문자(Cc) → 공백 (탭 · 줄바꿈 · CR 은 그대로)
    cleaned_chars:list = []
    for char in nfc_text:
        is_control = unicodedata.category(char) == "Cc"
        if is_control and char not in KEEP_CONTROL_CHARS:
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(char)
    cleaned_text = "".join(cleaned_chars)

    # 3) 앞뒤 공백 제거
    return cleaned_text.strip()


#------------------------------------------------------------------
# 캐시 키용으로 연속 공백(줄바꿈 포함)을 하나로 접는다. (판정 입력은 접지 않음 — plan R6)
# -in : normalized_text:str = '국방  작전계획\n\n대외비'
# -out: collapsed:str = '국방 작전계획 대외비'
#------------------------------------------------------------------
def collapse_whitespace(normalized_text:str) -> str:
    words = normalized_text.split()   # 인자 없는 split 은 모든 공백 덩어리로 나눔
    return " ".join(words)


#------------------------------------------------------------------
# 캐시 키를 만든다. => 정규화 글 ‖ 정책 묶음 지문 ‖ LLM 모델 ‖ LoRA 라벨 ‖ 판정 글자 수 의 sha256 (plan R4)
# => 정책 · 모델 · 어댑터 · 판정 상한이 바뀌면 키가 달라져 옛 결과를 쓰지 않는다. (US3 시나리오 2)
# -in : normalized_text:str = normalize_text() 결과
# -in : policy_version:str = 'sha256:…' (없으면 '')
# -in : model:str = LLM 모델 id, lora:str = 'cso_lora@ab12…' (없으면 '')
# -in : judge_max_chars:int = 1500
# -out: key:str = 64자리 16진수
#------------------------------------------------------------------
def cache_key(normalized_text:str, policy_version:str, model:str, lora:str, judge_max_chars:int) -> str:
    assert normalized_text, f'normalized_text is empty'

    # 구분자 '\x1f'(단위 구분 문자)는 정규화 때 공백으로 바뀌므로 글 안에 남지 않음 → 경계가 섞이지 않음
    parts = [
        collapse_whitespace(normalized_text),
        str(policy_version or ""),
        str(model or ""),
        str(lora or ""),
        str(int(judge_max_chars)),
    ]
    joined = "\x1f".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


#------------------------------------------------------------------
# 글의 sha256 (결과 저장 input_path · 로그용). 원문 대신 이 값만 남긴다.
# -in : normalized_text:str = '국방 작전계획 대외비'
# -out: hex:str = 64자리 16진수
#------------------------------------------------------------------
def text_sha256(normalized_text:str) -> str:
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


#------------------------------------------------------------------
# 정규화 글의 앞 judged_chars 글자가 '요청 원문'에서는 어디까지인지(코드 포인트 위치) 구한다.
# => span 은 원문 기준이므로, 잘린 경우 원문의 어느 위치까지가 판정 범위인지 알아야 in_judged_part 를 정할 수 있다.
# => 원문이 이미 NFC 면 정규화는 '앞 공백 제거 + 제어 문자 1:1 치환'뿐이라 앞 공백 수만큼 밀면 된다.
# => NFC 가 아니면(자모가 풀어 쓰인 글 등) 글자 수가 달라지므로, 원문 앞부분을 정규화해 보며 이분 탐색한다.
# -in : original_text:str = 요청 원문
# -in : judged_chars:int = 정규화 글에서 LLM 에 넣은 글자 수
# -out: original_end:int = 원문에서 판정 범위의 끝 위치 (이 위치 앞까지가 판정 범위)
#------------------------------------------------------------------
def judged_end_in_original(original_text:str, judged_chars:int) -> int:
    if judged_chars <= 0:
        return 0

    #==============================================================
    # 1) 원문이 이미 NFC : 앞 공백 수 + 판정 글자 수
    #==============================================================
    if unicodedata.is_normalized("NFC", original_text):
        leading_spaces = len(original_text) - len(original_text.lstrip())
        original_end = leading_spaces + judged_chars
        if original_end > len(original_text):
            original_end = len(original_text)
        return original_end

    #==============================================================
    # 2) NFC 가 아님 : 원문 앞 middle 글자를 정규화한 길이가 judged_chars 를 '넘는' 가장 작은 middle 을 찾고, 그 바로 앞이 끝
    #    => '넘지 않는 가장 긴 앞부분' 이어야 마지막 글자의 뒤따르는 자모(받침 등)까지 판정 범위에 들어간다.
    #       예) NFD '가나다라' 에서 2글자 → '가나' (4) — '가ᄂ' (3) 에서 끊으면 '나' 가 반쪽이 됨
    #==============================================================
    low = 0
    high = len(original_text) + 1   # len+1 = '넘는 곳이 없음' (전체가 판정 범위)
    while low < high:
        middle = (low + high) // 2
        if middle > len(original_text):
            high = middle
            continue
        prefix_length = len(normalize_text(original_text[:middle]))
        if prefix_length > judged_chars:
            high = middle
        else:
            low = middle + 1
    original_end = low - 1
    if original_end > len(original_text):
        original_end = len(original_text)
    return original_end


#######################################################################################################
# 판정 결과 캐시 : 해시 키 → 결과 (원문 없음), 크기 상한(LRU) + 유효 시간(TTL)
#######################################################################################################
class TextResultCache:

    #------------------------------------------------------------------
    # -in : max_entries:int = 4096 (0 이면 캐시 끔 — get 은 늘 None, put 은 무시)
    # -in : ttl_sec:float = 3600 (0 이하면 시간 만료 없음)
    #------------------------------------------------------------------
    def __init__(self, max_entries:int, ttl_sec:float):
        assert max_entries >= 0, f'max_entries is wrong'
        self.max_entries = int(max_entries)       # 최대 항목 수
        self.ttl_sec = float(ttl_sec)             # 항목 유효 시간(초)
        self._entries = collections.OrderedDict() # 키 → {'value': dict, 'created_at': float} (끝이 가장 최근 사용)
        self._lock = threading.Lock()             # 여러 스레드(FastAPI 스레드풀)에서 동시에 부르므로 잠금

    #------------------------------------------------------------------
    # 캐시에서 결과를 꺼낸다. 없거나 만료면 None. 꺼낸 항목은 '최근 사용'으로 옮김(LRU)
    # -in : key:str = cache_key() 결과
    # -out: value:dict|None = 저장한 결과의 복사본 (호출 측이 고쳐도 캐시는 그대로)
    #------------------------------------------------------------------
    def get(self, key:str) -> Optional[dict]:
        if self.max_entries <= 0:
            return None   # 캐시 꺼짐

        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None

            # 만료 확인
            age_sec = time.time() - entry["created_at"]
            is_expired = self.ttl_sec > 0 and age_sec > self.ttl_sec
            if is_expired:
                del self._entries[key]
                return None

            self._entries.move_to_end(key)   # 최근 사용으로
            return dict(entry["value"])

    #------------------------------------------------------------------
    # 캐시에 결과를 넣는다. 크기를 넘으면 가장 오래 안 쓴 항목부터 지움
    # -in : key:str, value:dict = 판정 결과 (원문 · span 없이)
    #------------------------------------------------------------------
    def put(self, key:str, value:dict):
        if self.max_entries <= 0:
            return   # 캐시 꺼짐

        with self._lock:
            self._entries[key] = {"value": dict(value), "created_at": time.time()}
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)   # 맨 앞 = 가장 오래 안 쓴 항목

    #------------------------------------------------------------------
    # 캐시를 모두 비운다. (POST /policy/reload 때)
    #------------------------------------------------------------------
    def clear(self):
        with self._lock:
            self._entries.clear()

    #------------------------------------------------------------------
    # 지금 항목 수
    #------------------------------------------------------------------
    def size(self) -> int:
        with self._lock:
            return len(self._entries)

    #------------------------------------------------------------------
    # 시험 · 점검용 : 캐시 내부 값을 그대로 복사해 돌려준다 (원문이 없는지 확인할 때, SC-007)
    # -out: snapshot:dict = {키: 값 dict}
    #------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            copied:dict = {}
            for key, entry in self._entries.items():
                copied[key] = dict(entry["value"])
            return copied


#######################################################################################################
# 동시 처리 한도 : 동시에 LLM 을 부르는 텍스트 요청 수를 제한 (plan R5)
#   => FastAPI 의 def 엔드포인트는 스레드풀에서 돌므로 threading 세마포어로 충분하다.
#######################################################################################################
class TextGate:

    #------------------------------------------------------------------
    # -in : max_concurrency:int = 2 (1 이상)
    #------------------------------------------------------------------
    def __init__(self, max_concurrency:int):
        assert max_concurrency >= 1, f'max_concurrency is wrong'
        self.max_concurrency = int(max_concurrency)
        self._semaphore = threading.BoundedSemaphore(self.max_concurrency)
        self._in_flight = 0                 # 지금 자리를 잡고 처리 중인 요청 수 (지표용)
        self._count_lock = threading.Lock()

    #------------------------------------------------------------------
    # 자리를 얻는다. wait_ms 안에 못 얻으면 False (호출 측이 BUSY 로 응답)
    # -in : wait_ms:int = 800
    # -out: acquired:bool = True 면 처리 후 반드시 release() 를 불러야 함
    #------------------------------------------------------------------
    def acquire(self, wait_ms:int) -> bool:
        wait_sec = max(0.0, float(wait_ms) / 1000.0)
        acquired = self._semaphore.acquire(timeout=wait_sec)
        if acquired:
            with self._count_lock:
                self._in_flight = self._in_flight + 1
        return acquired

    #------------------------------------------------------------------
    # 자리를 돌려준다.
    #------------------------------------------------------------------
    def release(self):
        with self._count_lock:
            self._in_flight = self._in_flight - 1
        self._semaphore.release()

    #------------------------------------------------------------------
    # 지금 처리 중인 요청 수
    #------------------------------------------------------------------
    def in_flight(self) -> int:
        with self._count_lock:
            return self._in_flight


#------------------------------------------------------------------
# 분위수(nearest-rank 방식)를 구한다. 표본이 없으면 None
# -in : values:list = [12, 30, 18, ...], percent:float = 95
# -out: value:float|None = 정렬한 표본에서 ceil(percent/100 × n) 번째 값
#------------------------------------------------------------------
def percentile(values:list, percent:float) -> Optional[float]:
    if len(values) == 0:
        return None
    sorted_values = sorted(values)
    rank = math.ceil(percent / 100.0 * len(sorted_values))   # 1부터 세는 순위
    if rank < 1:
        rank = 1
    return float(sorted_values[rank - 1])


#######################################################################################################
# 경로 지표 : 요청 · 캐시 적중 · 바쁨 거절 · 오류 코드별 건수, 최근 지연 표본 (FR-014)
#######################################################################################################
class TextApiMetrics:

    #------------------------------------------------------------------
    # -in : window:int = 1000 (지연 분위수에 쓰는 최근 표본 수)
    #------------------------------------------------------------------
    def __init__(self, window:int):
        assert window >= 1, f'window is wrong'
        self.requests = 0                    # 받은 요청 수 (입력 오류 · 거절 포함)
        self.successes = 0                   # 성공 응답 수
        self.cache_hits = 0                  # 캐시 적중 수
        self.busy_rejects = 0                # BUSY 거절 수
        self.errors_by_code:dict = {}        # 오류 코드 → 건수 (BUSY 포함)
        self.started_at = time.time()        # 지표를 모으기 시작한 시각
        self._all_ms = collections.deque(maxlen=int(window))    # 성공 응답 전체 지연(ms)
        self._miss_ms = collections.deque(maxlen=int(window))   # 캐시 미적중 성공 응답 지연(ms)
        self._hit_ms = collections.deque(maxlen=int(window))    # 캐시 적중 응답 지연(ms)
        self._lock = threading.Lock()

    #------------------------------------------------------------------
    # 요청 하나의 결과를 기록한다.
    # -in : elapsed_ms:float = 서버 처리 시간
    # -option : cached:bool = 캐시 적중이면 True (default=False)
    # -option : error_code:str = 오류면 'TEXT_EMPTY' 등, 성공이면 "" (default="")
    #------------------------------------------------------------------
    def record(self, elapsed_ms:float, cached:bool=False, error_code:str=""):
        with self._lock:
            self.requests = self.requests + 1

            # 오류 응답
            if error_code:
                previous_count = self.errors_by_code.get(error_code, 0)
                self.errors_by_code[error_code] = previous_count + 1
                if error_code == "BUSY":
                    self.busy_rejects = self.busy_rejects + 1
                return

            # 성공 응답
            self.successes = self.successes + 1
            self._all_ms.append(float(elapsed_ms))
            if cached:
                self.cache_hits = self.cache_hits + 1
                self._hit_ms.append(float(elapsed_ms))
            else:
                self._miss_ms.append(float(elapsed_ms))

    #------------------------------------------------------------------
    # 지금 지표를 dict 로 돌려준다.
    # -out: stats:dict = {requests, successes, cache_hits, cache_hit_rate, busy_rejects, errors_by_code,
    #                     p50_ms, p95_ms, miss_p50_ms, miss_p95_ms, hit_p50_ms, hit_p95_ms, samples, since}
    #------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            all_ms = list(self._all_ms)
            miss_ms = list(self._miss_ms)
            hit_ms = list(self._hit_ms)

            # 캐시 적중률 = 적중 / 성공 응답 (성공이 0 이면 0)
            hit_rate = 0.0
            if self.successes > 0:
                hit_rate = round(self.cache_hits / self.successes, 4)

            return {
                "requests": self.requests,
                "successes": self.successes,
                "cache_hits": self.cache_hits,
                "cache_hit_rate": hit_rate,
                "busy_rejects": self.busy_rejects,
                "errors_by_code": dict(self.errors_by_code),
                "p50_ms": percentile(all_ms, 50),
                "p95_ms": percentile(all_ms, 95),
                "miss_p50_ms": percentile(miss_ms, 50),
                "miss_p95_ms": percentile(miss_ms, 95),
                "hit_p50_ms": percentile(hit_ms, 50),
                "hit_p95_ms": percentile(hit_ms, 95),
                "samples": len(all_ms),
                "since": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.started_at)),
            }
