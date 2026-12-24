#----------------------------------------------------------------------
# MD-031 공유폴더(파일서버 · NAS) 변경분 증분 스캔 — 새로 생기거나 바뀐 파일만 비동기 분류 큐에 넣는다
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : app.py 가 RepoScanService 를 만들어 시작하고, src/server/scan_api.py 의 /scans 가 부른다
# - 출처 : specs/MD-031-repo-incremental-scan (spec.md · plan.md)
# - 설정 : config/settings.yaml 의 REPO_SCAN 절 (ASYNC.ENABLED 도 true 여야 함)
#----------------------------------------------------------------------
# 한 번의 스캔이 하는 일 :
#   1) 폴더를 순회하며 (경로, 수정시각, 크기)를 지난 기록(scan_snapshots)과 비교 → 같으면 파일을 열지 않고 넘어감
#   2) 새 파일 · 바뀐 파일만 sha256 계산 → 내용이 같으면(touch) 기록만 고침
#   3) 같은 본문 · 같은 정책 · 같은 시스템 태그의 판정이 있으면 그 판정에 연결, 없으면 작업 큐(classify_jobs)에 넣음
#   4) 끝까지 정상으로 돌았을 때만, 이번에 못 본 파일을 '삭제됨(removed_at)' 으로 표시
#   5) 연결해 둔 판정이 더는 맞지 않는 사본(원본이 바뀜 등)은 자기 작업으로 다시 넣음
#
# 등급이 조용히 틀리지 않게 지키는 규칙 :
#   - 자기 판정이 있는 파일의 내용이 바뀌면 재사용하지 않고 늘 새 작업으로 넣는다.
#     (A → B → A 로 되돌린 파일에 옛 A 작업을 붙이면, '문서의 최신 결과' 는 여전히 B 라서 등급이 틀림)
#   - 다른 정보시스템 · 저장소 태그가 붙은 판정은 재사용하지 않는다.
#     (N2SF 는 시스템 안의 최고 등급이 시스템 등급 — 사본이 다른 시스템으로 세어지면 등급이 낮게 나옴)
#   - 폴더가 안 열리면 그 아래 파일은 '못 본 것' 이지 '지워진 것' 이 아니다.
#   - 원본은 읽기만 한다 (open 'rb' · stat · scandir 뿐)
#----------------------------------------------------------------------
# 호출 예시
# service = RepoScanService(settings_fn=lambda: settings, job_store_fn=lambda: job_store, db_path_fn=lambda: 'data/x.db',
#                           policy_version_fn=lambda: 'sha256:…', wake_fn=job_worker.wake)
# service.start()
# run, code, message, extra = service.start_scan(root_text='설계팀')
# service.get_scan(run['scan_id'])   # {'status': 'done', 'seen': 10248, 'new': 12, 'changed': 3, ...}
#----------------------------------------------------------------------

import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import stat as stat_module
import threading
import time
import traceback
import unicodedata
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Callable, Iterator, Optional, Tuple

from src.server.job_queue import SQLITE_TIMEOUT_SEC, compute_source_hash, now_iso
from src.server.security import list_scan_roots, validate_scan_root, validate_source_path

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 스캔 상태 값
SCAN_RUNNING = "running"          # 도는 중
SCAN_PAUSED = "paused"            # 시간 창이 끝나 멈춤 (다음 창에 이어감)
SCAN_DONE = "done"                # 끝까지 돎
SCAN_ERROR = "error"              # 폴더를 읽을 수 없음 등
SCAN_INTERRUPTED = "interrupted"  # 서버가 꺼져 끊김 (다시 시작하면 기록을 기준으로 처음부터 비교)
SCAN_STATUS_VALUES = [SCAN_RUNNING, SCAN_PAUSED, SCAN_DONE, SCAN_ERROR, SCAN_INTERRUPTED]

# 스캔이 만든 문서 ID 머리 (app._run_async_job 이 이 머리로 스캔 작업인지 알아봄)
SCAN_DOC_PREFIX = "fs:"
MAX_DOC_ID_CHARS = 200     # 문서 ID 최대 길이 (AsyncClassifyRequest.doc_id 와 같게) — 넘으면 경로 해시로 줄임

TOUCH_BATCH_ROWS = 500     # '이번에도 봤음' 표시를 한 번에 저장할 행 수
MAX_ERRORS_KEPT = 100      # 스캔 하나에 남길 오류 목록 최대 수 (수는 error_count 로 모두 셈)
PROGRESS_SAVE_SEC = 2.0    # 진행 건수를 DB 에 적는 간격(초)
HASH_LOOKAHEAD = 4         # 해시 스레드 하나당 미리 맡겨 둘 파일 수

# 설정 기본값 (settings.yaml 에 REPO_SCAN 절이 없거나 키가 빠져도 이 값으로 동작)
DEFAULT_SCAN_SETTINGS = {
    "ENABLED": False,
    "ROOTS": [],
    "EXCLUDE": ["~$*", "._*", ".DS_Store", "Thumbs.db", "*.tmp", "*/.snapshot/*"],
    "EXTENSIONS": {
        "document": [".pdf", ".hwp", ".hwpx", ".docx", ".xlsx", ".pptx", ".txt", ".zip", ".eml", ".msg"],
        "image": [".jpg", ".png", ".tif"],
        "cad": [".dwg", ".dxf"],
        "video": [".mp4", ".mov"],
        "audio": [".mp3", ".wav", ".m4a"],
    },
    "MAX_FILE_MB": 500,
    "MAX_WORKERS": 2,
    "WINDOW": "",
    "QUEUE_HIGH_WATER": 0.9,
    "REUSE_BY_HASH": True,
    "FULL_HASH_EVERY_N": 0,
    "PRIORITY": 3,
}

# 건수 칸 이름 (scan_runs 컬럼 · 응답 키 공통)
COUNT_KEYS = ["seen", "new", "changed", "removed", "queued", "reused", "skipped", "hashed", "error_count"]

