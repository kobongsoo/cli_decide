#----------------------------------------------------------------------
# moai_decide 공유폴더 변경분 증분 스캔 시험 (MD-031) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (unittest 표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_repo_scan -v
# - 출처 : specs/MD-031-repo-incremental-scan (spec 수락 시나리오 · SC-001 ~ SC-005)
#----------------------------------------------------------------------
# 확인하는 것 :
#   RootCheckTest    — 등록 안 된 폴더 · 허용 폴더 밖 · '..' · 심볼릭 링크 루트 거부, 이름으로 찾기
#   WindowTest       — 시간 창 계산 (자정을 넘는 창 · 다음 시작 시각 · 잘못된 형식)
#   FirstScanTest    — 첫 스캔 건수 · 작업 내용 · 제외 · 링크 · 큰 파일 · 빈 파일 · NFC 이름
#   ChangeScanTest   — 변경 없음(파일 열기 0회) · 수정 · 추가 · 삭제 · touch · 되돌린 내용 · 다시 나타난 파일
#   SafetyTest       — 마운트 끊김 · 빈 마운트 폴더 · 하위 폴더 권한 거부 · 쓰는 중인 파일 · 원본 불변 · 중단
#   ReuseTest        — 사본 재사용 · 정책 다름 · 끔 · 시스템 태그 다름 · 옮긴 파일 · 원본이 바뀐 사본 · 실패 재시도
#   ThrottleTest     — 시간 창 밖 · 멈췄다 이어가기 · 대기열 수위 · 해시 동시 수
#   ReportTest       — 지워진 파일은 N2SF 집계에서 빠지고, 옮긴 파일은 남음
#   ApiTest          — /scans 응답 코드 (202 · 400 · 404 · 409 · 503)
#   AsyncHashTest    — 대기 중 바뀐 파일은 처리할 때의 내용으로 해시를 저장
#----------------------------------------------------------------------
# 결과 DB 는 늘 임시 폴더에 만든다 (운영 DB data/moai_decide_results.db 는 열지 않음)
#----------------------------------------------------------------------

import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from datetime import datetime
from unittest import mock

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import FastAPI, HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.repo_scanner as repo_scan
from src.server.job_queue import JobStore
from src.server.repo_scanner import RepoScanService, is_in_window, next_window_start, parse_window
from src.server.result_store import ResultStore
from src.server.scan_api import ScanStartRequest, register_scan_routes
from src.server.security import validate_scan_root

POLICY = "sha256:policy-1"   # 시험용 정책 지문


#------------------------------------------------------------------
# 조건이 참이 될 때까지 기다림 (최대 timeout_sec)
#------------------------------------------------------------------
def wait_until(check_func, timeout_sec:float=8) -> bool:
    end_time = time.time() + timeout_sec
    while time.time() < end_time:
        if check_func():
            return True
        time.sleep(0.01)
    return check_func()


