#----------------------------------------------------------------------
# moai_decide 비동기 분류 콜백 — HMAC 서명 · 전송 · 지수 백오프 재시도
# - 설치 : pip install requests
# - 실행 : from src.server.callback import CallbackSender, sign_body, verify_signature
# - 출처 : specs/MD-001-async-classify-api (User Story 2, FR-005)
# - 설정 : config/settings.yaml 의 ASYNC 섹션
#     CALLBACK_SECRET      : 서명 비밀값 (문서중앙화와 같은 값을 나눠 가짐)
#     CALLBACK_RETRIES     : 최대 전송 횟수 (첫 전송 포함)
#     CALLBACK_BACKOFF_SEC : 재전송 대기 시작값 → 2, 4, 8 … 초
#     CALLBACK_TIMEOUT_SEC : 한 번 전송 최대 대기
#     CALLBACK_ALLOW_HOSTS : 보낼 수 있는 호스트 목록 (보내기 직전에 다시 확인)
#----------------------------------------------------------------------
# 콜백 규격 (문서중앙화와의 계약) :
#   POST <callback_url>
#   Content-Type : application/json; charset=utf-8
#   X-Moai-Job-Id : j_...
#   X-Moai-Signature : sha256=<hex(HMAC-SHA256(CALLBACK_SECRET, 본문 바이트 그대로))>
#   본문 : {"doc_id", "job_id", "status"(done|error), "result"(ClassifyResponse), "policy_version", "label", "sent_at"}
#   [bong][2026-12-16] MD-002 : label = 서명된 등급 라벨 묶음(moai.label/v1). LABEL.ENABLED 가 꺼졌거나 분류 실패면 null.
#                              policy_version = 라벨의 정책 버전 (라벨이 없으면 null)
#   => 받는 쪽은 '받은 본문 바이트'로 서명을 다시 계산해 비교한다 (JSON 을 다시 직렬화하면 바이트가 달라져 불일치).
#   => 2xx 응답이면 성공, 그 외(또는 연결 실패)면 재전송. 같은 job_id 가 여러 번 올 수 있으니 받는 쪽은 멱등하게 처리.
#----------------------------------------------------------------------
# 호출 예시
# sender = CallbackSender(job_store=store, settings_getter=lambda: settings)
# sender.dispatch(job_id='j_...')        # 뒤에서(스레드) 전송
# ok = sender.send_now(job_id='j_...')   # 지금 이 자리에서 전송 (시험용)
#----------------------------------------------------------------------

import hashlib
import hmac
import json
import threading
import time
from typing import Callable, Optional, Tuple

import requests  # pip install requests

from src.server.security import is_callback_url_allowed
from src.server.evidence_redact import redact_response_dict   # [bong][2026-12-28] MD-038
from src.server.job_queue import now_iso, CALLBACK_PENDING, CALLBACK_SENT, CALLBACK_FAILED


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
SIGNATURE_HEADER = "X-Moai-Signature"   # 서명 헤더 이름
JOB_ID_HEADER = "X-Moai-Job-Id"         # 작업 ID 헤더 이름
SIGNATURE_PREFIX = "sha256="            # 서명 값 앞머리 (GitHub 웹훅과 같은 형식)


#------------------------------------------------------------------
# 본문 바이트에 HMAC-SHA256 서명을 만든다.
# -in : body:bytes = b'{"doc_id":"DOC-123",...}'
# -in : secret:str = 'my-shared-secret'
# -out: signature:str = 'sha256=3f2a...' (64자리 16진수)
#------------------------------------------------------------------
def sign_body(body:bytes, secret:str) -> str:
    assert secret, f'secret is empty'
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return SIGNATURE_PREFIX + digest


#------------------------------------------------------------------
# 받은 본문의 서명이 맞는지 확인한다. (받는 쪽 예제 · 시험용)
# -in : body:bytes = 받은 본문 바이트 그대로
# -in : signature:str = 헤더 X-Moai-Signature 값
# -in : secret:str = 공유 비밀값
# -out: ok:bool = True 면 서명 일치
#------------------------------------------------------------------
def verify_signature(body:bytes, signature:str, secret:str) -> bool:
    if not signature or not secret:
        return False
    expected_signature = sign_body(body=body, secret=secret)
    # compare_digest : 비교 시간을 일정하게 해 한 글자씩 맞혀 보는 공격(타이밍 공격)을 막음
    return hmac.compare_digest(expected_signature, signature)


#------------------------------------------------------------------
# 콜백 본문(CallbackPayload)을 만든다.
# -in : job:dict = JobStore.get_job() 결과
# -option : label:dict = 서명된 등급 라벨 묶음 (default=None)   [bong][2026-12-16] MD-002 FR-003
# -out: payload:dict = {'doc_id', 'job_id', 'status', 'result', 'policy_version', 'label', 'sent_at'}
#------------------------------------------------------------------
def build_payload(job:dict, label:Optional[dict]=None) -> dict:
    policy_version = None
    if label:
        policy_version = label.get("policy_version")

    payload = {
        "doc_id": job.get("doc_id"),
        "job_id": job.get("job_id"),
        "status": job.get("status"),          # done / error
        "result": job.get("result"),          # ClassifyResponse dict (/classify 응답과 같은 형식)
        "policy_version": policy_version,     # [bong][2026-12-16] 라벨의 정책 버전 (라벨이 없으면 null)
        "label": label,                       # [bong][2026-12-16] MD-002 등급 라벨 묶음 (없으면 null)
        "sent_at": now_iso(),
    }
    return payload


