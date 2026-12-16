#----------------------------------------------------------------------
# moai_decide 비동기 분류 API 시험 (MD-001) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (unittest · http.server 표준 라이브러리, 서버와 같은 requests · fastapi)
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_async_jobs -v
# - 출처 : specs/MD-001-async-classify-api (spec.md 의 수락 시나리오 · SC-001~003)
#----------------------------------------------------------------------
# 확인하는 것 :
#   JobStoreTest    — 작업 저장 · 상태 전이 · 멱등 · 동시 중복 100건 · 재시작 복구 · 우선순위 · 대기열 상한 · 통계
#   MigrationTest   — 예전 결과 DB 에 doc_id · job_id 컬럼이 자동으로 붙고 예전 행이 그대로 읽히는지
#   SourceHashTest  — 로컬 파일 sha256 · 없는 파일 · URL(ETag) 해시
#   AsyncApiTest    — /classify/async · /jobs · 오류 응답(400 · 429 · 503) · 재시도 · API 키 · 접수 시간
#   CallbackTest    — 로컬 http.server 로 콜백 수신 · 서명 검증 · 500 세 번 후 failed · 다시 보내기
#   WorkerThreadTest — 실제 워커 스레드로 queued → running → done, start/stop 훅
#----------------------------------------------------------------------

import copy
import http.server
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.schemas import AsyncClassifyRequest, ClassifyResponse, ErrorInfo
from src.server.job_queue import JobStore, JobWorker, compute_source_hash
from src.server.callback import CallbackSender, verify_signature


# 시험용 상수
SECRET = "unit-test-secret"   # 콜백 서명 비밀값


#------------------------------------------------------------------
# 시험용 가짜 LLM 분류기 (문서 분류가 모델 서버 없이 'open' 으로 끝나도록)
#------------------------------------------------------------------
class FakeLlmClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        result = {
            "grade": "open", "code": "O", "confidence": 0.9,
            "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9},
            "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "O", "keywords": []},
        }
        return result, 0


#------------------------------------------------------------------
# 시험용 콜백 수신 서버 : 받은 요청을 기록하고, status_codes 에 적은 순서대로 응답 코드를 돌려줌
#------------------------------------------------------------------
class CallbackReceiver:

    def __init__(self):
        self.received:list = []          # [{'headers': {...}, 'body': b'...'}, ...]
        self.status_codes:list = []      # 앞에서부터 하나씩 꺼내 응답 (비면 200)
        receiver = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                receiver.received.append({"headers": dict(self.headers), "body": body})
                status_code = 200
                if receiver.status_codes:
                    status_code = receiver.status_codes.pop(0)
                self.send_response(status_code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass   # 시험 출력이 지저분해지지 않도록 접속 로그 끔

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)   # 포트 0 = 빈 포트 자동
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/moai/callback"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


#------------------------------------------------------------------
# 조건이 참이 될 때까지 기다림 (뒤에서 도는 스레드 결과 확인용)
# -in : check_func = 참/거짓을 돌려주는 함수
# -option : timeout_sec:float = 최대 대기 (default=5)
# -out: bool = 시간 안에 참이 됐으면 True
#------------------------------------------------------------------
def wait_until(check_func, timeout_sec:float=5) -> bool:
    end_time = time.time() + timeout_sec
    while time.time() < end_time:
        if check_func():
            return True
        time.sleep(0.02)
    return check_func()


