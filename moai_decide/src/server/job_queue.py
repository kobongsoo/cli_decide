#----------------------------------------------------------------------
# moai_decide 비동기 분류 작업 큐 — SQLite 작업 테이블 + 워커 스레드
# - 설치 : pip install requests  (URL 입력의 중복 확인용 HEAD 요청. 나머지는 표준 라이브러리)
# - 실행 : from src.server.job_queue import JobStore, JobWorker, compute_source_hash
# - 출처 : specs/MD-001-async-classify-api (spec.md · plan.md)
# - 설정 : config/settings.yaml 의 ASYNC 섹션 (WORKERS · MAX_QUEUE · MAX_ATTEMPTS · RETRY_DELAY_SEC · RETRY_ERROR_CODES)
#----------------------------------------------------------------------
# 만든 이유 :
#   동기 POST /classify 는 CAD · 동영상에서 수십 초~수 분이 걸려, 문서중앙화가 파일을 저장할 때
#   분류를 기다리면 저장 흐름이 막힌다. 그래서 '접수(바로 202)'와 '처리(뒤에서 워커)'를 나눈다.
#
# 구조 :
#   JobStore  — classify_jobs 테이블 (결과 DB 와 같은 파일, WAL 모드)
#               작업 저장 · 멱등(같은 doc_id + 같은 파일 해시면 기존 작업) · 상태 전이 · 재시작 복구 · 목록 · 통계
#   JobWorker — 서버 프로세스 안 스레드. 대기 작업을 하나씩 꺼내 분류 함수(_classify_and_save)를 부르고 결과를 기록
#
# 작업 상태 전이 :
#   queued(대기) → running(처리 중) → done(분류 성공) 또는 error(분류 실패)
#   running 중 일시 오류(MODEL_ERROR 등)면 attempts < MAX_ATTEMPTS 일 때 RETRY_DELAY_SEC 뒤 다시 queued
#   서버가 꺼질 때 running 이던 작업은 다음 시작 때 recover_running() 이 queued 로 되돌림 (유실 0)
#----------------------------------------------------------------------
# 호출 예시
# store = JobStore(db_path='data/moai_decide_results.db')
# file_hash, message = compute_source_hash(path='/data/a.hwpx')
# job, deduplicated, error = store.enqueue(doc_id='DOC-123', source_type='document', path='/data/a.hwpx',
#                                          file_hash=file_hash, options={}, callback_url=None, priority=5, max_queue=1000)
# worker = JobWorker(job_store=store, classify_func=my_classify, settings_getter=lambda: settings)
# worker.start()          # 뒤에서 처리 시작
# store.get_job(job['job_id'])
#----------------------------------------------------------------------

import hashlib
import json
import os
import sqlite3
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Tuple

import requests  # pip install requests


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 작업 상태 값
JOB_QUEUED = "queued"     # 대기 중
JOB_RUNNING = "running"   # 처리 중
JOB_DONE = "done"         # 분류 성공으로 끝남
JOB_ERROR = "error"       # 분류 실패로 끝남

# 콜백 상태 값
CALLBACK_NONE = "none"        # callback_url 없음
CALLBACK_PENDING = "pending"  # 보낼 예정 또는 보내는 중
CALLBACK_SENT = "sent"        # 2xx 응답 받음
CALLBACK_FAILED = "failed"    # 재시도까지 모두 실패

FILE_HASH_CHUNK_SIZE = 1024 * 1024   # 파일 해시를 계산할 때 한 번에 읽을 크기 (1MB, 큰 동영상도 메모리를 적게 씀)
SQLITE_TIMEOUT_SEC = 10              # 다른 연결이 쓰는 중일 때 기다릴 최대 초 (그 뒤에는 'database is locked' 오류)
MAX_LIST_LIMIT = 500                 # GET /jobs 한 페이지 최대 건수