#------------------------------------------------------------------
# 콜백을 보낸다 (2xx 가 아니면 지수 백오프로 재전송).
# -in : callback_url:str = 'https://dms.local/moai/callback'
# -in : payload:dict = build_payload() 결과
# -in : secret:str = 서명 비밀값
# -option : max_tries:int = 최대 전송 횟수, 첫 전송 포함 (default=3)
# -option : backoff_sec:float = 재전송 대기 시작값, 2배씩 늘어남 (default=2 → 2, 4, 8 …)
# -option : timeout_sec:float = 한 번 전송 최대 대기 (default=10)
# -option : sleep_func:Callable = 대기 함수 (default=time.sleep, 시험에서는 기다리지 않는 함수로 바꿈)
# -option : extra_headers:dict = 더 넣을 헤더 (default=None)  [bong][2026-12-31] MD-050 조치 키
# -out: ok:bool = True 면 2xx 받음
# -out: tries:int = 실제로 보낸 횟수
# -out: last_error:str = 마지막 실패 이유 (성공이면 "")
#------------------------------------------------------------------
def send_callback(callback_url:str, payload:dict, secret:str, max_tries:int=3, backoff_sec:float=2,
                  timeout_sec:float=10, sleep_func:Callable=time.sleep,
                  extra_headers:Optional[dict]=None) -> Tuple[bool, int, str]:
    assert callback_url, f'callback_url is empty'
    assert max_tries > 0, f'max_tries is wrong'

    # 1) 본문 바이트 만들기 → 이 바이트 그대로 서명하고 그대로 보냄
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        JOB_ID_HEADER: str(payload.get("job_id", "")),
        SIGNATURE_HEADER: sign_body(body=body, secret=secret),
        **(extra_headers or {}),                                  # [bong][2026-12-31] MD-050
    }

    tries:int = 0
    last_error:str = ""

    # 2) 최대 max_tries 번 보내기
    for try_index in range(max_tries):
        # 두 번째부터는 기다렸다가 보냄 (2초, 4초, 8초 …)
        if try_index > 0:
            wait_sec = backoff_sec * (2 ** (try_index - 1))
            sleep_func(wait_sec)

        tries = tries + 1
        try:
            # allow_redirects=False : 허용 호스트가 다른 주소로 리다이렉트해도 따라가지 않음 (SSRF 방지)
            response = requests.post(callback_url, data=body, headers=headers,
                                     timeout=timeout_sec, allow_redirects=False)
            if 200 <= response.status_code < 300:
                return True, tries, ""
            last_error = f"HTTP {response.status_code}"
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"

        print(f"[warn]send_callback=>전송 실패 {tries}/{max_tries}: {callback_url} ({last_error})")

    return False, tries, last_error