CREATE_SCAN_SQL = [
    # 스캔 한 번에 한 줄
    """
    CREATE TABLE IF NOT EXISTS scan_runs (
        scan_id TEXT PRIMARY KEY,
        root_id TEXT NOT NULL,
        root_path TEXT NOT NULL,
        status TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        started_at TEXT,
        finished_at TEXT,
        seen INTEGER NOT NULL DEFAULT 0,
        new INTEGER NOT NULL DEFAULT 0,
        changed INTEGER NOT NULL DEFAULT 0,
        removed INTEGER NOT NULL DEFAULT 0,
        queued INTEGER NOT NULL DEFAULT 0,
        reused INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0,
        hashed INTEGER NOT NULL DEFAULT 0,
        error_count INTEGER NOT NULL DEFAULT 0,
        skipped_json TEXT NOT NULL DEFAULT '{}',
        errors_json TEXT NOT NULL DEFAULT '[]',
        policy_version TEXT
    )
    """,
    # 파일마다 마지막 상태 한 줄
    # => rel_path      : NFC 로 맞춘 상대 경로 (맥 NFD · 윈도우 NFC 차이로 새 파일처럼 보이지 않게), open_path : 실제로 열 경로
    # => source_doc_id : 이 파일의 등급을 가진 문서 ID (자기 doc_id 이거나, 같은 본문을 먼저 판정한 다른 문서)
    """
    CREATE TABLE IF NOT EXISTS scan_snapshots (
        root_id TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        open_path TEXT NOT NULL,
        source_type TEXT NOT NULL,
        mtime_ns INTEGER NOT NULL,
        size INTEGER NOT NULL,
        file_hash TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        source_doc_id TEXT,
        job_id TEXT,
        request_id TEXT,
        policy_version TEXT,
        last_seen_scan TEXT,
        removed_at TEXT,
        PRIMARY KEY (root_id, rel_path)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_scan_runs_root ON scan_runs(root_id, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_scan_snap_hash ON scan_snapshots(root_id, file_hash)",      # 같은 스캔 안의 사본 찾기
    "CREATE INDEX IF NOT EXISTS idx_scan_snap_doc ON scan_snapshots(doc_id)",                   # 집계에서 지워진 문서 찾기
    "CREATE INDEX IF NOT EXISTS idx_scan_snap_source ON scan_snapshots(source_doc_id)",         # 이 판정에 기대는 파일 찾기
]


#------------------------------------------------------------------
# 서버가 꺼지는 중이라 스캔을 멈춰야 할 때 내는 예외
#------------------------------------------------------------------
class ScanStopped(Exception):
    pass


#------------------------------------------------------------------
# 루트를 읽을 수 없어 스캔을 오류로 끝낼 때 내는 예외 (이때는 삭제 표시를 하지 않음)
#------------------------------------------------------------------
class ScanFailed(Exception):
    pass


#------------------------------------------------------------------
# settings.yaml 의 REPO_SCAN 절을 기본값과 합친다.
# -in : settings:dict = 서버 전체 설정
# -out: scan_settings:dict = DEFAULT_SCAN_SETTINGS 에 설정 값을 덮어쓴 사본
#------------------------------------------------------------------
def merge_scan_settings(settings:dict) -> dict:
    assert settings is not None, f'settings is empty'
    scan_settings = dict(DEFAULT_SCAN_SETTINGS)
    section = settings.get("REPO_SCAN") or {}
    for key, value in section.items():
        if value is not None:   # 값이 빈 키는 기본값 그대로
            scan_settings[key] = value
    return scan_settings


#######################################################################################################
# 시간 창 — "22:00-06:00" 처럼 스캔이 돌아도 되는 시간
#######################################################################################################

#------------------------------------------------------------------
# 시간 창 글자를 (시작 분, 끝 분)으로 바꾼다.
# -in : window_text:str = '22:00-06:00' ('' 이면 언제나 → None)
# -out: window:Optional[tuple] = (1320, 360) (하루를 0~1439 분으로)
#       => 형식이 틀리면 ValueError (조용히 '언제나' 로 바꾸면 업무시간에 돌 수 있음)
#------------------------------------------------------------------
def parse_window(window_text:str) -> Optional[tuple]:
    text = str(window_text or "").strip()
    if text == "":
        return None

    match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", text)
    if match is None:
        raise ValueError(f"REPO_SCAN.WINDOW 형식이 틀렸습니다: '{text}' (예: '22:00-06:00')")
    start_hour, start_minute, end_hour, end_minute = [int(part) for part in match.groups()]   # 글자 4개를 숫자로
    if start_hour > 23 or end_hour > 23 or start_minute > 59 or end_minute > 59:
        raise ValueError(f"REPO_SCAN.WINDOW 시각이 틀렸습니다: '{text}'")

    start_at = start_hour * 60 + start_minute
    end_at = end_hour * 60 + end_minute
    if start_at == end_at:
        raise ValueError(f"REPO_SCAN.WINDOW 의 시작과 끝이 같습니다: '{text}' (언제나 돌리려면 빈 값)")
    return start_at, end_at


#------------------------------------------------------------------
# 지금이 시간 창 안인지 (끝 시각은 포함하지 않음 : 06:00 이면 창 밖)
# -in : now:datetime = 지금(서버 장비의 현지 시각), window:tuple = parse_window() 결과
#------------------------------------------------------------------
def is_in_window(now:datetime, window:Optional[tuple]) -> bool:
    if window is None:
        return True
    start_at, end_at = window
    minute_of_day = now.hour * 60 + now.minute
    if start_at < end_at:   # 같은 날 안 (09:00-18:00)
        return start_at <= minute_of_day < end_at
    return minute_of_day >= start_at or minute_of_day < end_at   # 자정을 넘음 (22:00-06:00)


#------------------------------------------------------------------
# 다음에 창이 열리는 시각
#------------------------------------------------------------------
def next_window_start(now:datetime, window:tuple) -> datetime:
    start_at = window[0]
    candidate = now.replace(hour=start_at // 60, minute=start_at % 60, second=0, microsecond=0)
    if candidate <= now:
        candidate = candidate + timedelta(days=1)
    return candidate


#######################################################################################################
# 폴더 순회
#######################################################################################################

#------------------------------------------------------------------
# 확장자 → 입력 유형 표를 만든다. {'document': ['.pdf']} → {'.pdf': 'document'}
#------------------------------------------------------------------
def build_extension_map(extensions:dict) -> dict:
    extension_map:dict = {}
    for source_type, extension_list in (extensions or {}).items():
        for extension in extension_list or []:
            extension_map[str(extension).lower()] = source_type
    return extension_map


#------------------------------------------------------------------
# 제외 패턴에 걸리는지 본다.
# => 이름만('~$*') 또는 경로('*/백업/*') 둘 다 됨. 대소문자는 가리지 않고, 한글은 NFC 로 맞춰 비교.
# -in : name:str = '~$보고서.docx', rel_path:str = '2026/~$보고서.docx'
# -in : patterns:list = NFC · 소문자로 바꿔 둔 패턴
# -option : is_dir:bool = True 면 폴더 — '*/백업/*' 이 '백업' 폴더 자체에도 걸리게 끝에 '/' 를 붙여 봄
#------------------------------------------------------------------
def is_excluded(name:str, rel_path:str, patterns:list, is_dir:bool=False) -> bool:
    lower_name = name.lower()
    slash_path = "/" + rel_path.lower()   # 맨 위 폴더도 '*/백업/*' 에 걸리도록 앞에 '/'
    if is_dir:
        slash_path = slash_path + "/"
    for pattern in patterns:
        if fnmatch.fnmatchcase(lower_name, pattern) or fnmatch.fnmatchcase(slash_path, pattern):
            return True
    return False


#------------------------------------------------------------------
# 루트 아래를 순회하며 파일마다 하나씩 내놓는다. (파일은 열지 않고 이름 · 크기 · 수정시각만 읽음)
# => 폴더 하나씩 목록을 읽으므로 수십만 파일이어도 전체 목록을 메모리에 올리지 않는다.
# => 심볼릭 링크는 파일 · 폴더 모두 따라가지 않는다 (루트 밖으로 나가는 것을 막음).
# -in : root_path:str = '/Volumes/nas/설계팀', scan_settings:dict = merge_scan_settings() 결과
# -out: item:dict = 셋 중 하나
#       {'kind':'file', 'rel_path', 'open_path', 'source_type', 'mtime_ns', 'size'}
#       {'kind':'skip', 'rel_path', 'reason'}              reason = excluded/unsupported/symlink/too_large/empty/name_collision
#       {'kind':'error', 'rel_path', 'reason'}             이 경로(폴더면 그 아래 전부)를 이번에 못 봄
#       => 루트 자체를 못 열면 ScanFailed
#------------------------------------------------------------------
def walk_root(root_path:str, scan_settings:dict) -> Iterator[dict]:
    extension_map = build_extension_map(scan_settings["EXTENSIONS"])
    max_file_bytes = float(scan_settings["MAX_FILE_MB"]) * 1024 * 1024
    patterns = [unicodedata.normalize("NFC", str(pattern)).lower() for pattern in scan_settings["EXCLUDE"]]   # 비교용으로 맞춤

    pending_dirs:list = [("", root_path)]   # 아직 안 읽은 폴더 (상대 경로, 실제 경로)
    while pending_dirs:
        dir_rel, dir_path = pending_dirs.pop()

        # 1) 폴더 하나의 목록 읽기 (이름순 — 다시 돌려도 같은 순서)
        try:
            with os.scandir(dir_path) as scan_iterator:
                entries = sorted(scan_iterator, key=lambda entry: entry.name)
        except OSError as e:
            if dir_rel == "":
                raise ScanFailed(f"폴더를 열 수 없습니다: {root_path} ({e.strerror})")
            yield {"kind": "error", "rel_path": dir_rel, "reason": f"폴더를 열 수 없음 ({e.strerror})"}
            continue

        # 2) 항목마다 판단
        seen_names:set = set()      # 이 폴더에서 본 이름 (NFC) — 리눅스에서는 NFC · NFD 이름 두 파일이 함께 있을 수 있음
        child_dirs:list = []
        for entry in entries:
            name = unicodedata.normalize("NFC", entry.name)
            rel_path = name if dir_rel == "" else f"{dir_rel}/{name}"
            if name in seen_names:
                yield {"kind": "skip", "rel_path": rel_path, "reason": "name_collision"}
                continue
            seen_names.add(name)

            try:
                entry_stat = entry.stat(follow_symlinks=False)
            except OSError as e:
                yield {"kind": "error", "rel_path": rel_path, "reason": f"정보를 읽을 수 없음 ({e.strerror})"}
                continue

            is_dir = stat_module.S_ISDIR(entry_stat.st_mode)
            if is_excluded(name=name, rel_path=rel_path, patterns=patterns, is_dir=is_dir):
                yield {"kind": "skip", "rel_path": rel_path, "reason": "excluded"}   # 폴더면 통째로 1건
            elif stat_module.S_ISLNK(entry_stat.st_mode):
                yield {"kind": "skip", "rel_path": rel_path, "reason": "symlink"}
            elif is_dir:
                child_dirs.append((rel_path, entry.path))
            else:
                yield _file_item(entry_path=entry.path, name=name, rel_path=rel_path, entry_stat=entry_stat,
                                 extension_map=extension_map, max_file_bytes=max_file_bytes)

        # 3) 하위 폴더는 이름순으로 다음에 (뒤에서 꺼내므로 거꾸로 넣음)
        for child_dir in reversed(child_dirs):
            pending_dirs.append(child_dir)


#------------------------------------------------------------------
# 파일 하나를 '넣을 파일' 또는 '건너뜀' 으로 나눈다. (walk_root 도우미)
#------------------------------------------------------------------
def _file_item(entry_path:str, name:str, rel_path:str, entry_stat, extension_map:dict, max_file_bytes:float) -> dict:
    extension = os.path.splitext(name)[1].lower()
    source_type = extension_map.get(extension)
    is_regular = stat_module.S_ISREG(entry_stat.st_mode)   # 소켓 · 장치 파일은 열면 멈출 수 있어 제외
    if source_type is None or not is_regular:
        return {"kind": "skip", "rel_path": rel_path, "reason": "unsupported"}
    if entry_stat.st_size == 0:
        return {"kind": "skip", "rel_path": rel_path, "reason": "empty"}
    if entry_stat.st_size > max_file_bytes:
        return {"kind": "skip", "rel_path": rel_path, "reason": "too_large"}
    return {"kind": "file", "rel_path": rel_path, "open_path": entry_path, "source_type": source_type,
            "mtime_ns": entry_stat.st_mtime_ns, "size": entry_stat.st_size}


#------------------------------------------------------------------
# 문서 ID 를 만든다. 'fs:<루트 ID>:<상대 경로>' (너무 길면 경로 대신 해시)
#------------------------------------------------------------------
def make_doc_id(root_id:str, rel_path:str) -> str:
    doc_id = f"{SCAN_DOC_PREFIX}{root_id}:{rel_path}"
    if len(doc_id) <= MAX_DOC_ID_CHARS:
        return doc_id
    path_hash = hashlib.sha256(rel_path.encode("utf-8", "surrogatepass")).hexdigest()[:32]
    return f"{SCAN_DOC_PREFIX}{root_id}:h-{path_hash}"


#------------------------------------------------------------------
# 파일 해시를 계산하고, 읽는 동안 파일이 바뀌지 않았는지 확인한다. (해시 스레드에서 돎)
# -in : item:dict = walk_root 의 file 항목
# -out: file_hash:str = 'sha256:…' (실패 · 쓰는 중이면 '')
# -out: problem:str = '' 이면 정상, 'changing' = 쓰는 중, 그 밖 = 오류 설명
#------------------------------------------------------------------
def hash_stable(item:dict) -> Tuple[str, str]:
    file_hash, message = compute_source_hash(path=item["open_path"])
    if not file_hash:
        return "", message or "파일을 읽을 수 없음"
    try:
        after_stat = os.stat(item["open_path"], follow_symlinks=False)
    except OSError as e:
        return "", f"파일을 읽을 수 없음 ({e.strerror})"
    is_same = after_stat.st_mtime_ns == item["mtime_ns"] and after_stat.st_size == item["size"]
    if not is_same:
        return "", "changing"
    return file_hash, ""


#######################################################################################################
# ScanStore 클래스 — 스캔 기록 · 파일 기록 (결과 DB 와 같은 파일의 scan_runs · scan_snapshots)
#   => 같은 파일에 두는 이유 : 작업(classify_jobs) · 결과(classify_results)와 묶어(JOIN) 봐야 하고,
#      지워진 파일을 N2SF 집계에서 빼는 것도 한 쿼리로 끝난다.
#######################################################################################################
class ScanStore:

    #######################################################################################################
    # __init__
    # -in : db_path:str = 결과 DB 경로
    #######################################################################################################
    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        conn = self.connect()
        try:
            for create_sql in CREATE_SCAN_SQL:
                conn.execute(create_sql)
            conn.commit()
        finally:
            conn.close()

    #######################################################################################################
    # connect — DB 연결 (쓰고 나서 꼭 close). 스캔 스레드는 하나를 열어 끝까지 씀
    #######################################################################################################
    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=SQLITE_TIMEOUT_SEC)
        conn.row_factory = sqlite3.Row
        return conn

    #######################################################################################################
    # recover_interrupted — 서버가 꺼져 끊긴 스캔을 interrupted 로 바꿈 (서버 시작 때)
    #######################################################################################################
    def recover_interrupted(self) -> int:
        conn = self.connect()
        try:
            cursor = conn.execute("UPDATE scan_runs SET status = ?, finished_at = ? WHERE status IN (?, ?)",
                                  (SCAN_INTERRUPTED, now_iso(), SCAN_RUNNING, SCAN_PAUSED))
            conn.commit()
            return cursor.rowcount
        finally:
            conn.close()

    #######################################################################################################
    # insert_run · save_run — 스캔 한 줄 만들기 · 상태와 건수 저장
    # -in : run:dict = {scan_id, root_id, root_path, status, message, started_at, finished_at, 건수…, skipped_detail, errors, policy_version}
    #######################################################################################################
    def insert_run(self, run:dict):
        conn = self.connect()
        try:
            conn.execute("INSERT INTO scan_runs (scan_id, root_id, root_path, status, started_at, policy_version) VALUES (?, ?, ?, ?, ?, ?)",
                         (run["scan_id"], run["root_id"], run["root"], run["status"], run["started_at"], run["policy_version"]))
            conn.commit()
        finally:
            conn.close()

    def save_run(self, conn, run:dict):
        count_sql = ", ".join([f"{key} = ?" for key in COUNT_KEYS])   # 칸 이름은 상수, 값은 ? 바인딩
        values = [run[key] for key in COUNT_KEYS]
        conn.execute(f"UPDATE scan_runs SET status = ?, message = ?, finished_at = ?, skipped_json = ?, errors_json = ?, {count_sql} WHERE scan_id = ?",
                     [run["status"], run["message"], run["finished_at"], json.dumps(run["skipped_detail"]),
                      json.dumps(run["errors"], ensure_ascii=False)] + values + [run["scan_id"]])
        conn.commit()

    #######################################################################################################
    # get_run · list_runs — 스캔 조회
    # -out: run:dict 또는 None / (runs:list, total:int)
    #######################################################################################################
    def _row_to_run(self, row) -> dict:
        run = dict(row)
        run["root"] = run.pop("root_path")
        run["skipped_detail"] = json.loads(run.pop("skipped_json"))
        run["errors"] = json.loads(run.pop("errors_json"))
        run["waiting_queue"] = False   # 도는 중이면 서비스가 메모리 값으로 덮어씀
        return run

    def get_run(self, scan_id:str) -> Optional[dict]:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM scan_runs WHERE scan_id = ?", (scan_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return self._row_to_run(row)

    def list_runs(self, root_id:str="", status:str="", limit:int=50, offset:int=0) -> Tuple[list, int]:
        conditions:list = []
        params:list = []
        if root_id:
            conditions.append("root_id = ?")
            params.append(root_id)
        if status:
            conditions.append("status = ?")
            params.append(status)
        where_sql = ""
        if conditions:
            where_sql = " WHERE " + " AND ".join(conditions)

        conn = self.connect()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM scan_runs{where_sql}", params).fetchone()[0]
            rows = conn.execute(f"SELECT * FROM scan_runs{where_sql} ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?",
                                params + [limit, offset]).fetchall()
        finally:
            conn.close()
        return [self._row_to_run(row) for row in rows], total   # 행마다 dict 로

    #######################################################################################################
    # count_finished — 이 루트를 끝까지 돈 횟수 (FULL_HASH_EVERY_N 용)
    #######################################################################################################
    def count_finished(self, conn, root_id:str) -> int:
        return conn.execute("SELECT COUNT(*) FROM scan_runs WHERE root_id = ? AND status = ?", (root_id, SCAN_DONE)).fetchone()[0]

    def count_live(self, conn, root_id:str) -> int:
        return conn.execute("SELECT COUNT(*) FROM scan_snapshots WHERE root_id = ? AND removed_at IS NULL", (root_id,)).fetchone()[0]

    #######################################################################################################
    # 파일 기록 읽기 · 쓰기
    #######################################################################################################
    def get_snapshot(self, conn, root_id:str, rel_path:str) -> Optional[dict]:
        row = conn.execute("SELECT * FROM scan_snapshots WHERE root_id = ? AND rel_path = ?", (root_id, rel_path)).fetchone()
        if row is None:
            return None
        return dict(row)

    # 파일 한 줄을 통째로 저장 (있으면 덮어씀)
    def put_snapshot(self, conn, snapshot:dict):
        columns = ["root_id", "rel_path", "open_path", "source_type", "mtime_ns", "size", "file_hash", "doc_id", "source_doc_id",
                   "job_id", "request_id", "policy_version", "last_seen_scan", "removed_at"]
        placeholders = ",".join(["?"] * len(columns))
        values = [snapshot[column] for column in columns]
        conn.execute(f"INSERT OR REPLACE INTO scan_snapshots ({','.join(columns)}) VALUES ({placeholders})", values)
        conn.commit()

    # '이번 스캔에서도 봤음' 을 모아서 저장
    def touch_many(self, conn, root_id:str, scan_id:str, rel_paths:list):
        if not rel_paths:
            return
        rows = [(scan_id, root_id, rel_path) for rel_path in rel_paths]   # 바인딩 값 묶음
        conn.executemany("UPDATE scan_snapshots SET last_seen_scan = ? WHERE root_id = ? AND rel_path = ?", rows)
        conn.commit()

    # 못 연 경로와 그 아래 파일을 '봤음' 으로 둠 (삭제로 오판하지 않게)
    # => '폴더/' 로 시작하는 이름은 글자 순서로 '폴더/' 이상 '폴더0' 미만 ('0' 은 '/' 바로 다음 글자) — 기본 키 색인을 씀
    def touch_under(self, conn, root_id:str, scan_id:str, rel_path:str):
        conn.execute("UPDATE scan_snapshots SET last_seen_scan = ? WHERE root_id = ? AND (rel_path = ? OR (rel_path >= ? AND rel_path < ?))",
                     (scan_id, root_id, rel_path, rel_path + "/", rel_path + "0"))
        conn.commit()

    # 이번에 못 본 파일을 삭제됨으로 표시 (정상 종료한 스캔에서만 부를 것)
    def mark_removed(self, conn, root_id:str, scan_id:str) -> int:
        cursor = conn.execute("UPDATE scan_snapshots SET removed_at = ? WHERE root_id = ? AND removed_at IS NULL AND last_seen_scan IS NOT ?",
                              (now_iso(), root_id, scan_id))
        conn.commit()
        return cursor.rowcount

    #######################################################################################################
    # find_waiting_twin — 같은 루트에서 같은 본문으로 '처리를 기다리는' 파일을 찾는다 (같은 스캔 안의 사본)
    # -out: {doc_id, job_id} 또는 None
    #######################################################################################################
    def find_waiting_twin(self, conn, root_id:str, file_hash:str, source_type:str, policy_version:str, doc_id:str) -> Optional[dict]:
        row = conn.execute(
            "SELECT s.doc_id, s.job_id FROM scan_snapshots s JOIN classify_jobs j ON j.job_id = s.job_id "
            "WHERE s.root_id = ? AND s.file_hash = ? AND s.source_type = ? AND s.policy_version IS ? AND s.removed_at IS NULL "
            "AND s.source_doc_id = s.doc_id AND s.doc_id != ? AND j.status IN ('queued', 'running') LIMIT 1",
            (root_id, file_hash, source_type, policy_version, doc_id)).fetchone()
        if row is None:
            return None
        return dict(row)

    #######################################################################################################
    # find_reusable — 같은 본문 · 유형 · 정책 · 태그의 성공 결과를 찾는다 (US3, FR-007)
    # => ResultStore.find_by_hash 를 쓰지 않는 이유 : 태그 비교와 '그 문서의 최신 결과인지' 확인이 함께 필요함
    #    (원본이 그 뒤에 바뀌었으면 옛 판정에 연결하지 않음)
    # -out: {request_id, doc_id} 또는 None
    #######################################################################################################
    def find_reusable(self, conn, file_hash:str, source_type:str, policy_version:str, root:dict) -> Optional[dict]:
        rows = conn.execute(
            "SELECT id, request_id, doc_id FROM classify_results WHERE content_sha256 = ? AND status = 'success' "
            "AND source_type = ? AND policy_version = ? AND system_id IS ? AND repository IS ? ORDER BY id DESC LIMIT 20",
            (file_hash[len("sha256:"):], source_type, policy_version, root["system_id"], root["repository"])).fetchall()
        for row in rows:
            if not row["doc_id"]:
                return {"request_id": row["request_id"], "doc_id": None}   # 문서 ID 없는 결과 (동기 /classify)
            latest_id = conn.execute("SELECT MAX(id) FROM classify_results WHERE doc_id = ?", (row["doc_id"],)).fetchone()[0]
            # 그 문서가 스캔 파일이고 내용이 이미 바뀌었으면(새 판정을 기다리는 중) 옛 판정이므로 쓰지 않음
            changed_row = conn.execute("SELECT 1 FROM scan_snapshots WHERE doc_id = ? AND removed_at IS NULL AND file_hash != ?",
                                       (row["doc_id"], file_hash)).fetchone()
            if latest_id == row["id"] and changed_row is None:
                return {"request_id": row["request_id"], "doc_id": row["doc_id"]}
        return None

    #######################################################################################################
    # fill_request_ids — 끝난 작업의 결과 번호를 파일 기록에 채움
    #######################################################################################################
    def fill_request_ids(self, conn, root_id:str):
        conn.execute(
            "UPDATE scan_snapshots SET request_id = (SELECT j.request_id FROM classify_jobs j WHERE j.job_id = scan_snapshots.job_id) "
            "WHERE root_id = ? AND request_id IS NULL AND job_id IN (SELECT job_id FROM classify_jobs WHERE status = 'done')", (root_id,))
        conn.commit()

    #######################################################################################################
    # list_needs_queue — 연결해 둔 판정이 더는 맞지 않아 자기 작업이 필요한 파일
    # => 1) 다른 문서의 판정을 빌렸는데 그 문서의 내용이 바뀜 (파일 기록 또는 최신 결과의 해시가 다름)
    #    2) 빌린 문서가 지워졌고 정책도 바뀜 (옛 경로는 /reclassify 로 다시 판정할 수 없음)
    #    3) retry_failed 면 작업이 실패로 끝난 파일
    # -out: snapshots:list
    #######################################################################################################
    def list_needs_queue(self, conn, root_id:str, policy_version:str, retry_failed:bool) -> list:
        borrowed_sql = "s.source_doc_id IS NOT NULL AND s.source_doc_id != s.doc_id"
        source_changed_sql = (
            "(EXISTS (SELECT 1 FROM scan_snapshots d WHERE d.doc_id = s.source_doc_id AND d.removed_at IS NULL AND d.file_hash != s.file_hash) "
            "OR ((s.job_id IS NULL OR j.status IN ('done', 'error')) AND EXISTS (SELECT 1 FROM classify_results r "
            "WHERE r.id = (SELECT MAX(id) FROM classify_results WHERE doc_id = s.source_doc_id) "
            "AND r.status = 'success' AND r.content_sha256 != substr(s.file_hash, 8))))")   # 8 = 'sha256:' 다음 글자
        source_gone_sql = ("(s.policy_version IS NOT ? AND EXISTS (SELECT 1 FROM scan_snapshots d "
                           "WHERE d.doc_id = s.source_doc_id AND d.removed_at IS NOT NULL))")
        failed_sql = ""
        if retry_failed:
            failed_sql = " OR j.status = 'error'"
        rows = conn.execute(
            "SELECT s.* FROM scan_snapshots s LEFT JOIN classify_jobs j ON j.job_id = s.job_id "
            f"WHERE s.root_id = ? AND s.removed_at IS NULL AND (({borrowed_sql} AND ({source_changed_sql} OR {source_gone_sql})){failed_sql}) "
            "ORDER BY s.rel_path", (root_id, policy_version)).fetchall()
        return [dict(row) for row in rows]   # 행마다 dict 로

    #######################################################################################################
    # get_classify_counts — 이 루트에 지금 있는 파일들의 판정 상태 (스캔이 끝난 뒤 판정이 얼마나 됐는지)
    # -out: {'waiting': 5, 'done': 9870, 'error': 3}
    #######################################################################################################
    def get_classify_counts(self, root_id:str) -> dict:
        counts:dict = {"waiting": 0, "done": 0, "error": 0}
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT CASE WHEN s.job_id IS NULL OR j.status = 'done' THEN 'done' WHEN j.status = 'error' THEN 'error' ELSE 'waiting' END AS state, "
                "COUNT(*) AS file_count FROM scan_snapshots s LEFT JOIN classify_jobs j ON j.job_id = s.job_id "
                "WHERE s.root_id = ? AND s.removed_at IS NULL GROUP BY state", (root_id,)).fetchall()
        finally:
            conn.close()
        for row in rows:
            counts[row["state"]] = row["file_count"]
        return counts


#######################################################################################################
# ScanRunner 클래스 — 스캔 한 번 (스레드 하나에서 run() 을 끝까지 돎)
#######################################################################################################
class ScanRunner:

    #######################################################################################################
    # __init__
    # -in : service:RepoScanService = 설정 · 작업 저장소 · 시계를 빌려 씀
    # -in : root:dict = {root_id, name, path, system_id, repository}
    # -in : run:dict = 진행 상태 (service.get_scan 이 읽는 메모리 값)
    # -option : force:bool = True 면 시간 창을 무시, retry_failed:bool = True 면 실패한 파일을 다시 넣음
    #######################################################################################################
    def __init__(self, service, root:dict, run:dict, force:bool=False, retry_failed:bool=False):
        self.service = service
        self.store:ScanStore = service.store
        self.root = root
        self.run_state = run
        self.force = force
        self.retry_failed = retry_failed
        self.scan_settings = service.scan_settings()   # 도는 동안 규칙이 바뀌지 않게 시작할 때 값으로 고정
        self.window = parse_window(self.scan_settings["WINDOW"])
        self.conn = None                # 스캔 스레드가 쓰는 DB 연결
        self.touched:list = []          # '봤음' 표시를 기다리는 경로
        self.last_saved_at = 0.0        # 진행 건수를 마지막으로 저장한 때

    #######################################################################################################
    # run — 스캔 본체. 어떤 오류가 나도 상태를 남기고 끝낸다.
    #######################################################################################################
    def run(self):
        run = self.run_state
        try:
            self.conn = self.store.connect()
            root_identity = self._root_identity()

            # 1) 순회하며 새 파일 · 바뀐 파일을 큐에 넣음
            self._walk_and_place()

            # 2) 도는 동안 마운트가 풀리지 않았는지 확인한 뒤에만 삭제 표시
            self._check_root_still_there(root_identity=root_identity)
            run["removed"] = self.store.mark_removed(conn=self.conn, root_id=self.root["root_id"], scan_id=run["scan_id"])

            # 3) 근거를 잃은 사본 · (요청했으면) 실패한 파일을 다시 넣음
            self.store.fill_request_ids(conn=self.conn, root_id=self.root["root_id"])
            self._requeue_files()
            run["status"] = SCAN_DONE
        except ScanStopped:
            run["status"] = SCAN_INTERRUPTED
        except ScanFailed as e:
            run["status"] = SCAN_ERROR
            run["message"] = str(e)
        except Exception as e:
            print(f"[error]ScanRunner.run=>{e}")
            traceback.print_exc()
            run["status"] = SCAN_ERROR
            run["message"] = f"스캔 중 예상하지 못한 오류: {e}"
        finally:
            self._finish()

    #######################################################################################################
    # _finish — 끝난 상태를 저장하고 연결을 닫음
    #######################################################################################################
    def _finish(self):
        run = self.run_state
        run["waiting_queue"] = False
        run["finished_at"] = now_iso()
        try:
            if self.conn is None:
                self.conn = self.store.connect()
            self.store.save_run(conn=self.conn, run=run)
            self.conn.close()
        except Exception as e:
            print(f"[error]ScanRunner._finish=>{e}")
        print(f"*[scan] {run['scan_id']} {run['status']} 본 파일 {run['seen']} · 새 {run['new']} · 바뀜 {run['changed']} · "
              f"삭제 {run['removed']} · 큐 {run['queued']} · 재사용 {run['reused']} · 건너뜀 {run['skipped']} · 오류 {run['error_count']}")

    #######################################################################################################
    # 루트 확인 — 못 열거나, 비어 있거나, 도는 동안 다른 폴더로 바뀌면 오류 (삭제로 오판하지 않게)
    #######################################################################################################
    def _root_identity(self) -> tuple:
        try:
            root_stat = os.stat(self.root["path"], follow_symlinks=False)
        except OSError as e:
            raise ScanFailed(f"폴더를 열 수 없습니다: {self.root['path']} ({e.strerror})")
        return root_stat.st_dev, root_stat.st_ino   # 장치 번호 · 파일 번호 (마운트가 풀리면 달라짐)

    def _check_root_still_there(self, root_identity:tuple):
        if self._root_identity() != root_identity:
            raise ScanFailed("스캔하는 동안 폴더의 마운트가 바뀌었습니다. 연결을 확인하고 다시 스캔하세요.")
        # 리눅스는 마운트가 풀린 자리가 빈 폴더로 보임 → 파일이 있던 루트에서 한 건도 못 봤으면 끊긴 것으로 봄
        # (빈 자리에 .DS_Store 같은 파일만 생기기도 하므로 건너뛴 파일이 있어도 끊긴 것으로 봄)
        saw_nothing = self.run_state["seen"] == 0
        if saw_nothing and self.store.count_live(conn=self.conn, root_id=self.root["root_id"]) > 0:
            raise ScanFailed("파일이 있던 폴더에서 스캔할 파일을 하나도 찾지 못했습니다. 공유폴더 연결이 끊겼는지 확인하세요 (삭제로 처리하지 않았습니다).")

    #######################################################################################################
    # _walk_and_place — 순회 → (기록 비교) → 해시 → 배치
    # => 해시는 스레드 MAX_WORKERS 개가 나눠 하고, 결과는 순회 순서대로 이 스레드가 처리한다.
    #    (순서를 지켜야 '먼저 본 파일만 큐, 사본은 재사용' 이 늘 같은 결과가 됨)
    #######################################################################################################
    def _walk_and_place(self):
        run = self.run_state
        root_id = self.root["root_id"]
        worker_count = max(1, int(self.scan_settings["MAX_WORKERS"]))
        is_full_hash_turn = self._is_full_hash_turn()
        waiting_hashes:deque = deque()   # (item, snapshot, future) 순회 순서대로

        executor = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="moai-scan-hash")
        try:
            for item in walk_root(root_path=self.root["path"], scan_settings=self.scan_settings):
                self._wait_for_window()
                self._save_progress()
                if item["kind"] == "skip":
                    self._add_skip(reason=item["reason"])
                    continue
                if item["kind"] == "error":
                    self._add_error(rel_path=item["rel_path"], reason=item["reason"])
                    self.store.touch_under(conn=self.conn, root_id=root_id, scan_id=run["scan_id"], rel_path=item["rel_path"])
                    continue

                # 1) 지난 기록과 같으면 파일을 열지 않음 (FR-005)
                run["seen"] += 1
                snapshot = self.store.get_snapshot(conn=self.conn, root_id=root_id, rel_path=item["rel_path"])
                if not is_full_hash_turn and self._is_same_stat(item=item, snapshot=snapshot):
                    self._touch(rel_path=item["rel_path"])
                    continue

                # 2) 새 파일 · 바뀐 파일만 해시를 맡김 (너무 많이 쌓이지 않게 앞에서부터 처리)
                waiting_hashes.append((item, snapshot, executor.submit(hash_stable, item)))
                if len(waiting_hashes) >= worker_count * HASH_LOOKAHEAD:
                    self._handle_hashed(*waiting_hashes.popleft())
            while waiting_hashes:
                self._handle_hashed(*waiting_hashes.popleft())
            self._flush_touched()
        finally:
            executor.shutdown(wait=True, cancel_futures=True)   # 멈출 때 남은 해시는 취소

    # 이번이 '전부 다시 해시' 하는 회차인지 (FULL_HASH_EVERY_N = 0 이면 안 함)
    def _is_full_hash_turn(self) -> bool:
        every_n = int(self.scan_settings["FULL_HASH_EVERY_N"])
        if every_n <= 0:
            return False
        turn = self.store.count_finished(conn=self.conn, root_id=self.root["root_id"]) + 1   # 이번이 몇 번째인지
        return turn % every_n == 0

    # 지난 기록과 수정시각 · 크기가 같은지 (지워졌다 다시 나타난 파일은 다시 확인)
    def _is_same_stat(self, item:dict, snapshot:Optional[dict]) -> bool:
        if snapshot is None or snapshot["removed_at"] is not None:
            return False
        return snapshot["mtime_ns"] == item["mtime_ns"] and snapshot["size"] == item["size"]

    #######################################################################################################
    # _handle_hashed — 해시가 끝난 파일 하나를 처리 (기록만 고침 · 연결 · 큐)
    #######################################################################################################
    def _handle_hashed(self, item:dict, snapshot:Optional[dict], future):
        run = self.run_state
        file_hash, problem = future.result()
        run["hashed"] += 1

        # 1) 못 읽었거나 쓰는 중 → 이번 회는 넘어가고 다음 회에 다시 봄 (기록이 있으면 삭제로 보지 않게 '봤음' 표시)
        if problem:
            self._touch(rel_path=item["rel_path"])
            if problem == "changing":
                self._add_skip(reason="changing")
            else:
                self._add_error(rel_path=item["rel_path"], reason=problem)
            return

        # 2) 새 파일인지 바뀐 파일인지 세기
        is_back_or_new = snapshot is None or snapshot["removed_at"] is not None
        is_same_content = snapshot is not None and snapshot["file_hash"] == file_hash
        if is_back_or_new:
            run["new"] += 1
        elif is_same_content and self._is_same_stat(item=item, snapshot=snapshot):
            self._touch(rel_path=item["rel_path"])   # 전체 해시 회차에서 확인만 한 파일
            return
        else:
            run["changed"] += 1

        # 3) 내용이 그대로면(touch · 다시 나타남) 기록만 고침
        if is_same_content:
            updated = dict(snapshot)
            updated.update({"open_path": item["open_path"], "source_type": item["source_type"], "mtime_ns": item["mtime_ns"],
                            "size": item["size"], "last_seen_scan": run["scan_id"], "removed_at": None})
            self.store.put_snapshot(conn=self.conn, snapshot=updated)
            run["reused"] += 1
            return

        # 4) 내용이 다르면 연결하거나 큐에 넣음
        self._place(item=item, file_hash=file_hash, snapshot=snapshot)

    #######################################################################################################
    # _place — 파일 하나를 이미 있는 판정에 연결하거나 작업 큐에 넣고 기록을 저장
    # => 자기 판정이 있던 파일(has_own_result)은 늘 새 작업 : 문서의 '최신 결과' 가 지금 내용의 것이어야 하므로
    # -in : item:dict = {rel_path, open_path, source_type, mtime_ns, size}
    # -in : snapshot:Optional[dict] = 지난 기록 (없으면 None)
    #######################################################################################################
    def _place(self, item:dict, file_hash:str, snapshot:Optional[dict]):
        run = self.run_state
        root_id = self.root["root_id"]
        doc_id = make_doc_id(root_id=root_id, rel_path=item["rel_path"])
        policy_version = self.service.policy_version_fn()
        has_own_result = snapshot is not None and snapshot["source_doc_id"] == doc_id

        new_snapshot = {
            "root_id": root_id, "rel_path": item["rel_path"], "open_path": item["open_path"], "source_type": item["source_type"],
            "mtime_ns": item["mtime_ns"], "size": item["size"], "file_hash": file_hash, "doc_id": doc_id, "source_doc_id": doc_id,
            "job_id": None, "request_id": None, "policy_version": policy_version, "last_seen_scan": run["scan_id"], "removed_at": None,
        }

        # 1) 같은 본문을 이미 판정했거나 판정을 기다리는 중이면 연결
        #    (기다리는 쪽을 먼저 봄 : 그 사이 끝나도 결과 조회에서 잡힘. 거꾸로 보면 둘 다 놓칠 수 있음)
        if self.scan_settings["REUSE_BY_HASH"] and not has_own_result:
            twin = self.store.find_waiting_twin(conn=self.conn, root_id=root_id, file_hash=file_hash, source_type=item["source_type"],
                                                policy_version=policy_version, doc_id=doc_id)
            if twin is None:
                twin = self.store.find_reusable(conn=self.conn, file_hash=file_hash, source_type=item["source_type"],
                                                policy_version=policy_version, root=self.root)
            if twin is not None:
                new_snapshot["source_doc_id"] = twin["doc_id"]
                new_snapshot["job_id"] = twin.get("job_id")
                new_snapshot["request_id"] = twin.get("request_id")
                self.store.put_snapshot(conn=self.conn, snapshot=new_snapshot)
                run["reused"] += 1
                return

        # 2) 작업 큐에 넣음 (처음 보는 파일만 중복 확인 — 서버가 꺼져 기록을 못 남긴 작업을 다시 만들지 않게)
        job, deduplicated = self._enqueue(doc_id=doc_id, source_type=item["source_type"], path=item["open_path"], file_hash=file_hash,
                                          policy_version=policy_version, allow_dedup=snapshot is None)
        if job is None:
            self._add_error(rel_path=item["rel_path"], reason="작업을 저장하지 못함")
            self._touch(rel_path=item["rel_path"])
            return
        new_snapshot["job_id"] = job["job_id"]
        self.store.put_snapshot(conn=self.conn, snapshot=new_snapshot)
        if deduplicated:
            run["reused"] += 1
        else:
            run["queued"] += 1

    #######################################################################################################
    # _enqueue — 대기열에 자리가 날 때까지 기다렸다가 작업을 넣음 (429 로 실패하지 않음)
    # -out: job:Optional[dict] (DB 오류면 None), deduplicated:bool
    #######################################################################################################
    def _enqueue(self, doc_id:str, source_type:str, path:str, file_hash:str, policy_version:str, allow_dedup:bool) -> Tuple[Optional[dict], bool]:
        # 0) 넣기 직전에 허용 폴더를 다시 확인 (security.py 규칙과 같은 문)
        path_ok, path_message = validate_source_path(path=path, settings=self.service.settings_fn() or {})
        if not path_ok:
            print(f"[error]ScanRunner._enqueue=>{path_message}")
            return None, False

        options:dict = {}
        for tag_name in ["system_id", "repository"]:   # 루트에 적은 태그를 결과에 붙임 (MD-015 집계)
            if self.root[tag_name]:
                options[tag_name] = self.root[tag_name]

        while True:
            self._wait_for_queue()
            job, deduplicated, error = self.service.require_job_store().enqueue(
                doc_id=doc_id, source_type=source_type, path=path, file_hash=file_hash, options=options, callback_url=None,
                priority=int(self.scan_settings["PRIORITY"]), max_queue=self._max_queue(), policy_hash=policy_version,
                allow_dedup=allow_dedup)
            if error == 1001:   # 그 사이 다른 요청이 대기열을 채움 → 다시 기다림
                self._sleep()
                continue
            if error != 0:
                return None, False
            self.service.wake_fn()
            return job, deduplicated

    #######################################################################################################
    # _requeue_files — 연결해 둔 판정이 맞지 않는 사본 · 실패한 파일을 다시 넣음
    #######################################################################################################
    def _requeue_files(self):
        policy_version = self.service.policy_version_fn()
        snapshots = self.store.list_needs_queue(conn=self.conn, root_id=self.root["root_id"], policy_version=policy_version,
                                                retry_failed=self.retry_failed)
        for snapshot in snapshots:
            self._wait_for_window()
            self._save_progress()
            self._place(item=snapshot, file_hash=snapshot["file_hash"], snapshot=snapshot)

    #######################################################################################################
    # 기다리기 — 시간 창 · 대기열 (둘 다 서버가 꺼지면 ScanStopped)
    #######################################################################################################
    def _sleep(self):
        if self.service.stop_event.wait(timeout=self.service.poll_sec):
            raise ScanStopped()

    def _wait_for_window(self):
        if self.service.stop_event.is_set():
            raise ScanStopped()
        run = self.run_state
        if self.force or is_in_window(now=self.service.now_fn(), window=self.window):
            return
        run["status"] = SCAN_PAUSED
        self._save_progress(at_once=True)
        print(f"*[scan] {run['scan_id']} 시간 창이 끝나 멈춤 (다음 창에 이어감)")
        while not is_in_window(now=self.service.now_fn(), window=self.window):
            self._sleep()
        run["status"] = SCAN_RUNNING
        self._save_progress(at_once=True)

    def _max_queue(self) -> int:
        async_settings = (self.service.settings_fn() or {}).get("ASYNC") or {}
        return int(async_settings.get("MAX_QUEUE", 1000))

    def _wait_for_queue(self):
        run = self.run_state
        while True:
            self._wait_for_window()
            limit = max(1, int(self._max_queue() * float(self.scan_settings["QUEUE_HIGH_WATER"])))   # 문서중앙화 요청 자리를 남김
            if self.service.require_job_store().count_queued() < limit:
                run["waiting_queue"] = False
                return
            run["waiting_queue"] = True
            self._save_progress()
            self._sleep()

    #######################################################################################################
    # 기록 도우미
    #######################################################################################################
    def _add_skip(self, reason:str):
        run = self.run_state
        run["skipped"] += 1
        run["skipped_detail"][reason] = run["skipped_detail"].get(reason, 0) + 1

    def _add_error(self, rel_path:str, reason:str):
        run = self.run_state
        run["error_count"] += 1
        if len(run["errors"]) < MAX_ERRORS_KEPT:
            run["errors"].append({"path": rel_path, "reason": reason})

    def _touch(self, rel_path:str):
        self.touched.append(rel_path)
        if len(self.touched) >= TOUCH_BATCH_ROWS:
            self._flush_touched()

    def _flush_touched(self):
        self.store.touch_many(conn=self.conn, root_id=self.root["root_id"], scan_id=self.run_state["scan_id"], rel_paths=self.touched)
        self.touched = []

    def _save_progress(self, at_once:bool=False):
        is_due = time.time() - self.last_saved_at >= PROGRESS_SAVE_SEC
        if at_once or is_due:
            self.store.save_run(conn=self.conn, run=self.run_state)
            self.last_saved_at = time.time()


#######################################################################################################
# RepoScanService 클래스 — 스캔 시작 · 조회 · 서버 시작/종료 처리 (app.py 가 하나 만듦)
#######################################################################################################
class RepoScanService:

    #######################################################################################################
    # __init__
    # -in : settings_fn:Callable = 서버 설정, job_store_fn:Callable = JobStore 또는 None(ASYNC 꺼짐)
    # -in : db_path_fn:Callable = 결과 DB 경로, policy_version_fn:Callable = 지금 정책 지문
    # -in : wake_fn:Callable = 워커 깨우기
    # -option : now_fn:Callable = 현재 시각 (시험에서 바꿈, default=datetime.now)
    #######################################################################################################
    def __init__(self, settings_fn:Callable, job_store_fn:Callable, db_path_fn:Callable, policy_version_fn:Callable,
                 wake_fn:Callable, now_fn:Callable=datetime.now):
        self.settings_fn = settings_fn
        self.job_store_fn = job_store_fn
        self.db_path_fn = db_path_fn
        self.policy_version_fn = policy_version_fn
        self.wake_fn = wake_fn
        self.now_fn = now_fn
        self.poll_sec = 1.0                   # 기다리는 동안 다시 볼 간격(초)
        self.store:Optional[ScanStore] = None
        self.stop_event = threading.Event()   # 서버 종료 신호
        self.lock = threading.Lock()          # 스캔 시작을 한 번에 하나씩 (같은 루트 중복 시작 막기)
        self.active:dict = {}                 # root_id → {'run':dict, 'thread':Thread}

    def scan_settings(self) -> dict:
        return merge_scan_settings(self.settings_fn() or {})

    def require_job_store(self):
        job_store = self.job_store_fn()
        if job_store is None:
            raise ScanFailed("비동기 분류(ASYNC)가 꺼져 있습니다.")
        return job_store

    #######################################################################################################
    # unavailable_reason — /scans 를 쓸 수 없는 이유 ('' 이면 쓸 수 있음)
    #######################################################################################################
    def unavailable_reason(self) -> str:
        if not self.scan_settings()["ENABLED"]:
            return "공유폴더 스캔이 꺼져 있습니다. settings.yaml 의 REPO_SCAN.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요."
        if self.job_store_fn() is None:
            return "비동기 분류가 꺼져 있어 스캔할 수 없습니다. settings.yaml 의 ASYNC.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요."
        if self.store is None:
            return "공유폴더 스캔이 준비되지 않았습니다. 서버를 다시 시작하세요."
        return ""

    #######################################################################################################
    # start — 서버 시작 때 : 테이블 준비 · 끊긴 스캔 정리 · 설정 경고 (꺼져 있으면 아무것도 안 함)
    #######################################################################################################
    def start(self):
        scan_settings = self.scan_settings()
        if not scan_settings["ENABLED"]:
            print("*공유폴더 스캔: 꺼짐 (REPO_SCAN.ENABLED=false)")
            return
        if self.job_store_fn() is None:
            print("[warn]RepoScanService.start=>ASYNC.ENABLED 가 false 라 공유폴더 스캔을 켤 수 없습니다.")
            return

        self.stop_event.clear()
        self.store = ScanStore(db_path=self.db_path_fn())
        interrupted_count = self.store.recover_interrupted()
        roots = list_scan_roots(settings=self.settings_fn())
        print(f"*공유폴더 스캔: 켜짐 (루트 {len(roots)}개, 끊긴 스캔 {interrupted_count}건 정리)")

        # 설정 경고 : 시간 창 형식, 서로 겹치는 루트(같은 파일을 두 번 판정)
        try:
            parse_window(scan_settings["WINDOW"])
        except ValueError as e:
            print(f"[warn]RepoScanService.start=>{e}")
        for root in roots:
            for other in roots:
                if other["path"].startswith(root["path"] + os.sep):
                    print(f"[warn]RepoScanService.start=>루트가 겹칩니다 (같은 파일을 두 번 판정함): {root['path']} ⊃ {other['path']}")

    #######################################################################################################
    # stop — 서버 종료 때 : 도는 스캔에 멈춤 신호를 주고 잠깐 기다림 (interrupted 로 남음)
    #######################################################################################################
    def stop(self, timeout_sec:float=5):
        self.stop_event.set()
        with self.lock:
            threads = [entry["thread"] for entry in self.active.values()]   # 도는 스레드만 모음
        for thread in threads:
            thread.join(timeout=timeout_sec)

    #######################################################################################################
    # start_scan — 스캔 시작 (뒤에서 스레드로 돌고 바로 돌아옴)
    # -in : root_text:str = 루트 이름 '설계팀' 또는 경로
    # -option : force:bool = 시간 창 무시, retry_failed:bool = 실패한 파일도 다시 넣음
    # -out: run:dict = 스캔 상태 (실패면 {})
    # -out: code:str = '' 성공 | ROOT_NOT_REGISTERED | PATH_NOT_ALLOWED | SCAN_RUNNING | OUT_OF_WINDOW | BAD_SETTINGS
    # -out: message:str, extra:dict = {'scan_id':…} 또는 {'next_window_at':…}
    #######################################################################################################
    def start_scan(self, root_text:str, force:bool=False, retry_failed:bool=False) -> Tuple[dict, str, str, dict]:
        # 1) 루트 확인
        ok, root, code, message = validate_scan_root(root_text=root_text, settings=self.settings_fn() or {})
        if not ok:
            return {}, code, message, {}

        with self.lock:
            # 2) 같은 루트가 이미 도는 중인지
            entry = self.active.get(root["root_id"])
            if entry is not None and entry["thread"].is_alive():
                return {}, "SCAN_RUNNING", "이 폴더는 이미 스캔하는 중입니다.", {"scan_id": entry["run"]["scan_id"]}

            # 3) 시간 창
            try:
                window = parse_window(self.scan_settings()["WINDOW"])
            except ValueError as e:
                return {}, "BAD_SETTINGS", str(e), {}
            now = self.now_fn()
            if not force and not is_in_window(now=now, window=window):
                next_at = next_window_start(now=now, window=window).isoformat()
                return {}, "OUT_OF_WINDOW", f"지금은 스캔 시간이 아닙니다. 다음 시작 가능: {next_at}", {"next_window_at": next_at}

            # 4) 기록을 만들고 스레드 시작
            run:dict = {"scan_id": "s_" + uuid.uuid4().hex, "root_id": root["root_id"], "root": root["path"], "status": SCAN_RUNNING,
                        "message": "", "started_at": now_iso(), "finished_at": None, "skipped_detail": {}, "errors": [],
                        "waiting_queue": False, "policy_version": self.policy_version_fn()}
            for count_key in COUNT_KEYS:
                run[count_key] = 0
            self.store.insert_run(run=run)
            runner = ScanRunner(service=self, root=root, run=run, force=force, retry_failed=retry_failed)
            thread = threading.Thread(target=runner.run, name=f"moai-scan-{root['root_id']}", daemon=True)
            self.active[root["root_id"]] = {"run": run, "thread": thread}
            started_run = self._copy_run(run)   # 스레드가 고치기 전에 복사
            thread.start()
        print(f"*[scan] {run['scan_id']} 시작: {root['path']}")
        return started_run, "", "", {}

    # 도는 중인 상태를 안전하게 복사 (목록 · dict 는 스레드가 계속 고치므로 따로 복사)
    def _copy_run(self, run:dict) -> dict:
        copied = dict(run)
        copied["skipped_detail"] = dict(run["skipped_detail"])
        copied["errors"] = list(run["errors"])
        return copied

    #######################################################################################################
    # get_scan · list_scans — 조회 (도는 중이면 메모리의 최신 건수)
    #######################################################################################################
    def _live_run(self, scan_id:str) -> Optional[dict]:
        with self.lock:
            for entry in self.active.values():
                if entry["run"]["scan_id"] == scan_id and entry["thread"].is_alive():
                    return self._copy_run(entry["run"])
        return None

    def get_scan(self, scan_id:str) -> Optional[dict]:
        run = self._live_run(scan_id=scan_id)
        if run is None:
            run = self.store.get_run(scan_id=scan_id)
        if run is None:
            return None
        run["classify"] = self.store.get_classify_counts(root_id=run["root_id"])
        return run

    def list_scans(self, root_id:str="", status:str="", limit:int=50, offset:int=0) -> Tuple[list, int]:
        runs, total = self.store.list_runs(root_id=root_id, status=status, limit=limit, offset=offset)
        shown_runs:list = []
        for run in runs:
            live_run = self._live_run(scan_id=run["scan_id"])
            shown_runs.append(run if live_run is None else live_run)
        return shown_runs, total