# 작업 테이블
# => available_at : 이 시각 이후에만 꺼내 감 (일시 오류 재시도 때 RETRY_DELAY_SEC 만큼 미룸)
# => policy_hash  : 멱등 키 자리. MD-006(정책 버전 재분류)에서 정책 해시를 넣을 예정, 지금은 ""
CREATE_JOBS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS classify_jobs (
    job_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    path TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    policy_hash TEXT NOT NULL DEFAULT '',
    options_json TEXT,
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 5,
    attempts INTEGER NOT NULL DEFAULT 0,
    request_id TEXT,
    result_json TEXT,
    error_message TEXT NOT NULL DEFAULT '',
    callback_url TEXT,
    callback_status TEXT NOT NULL DEFAULT 'none',
    callback_attempts INTEGER NOT NULL DEFAULT 0,
    callback_error TEXT NOT NULL DEFAULT '',
    available_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
)
"""

CREATE_JOBS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_jobs_dedup ON classify_jobs(doc_id, file_hash, policy_hash)",   # 멱등 확인용
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON classify_jobs(status, priority, created_at)",     # 다음 작업 꺼내기용
    "CREATE INDEX IF NOT EXISTS idx_jobs_created ON classify_jobs(created_at)",                      # 목록 · 기간 필터용
]


#------------------------------------------------------------------
# 지금 시각을 ISO 8601(UTC, 밀리초) 문자열로 돌려준다.
# => 예: '2026-12-16T01:02:03.123+00:00'
#    SQLite julianday() 가 그대로 읽을 수 있고, 같은 형식끼리는 문자열 비교로 시각 비교가 된다.
# -option : after_sec:float = 지금부터 이 초 뒤의 시각 (default=0)
# -out: iso_text:str = ISO 시각 문자열
#------------------------------------------------------------------
def now_iso(after_sec:float=0) -> str:
    target_time = datetime.now(timezone.utc) + timedelta(seconds=after_sec)
    return target_time.isoformat(timespec="milliseconds")


#------------------------------------------------------------------
# 분류 입력(로컬 파일 또는 URL)의 '같은 파일인지' 판단용 해시를 만든다. (멱등 키, FR-002)
# => 로컬 파일 : 파일 내용 전체의 sha256 → 'sha256:<hex>'
# => URL      : HEAD 요청의 ETag · Content-Length · Last-Modified 를 URL 과 합쳐 sha256 → 'url:<hex>'
#               HEAD 가 안 되면(서버가 막음 · 시간 초과) URL 문자열만으로 → 'url-only:<hex>'
#               (다운로드 후 해시는 접수 응답 200ms 를 지킬 수 없어 쓰지 않음)
# -in : path:str = '/Volumes/데이터/a.hwpx' 또는 'https://example.com/a.pdf'
# -option : head_timeout_sec:float = URL HEAD 요청 최대 시간 (default=3)
# -out: file_hash:str = 해시 문자열 (실패하면 "")
# -out: message:str = 실패 이유 (성공이면 "")
#------------------------------------------------------------------
def compute_source_hash(path:str, head_timeout_sec:float=3) -> Tuple[str, str]:
    assert path, f'path is empty'

    lower_path = path.lower()
    is_url_path = lower_path.startswith("http://") or lower_path.startswith("https://")

    #==============================================================
    # 1) URL : HEAD 로 서버가 알려 주는 파일 표시값(ETag 등)을 받아 해시
    #==============================================================
    if is_url_path:
        return _compute_url_hash(url=path, head_timeout_sec=head_timeout_sec), ""

    #==============================================================
    # 2) 로컬 파일 : 내용 전체 sha256
    #==============================================================
    if not os.path.isfile(path):
        return "", f"파일을 찾을 수 없습니다: {path}"

    try:
        sha256 = hashlib.sha256()
        with open(path, "rb") as file_handle:
            while True:
                chunk = file_handle.read(FILE_HASH_CHUNK_SIZE)   # 1MB 씩 읽음
                if not chunk:
                    break   # 파일 끝
                sha256.update(chunk)
        return f"sha256:{sha256.hexdigest()}", ""
    except Exception as e:
        print(f"[error]compute_source_hash=>{e}")
        return "", f"파일을 읽을 수 없습니다: {path} ({e})"


#------------------------------------------------------------------
# URL 입력의 해시를 만든다. (compute_source_hash 의 URL 부분)
# -in : url:str = 'https://example.com/a.pdf' (validate_source_path 를 이미 통과한 주소)
# -in : head_timeout_sec:float = HEAD 요청 최대 시간
# -out: url_hash:str = 'url:<hex>' 또는 'url-only:<hex>'
#------------------------------------------------------------------
def _compute_url_hash(url:str, head_timeout_sec:float) -> str:
    marker_text:str = ""   # ETag · 길이 · 수정 시각을 이어 붙인 글

    try:
        # allow_redirects=False : 공개 주소가 내부망 주소로 리다이렉트해도 따라가지 않음 (SSRF 방지)
        head_response = requests.head(url, timeout=head_timeout_sec, allow_redirects=False)
        if 200 <= head_response.status_code < 300:
            etag = head_response.headers.get("ETag", "")
            content_length = head_response.headers.get("Content-Length", "")
            last_modified = head_response.headers.get("Last-Modified", "")
            marker_text = f"{etag}|{content_length}|{last_modified}"
    except Exception as e:
        print(f"[warn]_compute_url_hash=>HEAD 실패, URL 만으로 해시: {url} ({e})")

    # 표시값이 하나도 없으면(빈 '||') URL 만으로 구분
    has_marker = marker_text.replace("|", "") != ""
    if has_marker:
        hash_source = f"{url}\n{marker_text}"
        return "url:" + hashlib.sha256(hash_source.encode("utf-8")).hexdigest()

    return "url-only:" + hashlib.sha256(url.encode("utf-8")).hexdigest()


#######################################################################################################
# JobStore 클래스 — SQLite 작업 테이블 (classify_jobs)
#######################################################################################################
class JobStore:

    #######################################################################################################
    # __init__ — 작업 저장소 준비 (테이블 · 인덱스 생성, WAL 모드)
    # -in : db_path:str = 'data/moai_decide_results.db' (결과 저장소와 같은 파일을 씀)
    #######################################################################################################
    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'

        self.db_path = db_path                  # DB 파일 경로
        self.write_lock = threading.Lock()      # 같은 프로세스 안에서 '확인 후 쓰기'(멱등 · 꺼내기)를 한 번에 하나씩 하도록 잠금

        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)

        self._init_db()

    #######################################################################################################
    # _connect — DB 연결을 연다 (Row 를 dict 처럼 쓰도록 row_factory 설정)
    # -out: conn = sqlite3 연결 (쓰고 나서 꼭 close)
    #######################################################################################################
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=SQLITE_TIMEOUT_SEC)
        conn.row_factory = sqlite3.Row   # row['job_id'] 처럼 이름으로 읽기
        return conn

    #######################################################################################################
    # _init_db — WAL 모드 켜고, 작업 테이블 · 인덱스 생성
    # => WAL(Write-Ahead Log) : 쓰는 동안에도 다른 연결이 읽을 수 있어, 워커가 쓰는 중에 GET /jobs 가 막히지 않음
    #######################################################################################################
    def _init_db(self):
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")   # 한 번 켜면 DB 파일에 기록돼 계속 유지됨
            conn.execute(CREATE_JOBS_TABLE_SQL)
            for index_sql in CREATE_JOBS_INDEX_SQL:
                conn.execute(index_sql)
            conn.commit()
        finally:
            conn.close()
        print(f"*JobStore=>작업 테이블 준비 완료: {self.db_path}")

    #######################################################################################################
    # _row_to_job — DB 행을 작업 dict 로 바꾼다 (options_json · result_json 은 dict 로 풀어서 options · result 키로)
    # -in : row = sqlite3.Row
    # -out: job:dict = {'job_id':..., 'doc_id':..., 'options':{...}, 'result':{...} 또는 None, ...}
    #######################################################################################################
    def _row_to_job(self, row) -> dict:
        job = dict(row)

        options_json = job.pop("options_json", None)
        if options_json:
            job["options"] = json.loads(options_json)
        else:
            job["options"] = {}

        result_json = job.pop("result_json", None)
        if result_json:
            job["result"] = json.loads(result_json)
        else:
            job["result"] = None

        return job

    #######################################################################################################
    # enqueue — 작업을 접수한다 (멱등 확인 → 대기열 상한 확인 → 저장)
    # => 같은 doc_id + file_hash + policy_hash 의 작업이 이미 있고 error 가 아니면 새로 만들지 않고 그 작업을 돌려줌 (FR-002)
    #    (error 로 끝난 작업은 다시 요청하면 새 작업을 만들어 재처리 기회를 줌)
    # => 중복 요청은 대기열이 꽉 차 있어도 기존 작업을 돌려준다 (상한은 '새 작업'에만 적용)
    # -in : doc_id:str = 'DOC-123'
    # -in : source_type:str = 'document' (document/image/video/cad)
    # -in : path:str = '/data/a.hwpx'
    # -in : file_hash:str = 'sha256:...' (compute_source_hash 결과)
    # -in : options:dict = {'max_pages': 20, ...}
    # -in : callback_url:Optional[str] = 'https://dms.local/moai/callback' 또는 None
    # -in : priority:int = 0~9 (클수록 먼저)
    # -in : max_queue:int = 대기(queued) 작업 상한
    # -option : policy_hash:str = 정책 해시 자리 (default="", MD-006 에서 사용)
    # -option : allow_dedup:bool = False 면 같은 작업이 있어도 늘 새로 만듦 (default=True)
    #           [bong][2026-12-23] MD-031 : 내용이 A → B → A 로 되돌아온 파일은 옛 A 작업이 아니라 새 판정이 있어야 최신 결과가 A 가 됨
    # -out: job:dict = 새로 만든 작업 또는 기존 작업 (실패하면 {})
    # -out: deduplicated:bool = True 면 기존 작업을 돌려준 것
    # -out: error:int = 0=성공, 1001=대기열 상한 초과, 1002=DB 오류
    #######################################################################################################
    def enqueue(self, doc_id:str, source_type:str, path:str, file_hash:str, options:dict,
                callback_url:Optional[str], priority:int, max_queue:int, policy_hash:str="",
                allow_dedup:bool=True) -> Tuple[dict, bool, int]:
        assert doc_id, f'doc_id is empty'
        assert file_hash, f'file_hash is empty'

        job:dict = {}; deduplicated:bool = False; error:int = 0

        with self.write_lock:
            conn = self._connect()
            try:
                # BEGIN IMMEDIATE : 확인부터 저장까지 다른 프로세스의 쓰기도 끼어들지 못하게 쓰기 잠금을 먼저 잡음
                conn.execute("BEGIN IMMEDIATE")

                # 1) 멱등 확인 : 같은 문서 · 같은 파일 · 같은 정책의 살아 있는 작업이 있는지
                existing_row = None
                if allow_dedup:   # [bong][2026-12-23] MD-031
                    existing_row = conn.execute(
                        "SELECT * FROM classify_jobs WHERE doc_id = ? AND file_hash = ? AND policy_hash = ? "
                        "AND status != ? ORDER BY created_at DESC, rowid DESC LIMIT 1",   # [bong][2026-12-17] 같은 밀리초면 나중에 넣은 것
                        (doc_id, file_hash, policy_hash, JOB_ERROR),
                    ).fetchone()
                if existing_row is not None:
                    conn.rollback()
                    job = self._row_to_job(existing_row)
                    deduplicated = True
                    return job, deduplicated, error

                # 2) 대기열 상한 확인
                queued_count = conn.execute(
                    "SELECT COUNT(*) FROM classify_jobs WHERE status = ?", (JOB_QUEUED,)
                ).fetchone()[0]
                if queued_count >= max_queue:
                    conn.rollback()
                    error = 1001
                    return job, deduplicated, error

                # 3) 새 작업 저장
                job_id = "j_" + uuid.uuid4().hex   # 'j_' + 32자리 16진수
                created_at = now_iso()
                if callback_url:
                    callback_status = CALLBACK_PENDING   # 끝나면 보낼 예정
                else:
                    callback_status = CALLBACK_NONE

                conn.execute(
                    "INSERT INTO classify_jobs (job_id, doc_id, source_type, path, file_hash, policy_hash, options_json, "
                    "status, priority, attempts, callback_url, callback_status, available_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                    (job_id, doc_id, source_type, path, file_hash, policy_hash,
                     json.dumps(options, ensure_ascii=False), JOB_QUEUED, priority,
                     callback_url, callback_status, created_at, created_at),
                )
                conn.commit()

                # 4) 저장한 행을 다시 읽어 돌려줌 (기본값 컬럼까지 채워진 모양으로)
                saved_row = conn.execute("SELECT * FROM classify_jobs WHERE job_id = ?", (job_id,)).fetchone()
                job = self._row_to_job(saved_row)

            except Exception as e:
                print(f"[error]JobStore.enqueue=>{e}")
                conn.rollback()
                job = {}
                error = 1002
            finally:
                conn.close()

        return job, deduplicated, error

    #######################################################################################################
    # claim_next — 처리할 다음 작업을 하나 꺼내 running 으로 바꾼다
    # => 순서 : available_at 이 지난 queued 중 priority 높은 순 → 먼저 접수된 순
    # => attempts 를 1 늘리고 started_at 을 기록
    # -out: job:Optional[dict] = 꺼낸 작업 (없으면 None)
    #######################################################################################################
    def claim_next(self) -> Optional[dict]:
        with self.write_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                current_time = now_iso()

                # 1) 다음 작업 고르기
                #==============================================================
                # [bong][2026-12-17] 같은 시각(밀리초)에 들어온 작업은 먼저 넣은 순서(rowid)로 꺼냄
                # => created_at 은 밀리초까지만 기록해서, 같은 밀리초에 넣은 두 작업은 순서가 정해지지 않았다
                #    (Python 3.12 로 옮긴 뒤 빨라져서 test_list_and_stats 가 6번에 1번꼴로 실패 — B 가 A 보다 먼저 꺼내짐)
                # => rowid 는 INSERT 순서대로 커지므로 '먼저 넣은 것 먼저'(FIFO)가 늘 지켜진다
                #==============================================================
                next_row = conn.execute(
                    "SELECT job_id FROM classify_jobs WHERE status = ? AND available_at <= ? "
                    "ORDER BY priority DESC, created_at ASC, rowid ASC LIMIT 1",
                    (JOB_QUEUED, current_time),
                ).fetchone()
                if next_row is None:
                    conn.rollback()
                    return None   # 처리할 작업 없음

                # 2) running 으로 바꾸기 (status 조건을 다시 걸어 혹시 모를 중복 꺼내기를 막음)
                job_id = next_row["job_id"]
                update_cursor = conn.execute(
                    "UPDATE classify_jobs SET status = ?, attempts = attempts + 1, started_at = ? "
                    "WHERE job_id = ? AND status = ?",
                    (JOB_RUNNING, current_time, job_id, JOB_QUEUED),
                )
                if update_cursor.rowcount != 1:
                    conn.rollback()
                    return None
                conn.commit()

                # 3) 바뀐 작업 읽기
                claimed_row = conn.execute("SELECT * FROM classify_jobs WHERE job_id = ?", (job_id,)).fetchone()
                return self._row_to_job(claimed_row)

            except Exception as e:
                print(f"[error]JobStore.claim_next=>{e}")
                conn.rollback()
                return None
            finally:
                conn.close()

    #######################################################################################################
    # finish — 작업을 끝냄 (done 또는 error), 분류 결과(ClassifyResponse dict)를 함께 저장
    # -in : job_id:str = 'j_...'
    # -in : status:str = 'done' 또는 'error'
    # -option : request_id:str = 결과 저장소의 요청 ID (default=None)
    # -option : result:dict = ClassifyResponse.model_dump(mode="json") (default=None)
    # -option : error_message:str = 오류 메시지 (default="")
    # -out: ok:bool = True 면 저장 성공
    #######################################################################################################
    def finish(self, job_id:str, status:str, request_id:Optional[str]=None,
               result:Optional[dict]=None, error_message:str="") -> bool:
        assert status in [JOB_DONE, JOB_ERROR], f'status is wrong'

        result_json = None
        if result is not None:
            result_json = json.dumps(result, ensure_ascii=False)

        return self._execute_update(
            sql="UPDATE classify_jobs SET status = ?, request_id = ?, result_json = ?, error_message = ?, finished_at = ? "
                "WHERE job_id = ?",
            params=(status, request_id, result_json, error_message, now_iso(), job_id),
            caller="finish",
        )

    #######################################################################################################
    # requeue — 일시 오류로 끝난 작업을 다시 대기열에 넣음 (delay_sec 뒤에 꺼내 감)
    # -in : job_id:str = 'j_...'
    # -in : error_message:str = 이번 시도의 오류 (기록용)
    # -in : delay_sec:float = 다시 꺼낼 때까지 기다릴 초
    # -out: ok:bool = True 면 성공
    #######################################################################################################
    def requeue(self, job_id:str, error_message:str, delay_sec:float) -> bool:
        return self._execute_update(
            sql="UPDATE classify_jobs SET status = ?, error_message = ?, available_at = ?, started_at = NULL "
                "WHERE job_id = ?",
            params=(JOB_QUEUED, error_message, now_iso(after_sec=delay_sec), job_id),
            caller="requeue",
        )

    #######################################################################################################
    # update_callback — 콜백 상태를 기록
    # -in : job_id:str = 'j_...'
    # -in : callback_status:str = 'pending' / 'sent' / 'failed'
    # -option : callback_attempts:int = 이번 전송 묶음에서 시도한 횟수 (default=0)
    # -option : callback_error:str = 마지막 실패 이유 (default="")
    # -out: ok:bool = True 면 성공
    #######################################################################################################
    def update_callback(self, job_id:str, callback_status:str, callback_attempts:int=0, callback_error:str="") -> bool:
        return self._execute_update(
            sql="UPDATE classify_jobs SET callback_status = ?, callback_attempts = ?, callback_error = ? WHERE job_id = ?",
            params=(callback_status, callback_attempts, callback_error, job_id),
            caller="update_callback",
        )

    #######################################################################################################
    # recover_running — 서버 시작 때 running 으로 남은 작업을 queued 로 되돌림 (재시작 복구, SC-002)
    # => 서버가 처리 도중 꺼지면 그 작업은 running 으로 남는다. 시작할 때는 아직 어떤 워커도 돌지 않으므로
    #    running 은 모두 '주인 없는' 작업이다. attempts 는 그대로 둔다 (다시 꺼낼 때 1 늘어남).
    # -out: recovered_count:int = 되돌린 작업 수
    #######################################################################################################
    def recover_running(self) -> int:
        recovered_count:int = 0
        with self.write_lock:
            conn = self._connect()
            try:
                update_cursor = conn.execute(
                    "UPDATE classify_jobs SET status = ?, started_at = NULL, available_at = ? WHERE status = ?",
                    (JOB_QUEUED, now_iso(), JOB_RUNNING),
                )
                recovered_count = update_cursor.rowcount
                conn.commit()
            except Exception as e:
                print(f"[error]JobStore.recover_running=>{e}")
            finally:
                conn.close()

        if recovered_count > 0:
            print(f"*JobStore=>재시작 복구: running 작업 {recovered_count}건을 queued 로 되돌림")
        return recovered_count

    #######################################################################################################
    # list_pending_callbacks — 처리가 끝났는데 콜백이 아직 pending 인 작업 ID 목록 (재시작 때 다시 보내기용)
    # -out: job_ids:list = ['j_...', ...]
    #######################################################################################################
    def list_pending_callbacks(self) -> list:
        job_ids:list = []
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT job_id FROM classify_jobs WHERE status IN (?, ?) AND callback_status = ? ORDER BY finished_at",
                (JOB_DONE, JOB_ERROR, CALLBACK_PENDING),
            ).fetchall()
            for row in rows:
                job_ids.append(row["job_id"])
        except Exception as e:
            print(f"[error]JobStore.list_pending_callbacks=>{e}")
        finally:
            conn.close()
        return job_ids

    #######################################################################################################
    # get_job — 작업 하나 조회
    # -in : job_id:str = 'j_...'
    # -out: job:Optional[dict] = 작업 (없으면 None)
    #######################################################################################################
    def get_job(self, job_id:str) -> Optional[dict]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM classify_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            return self._row_to_job(row)
        except Exception as e:
            print(f"[error]JobStore.get_job=>{e}")
            return None
        finally:
            conn.close()

    #######################################################################################################
    # count_queued — 대기(queued) 작업 수
    # -out: count:int = 대기 작업 수 (실패하면 0)
    #######################################################################################################
    def count_queued(self) -> int:
        count:int = 0
        conn = self._connect()
        try:
            count = conn.execute("SELECT COUNT(*) FROM classify_jobs WHERE status = ?", (JOB_QUEUED,)).fetchone()[0]
        except Exception as e:
            print(f"[error]JobStore.count_queued=>{e}")
        finally:
            conn.close()
        return count

    #######################################################################################################
    # list_jobs — 작업 목록 (필터 · 페이지, 최근 접수 순)
    # -option : status:str = 'queued'/'running'/'done'/'error' (default="" = 전체)
    # -option : doc_id:str = 문서 ID (default="" = 전체)
    # -option : callback_status:str = 'none'/'pending'/'sent'/'failed' (default="" = 전체)
    # -option : created_from:str = 이 시각 이후 접수 (ISO, 예: '2026-12-16') (default="")
    # -option : created_to:str = 이 시각 이전 접수 (ISO, 예: '2026-12-17') (default="")
    # -option : limit:int = 페이지 크기 (default=100, 최대 500)
    # -option : offset:int = 건너뛸 수 (default=0)
    # -out: jobs:list = 작업 dict 목록
    # -out: total:int = 조건에 맞는 전체 수
    #######################################################################################################
    def list_jobs(self, status:str="", doc_id:str="", callback_status:str="",
                  created_from:str="", created_to:str="", limit:int=100, offset:int=0) -> Tuple[list, int]:
        jobs:list = []; total:int = 0

        # 1) WHERE 조건 만들기 (값은 모두 ? 바인딩 — SQL 인젝션 방지)
        conditions:list = []
        params:list = []
        if status:
            conditions.append("status = ?")
            params.append(status)
        if doc_id:
            conditions.append("doc_id = ?")
            params.append(doc_id)
        if callback_status:
            conditions.append("callback_status = ?")
            params.append(callback_status)
        if created_from:
            conditions.append("created_at >= ?")
            params.append(created_from)
        if created_to:
            conditions.append("created_at < ?")
            params.append(created_to)

        where_sql = ""
        if conditions:
            where_sql = " WHERE " + " AND ".join(conditions)

        # 2) 페이지 크기 범위 고정 (1 ~ 500)
        safe_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        safe_offset = max(0, int(offset))

        conn = self._connect()
        try:
            # 3) 전체 수
            total = conn.execute(f"SELECT COUNT(*) FROM classify_jobs{where_sql}", params).fetchone()[0]

            # 4) 이번 페이지
            page_params = params + [safe_limit, safe_offset]
            rows = conn.execute(
                f"SELECT * FROM classify_jobs{where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?", page_params
            ).fetchall()
            for row in rows:
                jobs.append(self._row_to_job(row))
        except Exception as e:
            print(f"[error]JobStore.list_jobs=>{e}")
        finally:
            conn.close()

        return jobs, total

    #######################################################################################################
    # get_stats — 대기열 통계 (US3)
    # -out: stats:dict = {
    #         'queue_length': 3,                  # 대기 작업 수
    #         'running': 1,                       # 처리 중 작업 수
    #         'by_status': {'done': 10, ...},     # 상태별 수
    #         'by_callback_status': {...},        # 콜백 상태별 수
    #         'avg_processing_ms': 1523.4,        # 끝난 작업의 평균 처리 시간 (시작~끝)
    #         'avg_wait_ms': 120.0,               # 평균 대기 시간 (접수~시작)
    #         'oldest_queued_at': '2026-...'      # 가장 오래 기다린 대기 작업의 접수 시각 (없으면 None)
    #       }
    #######################################################################################################
    def get_stats(self) -> dict:
        stats:dict = {}
        conn = self._connect()
        try:
            # 1) 상태별 수
            by_status:dict = {}
            for row in conn.execute("SELECT status, COUNT(*) AS cnt FROM classify_jobs GROUP BY status").fetchall():
                by_status[row["status"]] = row["cnt"]

            # 2) 콜백 상태별 수
            by_callback_status:dict = {}
            for row in conn.execute("SELECT callback_status, COUNT(*) AS cnt FROM classify_jobs GROUP BY callback_status").fetchall():
                by_callback_status[row["callback_status"]] = row["cnt"]

            # 3) 평균 처리 시간 (julianday 차이(일) × 86,400,000 = 밀리초)
            avg_processing_ms = conn.execute(
                "SELECT AVG((julianday(finished_at) - julianday(started_at)) * 86400000.0) FROM classify_jobs "
                "WHERE status IN (?, ?) AND started_at IS NOT NULL AND finished_at IS NOT NULL",
                (JOB_DONE, JOB_ERROR),
            ).fetchone()[0]

            # 4) 평균 대기 시간 (접수 → 처리 시작)
            avg_wait_ms = conn.execute(
                "SELECT AVG((julianday(started_at) - julianday(created_at)) * 86400000.0) FROM classify_jobs "
                "WHERE started_at IS NOT NULL"
            ).fetchone()[0]

            # 5) 가장 오래 기다린 대기 작업
            oldest_queued_at = conn.execute(
                "SELECT MIN(created_at) FROM classify_jobs WHERE status = ?", (JOB_QUEUED,)
            ).fetchone()[0]

            # 평균값이 없으면(끝난 작업 0건) 0.0
            if avg_processing_ms is None:
                avg_processing_ms = 0.0
            if avg_wait_ms is None:
                avg_wait_ms = 0.0

            stats = {
                "queue_length": by_status.get(JOB_QUEUED, 0),
                "running": by_status.get(JOB_RUNNING, 0),
                "by_status": by_status,
                "by_callback_status": by_callback_status,
                "avg_processing_ms": round(avg_processing_ms, 1),
                "avg_wait_ms": round(avg_wait_ms, 1),
                "oldest_queued_at": oldest_queued_at,
            }
        except Exception as e:
            print(f"[error]JobStore.get_stats=>{e}")
        finally:
            conn.close()
        return stats

    #######################################################################################################
    # _execute_update — UPDATE 한 문장을 실행하고 커밋 (finish · requeue · update_callback 공통)
    # -in : sql:str = UPDATE 문 (? 바인딩)
    # -in : params:tuple = 바인딩 값
    # -in : caller:str = 로그용 호출 함수 이름
    # -out: ok:bool = True 면 성공
    #######################################################################################################
    def _execute_update(self, sql:str, params:tuple, caller:str) -> bool:
        with self.write_lock:
            conn = self._connect()
            try:
                conn.execute(sql, params)
                conn.commit()
                return True
            except Exception as e:
                print(f"[error]JobStore.{caller}=>{e}")
                return False
            finally:
                conn.close()


#######################################################################################################
# JobWorker 클래스 — 대기 작업을 꺼내 분류하는 워커 스레드
#######################################################################################################
class JobWorker:

    #######################################################################################################
    # __init__
    # -in : job_store:JobStore = 작업 저장소
    # -in : classify_func:Callable = 작업 dict 를 받아 ClassifyResponse 를 돌려주는 함수
    #        (서버에서는 app._run_async_job → _classify_and_save 재사용, 시험에서는 가짜 함수)
    # -in : settings_getter:Callable = settings.yaml dict 를 돌려주는 함수 (부를 때마다 최신 설정을 읽음)
    # -option : on_finished:Callable = 작업이 끝날 때(done/error) 부를 함수, 인자 job_id (default=None, 콜백 전송용)
    #######################################################################################################
    def __init__(self, job_store:JobStore, classify_func:Callable, settings_getter:Callable,
                 on_finished:Optional[Callable]=None):
        assert job_store is not None, f'job_store is empty'
        assert classify_func is not None, f'classify_func is empty'

        self.job_store = job_store              # 작업 저장소
        self.classify_func = classify_func      # 실제 분류 함수
        self.settings_getter = settings_getter  # 설정 읽기 함수
        self.on_finished = on_finished          # 작업 끝 알림 (콜백 전송)
        self.wake_event = threading.Event()     # 새 작업이 들어오면 set → 기다리던 워커가 바로 깸
        self.stop_event = threading.Event()     # set 되면 워커 루프 종료
        self.threads:list = []                  # 워커 스레드 목록
        self.idle_wait_sec = 1.0                # 할 일이 없을 때 다시 볼 때까지 기다릴 초 (재시도 미룸 작업도 이 간격으로 확인)

    #######################################################################################################
    # _async_settings — 설정의 ASYNC 섹션 (없으면 {})
    #######################################################################################################
    def _async_settings(self) -> dict:
        settings = self.settings_getter() or {}
        return settings.get("ASYNC", {}) or {}

    #######################################################################################################
    # start — 워커 스레드를 ASYNC.WORKERS 개 띄운다
    # => daemon=True : 서버 프로세스가 끝나면 스레드도 같이 끝남 (처리 중이던 작업은 running 으로 남고 재시작 때 복구)
    #######################################################################################################
    def start(self):
        worker_count = int(self._async_settings().get("WORKERS", 1))
        if worker_count < 1:
            worker_count = 1

        self.stop_event.clear()
        for worker_index in range(worker_count):
            worker_thread = threading.Thread(
                target=self._run_loop, name=f"moai-job-worker-{worker_index}", daemon=True
            )
            worker_thread.start()
            self.threads.append(worker_thread)

        print(f"*JobWorker=>워커 {worker_count}개 시작")

    #######################################################################################################
    # wake — 새 작업이 들어왔다고 알림 (기다리던 워커를 바로 깨움)
    #######################################################################################################
    def wake(self):
        self.wake_event.set()

    #######################################################################################################
    # stop — 워커 종료 (지금 처리 중인 작업은 끝날 때까지 최대 timeout_sec 기다림)
    # -option : timeout_sec:float = 스레드 하나당 최대 대기 초 (default=5)
    #######################################################################################################
    def stop(self, timeout_sec:float=5):
        self.stop_event.set()
        self.wake_event.set()   # 기다리던 워커가 바로 깨어 종료하도록
        for worker_thread in self.threads:
            worker_thread.join(timeout=timeout_sec)
        self.threads = []
        print("*JobWorker=>워커 종료")

    #######################################################################################################
    # _run_loop — 워커 스레드 본체 : 작업이 있으면 처리, 없으면 잠깐 기다림
    #######################################################################################################
    def _run_loop(self):
        while not self.stop_event.is_set():
            try:
                processed = self.process_one()
            except Exception as e:
                # process_one 안에서 잡지 못한 예외라도 워커가 죽지 않게 (작업은 running 으로 남아 재시작 때 복구)
                print(f"[error]JobWorker._run_loop=>{e}")
                traceback.print_exc()
                processed = False

            if not processed:
                self.wake_event.wait(timeout=self.idle_wait_sec)
                self.wake_event.clear()

    #######################################################################################################
    # process_one — 대기 작업 하나를 꺼내 처리 (시험에서는 이 함수를 직접 불러 스레드 없이 확인)
    # -out: processed:bool = True 면 작업 하나를 처리함, False 면 꺼낼 작업이 없었음
    #######################################################################################################
    def process_one(self) -> bool:
        # 1) 다음 작업 꺼내기
        job = self.job_store.claim_next()
        if job is None:
            return False

        job_id = job["job_id"]
        print(f"*JobWorker=>작업 시작: {job_id} (doc_id={job['doc_id']}, 시도 {job['attempts']})")

        # 2) 분류 실행 (분류 함수가 예외를 던지면 INTERNAL_ERROR 로 취급)
        response_dict:Optional[dict] = None
        error_code:str = ""
        error_message:str = ""
        try:
            response = self.classify_func(job)
            response_dict = response.model_dump(mode="json")   # Enum 을 'success' 같은 문자열로
            if response_dict.get("status") != "success":
                error_info = response_dict.get("error") or {}
                error_code = error_info.get("code", "") or "UNKNOWN_ERROR"
                error_message = error_info.get("message", "") or ""
        except Exception as e:
            print(f"[error]JobWorker.process_one=>{job_id}: {e}")
            traceback.print_exc()
            error_code = "INTERNAL_ERROR"
            error_message = f"분류 함수 예외: {e}"

        # 3) 성공이면 done
        if error_code == "":
            self.job_store.finish(job_id=job_id, status=JOB_DONE,
                                  request_id=response_dict.get("request_id"), result=response_dict)
            print(f"*JobWorker=>작업 완료: {job_id}")
            self._notify_finished(job_id=job_id)
            return True

        # 4) 일시 오류이고 시도 횟수가 남았으면 다시 대기열로
        async_settings = self._async_settings()
        max_attempts = int(async_settings.get("MAX_ATTEMPTS", 2))
        retry_error_codes = async_settings.get("RETRY_ERROR_CODES", ["MODEL_ERROR", "INTERNAL_ERROR"]) or []
        retry_delay_sec = float(async_settings.get("RETRY_DELAY_SEC", 30))

        is_retryable_error = error_code in retry_error_codes
        has_attempts_left = job["attempts"] < max_attempts
        if is_retryable_error and has_attempts_left:
            self.job_store.requeue(job_id=job_id, error_message=f"{error_code}: {error_message}", delay_sec=retry_delay_sec)
            print(f"[warn]JobWorker=>일시 오류로 {retry_delay_sec}초 뒤 다시 시도: {job_id} ({error_code})")
            return True

        # 5) 그 외 오류 또는 시도 횟수 소진 → error 로 끝냄 (오류 응답도 result 에 담아 둠)
        request_id = None
        if response_dict is not None:
            request_id = response_dict.get("request_id")
        self.job_store.finish(job_id=job_id, status=JOB_ERROR, request_id=request_id,
                              result=response_dict, error_message=f"{error_code}: {error_message}")
        print(f"[warn]JobWorker=>작업 실패: {job_id} ({error_code})")
        self._notify_finished(job_id=job_id)
        return True

    #######################################################################################################
    # _notify_finished — 작업이 끝났음을 알림 (콜백 전송 함수 호출, 실패해도 워커는 계속)
    # -in : job_id:str = 'j_...'
    #######################################################################################################
    def _notify_finished(self, job_id:str):
        if self.on_finished is None:
            return
        try:
            self.on_finished(job_id)
        except Exception as e:
            print(f"[error]JobWorker._notify_finished=>{job_id}: {e}")