#######################################################################################################
# CallbackSender 클래스 — 작업이 끝나면 콜백을 보내고 결과를 작업 테이블에 기록
#######################################################################################################
class CallbackSender:

    #######################################################################################################
    # __init__
    # -in : job_store = JobStore (get_job · update_callback 사용)
    # -in : settings_getter:Callable = settings.yaml dict 를 돌려주는 함수
    # -option : sleep_func:Callable = 재전송 대기 함수 (default=time.sleep)
    # -option : label_builder:Callable = request_id → 라벨 묶음(dict 또는 None) 함수 (default=None)  [bong][2026-12-16] MD-002
    # -option : lexicon_getter:Callable = 등급 판단 사전 낱말을 돌려주는 함수 (default=None)  [bong][2026-12-28] MD-038 근거 가림용
    #######################################################################################################
    def __init__(self, job_store, settings_getter:Callable, sleep_func:Callable=time.sleep,
                 label_builder:Optional[Callable]=None, lexicon_getter:Optional[Callable]=None):
        assert job_store is not None, f'job_store is empty'

        self.job_store = job_store              # 작업 저장소
        self.settings_getter = settings_getter  # 설정 읽기 함수
        self.sleep_func = sleep_func            # 재전송 대기 함수
        self.label_builder = label_builder      # [bong][2026-12-16] 콜백 본문에 넣을 라벨 묶음 만드는 함수
        self.lexicon_getter = lexicon_getter    # [bong][2026-12-28] MD-038 사전 낱말 (고객 낱말만 골라 가리려고)
        self.in_flight_lock = threading.Lock()  # in_flight_job_ids 를 여러 스레드가 함께 고치지 않도록
        self.in_flight_job_ids:set = set()      # 지금 보내는 중인 작업 ID (같은 작업을 두 번 동시에 보내지 않도록)

    #######################################################################################################
    # is_in_flight — 이 작업의 콜백을 지금 보내는 중인지
    # -in : job_id:str = 'j_...'
    # -out: bool = True 면 보내는 중
    #######################################################################################################
    def is_in_flight(self, job_id:str) -> bool:
        with self.in_flight_lock:
            return job_id in self.in_flight_job_ids

    #######################################################################################################
    # dispatch — 콜백을 뒤에서(새 스레드) 보낸다 → 재전송 대기(최대 수십 초)가 분류 워커를 막지 않도록
    # -in : job_id:str = 'j_...'
    # -out: started:bool = True 면 전송 스레드를 띄움 (콜백 없음 · 이미 보내는 중이면 False)
    #######################################################################################################
    def dispatch(self, job_id:str) -> bool:
        job = self.job_store.get_job(job_id)
        if job is None or not job.get("callback_url"):
            return False   # 콜백 주소가 없는 작업
        if self.is_in_flight(job_id):
            return False   # 이미 보내는 중

        send_thread = threading.Thread(target=self.send_now, args=(job_id,),
                                       name=f"moai-callback-{job_id}", daemon=True)
        send_thread.start()
        return True

    #######################################################################################################
    # send_now — 콜백을 지금 이 자리에서 보내고 결과(sent/failed)를 기록
    # -in : job_id:str = 'j_...'
    # -out: ok:bool = True 면 전송 성공
    #######################################################################################################
    def send_now(self, job_id:str) -> bool:
        # 1) 같은 작업을 동시에 두 번 보내지 않도록 '보내는 중' 표시
        with self.in_flight_lock:
            if job_id in self.in_flight_job_ids:
                return False
            self.in_flight_job_ids.add(job_id)

        try:
            return self._send_and_record(job_id=job_id)
        except Exception as e:
            print(f"[error]CallbackSender.send_now=>{job_id}: {e}")
            self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_FAILED, callback_error=f"내부 오류: {e}")
            return False
        finally:
            with self.in_flight_lock:
                self.in_flight_job_ids.discard(job_id)

    #######################################################################################################
    # _send_and_record — send_now 본체 : 검사 → 전송 → 기록
    # -in : job_id:str = 'j_...'
    # -out: ok:bool = True 면 전송 성공
    #######################################################################################################
    def _send_and_record(self, job_id:str) -> bool:
        # 1) 작업 · 설정 읽기
        job = self.job_store.get_job(job_id)
        if job is None or not job.get("callback_url"):
            return False

        settings = self.settings_getter() or {}
        async_settings = settings.get("ASYNC", {}) or {}
        secret = str(async_settings.get("CALLBACK_SECRET", "") or "")
        callback_url = job["callback_url"]

        # 2) 보내기 직전 다시 검사 (접수 뒤 설정이 바뀌었을 수 있음)
        if not secret:
            self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_FAILED,
                                           callback_error="ASYNC.CALLBACK_SECRET 이 비어 있어 보내지 않음")
            return False
        url_ok, url_message = is_callback_url_allowed(callback_url=callback_url, settings=settings)
        if not url_ok:
            self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_FAILED, callback_error=url_message)
            return False

        # 3) 전송 (재시도 포함)
        self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_PENDING)
        # [bong][2026-12-16] MD-002 : 분류 성공 작업이면 라벨 묶음을 함께 보냄 (못 만들어도 콜백은 보냄)
        label = None
        if self.label_builder is not None and job.get("status") == "done" and job.get("request_id"):
            try:
                label = self.label_builder(job["request_id"])
            except Exception as e:
                print(f"[warn]CallbackSender=>라벨 만들기 실패, 라벨 없이 보냄: {job_id} ({e})")
        # [bong][2026-12-28] MD-038 : 근거 속 민감값을 가려서 보냄 (CHANNELS.callback, 꺼져 있으면 그대로)
        lexicon = None
        if self.lexicon_getter is not None:
            lexicon = self.lexicon_getter()
        safe_result = redact_response_dict(response=job.get("result"), channel="callback", settings=settings, lexicon=lexicon)
        payload = build_payload(job={**job, "result": safe_result}, label=label)
        ok, tries, last_error = send_callback(
            callback_url=callback_url,
            payload=payload,
            secret=secret,
            max_tries=int(async_settings.get("CALLBACK_RETRIES", 3)),
            backoff_sec=float(async_settings.get("CALLBACK_BACKOFF_SEC", 2)),
            timeout_sec=float(async_settings.get("CALLBACK_TIMEOUT_SEC", 10)),
            sleep_func=self.sleep_func,
        )

        # 4) 결과 기록
        if ok:
            self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_SENT, callback_attempts=tries)
            print(f"*CallbackSender=>콜백 전송 완료: {job_id} → {callback_url} ({tries}회)")
        else:
            self.job_store.update_callback(job_id=job_id, callback_status=CALLBACK_FAILED,
                                           callback_attempts=tries, callback_error=last_error)
            print(f"[warn]CallbackSender=>콜백 최종 실패: {job_id} → {callback_url} ({last_error})")
        return ok
