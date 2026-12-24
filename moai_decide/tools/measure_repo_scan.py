#----------------------------------------------------------------------
# MD-031 공유폴더 증분 스캔 측정 — 합성 폴더를 만들어 시간 · 건수 정확도 · 원본 불변을 잰다 (모델 서버 필요 없음)
# - 설치 : 없음
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_repo_scan.py --files 10000 --dup-ratio 0.3
# - 출처 : specs/MD-031-repo-incremental-scan (SC-001 · SC-002 · SC-003 · SC-005)
# - 주의 : 임시 폴더와 임시 DB 에서만 돈다. 판정은 하지 않으므로 '스캐너가 큐에 넣기까지' 의 시간이다.
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.repo_scanner as repo_scanner
from src.server.job_queue import JobStore
from src.server.repo_scanner import RepoScanService
from src.server.result_store import ResultStore

FILES_PER_DIR = 100      # 폴더 하나에 둘 파일 수
FILE_BYTES = 20 * 1024   # 파일 하나의 대략 크기


#------------------------------------------------------------------
# 합성 폴더를 만든다. (앞쪽은 서로 다른 글, 뒤쪽 dup_ratio 만큼은 앞쪽 파일의 사본)
# -out: paths:list = 파일 경로, copy_count:int = 사본 수
#------------------------------------------------------------------
def make_files(root:str, file_count:int, dup_ratio:float, rng:random.Random):
    paths:list = []
    copy_count = int(file_count * dup_ratio)
    unique_count = file_count - copy_count
    for index in range(file_count):
        folder = os.path.join(root, f"부서{index // 5000:02d}", f"폴더{index // FILES_PER_DIR:04d}")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"문서{index:06d}.txt")
        content_id = index
        if index >= unique_count:
            content_id = rng.randrange(unique_count)   # 앞쪽 파일 하나를 골라 그대로 베낌
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"문서 번호 {content_id}\n" + "가" * (FILE_BYTES // 3))
        paths.append(path)
    return paths, copy_count


# 폴더 전체의 (수정시각, 크기, 해시) — 원본 불변 확인용
def listing(root:str) -> dict:
    found:dict = {}
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                content_hash = hashlib.sha256(f.read()).hexdigest()
            file_stat = os.stat(path)
            found[path] = (file_stat.st_mtime_ns, file_stat.st_size, content_hash)
    return found


# 스캔 한 번을 끝까지 돌리고 (결과, 걸린 초)
def run_scan(service:RepoScanService, root:str):
    start_time = time.time()
    run, code, message, _ = service.start_scan(root_text=root)
    assert code == "", message
    while service.get_scan(run["scan_id"])["status"] == "running":
        time.sleep(0.05)
    return service.get_scan(run["scan_id"]), round(time.time() - start_time, 2)


def main():
    parser = argparse.ArgumentParser(description="공유폴더 증분 스캔 측정")
    parser.add_argument("--files", type=int, default=10000)
    parser.add_argument("--dup-ratio", type=float, default=0.3)
    parser.add_argument("--work-dir", default="", help="합성 폴더를 만들 곳 (default=시스템 임시 폴더)")
    args = parser.parse_args()

    rng = random.Random(31)
    work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_scan_measure_", dir=args.work_dir or None))
    root = os.path.join(work_dir, "nas")
    db_path = os.path.join(work_dir, "scan.db")
    settings = {"SECURITY": {"ALLOWED_LOCAL_DIRS": [work_dir]}, "ASYNC": {"ENABLED": True, "MAX_QUEUE": args.files * 10},
                "REPO_SCAN": {"ENABLED": True, "ROOTS": [{"name": "측정", "path": root}]}}
    report:dict = {"files": args.files}
    try:
        # 1) 준비
        paths, copy_count = make_files(root=root, file_count=args.files, dup_ratio=args.dup_ratio, rng=rng)
        before = listing(root)
        ResultStore(db_path=db_path)
        job_store = JobStore(db_path=db_path)
        service = RepoScanService(settings_fn=lambda: settings, job_store_fn=lambda: job_store, db_path_fn=lambda: db_path,
                                  policy_version_fn=lambda: "sha256:measure", wake_fn=lambda: None)
        service.start()

        # 2) 첫 스캔 (SC-003 : 큐 = 전체 − 사본)
        run, seconds = run_scan(service, root)
        report["첫 스캔"] = {"초": seconds, "new": run["new"], "queued": run["queued"], "reused": run["reused"], "정답 queued": args.files - copy_count}
        assert (run["queued"], run["reused"]) == (args.files - copy_count, copy_count), run

        # 3) 변경 없는 재스캔 (SC-001 : 해시 0회)
        repeat_seconds:list = []
        original_hash = repo_scanner.compute_source_hash

        def forbidden_hash(path):
            raise AssertionError(f"변경 없는 파일을 열었음: {path}")
        repo_scanner.compute_source_hash = forbidden_hash
        for _ in range(3):
            run, seconds = run_scan(service, root)
            assert run["hashed"] == 0 and run["queued"] == 0 and run["status"] == "done", run
            repeat_seconds.append(seconds)
        repo_scanner.compute_source_hash = original_hash
        report["변경 없는 재스캔"] = {"초": repeat_seconds, "해시": 0}
        assert listing(root) == before   # SC-005
        report["원본 불변"] = True

        # 4) 섞인 변경 (SC-002) : 사본이 없는 파일만 골라 수정 (사본의 원본을 고치면 사본도 큐에 들어가 정답이 달라짐)
        hash_counts:dict = {}
        for file_info in before.values():
            hash_counts[file_info[2]] = hash_counts.get(file_info[2], 0) + 1
        lonely_paths = [path for path in paths if hash_counts[before[path][2]] == 1]   # 사본 없는 파일
        chosen = rng.sample(lonely_paths, 150)
        for path in chosen[:50]:
            with open(path, "a", encoding="utf-8") as f:
                f.write("고침")
        for path in chosen[50:100]:
            os.remove(path)
        for path in chosen[100:150]:
            os.utime(path, (1000, 1000))
        for index in range(50):
            with open(os.path.join(root, f"추가{index}.txt"), "w", encoding="utf-8") as f:
                f.write(f"추가한 글 {index}")
        run, seconds = run_scan(service, root)
        expected = {"new": 50, "changed": 100, "removed": 50, "queued": 100, "reused": 50, "error_count": 0}
        actual = {key: run[key] for key in expected}
        report["섞인 변경"] = {"초": seconds, "정답": expected, "결과": actual}
        assert actual == expected
        service.stop()
        report["DB MB"] = round(os.path.getsize(db_path) / 1024 / 1024, 1)
        print(json.dumps(report, ensure_ascii=False, indent=1))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