#######################################################################################################
# JobStore 시험
#######################################################################################################
class JobStoreTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_jobs_")
        self.db_path = os.path.join(self.work_dir, "jobs.db")
        self.store = JobStore(db_path=self.db_path)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _enqueue(self, doc_id:str="DOC-1", file_hash:str="sha256:aaa", priority:int=5, max_queue:int=1000):
        return self.store.enqueue(doc_id=doc_id, source_type="document", path="/x/a.txt", file_hash=file_hash,
                                  options={}, callback_url=None, priority=priority, max_queue=max_queue)

    def test_state_transition(self):
        job, deduplicated, error = self._enqueue()
        self.assertEqual((job["status"], deduplicated, error), ("queued", False, 0))
        self.assertTrue(job["job_id"].startswith("j_"))
        self.assertEqual(job["callback_status"], "none")

        claimed = self.store.claim_next()
        self.assertEqual((claimed["job_id"], claimed["status"], claimed["attempts"]), (job["job_id"], "running", 1))
        self.assertIsNone(self.store.claim_next())   # 더 꺼낼 작업 없음

        self.store.finish(job_id=job["job_id"], status="done", request_id="req-1", result={"status": "success"})
        finished = self.store.get_job(job["job_id"])
        self.assertEqual((finished["status"], finished["request_id"], finished["result"]), ("done", "req-1", {"status": "success"}))
        self.assertIsNotNone(finished["finished_at"])

    def test_idempotency(self):
        first, _, _ = self._enqueue(file_hash="sha256:aaa")
        same, deduplicated, _ = self._enqueue(file_hash="sha256:aaa")
        self.assertEqual((same["job_id"], deduplicated), (first["job_id"], True))

        changed, deduplicated, _ = self._enqueue(file_hash="sha256:bbb")   # 파일 내용이 바뀌면 새 작업
        self.assertNotEqual(changed["job_id"], first["job_id"])
        self.assertFalse(deduplicated)

        other_doc, deduplicated, _ = self._enqueue(doc_id="DOC-2", file_hash="sha256:aaa")   # 다른 문서도 새 작업
        self.assertFalse(deduplicated)

        # error 로 끝난 작업은 다시 요청하면 새 작업 (재처리 기회)
        self.store.finish(job_id=first["job_id"], status="error", error_message="x")
        retried, deduplicated, _ = self._enqueue(file_hash="sha256:aaa")
        self.assertNotEqual(retried["job_id"], first["job_id"])
        self.assertFalse(deduplicated)

    def test_concurrent_duplicates_make_one_job(self):   # SC-003
        job_ids:list = []
        ids_lock = threading.Lock()

        def submit():
            job, _, error = self._enqueue(doc_id="DOC-SAME", file_hash="sha256:same")
            with ids_lock:
                job_ids.append((job.get("job_id"), error))

        threads = [threading.Thread(target=submit) for _ in range(100)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(job_ids), 100)
        self.assertEqual(len(set(job_ids)), 1)   # 100건 모두 같은 job_id, error 0
        count = sqlite3.connect(self.db_path).execute("SELECT COUNT(*) FROM classify_jobs").fetchone()[0]
        self.assertEqual(count, 1)

    def test_restart_recovery(self):   # SC-002
        job, _, _ = self._enqueue()
        self.store.claim_next()   # running 상태에서 서버가 죽었다고 가정

        restarted_store = JobStore(db_path=self.db_path)   # 새 프로세스처럼 새 저장소
        self.assertEqual(restarted_store.recover_running(), 1)
        self.assertEqual(restarted_store.get_job(job["job_id"])["status"], "queued")

        claimed = restarted_store.claim_next()
        self.assertEqual((claimed["job_id"], claimed["attempts"]), (job["job_id"], 2))

    def test_priority_order(self):
        low, _, _ = self._enqueue(doc_id="LOW", priority=1)
        high, _, _ = self._enqueue(doc_id="HIGH", priority=9)
        normal, _, _ = self._enqueue(doc_id="NORMAL", priority=5)
        order = [self.store.claim_next()["doc_id"] for _ in range(3)]   # 꺼낸 순서
        self.assertEqual(order, ["HIGH", "NORMAL", "LOW"])

    def test_queue_limit(self):
        self._enqueue(doc_id="A")
        self._enqueue(doc_id="B")
        _, _, error = self._enqueue(doc_id="C", max_queue=2)
        self.assertEqual(error, 1001)
        _, deduplicated, error = self._enqueue(doc_id="A", max_queue=2)   # 중복 요청은 상한과 상관없이 기존 작업
        self.assertEqual((deduplicated, error), (True, 0))

    def test_requeue_waits_delay(self):
        job, _, _ = self._enqueue()
        self.store.claim_next()
        self.store.requeue(job_id=job["job_id"], error_message="MODEL_ERROR: x", delay_sec=60)
        self.assertEqual(self.store.get_job(job["job_id"])["status"], "queued")
        self.assertIsNone(self.store.claim_next())   # 60초 전에는 꺼내지 않음

    def test_list_and_stats(self):
        first, _, _ = self._enqueue(doc_id="A")
        self._enqueue(doc_id="B")
        self.store.claim_next()
        self.store.finish(job_id=first["job_id"], status="error", error_message="x")

        jobs, total = self.store.list_jobs(status="error")
        self.assertEqual((total, jobs[0]["doc_id"]), (1, "A"))
        jobs, total = self.store.list_jobs(doc_id="B")
        self.assertEqual(total, 1)
        jobs, total = self.store.list_jobs(limit=1)
        self.assertEqual((total, len(jobs)), (2, 1))
        jobs, total = self.store.list_jobs(created_from="2999-01-01")
        self.assertEqual(total, 0)

        stats = self.store.get_stats()
        self.assertEqual((stats["queue_length"], stats["by_status"]["error"]), (1, 1))
        self.assertGreaterEqual(stats["avg_processing_ms"], 0.0)


