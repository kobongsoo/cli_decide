#----------------------------------------------------------------------
# 폴더 훑기와 이 PC 의 목록 DB (MD-040)
# - 폴더 훑기 규칙은 서버의 src/server/repo_scanner.py 와 같음 (PC 에는 서버 코드를 깔지 않아 옮겨 적음)
# - 원본 파일은 읽기만 함
#----------------------------------------------------------------------

import fnmatch
import hashlib
import os
import sqlite3
import stat
import unicodedata
from typing import Iterator
from uuid import uuid4

# 전역 변수들 선언
#----------------------------------------------------------------------
# 내려받지 않은 클라우드 파일 : OFFLINE · RECALL_ON_OPEN · RECALL_ON_DATA_ACCESS (열면 내려받기가 시작되므로 열지 않음)
CLOUD_ATTRIBUTES:int = 0x1000 | 0x40000 | 0x400000
HASH_CHUNK_BYTES:int = 1024 * 1024
STATUS_PENDING, STATUS_UPLOADED, STATUS_DONE, STATUS_ERROR, STATUS_SKIPPED = "pending", "uploaded", "done", "error", "skipped"
COLUMNS:tuple = ("path", "mtime", "size", "sha256", "doc_key", "grade", "item_no", "status", "note", "is_current_policy", "is_review_pending",
                 "classified_at", "checked_at", "job_id", "attempts")
SCHEMAS:tuple = ("""
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, mtime INTEGER NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, doc_key TEXT NOT NULL, grade TEXT, item_no TEXT,
    status TEXT NOT NULL, note TEXT NOT NULL, is_current_policy INTEGER NOT NULL, is_review_pending INTEGER NOT NULL, classified_at TEXT, checked_at REAL NOT NULL,
    job_id TEXT, attempts INTEGER NOT NULL)
""", "CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT NOT NULL)")


# 새 줄 (아직 해시를 재지 않음)
def new_row(path:str) -> dict:
    return {"path": path, "mtime": 0, "size": 0, "sha256": "", "doc_key": uuid4().hex, "grade": None, "item_no": None, "status": STATUS_PENDING, "note": "",
            "is_current_policy": 1, "is_review_pending": 0, "classified_at": None, "checked_at": 0.0, "job_id": None, "attempts": 0}


#######################################################################################################
# LocalStore — 이 PC 의 목록 (경로가 든 유일한 자리. 서버로 보내지 않음)
#######################################################################################################
class LocalStore:

    def __init__(self, data_dir:str):
        os.makedirs(data_dir, mode=0o700, exist_ok=True)
        self.connection = sqlite3.connect(os.path.join(data_dir, "agent.db"), timeout=10)
        self.connection.row_factory = sqlite3.Row
        with self.connection:
            for schema in SCHEMAS:
                self.connection.execute(schema)

    def close(self):
        self.connection.close()

    def load(self) -> dict:
        return {row["path"]: dict(row) for row in self.connection.execute("SELECT * FROM files")}

    def save(self, rows:list):
        marks = ", ".join("?" for _column in COLUMNS)
        with self.connection:
            self.connection.executemany(f"INSERT OR REPLACE INTO files ({', '.join(COLUMNS)}) VALUES ({marks})",
                                        [[row[column] for column in COLUMNS] for row in rows])

    def delete(self, paths:list):
        with self.connection:
            self.connection.executemany("DELETE FROM files WHERE path = ?", [[path] for path in paths])

    def get_state(self, name:str) -> str:
        row = self.connection.execute("SELECT value FROM state WHERE name = ?", [name]).fetchone()
        return "" if row is None else row["value"]

    def set_state(self, name:str, value:str):
        with self.connection:
            self.connection.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", [name, value])


#######################################################################################################
# 폴더 훑기
#######################################################################################################

# 이름만('~$*') 또는 경로('*/AppData/*') 패턴. 대소문자 · 한글 조합형은 가리지 않음
def is_excluded(name:str, relative_path:str, patterns:list, is_dir:bool) -> bool:
    slash_path = "/" + relative_path + ("/" if is_dir else "")
    return any(fnmatch.fnmatchcase(name, pattern) or fnmatch.fnmatchcase(slash_path, pattern) for pattern in patterns)


#------------------------------------------------------------------
# 폴더 하나와 그 아래를 훑는다. 파일은 열지 않고 이름 · 크기 · 수정시각만 읽음
# => 바로 가기 폴더(링크 · 정션)는 따라가지 않음 (지정한 폴더 밖으로 나가지 않게)
# -out: item:dict = {'kind': 'file', 'path', 'mtime', 'size', 'is_cloud'} 또는 {'kind': 'unreadable', 'path'} (이 아래는 이번에 못 봄)
#------------------------------------------------------------------
def walk_folder(root:str, extensions:list, exclude:list) -> Iterator[dict]:
    patterns = [unicodedata.normalize("NFC", str(pattern)).lower() for pattern in exclude]
    waiting:list = [("", root)]
    while waiting:
        relative_dir, dir_path = waiting.pop()
        try:
            with os.scandir(dir_path) as found:
                entries = sorted(found, key=lambda entry: entry.name)
        except OSError:
            yield {"kind": "unreadable", "path": dir_path}
            continue
        for entry in entries:
            name = unicodedata.normalize("NFC", entry.name).lower()
            relative_path = f"{relative_dir}/{name}" if relative_dir else name
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                yield {"kind": "unreadable", "path": entry.path}
                continue
            is_dir = stat.S_ISDIR(info.st_mode)
            if entry.is_symlink() or entry.is_junction() or is_excluded(name=name, relative_path=relative_path, patterns=patterns, is_dir=is_dir):
                continue
            if is_dir:
                waiting.append((relative_path, entry.path))
            elif stat.S_ISREG(info.st_mode) and os.path.splitext(name)[1] in extensions and info.st_size > 0:
                is_cloud = bool(getattr(info, "st_file_attributes", 0) & CLOUD_ATTRIBUTES)
                yield {"kind": "file", "path": entry.path, "mtime": info.st_mtime_ns, "size": info.st_size, "is_cloud": is_cloud}


#------------------------------------------------------------------
# 해시를 잰다. 다른 프로그램이 잠갔거나 재는 사이에 바뀌었으면 ''
#------------------------------------------------------------------
def hash_file(path:str, mtime:int, size:int) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as source_file:
            while chunk := source_file.read(HASH_CHUNK_BYTES):
                digest.update(chunk)
        after = os.stat(path, follow_symlinks=False)
    except OSError:
        return ""
    return digest.hexdigest() if (after.st_mtime_ns, after.st_size) == (mtime, size) else ""