#######################################################################################################
# 공통 준비 : 임시 공유폴더 · 결과 DB · 스캔 서비스
#######################################################################################################
class ScanTestBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_scan_"))
        self.root = os.path.join(self.work_dir, "nas")
        os.makedirs(self.root)
        self.db_path = os.path.join(self.work_dir, "results.db")
        self.result_store = ResultStore(db_path=self.db_path)
        self.job_store = JobStore(db_path=self.db_path)
        self.policy = POLICY
        self.now = datetime(2026, 12, 23, 12, 0)
        self.wake_count = 0
        self.settings = {
            "SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir]},
            "ASYNC": {"ENABLED": True, "MAX_QUEUE": 1000},
            "REPO_SCAN": {"ENABLED": True, "ROOTS": [{"name": "설계팀", "path": self.root}], "MAX_FILE_MB": 1},
        }
        self.service = self.make_service()

    def tearDown(self):
        self.service.stop(timeout_sec=5)
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def make_service(self):
        def wake():
            self.wake_count += 1
        service = RepoScanService(settings_fn=lambda: self.settings, job_store_fn=lambda: self.job_store,
                                  db_path_fn=lambda: self.db_path, policy_version_fn=lambda: self.policy,
                                  wake_fn=wake, now_fn=lambda: self.now)
        service.poll_sec = 0.02   # 시험은 짧게 확인
        service.start()
        return service

    def write(self, rel_path:str, text:str) -> str:
        path = os.path.join(self.root, rel_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    # 스캔 한 번을 시작해 끝까지 기다리고 결과를 돌려줌
    def scan(self, **options) -> dict:
        run, code, message, _ = self.service.start_scan(root_text=self.root, **options)
        self.assertEqual(code, "", message)
        self.assertTrue(wait_until(lambda: self.service.get_scan(run["scan_id"])["status"]
                                   not in ["running", "paused"]))
        return self.service.get_scan(run["scan_id"])

    def assert_counts(self, run:dict, **expected):
        actual = {key: run[key] for key in expected}
        self.assertEqual(actual, expected, run)

    # 대기 작업을 모두 '분류 성공'(또는 실패)으로 끝냄 — 실제 워커처럼 그때의 파일 내용으로 해시를 저장
    def finish_jobs(self, code:str="O", fail:bool=False):
        while True:
            job = self.job_store.claim_next()
            if job is None:
                return
            request_id = "req-" + job["job_id"]
            if fail:
                self.job_store.finish(job_id=job["job_id"], status="error", request_id=request_id, error_message="MODEL_ERROR")
                continue
            with open(job["path"], "rb") as f:
                content_sha256 = hashlib.sha256(f.read()).hexdigest()
            options = job["options"]
            self.result_store.save_result(
                {"request_id": request_id, "source_type": job["source_type"], "input_path": job["path"], "status": "success",
                 "system_id": options.get("system_id"), "repository": options.get("repository"),
                 "result": {"label": "open", "code": code, "confidence": 0.9,
                            "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9}, "rationale": {}}},
                doc_id=job["doc_id"], job_id=job["job_id"], content_sha256=content_sha256,
                policy_version=job["policy_hash"], options=options)
            self.job_store.finish(job_id=job["job_id"], status="done", request_id=request_id, result={"status": "success"})

    def jobs(self) -> list:
        return self.job_store.list_jobs(limit=500)[0]

    def snapshot(self, rel_path:str) -> dict:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM scan_snapshots WHERE rel_path = ?", (rel_path,)).fetchone()
        conn.close()
        return dict(row) if row is not None else None


class RootCheckTest(ScanTestBase):

    def test_registered_root_by_path_and_name(self):
        for root_text in [self.root, self.root + "/", "설계팀", unicodedata.normalize("NFD", "설계팀")]:
            ok, root, code, _ = validate_scan_root(root_text=root_text, settings=self.settings)
            self.assertTrue(ok, root_text)
            self.assertEqual(root["path"], self.root)
            self.assertEqual(len(root["root_id"]), 12)

    def test_rejects(self):
        other = os.path.join(self.work_dir, "other")
        os.makedirs(other)
        # 등록 안 된 폴더 · 등록 폴더의 하위 · '..' 로 빠져나감
        for root_text in [other, os.path.join(self.root, "sub"), self.root + "/../other", "없는이름", ""]:
            ok, _, code, _ = validate_scan_root(root_text=root_text, settings=self.settings)
            self.assertEqual((ok, code), (False, "ROOT_NOT_REGISTERED"), root_text)
        # 등록은 했지만 허용 폴더 밖
        self.settings["REPO_SCAN"]["ROOTS"].append({"name": "밖", "path": "/usr/share"})
        ok, _, code, _ = validate_scan_root(root_text="밖", settings=self.settings)
        self.assertEqual((ok, code), (False, "PATH_NOT_ALLOWED"))
        # 루트 자체가 심볼릭 링크
        link = os.path.join(self.work_dir, "link")
        os.symlink(other, link)
        self.settings["REPO_SCAN"]["ROOTS"].append({"name": "링크", "path": link})
        ok, _, code, _ = validate_scan_root(root_text="링크", settings=self.settings)
        self.assertEqual((ok, code), (False, "PATH_NOT_ALLOWED"))


class WindowTest(unittest.TestCase):

    def test_window(self):
        night = parse_window("22:00-06:00")
        for hour, minute, expected in [(22, 0, True), (23, 59, True), (0, 0, True), (5, 59, True), (6, 0, False), (12, 0, False)]:
            self.assertEqual(is_in_window(datetime(2026, 12, 23, hour, minute), night), expected, (hour, minute))
        day = parse_window("09:00-18:00")
        self.assertTrue(is_in_window(datetime(2026, 12, 23, 9, 0), day))
        self.assertFalse(is_in_window(datetime(2026, 12, 23, 18, 0), day))
        self.assertTrue(is_in_window(datetime(2026, 12, 23, 3, 0), parse_window("")))   # 빈 값 = 언제나

    def test_next_start(self):
        night = parse_window("22:00-06:00")
        self.assertEqual(next_window_start(datetime(2026, 12, 23, 12, 0), night), datetime(2026, 12, 23, 22, 0))
        day = parse_window("09:00-18:00")
        self.assertEqual(next_window_start(datetime(2026, 12, 23, 20, 0), day), datetime(2026, 12, 24, 9, 0))

    def test_bad_format(self):
        for text in ["22-6", "25:00-06:00", "22:00", "09:00-09:00"]:
            with self.assertRaises(ValueError, msg=text):
                parse_window(text)


class FirstScanTest(ScanTestBase):

    def test_first_scan(self):   # US1 수락 1 · 3
        for index in range(5):
            self.write(f"폴더{index}/문서{index}.txt", f"내용 {index}")
        self.write("폴더0/~$문서0.docx", "잠금 파일")
        self.write("폴더0/프로그램.exe", "실행 파일")
        run = self.scan()
        self.assert_counts(run, status="done", seen=5, new=5, changed=0, removed=0, queued=5, reused=0, skipped=2)
        self.assertEqual(run["skipped_detail"], {"excluded": 1, "unsupported": 1})

        jobs = self.jobs()
        self.assertEqual(len(jobs), 5)
        for job in jobs:
            self.assertTrue(job["doc_id"].startswith("fs:"))
            self.assertEqual((job["priority"], job["callback_url"], job["policy_hash"]), (3, None, POLICY))
        self.assertGreater(self.wake_count, 0)
        self.assertEqual(run["classify"], {"waiting": 5, "done": 0, "error": 0})

    def test_types_and_exclude_folder(self):
        self.write("도면.DWG", "a"); self.write("사진.jpg", "b"); self.write("회의.mp3", "c"); self.write("영상.mp4", "d")
        self.write("백업/옛문서.txt", "e"); self.write("a/백업/옛문서.txt", "f")
        self.settings["REPO_SCAN"]["EXCLUDE"] = ["*/백업/*"]
        run = self.scan()
        self.assert_counts(run, queued=4, skipped=2)
        types = sorted(job["source_type"] for job in self.jobs())
        self.assertEqual(types, ["audio", "cad", "image", "video"])

    def test_link_large_empty(self):
        outside = os.path.join(self.work_dir, "밖.txt")
        with open(outside, "w") as f:
            f.write("밖의 글")
        os.symlink(outside, os.path.join(self.root, "링크.txt"))
        os.symlink(self.work_dir, os.path.join(self.root, "링크폴더"))
        self.write("큰파일.txt", "x" * (1024 * 1024 + 1))
        self.write("빈파일.txt", "")
        self.write("보통.txt", "보통")
        run = self.scan()
        self.assert_counts(run, queued=1, skipped=4)
        self.assertEqual(run["skipped_detail"], {"symlink": 2, "too_large": 1, "empty": 1})

    def test_nfc_key_and_long_path(self):
        self.write(unicodedata.normalize("NFD", "한글문서.txt"), "내용")
        long_rel = "/".join(["아주긴폴더이름" * 4] * 6) + "/문서.txt"
        self.write(long_rel, "긴 경로")
        self.scan()
        self.assertIsNotNone(self.snapshot(unicodedata.normalize("NFC", "한글문서.txt")))
        long_doc_id = self.snapshot(long_rel)["doc_id"]
        self.assertLessEqual(len(long_doc_id), 200)
        self.assert_counts(self.scan(), new=0, changed=0, queued=0)

    def test_root_tags_go_to_options(self):
        self.settings["REPO_SCAN"]["ROOTS"][0].update({"system_id": "HR-01", "repository": "nas1"})
        self.write("a.txt", "내용")
        self.scan()
        self.assertEqual(self.jobs()[0]["options"], {"system_id": "HR-01", "repository": "nas1"})


class ChangeScanTest(ScanTestBase):

    def test_no_change_opens_nothing(self):   # US2 수락 1, SC-001
        for index in range(5):
            self.write(f"문서{index}.txt", f"내용 {index}")
        self.scan()
        with mock.patch.object(repo_scan, "compute_source_hash", side_effect=AssertionError("파일을 열었음")) as hash_mock:
            run = self.scan()
        self.assertEqual(hash_mock.call_count, 0)
        self.assert_counts(run, status="done", seen=5, new=0, changed=0, removed=0, queued=0, reused=0, hashed=0)

    def test_mixed_changes(self):   # US2 독립 시험, SC-002
        for name in ["수정", "삭제", "만짐", "그대로"]:
            self.write(f"{name}.txt", f"{name} 원본")
        self.scan()
        self.write("수정.txt", "새 내용입니다")
        self.write("추가.txt", "추가된 글")
        os.remove(os.path.join(self.root, "삭제.txt"))
        os.utime(os.path.join(self.root, "만짐.txt"), (1000, 1000))
        run = self.scan()
        self.assert_counts(run, seen=4, new=1, changed=2, removed=1, queued=2, reused=1, hashed=3)
        self.assertIsNotNone(self.snapshot("삭제.txt")["removed_at"])
        self.assert_counts(self.scan(), new=0, changed=0, removed=0, queued=0)   # 지운 파일을 두 번 세지 않음

    def test_content_goes_back(self):   # A → B → A : 마지막 결과가 A 여야 함 (옛 작업 재사용 금지)
        path = self.write("문서.txt", "A 내용")
        self.scan(); self.finish_jobs()
        for index, text in enumerate(["B 내용!", "A 내용"]):
            self.write("문서.txt", text)
            os.utime(path, (2000 + index, 2000 + index))
            self.assert_counts(self.scan(), changed=1, queued=1)
            self.finish_jobs()
        doc_id = self.snapshot("문서.txt")["doc_id"]
        latest = self.result_store.get_latest_by_doc_ids(doc_ids=[doc_id])[doc_id]
        conn = sqlite3.connect(self.db_path)
        saved_hash = conn.execute("SELECT content_sha256 FROM classify_results WHERE request_id = ?", (latest["request_id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(saved_hash, hashlib.sha256("A 내용".encode("utf-8")).hexdigest())

    def test_file_comes_back(self):
        path = self.write("문서.txt", "내용"); self.write("다른.txt", "다른 글")
        self.scan(); self.finish_jobs()
        os.rename(path, os.path.join(self.work_dir, "밖"))
        self.assert_counts(self.scan(), removed=1)
        os.rename(os.path.join(self.work_dir, "밖"), path)
        self.assert_counts(self.scan(), new=1, queued=0, reused=1, removed=0)
        self.assertIsNone(self.snapshot("문서.txt")["removed_at"])

    def test_full_hash_turn(self):   # 수정시각 · 크기가 같아도 N 번째에는 다시 확인
        self.settings["REPO_SCAN"]["FULL_HASH_EVERY_N"] = 2
        path = self.write("문서.txt", "내용 1")
        stat = os.stat(path)
        self.scan()
        self.write("문서.txt", "내용 2")
        os.utime(path, ns=(stat.st_mtime_ns, stat.st_mtime_ns))
        self.assert_counts(self.scan(), changed=1, queued=1)


class SafetyTest(ScanTestBase):

    def test_unmounted_root(self):   # SC-004
        self.write("a.txt", "a"); self.write("b.txt", "b")
        self.scan()
        os.rename(self.root, self.root + "_끊김")
        self.assert_counts(self.scan(), status="error", removed=0)
        os.makedirs(self.root)   # 리눅스 : 마운트가 풀리면 빈 폴더로 보임
        self.assert_counts(self.scan(), status="error", removed=0)
        self.write(".DS_Store", "x")   # 빈 자리에 숨김 파일만 생겨도 마찬가지
        self.assert_counts(self.scan(), status="error", removed=0)
        self.assertIsNone(self.snapshot("a.txt")["removed_at"])

    def test_root_swapped_during_scan(self):
        self.write("a.txt", "a"); self.write("b.txt", "b")
        self.scan()
        original_walk = repo_scan.walk_root

        def walk_then_swap(*args, **kwargs):
            for item in original_walk(*args, **kwargs):
                yield item
                if os.path.exists(os.path.join(self.root, "b.txt")):
                    os.rename(self.root, self.root + "_끊김")
                    os.makedirs(self.root)
                return
        with mock.patch.object(repo_scan, "walk_root", walk_then_swap):
            self.assert_counts(self.scan(), status="error", removed=0)

    @unittest.skipIf(os.geteuid() == 0, "root 는 권한 거부가 안 생김")
    def test_denied_subfolder(self):
        self.write("열림/a.txt", "a"); self.write("닫힘/b.txt", "b"); self.write("닫힘/속/c.txt", "c"); self.write("닫힘2/d.txt", "d")
        self.scan()
        os.remove(os.path.join(self.root, "닫힘2/d.txt"))
        closed = os.path.join(self.root, "닫힘")
        os.chmod(closed, 0)
        try:
            run = self.scan()
        finally:
            os.chmod(closed, 0o755)
        self.assert_counts(run, status="done", removed=1, error_count=1)   # 닫힌 폴더의 파일은 삭제로 보지 않음
        self.assertEqual(run["errors"][0]["path"], "닫힘")
        self.assertIsNone(self.snapshot("닫힘/속/c.txt")["removed_at"])

    def test_file_being_written(self):
        path = self.write("쓰는중.txt", "처음")
        original_hash = repo_scan.compute_source_hash

        def hash_while_writing(path):
            result = original_hash(path=path)
            with open(path, "a") as f:
                f.write("더 씀")
            return result
        with mock.patch.object(repo_scan, "compute_source_hash", hash_while_writing):
            run = self.scan()
        self.assert_counts(run, new=0, queued=0, skipped=1)
        self.assertEqual(run["skipped_detail"], {"changing": 1})
        self.assert_counts(self.scan(), new=1, queued=1)   # 다음 회에 다시 봄

    def test_source_unchanged(self):   # SC-005
        for index in range(10):
            self.write(f"d{index % 3}/f{index}.txt", f"글 {index % 7}")

        def listing():
            found = {}
            for folder, _, names in os.walk(self.root):
                for name in names:
                    path = os.path.join(folder, name)
                    stat = os.stat(path)
                    with open(path, "rb") as f:
                        found[path] = (stat.st_mtime_ns, stat.st_size, hashlib.sha256(f.read()).hexdigest())
            return found
        before = listing()
        self.scan(); self.scan()
        self.assertEqual(listing(), before)

    def test_stop_and_restart(self):
        for index in range(30):
            self.write(f"f{index}.txt", f"글 {index}")
        self.settings["ASYNC"]["MAX_QUEUE"] = 5   # 대기열이 차서 기다리는 동안 서버를 멈춤
        run, _, _, _ = self.service.start_scan(root_text=self.root)
        self.assertTrue(wait_until(lambda: self.service.get_scan(run["scan_id"])["waiting_queue"]))
        self.service.stop(timeout_sec=5)
        self.service = self.make_service()
        stopped = self.service.get_scan(run["scan_id"])
        self.assertEqual((stopped["status"], stopped["removed"]), ("interrupted", 0))
        self.settings["ASYNC"]["MAX_QUEUE"] = 1000
        self.scan()
        self.assertEqual(len(self.jobs()), 30)   # 이미 넣은 작업은 중복되지 않음

    def test_killed_server_leaves_interrupted(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT INTO scan_runs (scan_id, root_id, root_path, status, started_at) VALUES ('s_x', 'r', '/x', 'running', 't')")
        conn.commit(); conn.close()
        self.service.start()   # 서버가 다시 뜸
        self.assertEqual(self.service.get_scan("s_x")["status"], "interrupted")


class ReuseTest(ScanTestBase):

    def test_copies_in_one_scan(self):   # US3 독립 시험, SC-003
        self.write("원본.txt", "같은 글"); self.write("사본/사본1.txt", "같은 글"); self.write("사본/사본2.txt", "같은 글")
        run = self.scan()
        self.assert_counts(run, new=3, queued=1, reused=2)
        self.finish_jobs()
        run = self.scan()
        self.assert_counts(run, queued=0)
        self.assertEqual(run["classify"], {"waiting": 0, "done": 3, "error": 0})
        self.assertIsNotNone(self.snapshot("사본/사본1.txt")["request_id"])
        self.assertEqual(self.snapshot("사본/사본1.txt")["request_id"], self.snapshot("원본.txt")["request_id"])

    def test_policy_and_switch(self):   # US3 수락 2 · 3
        self.write("원본.txt", "같은 글")
        self.scan(); self.finish_jobs()
        self.policy = "sha256:policy-2"
        self.write("사본1.txt", "같은 글")
        self.assert_counts(self.scan(), new=1, queued=1, reused=0)
        self.settings["REPO_SCAN"]["REUSE_BY_HASH"] = False
        self.finish_jobs()
        self.write("사본2.txt", "같은 글")
        self.assert_counts(self.scan(), new=1, queued=1, reused=0)

    def test_other_system_is_not_reused(self):   # 다른 정보시스템의 판정을 빌리면 이 시스템 집계에서 빠짐
        self.result_store.save_result(
            {"request_id": "other", "source_type": "document", "input_path": "/x.txt", "status": "success", "system_id": "FIN-02",
             "result": {"label": "critical", "code": "C", "confidence": 0.9, "probs": {}, "rationale": {}}},
            doc_id="DMS-1", content_sha256=hashlib.sha256("같은 글".encode()).hexdigest(), policy_version=POLICY)
        self.settings["REPO_SCAN"]["ROOTS"][0]["system_id"] = "HR-01"
        self.write("사본.txt", "같은 글")
        self.assert_counts(self.scan(), queued=1, reused=0)

    def test_original_changes_then_copy_gets_own_job(self):
        original = self.write("원본.txt", "같은 글"); self.write("사본.txt", "같은 글")
        self.scan(); self.finish_jobs()
        # 이름 순서상 '사본'이 먼저 판정됨 → 판정을 가진 쪽(사본)을 바꿈
        self.write("사본.txt", "완전히 다른 글")
        self.assertEqual(self.snapshot("원본.txt")["source_doc_id"], self.snapshot("사본.txt")["doc_id"])
        self.assert_counts(self.scan(), changed=1, queued=2)   # 바뀐 파일 + 근거를 잃은 파일
        self.assertEqual(self.snapshot("원본.txt")["source_doc_id"], self.snapshot("원본.txt")["doc_id"])
        self.assertTrue(os.path.exists(original))
        self.finish_jobs()
        self.assert_counts(self.scan(), queued=0)

    def test_moved_file_and_policy_change(self):
        self.write("옛폴더/문서.txt", "글"); self.write("다른.txt", "다른 글")
        self.scan(); self.finish_jobs()
        os.makedirs(os.path.join(self.root, "새폴더"))
        os.rename(os.path.join(self.root, "옛폴더/문서.txt"), os.path.join(self.root, "새폴더/문서.txt"))
        self.assert_counts(self.scan(), new=1, removed=1, queued=0, reused=1)
        self.policy = "sha256:policy-2"   # 옛 경로는 재분류할 수 없으므로 새 경로로 다시 판정
        self.assert_counts(self.scan(), queued=1)

    def test_retry_failed(self):
        self.write("a.txt", "가"); self.write("b.txt", "가"); self.write("c.txt", "나")
        self.scan(); self.finish_jobs(fail=True)
        run = self.scan()
        self.assert_counts(run, queued=0)   # 그냥 스캔은 실패한 파일을 되풀이하지 않음
        self.assertEqual(run["classify"], {"waiting": 0, "done": 0, "error": 3})
        self.assert_counts(self.scan(retry_failed=True), queued=2, reused=1)
        self.finish_jobs()
        self.assertEqual(self.scan()["classify"], {"waiting": 0, "done": 3, "error": 0})


class ThrottleTest(ScanTestBase):

    def test_out_of_window(self):   # US4 수락 1
        self.settings["REPO_SCAN"]["WINDOW"] = "22:00-06:00"
        self.write("a.txt", "a")
        _, code, _, extra = self.service.start_scan(root_text=self.root)
        self.assertEqual((code, extra["next_window_at"]), ("OUT_OF_WINDOW", "2026-12-23T22:00:00"))
        self.assert_counts(self.scan(force=True), status="done", queued=1)

    def test_pause_and_resume(self):   # US4 수락 2
        self.settings["REPO_SCAN"]["WINDOW"] = "22:00-06:00"
        self.now = datetime(2026, 12, 23, 5, 59)
        self.settings["ASYNC"]["MAX_QUEUE"] = 3
        for index in range(10):
            self.write(f"f{index}.txt", f"글 {index}")
        run, _, _, _ = self.service.start_scan(root_text=self.root)
        scan_id = run["scan_id"]
        self.assertTrue(wait_until(lambda: self.service.get_scan(scan_id)["waiting_queue"]))
        self.now = datetime(2026, 12, 23, 6, 0)
        self.assertTrue(wait_until(lambda: self.service.get_scan(scan_id)["status"] == "paused"))
        self.finish_jobs()
        time.sleep(0.1)
        self.assertEqual(self.job_store.count_queued(), 0)   # 멈춘 동안 새로 넣지 않음
        self.settings["ASYNC"]["MAX_QUEUE"] = 1000
        self.now = datetime(2026, 12, 23, 22, 0)
        self.assertTrue(wait_until(lambda: self.service.get_scan(scan_id)["status"] == "done"))
        self.assert_counts(self.service.get_scan(scan_id), new=10, queued=10)

    def test_queue_high_water(self):   # US4 수락 3
        self.settings["ASYNC"]["MAX_QUEUE"] = 10
        for index in range(25):
            self.write(f"f{index:02d}.txt", f"글 {index}")
        run, _, _, _ = self.service.start_scan(root_text=self.root)
        self.assertTrue(wait_until(lambda: self.service.get_scan(run["scan_id"])["waiting_queue"]))
        self.assertEqual(self.job_store.count_queued(), 9)   # 90% 에서 멈춤
        while self.service.get_scan(run["scan_id"])["status"] == "running":
            self.finish_jobs()
            time.sleep(0.01)
        self.assert_counts(self.service.get_scan(run["scan_id"]), status="done", queued=25, error_count=0)

    def test_hash_workers(self):
        self.settings["REPO_SCAN"]["MAX_WORKERS"] = 2
        for index in range(20):
            self.write(f"f{index}.txt", f"글 {index}")
        lock = threading.Lock()
        state = {"now": 0, "max": 0}
        original_hash = repo_scan.compute_source_hash

        def counting_hash(path):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.01)
            result = original_hash(path=path)
            with lock:
                state["now"] -= 1
            return result
        with mock.patch.object(repo_scan, "compute_source_hash", counting_hash):
            self.scan()
        self.assertEqual(state["max"], 2)


class ReportTest(ScanTestBase):

    def total(self) -> int:
        return sum(row["doc_count"] for row in self.result_store.get_system_group_counts())

    def test_removed_and_moved(self):
        self.write("남음.txt", "가"); self.write("지움.txt", "나"); self.write("옮김.txt", "다")
        self.result_store.save_result({"request_id": "dms", "source_type": "document", "input_path": "/x.txt", "status": "success",
                                       "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": {}, "rationale": {}}},
                                      doc_id="DMS-1")
        self.scan(); self.finish_jobs()
        self.assertEqual(self.total(), 4)
        os.remove(os.path.join(self.root, "지움.txt"))
        os.rename(os.path.join(self.root, "옮김.txt"), os.path.join(self.root, "옮긴뒤.txt"))
        self.scan()
        self.assertEqual(self.total(), 3)   # 지운 파일만 빠지고, 옮긴 파일 · 스캔과 무관한 문서는 남음
        self.assertEqual(len(self.result_store.list_results()), 4)   # 결과 기록은 지우지 않음

    def test_store_without_scan_table(self):   # 스캔을 한 번도 안 켠 DB 도 예전과 같음
        store = ResultStore(db_path=os.path.join(self.work_dir, "plain.db"))
        store.save_result({"request_id": "r", "source_type": "document", "input_path": "/x", "status": "success",
                           "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": {}, "rationale": {}}}, doc_id="D")
        self.assertEqual(sum(row["doc_count"] for row in store.get_system_group_counts()), 1)


class ApiTest(ScanTestBase):

    def setUp(self):
        super().setUp()
        fastapi_app = FastAPI()
        register_scan_routes(fastapi_app=fastapi_app, service=self.service)
        self.endpoints = {}
        for route in fastapi_app.routes:
            for method in getattr(route, "methods", None) or []:
                self.endpoints[(method, route.path)] = route.endpoint

    def call_error(self, method:str, path:str, **kwargs):
        with self.assertRaises(HTTPException) as caught:
            self.endpoints[(method, path)](**kwargs)
        return caught.exception

    def test_flow(self):
        self.write("a.txt", "a")
        started = self.endpoints[("POST", "/scans")](request=ScanStartRequest(root="설계팀"))
        self.assertTrue(started.scan_id.startswith("s_"))
        get_scan = self.endpoints[("GET", "/scans/{scan_id}")]
        self.assertTrue(wait_until(lambda: get_scan(scan_id=started.scan_id).status == "done"))
        listing = self.endpoints[("GET", "/scans")](root="설계팀", status="done", limit=10, offset=0)
        self.assertEqual((listing.total, listing.scans[0].queued), (1, 1))
        self.assertEqual(self.call_error("GET", "/scans/{scan_id}", scan_id="s_none").status_code, 404)

    def test_errors(self):
        error = self.call_error("POST", "/scans", request=ScanStartRequest(root="/etc"))
        self.assertEqual((error.status_code, error.detail["code"]), (400, "ROOT_NOT_REGISTERED"))
        self.settings["REPO_SCAN"]["WINDOW"] = "22:00-06:00"
        error = self.call_error("POST", "/scans", request=ScanStartRequest(root="설계팀"))
        self.assertEqual((error.status_code, error.detail["code"]), (409, "OUT_OF_WINDOW"))
        self.settings["REPO_SCAN"]["WINDOW"] = "엉터리"
        self.assertEqual(self.call_error("POST", "/scans", request=ScanStartRequest(root="설계팀")).status_code, 503)

    def test_running_twice(self):   # US1 수락 4
        self.settings["ASYNC"]["MAX_QUEUE"] = 1
        for index in range(3):
            self.write(f"{index}.txt", str(index))
        started = self.endpoints[("POST", "/scans")](request=ScanStartRequest(root="설계팀"))
        error = self.call_error("POST", "/scans", request=ScanStartRequest(root=self.root))
        self.assertEqual((error.status_code, error.detail["code"], error.detail["scan_id"]), (409, "SCAN_RUNNING", started.scan_id))

    def test_disabled(self):
        self.settings["REPO_SCAN"]["ENABLED"] = False
        self.assertEqual(self.call_error("POST", "/scans", request=ScanStartRequest(root="설계팀")).status_code, 503)
        self.assertEqual(self.call_error("GET", "/scans", root="", status="", limit=10, offset=0).status_code, 503)
        self.settings["REPO_SCAN"]["ENABLED"] = True
        self.job_store = None   # ASYNC 꺼짐
        self.assertEqual(self.call_error("POST", "/scans", request=ScanStartRequest(root="설계팀")).status_code, 503)

    def test_app_has_routes(self):
        paths = app_module.app.openapi()["paths"]
        self.assertIn("/scans", paths)
        self.assertIn("/scans/{scan_id}", paths)


class AsyncHashTest(unittest.TestCase):

    def test_scan_job_does_not_pass_old_hash(self):
        for doc_id, expected in [("fs:abc:문서.txt", None), ("DOC-1", "aaa")]:
            job = {"job_id": "j", "doc_id": doc_id, "source_type": "document", "path": "/x.txt", "options": {}, "file_hash": "sha256:aaa"}
            response = mock.Mock(result=None)
            with mock.patch.object(app_module, "_classify_and_save", return_value=response) as classify_mock:
                app_module._run_async_job(job)
            self.assertEqual(classify_mock.call_args.kwargs["content_sha256"], expected)


if __name__ == "__main__":
    unittest.main()