#######################################################################################################
# 결과 DB 마이그레이션 시험 (FR-006)
#######################################################################################################
class MigrationTest(unittest.TestCase):

    def test_old_db_gets_columns(self):
        work_dir = tempfile.mkdtemp(prefix="moai_migrate_")
        try:
            db_path = os.path.join(work_dir, "old.db")

            # 1) 예전 스키마(doc_id · job_id 없음)로 DB 와 행 하나 만들기
            conn = sqlite3.connect(db_path)
            conn.execute("""CREATE TABLE classify_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT UNIQUE NOT NULL, batch_id TEXT,
                source_type TEXT NOT NULL, input_path TEXT NOT NULL, status TEXT NOT NULL, label TEXT, code TEXT,
                confidence REAL, probs_json TEXT, rationale_json TEXT, processing_json TEXT, error_code TEXT,
                error_message TEXT, elapsed_ms INTEGER, created_at TEXT NOT NULL)""")
            conn.execute("INSERT INTO classify_results (request_id, source_type, input_path, status, created_at) "
                         "VALUES ('old-1', 'document', '/a.txt', 'success', '2026-12-01')")
            conn.commit()
            conn.close()

            # 2) ResultStore 를 열면 컬럼이 붙어야 함
            store = result_store_module.ResultStore(db_path=db_path)
            columns = [row[1] for row in sqlite3.connect(db_path).execute("PRAGMA table_info(classify_results)")]
            self.assertIn("doc_id", columns)
            self.assertIn("job_id", columns)

            # 3) 예전 행은 그대로 읽히고, 새 행은 doc_id · job_id 와 함께 저장
            self.assertIsNone(store.get_result("old-1")["doc_id"])
            store.save_result({"request_id": "new-1", "source_type": "document", "input_path": "/b.txt",
                               "status": "success"}, doc_id="DOC-9", job_id="j_9")
            saved = store.get_result("new-1")
            self.assertEqual((saved["doc_id"], saved["job_id"]), ("DOC-9", "j_9"))

            # 4) 두 번 열어도 오류 없음 (이미 컬럼이 있으면 그냥 지나감)
            result_store_module.ResultStore(db_path=db_path)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)


#######################################################################################################
# 파일 해시 시험 (FR-002)
#######################################################################################################
class SourceHashTest(unittest.TestCase):

    def test_local_and_missing(self):
        work_dir = tempfile.mkdtemp(prefix="moai_hash_")
        try:
            path = os.path.join(work_dir, "a.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("내용")
            first_hash, _ = compute_source_hash(path=path)
            second_hash, _ = compute_source_hash(path=path)
            self.assertTrue(first_hash.startswith("sha256:"))
            self.assertEqual(first_hash, second_hash)

            with open(path, "w", encoding="utf-8") as f:
                f.write("바뀐 내용")
            changed_hash, _ = compute_source_hash(path=path)
            self.assertNotEqual(first_hash, changed_hash)

            missing_hash, message = compute_source_hash(path=os.path.join(work_dir, "none.txt"))
            self.assertEqual(missing_hash, "")
            self.assertIn("찾을 수 없습니다", message)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def test_url_uses_etag(self):
        etag_box = {"etag": '"v1"'}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("ETag", etag_box["etag"])
                self.send_header("Content-Length", "10")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/a.pdf"
            first_hash, _ = compute_source_hash(path=url)
            self.assertTrue(first_hash.startswith("url:"))
            self.assertEqual(first_hash, compute_source_hash(path=url)[0])
            etag_box["etag"] = '"v2"'   # 서버 쪽 파일이 바뀜
            self.assertNotEqual(first_hash, compute_source_hash(path=url)[0])
        finally:
            server.shutdown()
            server.server_close()

        # HEAD 가 안 되는 주소 → URL 만으로
        dead_hash, _ = compute_source_hash(path="http://127.0.0.1:1/none.pdf", head_timeout_sec=0.5)
        self.assertTrue(dead_hash.startswith("url-only:"))


#######################################################################################################
# API 시험 공통 준비 (엔드포인트 함수를 직접 부름, 워커는 process_one 으로 한 건씩 돌림)
#######################################################################################################
class AsyncTestBase(unittest.TestCase):

    #------------------------------------------------------------------
    # 시험 전 준비 : 임시 폴더 · 임시 DB · 가짜 분류기 · 설정 사본(ASYNC 켬) · 작업 저장소 · 워커
    #------------------------------------------------------------------
    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_async_")
        self.real_work_dir = os.path.realpath(self.work_dir)

        # 시험 문서
        self.doc_path = os.path.join(self.work_dir, "doc.txt")
        self.tiny_path = os.path.join(self.work_dir, "tiny.txt")
        with open(self.doc_path, "w", encoding="utf-8") as f:
            f.write("본 공문은 2026년 예산 집행 계획을 알리는 문서입니다.")
        with open(self.tiny_path, "w", encoding="utf-8") as f:
            f.write("짧음")

        # 임시 결과 DB (운영 DB 를 건드리지 않도록)
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "async.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings.setdefault("SECURITY", {})
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.real_work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["ASYNC"] = {
            "ENABLED": True, "WORKERS": 1, "MAX_QUEUE": 1000, "MAX_ATTEMPTS": 2, "RETRY_DELAY_SEC": 0,
            "RETRY_ERROR_CODES": ["MODEL_ERROR", "INTERNAL_ERROR"], "CALLBACK_SECRET": SECRET,
            "CALLBACK_RETRIES": 3, "CALLBACK_BACKOFF_SEC": 0.01, "CALLBACK_TIMEOUT_SEC": 3,
            "CALLBACK_ALLOW_HOSTS": ["127.0.0.1"], "URL_HEAD_TIMEOUT_SEC": 1,
        }
        app_module._load_settings = lambda: self.settings

        # 가짜 LLM 분류기
        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = FakeLlmClassifier()

        # 작업 저장소 · 콜백 전송기 · 워커 (워커 스레드는 띄우지 않고 process_one 으로 직접 돌림)
        self.saved_async = (app_module._g_job_store, app_module._g_job_worker, app_module._g_callback_sender)
        self.job_store = JobStore(db_path=self.db_path)
        self.sender = CallbackSender(job_store=self.job_store, settings_getter=app_module._current_settings,
                                     sleep_func=lambda seconds: None)   # 재전송 대기를 건너뜀
        self.worker = JobWorker(job_store=self.job_store, classify_func=app_module._run_async_job,
                                settings_getter=app_module._current_settings, on_finished=self.sender.dispatch)
        app_module._g_job_store = self.job_store
        app_module._g_callback_sender = self.sender
        app_module._g_job_worker = self.worker

    #------------------------------------------------------------------
    # 시험 뒤 정리
    #------------------------------------------------------------------
    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_job_store, app_module._g_job_worker, app_module._g_callback_sender = self.saved_async
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _request(self, doc_id:str="DOC-1", path:str="", callback_url=None, priority:int=5) -> AsyncClassifyRequest:
        if not path:
            path = self.doc_path
        return AsyncClassifyRequest(doc_id=doc_id, source_type="document", path=path,
                                    callback_url=callback_url, priority=priority)

    def _status_code_of(self, func, *args, **kwargs) -> int:
        try:
            func(*args, **kwargs)
            return 200
        except HTTPException as e:
            return e.status_code


#######################################################################################################
# API 시험
#######################################################################################################
class AsyncApiTest(AsyncTestBase):

    #-------------------------------------------------------------------
    # US1 : 접수 → 처리 → 결과
    #-------------------------------------------------------------------
    def test_accept_then_done_with_classify_response(self):   # US1 시나리오 1 · 2, FR-006
        accepted = app_module.classify_async(self._request())
        self.assertEqual((accepted.status, accepted.deduplicated), ("queued", False))
        self.assertEqual(app_module.get_job(accepted.job_id).status, "queued")

        self.assertTrue(self.worker.process_one())
        job_response = app_module.get_job(accepted.job_id)
        self.assertEqual(job_response.status, "done")
        self.assertIsInstance(job_response.result, ClassifyResponse)   # /classify 와 같은 형식
        self.assertEqual((job_response.result.status.value, job_response.result.result.label), ("success", "open"))
        self.assertEqual(job_response.callback_status, "none")

        # 결과 저장소에도 doc_id · job_id 와 함께 저장
        saved = result_store_module._g_result_store.get_result(job_response.request_id)
        self.assertEqual((saved["doc_id"], saved["job_id"]), ("DOC-1", accepted.job_id))

    def test_running_state_seen_during_classify(self):   # queued → running → done
        seen_status:list = []

        def classify_and_look(job):
            seen_status.append(self.job_store.get_job(job["job_id"])["status"])
            return app_module._run_async_job(job)

        self.worker.classify_func = classify_and_look
        accepted = app_module.classify_async(self._request())
        self.worker.process_one()
        self.assertEqual(seen_status, ["running"])
        self.assertEqual(self.job_store.get_job(accepted.job_id)["status"], "done")

    def test_accept_is_fast(self):   # SC-001 : 접수 p95 < 200ms
        elapsed_list:list = []
        for index in range(40):
            start_time = time.time()
            app_module.classify_async(self._request(doc_id=f"DOC-{index}"))
            elapsed_list.append((time.time() - start_time) * 1000)
        elapsed_list.sort()
        p95_ms = elapsed_list[int(len(elapsed_list) * 0.95) - 1]
        print(f"*접수 p95: {p95_ms:.1f}ms")
        self.assertLess(p95_ms, 200)

    def test_duplicate_100_requests_one_job(self):   # US1 시나리오 3, SC-003 (엔드포인트로)
        job_ids:list = []
        ids_lock = threading.Lock()

        def submit():
            accepted = app_module.classify_async(self._request(doc_id="DOC-DUP"))
            with ids_lock:
                job_ids.append(accepted.job_id)

        threads = [threading.Thread(target=submit) for _ in range(100)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(job_ids), 100)
        self.assertEqual(len(set(job_ids)), 1)
        self.assertEqual(app_module.list_jobs().total, 1)

        # 처리가 끝난 뒤에 같은 요청이 와도 기존 작업(done)을 돌려줌
        self.worker.process_one()
        again = app_module.classify_async(self._request(doc_id="DOC-DUP"))
        self.assertEqual((again.job_id, again.status, again.deduplicated), (job_ids[0], "done", True))

    #-------------------------------------------------------------------
    # 오류 응답 : 400 · 429 · 503 · 404
    #-------------------------------------------------------------------
    def test_rejections(self):
        self.assertEqual(self._status_code_of(app_module.classify_async, self._request(path="/etc/passwd")), 400)
        self.assertEqual(self._status_code_of(app_module.classify_async,
                                              self._request(path=os.path.join(self.work_dir, "none.txt"))), 400)
        self.assertEqual(self._status_code_of(app_module.classify_async,
                                              self._request(path="http://192.168.0.1/a.pdf")), 400)
        self.assertEqual(self._status_code_of(app_module.classify_async,
                                              self._request(callback_url="https://evil.example.com/cb")), 400)
        self.settings["ASYNC"]["CALLBACK_SECRET"] = ""
        self.assertEqual(self._status_code_of(app_module.classify_async,
                                              self._request(callback_url="http://127.0.0.1/cb")), 400)
        self.assertEqual(self._status_code_of(app_module.get_job, "j_none"), 404)
        self.assertEqual(self._status_code_of(app_module.list_jobs, status="weird"), 400)

    def test_queue_full_is_429(self):
        self.settings["ASYNC"]["MAX_QUEUE"] = 2
        app_module.classify_async(self._request(doc_id="A"))
        app_module.classify_async(self._request(doc_id="B"))
        self.assertEqual(self._status_code_of(app_module.classify_async, self._request(doc_id="C")), 429)

    def test_disabled_is_503(self):
        app_module._g_job_store = None
        self.assertEqual(self._status_code_of(app_module.classify_async, self._request()), 503)
        self.assertEqual(self._status_code_of(app_module.list_jobs), 503)

    def test_api_key_applies(self):   # FR-007
        class FakeUrl:
            def __init__(self, path): self.path = path
        class FakeRequest:
            def __init__(self, path, key):
                self.url = FakeUrl(path)
                self.headers = {"X-API-Key": key} if key else {}

        self.settings["SECURITY"]["API_KEY"] = "secret123"
        for path in ["/classify/async", "/jobs", "/jobs/j_1", "/jobs/j_1/callback/retry"]:
            with self.assertRaises(HTTPException) as caught:
                app_module._verify_api_key(FakeRequest(path, ""))
            self.assertEqual(caught.exception.status_code, 401, path)
            app_module._verify_api_key(FakeRequest(path, "secret123"))   # 맞는 키는 통과

    #-------------------------------------------------------------------
    # 분류 오류 · 재시도
    #-------------------------------------------------------------------
    def test_non_retryable_error_ends_at_once(self):
        accepted = app_module.classify_async(self._request(path=self.tiny_path))   # 글이 너무 짧음 → EXTRACTION_ERROR
        self.worker.process_one()
        job = app_module.get_job(accepted.job_id)
        self.assertEqual((job.status, job.attempts), ("error", 1))
        self.assertIn("EXTRACTION_ERROR", job.error_message)
        self.assertEqual(job.result.error.code, "EXTRACTION_ERROR")   # 오류 응답도 결과에 담김

    def test_transient_error_is_retried(self):
        call_count = {"count": 0}

        def model_down(job):
            call_count["count"] = call_count["count"] + 1
            return ClassifyResponse(source_type="document", input_path=job["path"], status="error",
                                    error=ErrorInfo(code="MODEL_ERROR", message="서버 꺼짐"))

        self.worker.classify_func = model_down
        accepted = app_module.classify_async(self._request())
        self.worker.process_one()
        self.assertEqual(app_module.get_job(accepted.job_id).status, "queued")   # 다시 대기열로
        self.worker.process_one()
        job = app_module.get_job(accepted.job_id)
        self.assertEqual((job.status, job.attempts, call_count["count"]), ("error", 2, 2))   # MAX_ATTEMPTS=2 에서 멈춤

    def test_classify_exception_becomes_error(self):
        def broken(job):
            raise RuntimeError("터짐")

        self.settings["ASYNC"]["MAX_ATTEMPTS"] = 1
        self.worker.classify_func = broken
        accepted = app_module.classify_async(self._request())
        self.worker.process_one()
        job = app_module.get_job(accepted.job_id)
        self.assertEqual(job.status, "error")
        self.assertIn("INTERNAL_ERROR", job.error_message)

    #-------------------------------------------------------------------
    # US3 : 목록 · 통계
    #-------------------------------------------------------------------
    def test_list_with_filters_and_stats(self):
        ok_job = app_module.classify_async(self._request(doc_id="OK"))
        bad_job = app_module.classify_async(self._request(doc_id="BAD", path=self.tiny_path, priority=9))
        app_module.classify_async(self._request(doc_id="WAIT", priority=0))
        self.worker.process_one()   # BAD (우선순위 9)
        self.worker.process_one()   # OK

        failed_page = app_module.list_jobs(status="failed")   # failed = error
        self.assertEqual((failed_page.total, failed_page.jobs[0].job_id), (1, bad_job.job_id))
        doc_page = app_module.list_jobs(doc_id="OK")
        self.assertEqual((doc_page.total, doc_page.jobs[0].status), (1, "done"))
        self.assertEqual(doc_page.jobs[0].job_id, ok_job.job_id)

        stats = app_module.list_jobs().stats
        self.assertEqual(stats["queue_length"], 1)
        self.assertEqual(stats["by_status"], {"done": 1, "error": 1, "queued": 1})
        self.assertIn("avg_processing_ms", stats)


#######################################################################################################
# 콜백 시험 (US2) — 로컬 http.server 로 받음
#######################################################################################################
class CallbackTest(AsyncTestBase):

    def setUp(self):
        super().setUp()
        self.receiver = CallbackReceiver()

    def tearDown(self):
        self.receiver.close()
        super().tearDown()

    def _wait_callback_done(self, job_id:str):
        finished = wait_until(lambda: self.job_store.get_job(job_id)["callback_status"] != "pending"
                              and not self.sender.is_in_flight(job_id))
        self.assertTrue(finished, "콜백이 시간 안에 끝나지 않음")
        return app_module.get_job(job_id)

    def test_callback_signed_payload(self):   # US2 시나리오 1
        accepted = app_module.classify_async(self._request(callback_url=self.receiver.url))
        self.assertEqual(app_module.get_job(accepted.job_id).callback_status, "pending")
        self.worker.process_one()
        job = self._wait_callback_done(accepted.job_id)
        self.assertEqual((job.callback_status, job.callback_attempts), ("sent", 1))

        received = self.receiver.received[0]
        headers = {key.lower(): value for key, value in received["headers"].items()}
        self.assertEqual(headers["x-moai-job-id"], accepted.job_id)
        self.assertTrue(verify_signature(body=received["body"], signature=headers["x-moai-signature"], secret=SECRET))
        self.assertFalse(verify_signature(body=received["body"], signature=headers["x-moai-signature"], secret="wrong"))

        payload = json.loads(received["body"].decode("utf-8"))
        self.assertEqual((payload["doc_id"], payload["job_id"], payload["status"]), ("DOC-1", accepted.job_id, "done"))
        self.assertEqual(payload["result"]["result"]["label"], "open")
        self.assertIn("policy_version", payload)

    def test_callback_500_three_times_then_retry(self):   # US2 시나리오 2
        self.receiver.status_codes = [500, 500, 500]
        accepted = app_module.classify_async(self._request(callback_url=self.receiver.url))
        self.worker.process_one()
        job = self._wait_callback_done(accepted.job_id)
        self.assertEqual((job.status, job.callback_status, job.callback_attempts), ("done", "failed", 3))
        self.assertIn("500", job.callback_error)
        self.assertEqual(len(self.receiver.received), 3)

        # 받는 쪽이 살아난 뒤 다시 보내기
        retried = app_module.retry_job_callback(accepted.job_id)
        self.assertEqual(retried.callback_status, "pending")
        job = self._wait_callback_done(accepted.job_id)
        self.assertEqual(job.callback_status, "sent")
        self.assertEqual(len(self.receiver.received), 4)

    def test_retry_rejections(self):
        no_callback = app_module.classify_async(self._request(doc_id="NOCB"))
        self.assertEqual(self._status_code_of(app_module.retry_job_callback, no_callback.job_id), 409)
        waiting = app_module.classify_async(self._request(doc_id="WAIT", callback_url=self.receiver.url))
        self.assertEqual(self._status_code_of(app_module.retry_job_callback, waiting.job_id), 409)   # 아직 처리 전
        self.assertEqual(self._status_code_of(app_module.retry_job_callback, "j_none"), 404)

    def test_callback_host_removed_after_accept(self):   # 접수 뒤 허용 목록에서 빠지면 보내지 않음
        accepted = app_module.classify_async(self._request(callback_url=self.receiver.url))
        self.settings["ASYNC"]["CALLBACK_ALLOW_HOSTS"] = ["dms.local"]
        self.worker.process_one()
        job = self._wait_callback_done(accepted.job_id)
        self.assertEqual(job.callback_status, "failed")
        self.assertEqual(len(self.receiver.received), 0)


#######################################################################################################
# 실제 워커 스레드 · 서버 시작/종료 훅 시험
#######################################################################################################
class WorkerThreadTest(AsyncTestBase):

    def test_thread_worker_and_startup_recovery(self):
        # 1) 지난번 서버가 running 으로 남긴 작업 하나 만들기
        leftover = app_module.classify_async(self._request(doc_id="LEFT"))
        self.job_store.claim_next()
        self.assertEqual(self.job_store.get_job(leftover.job_id)["status"], "running")

        # 2) 서버 시작 훅 → 복구 + 워커 스레드 시작
        app_module.start_async_jobs()
        try:
            self.assertIsNotNone(app_module._g_job_worker)
            self.assertTrue(wait_until(lambda: app_module.get_job(leftover.job_id).status == "done"))

            # 3) 새 요청도 스레드가 처리
            accepted = app_module.classify_async(self._request(doc_id="NEW"))
            self.assertTrue(wait_until(lambda: app_module.get_job(accepted.job_id).status == "done"))
        finally:
            app_module.stop_async_jobs()
        self.assertIsNone(app_module._g_job_worker)

    def test_startup_disabled(self):
        app_module._g_job_store = None
        self.settings["ASYNC"]["ENABLED"] = False
        app_module.start_async_jobs()
        self.assertIsNone(app_module._g_job_store)


if __name__ == "__main__":
    unittest.main()
