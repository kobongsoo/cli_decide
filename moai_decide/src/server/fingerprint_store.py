#----------------------------------------------------------------------
# 원본 지문 저장소 · 관리 · 분류 연결 (MD-027)
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 실행 : from src.server.fingerprint_store import FingerprintService, register_fingerprint_routes
# - 출처 : cli_decide/specs/MD-027-source-fingerprint (spec FR-001 ~ FR-010, plan Phase 0 · Phase 1)
#          계산(정규화 · 조각 · 해시 · 색인)은 src/policy/fingerprint.py
#----------------------------------------------------------------------
# 무엇을 하나 :
#   1) FingerprintStore   : 지문 · 이력을 SQLite(FINGERPRINT.DB_PATH)에 둔다. 글은 저장하지 않는다 (해시 숫자 · 개수만).
#   2) FingerprintService : 등록(pending_approval) → 승인(active) → 끄기(disabled) · 지우기, 등록 전 시험, 분류 때 조회 · 등급 상향
#   3) register_fingerprint_routes : /fingerprints* API 를 앱에 붙인다 (app.py 를 작게 두려고 여기 둠 — retention_service 와 같은 방식)
#
# 기능이 꺼지는 경우 (분류는 늘 계속됨) :
#   ENABLED=false · 해시 비밀값 없음 · 비밀값이 바뀜 · DB 가 깨짐 → 경고를 남기고 조회하지 않는다. 관리 API 는 503.
#   사용 중(active) 지문이 0개면 켜져 있어도 분류 결과 · 정책 지문이 예전과 같다 (SC-005).
#
# 원문을 남기지 않는 규칙 (SC-004) :
#   DB 에는 해시 숫자 · 개수 · 사람이 적은 이름과 사유 · 파일 경로만. 로그 · 오류 메시지에도 본문을 넣지 않는다.
#
# [bong][2026-12-24] MD-034 공표 원문(공개 자료) 등록부 — 같은 표 · 같은 승인 흐름에 종류(kind)만 더함
#   source = 기밀 원본(위 설명 그대로, 등급을 올림) · public = 이미 공표한 원문(보도자료 · 공고 …)
#   => 색인은 둘로 나눠 서로 섞어 견주지 않는다. 공표 원문은 등급을 바꾸지 않고 '제안 등급 O' 와 검토 사유만 붙인다.
#   => FINGERPRINT.ENABLED 와 PUBLIC_REGISTRY.ENABLED 는 따로 켠다. DB · 비밀값 · 조각 크기는 FINGERPRINT 절을 함께 쓴다.
#   => 출처 : cli_decide/specs/MD-034-public-registry
#
# 이 모듈은 app.py 를 가져오지 않는다 (순환 import 방지). 글 추출 · 결과 저장소 · 설정은 app.py 가 함수로 넣어 준다.
# 단일 프로세스 가정 : 다른 프로세스가 DB 를 바꾸면 POST /policy/reload 또는 재시작 뒤에 반영된다.
#----------------------------------------------------------------------
# 호출 예시
# service = FingerprintService(settings_fn=…, registry_fn=…, extract_fn=…, result_store_fn=…, base_dir=moai_decide_dir)
# service.load()
# item = service.register(path="/data/사업계획.docx", request_id="", name="2027 사업계획 원본", grade="C", reason="…", registered_by="kim")
# service.approve(fingerprint_id=item["id"], approver="lee")
#----------------------------------------------------------------------

import os
import secrets
import sqlite3
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import date, datetime
from typing import Callable, Optional

from fastapi import Header, HTTPException

from src.label.bundle import file_sha256, resolve_secret
from src.loader.doc_loader import is_url
from src.policy.fingerprint import (
    NORMALIZE_VERSION, DEFAULT_SHINGLE_CHARS, DEFAULT_SAMPLE_MODULUS, MIN_SECRET_LENGTH, FingerprintIndex, Sketch,
    blob_to_hashes, boilerplate_shingles, compare_sketches, derive_key, hashes_to_blob, key_check_value,
    load_boilerplate, make_sketch,
)
from src.server.schemas import FingerprintAction, FingerprintApprove, FingerprintCreate, FingerprintItem, FingerprintTest
from src.server.security import validate_source_path
from src.server.triage import GRADE_RANK, merge_triage_settings, probs_by_code

# 전역 변수들 선언
#----------------------------------------------------------------------
STATUS_PENDING = "pending_approval"   # 등록함 — 다른 사람의 승인을 기다림 (판정에 안 쓰임)
STATUS_ACTIVE = "active"              # 승인함 — 분류 때 견줌
STATUS_DISABLED = "disabled"          # 끔 — 지문은 남지만 안 쓰임
FINGERPRINT_STATUSES = [STATUS_PENDING, STATUS_ACTIVE, STATUS_DISABLED]
REGISTER_GRADES = ["C", "S"]          # 등록할 수 있는 등급 (O 는 올릴 것이 없어 뜻이 없음)

SOURCE_FINGERPRINT = "fingerprint"            # result.grade_source : 원본 지문 때문에 최종 등급이 올라감
SOURCE_CONTENT = "content"                    # result.grade_source : 내용 판정 그대로 (business_grades 와 같은 값)
COMPONENT_NAME = "fingerprints"               # 정책 지문(MD-006) 구성 요소 : active 지문 목록 + 판정 설정 (FR-009)
COMPONENT_BOILERPLATE = "fingerprint_boilerplate"   # 정책 지문 구성 요소 : 공통 문구 파일
FINGERPRINT_ID_PREFIX = "fp_"                 # 지문 ID 앞머리
SOURCE_KIND_TEXT = "text"                     # 원본 글이 파일에서 그대로 나옴
SOURCE_KIND_OCR = "ocr"                       # 원본 글에 OCR 이 섞임 (글자 오차로 포함률이 낮게 나올 수 있음)
WARNING_MANY_MATCHES = "many_matches"         # 시험 문서의 10% 이상이 문턱을 넘음
MANY_MATCHES_RATE = 0.1
MAX_TEST_FILES = 200                          # /test 한 번에 볼 수 있는 파일 수 (동기 요청이 너무 오래 걸리지 않게)
RATIO_DIGITS = 3                              # 응답에 보일 포함률 · Jaccard 소수 자리
MIN_BODY_RATE = 0.5                           # 공통 문구를 빼고 남은 글이 MIN_CHARS 의 이 비율보다 적으면 견주지 않음

# [bong][2026-12-24] MD-034 공표 원문
KIND_SOURCE = "source"                        # 기밀 원본 (일치하면 등급을 올림)
KIND_PUBLIC = "public"                        # 공표 원문 (일치하면 O 를 제안만 함)
FINGERPRINT_KINDS = [KIND_SOURCE, KIND_PUBLIC]
KIND_NAMES = {KIND_SOURCE: "기밀 원본", KIND_PUBLIC: "공표 원문"}
PUBLIC_ID_PREFIX = "pub_"                     # 공표 원문 ID 앞머리
PUBLIC_GRADE = "O"                            # 공표 원문의 등급 칸 · 제안 등급
COMPONENT_PUBLIC = "public_fingerprints"      # 정책 지문 구성 요소 : 사용 중인 공표 원문 목록 + 문턱 (FR-010)
PUBLIC_MODE_SUGGEST = "suggest"               # 1단계에서 쓸 수 있는 유일한 방식 (제안만)
DATE_FORMAT = "%Y-%m-%d"                      # 공표일 모양
DATE_LENGTH = 10                              # 'YYYY-MM-DD' 글자 수
SUGGEST_TEXT = f"제안 등급 {PUBLIC_GRADE} (겹치지 않은 부분을 확인한 뒤 변경)"   # 근거 글 끝에 붙이는 말

# PUBLIC_REGISTRY 설정 기본값
DEFAULT_PUBLIC_SETTINGS:dict = {
    "ENABLED": False,
    "MATCH_CONTAINMENT": 0.8,
    "MODE": PUBLIC_MODE_SUGGEST,
}

# FINGERPRINT 설정 기본값 (settings.yaml 에 키가 빠져 있어도 동작)
DEFAULT_FINGERPRINT_SETTINGS:dict = {
    "ENABLED": False,
    "DB_PATH": "data/fingerprints.db",
    "HASH_KEY": "env:MOAI_FINGERPRINT_KEY",
    "SHINGLE_CHARS": DEFAULT_SHINGLE_CHARS,
    "SAMPLE_MODULUS": DEFAULT_SAMPLE_MODULUS,
    "MATCH_CONTAINMENT": 0.3,
    "MIN_CHARS": 300,
    "MAX_PAGES": 0,
    "BOILERPLATE_FILE": "config/fingerprint_boilerplate.yaml",
    "REQUIRE_SEPARATE_APPROVER": True,
}

CREATE_TABLE_SQL = [
    # 지문 한 개에 한 줄. sketch = 48비트 키 해시를 8바이트 정수로 나열한 것 (글 · 조각은 없음)
    """
    CREATE TABLE IF NOT EXISTS fingerprints (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        grade TEXT NOT NULL,
        reason TEXT NOT NULL,
        status TEXT NOT NULL,
        sketch BLOB NOT NULL,
        shingle_count INTEGER NOT NULL,
        char_count INTEGER NOT NULL,
        shingle_chars INTEGER NOT NULL,
        sample_modulus INTEGER NOT NULL,
        normalize_version INTEGER NOT NULL,
        source_path TEXT,
        source_sha256 TEXT,
        source_kind TEXT NOT NULL,
        source_request_id TEXT,
        registered_by TEXT NOT NULL,
        approved_by TEXT,
        created_at TEXT NOT NULL,
        approved_at TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    # 이력은 지문을 지워도 남는다 (이름 · 등급을 함께 적어 두어 무엇이었는지 알 수 있게)
    """
    CREATE TABLE IF NOT EXISTS fingerprint_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fp_id TEXT NOT NULL,
        name TEXT NOT NULL,
        grade TEXT NOT NULL,
        action TEXT NOT NULL,
        actor TEXT NOT NULL,
        reason TEXT,
        at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_fingerprint_history_fp ON fingerprint_history(fp_id)",
    # key_check : 해시 비밀값이 바뀌었는지 확인하는 값
    "CREATE TABLE IF NOT EXISTS fingerprint_meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
]

# [bong][2026-12-24] MD-034 : 나중에 더한 칸 (예전 DB 는 열 때 ALTER TABLE 로 붙임 → 예전 지문은 모두 'source')
ADDED_COLUMNS = [
    ("kind", f"TEXT NOT NULL DEFAULT '{KIND_SOURCE}'"),   # source | public
    ("published_ref", "TEXT"),                            # 공표처 (주소 · 문서 번호, 공표 원문만)
    ("published_on", "TEXT"),                             # 공표일 'YYYY-MM-DD' (공표 원문만)
]


#######################################################################################################
# 지문 처리 오류 (HTTP 상태 코드와 한국어 메시지 → 라우트가 HTTPException 으로 바꿈). 메시지에 본문을 넣지 않는다.
#######################################################################################################
class FingerprintError(Exception):

    #------------------------------------------------------------------
    # -in : status_code:int = 400 · 403 · 404 · 409 · 503, message:str = 한국어 이유
    #------------------------------------------------------------------
    def __init__(self, status_code:int, message:str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


#######################################################################################################
# FingerprintStore — SQLite 저장 (오류는 sqlite3.Error 그대로 던짐 → 서비스가 처리)
#######################################################################################################
class FingerprintStore:

    #------------------------------------------------------------------
    # -in : db_path:str = '/…/moai_decide/data/fingerprints.db' (폴더가 없으면 만듦)
    #------------------------------------------------------------------
    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        folder = os.path.dirname(db_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        is_new_file = not os.path.exists(db_path)
        with self._connect() as conn:
            for table_sql in CREATE_TABLE_SQL:
                conn.execute(table_sql)
            # [bong][2026-12-24] MD-034 : 빠진 칸만 더함 (이미 있으면 그대로)
            column_names:set = set()
            for column in conn.execute("PRAGMA table_info(fingerprints)").fetchall():
                column_names.add(column["name"])
            for column_name, column_type in ADDED_COLUMNS:
                if column_name not in column_names:
                    conn.execute(f"ALTER TABLE fingerprints ADD COLUMN {column_name} {column_type}")
        if is_new_file:
            os.chmod(db_path, 0o600)   # 서버 계정만 읽기 · 쓰기 (윈도우에서는 효과 없음)

    #------------------------------------------------------------------
    # 연결 하나를 열고, 잘 끝나면 저장(commit), 예외면 되돌림(rollback), 늘 닫는다.
    #------------------------------------------------------------------
    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA secure_delete = ON")   # 지운 지문의 해시가 파일의 빈 곳에 남지 않게 0 으로 덮음
            with conn:
                yield conn
        finally:
            conn.close()

    #------------------------------------------------------------------
    # 메타 값 읽기 · 쓰기 (없으면 None)
    #------------------------------------------------------------------
    def get_meta(self, name:str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM fingerprint_meta WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, name:str, value:str):
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO fingerprint_meta (name, value) VALUES (?, ?)", (name, value))

    #------------------------------------------------------------------
    # 이력 한 줄 (같은 연결 안에서 — 상태 변경과 이력이 함께 저장되거나 함께 취소되게)
    #------------------------------------------------------------------
    def _add_history(self, conn, row:dict, action:str, actor:str, reason:str):
        conn.execute("INSERT INTO fingerprint_history (fp_id, name, grade, action, actor, reason, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (row["id"], row["name"], row["grade"], action, actor, reason, now_iso()))

    #------------------------------------------------------------------
    # 지문 등록
    # -in : row:dict = fingerprints 칸 전부 (created_at · updated_at 은 여기서 채움)
    #------------------------------------------------------------------
    def insert(self, row:dict):
        values = dict(row)
        values["created_at"] = values["updated_at"] = now_iso()
        columns = list(values)
        placeholders = ", ".join("?" for _ in columns)
        with self._connect() as conn:
            conn.execute(f"INSERT INTO fingerprints ({', '.join(columns)}) VALUES ({placeholders})", list(values.values()))
            self._add_history(conn, row=values, action="register", actor=row["registered_by"], reason=row["reason"])

    def get(self, fingerprint_id:str) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM fingerprints WHERE id = ?", (fingerprint_id,)).fetchone()
        return dict(row) if row else None

    def find_by_sha(self, sha256_hex:str) -> list:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM fingerprints WHERE source_sha256 = ?", (sha256_hex,)).fetchall()
        return [dict(row) for row in rows]

    # [bong][2026-12-24] MD-034 : kind 조건 추가 (비면 두 종류 모두)
    def list_rows(self, status:str = "", kind:str = "") -> list:
        sql = "SELECT * FROM fingerprints"
        conditions:list = []
        values:list = []
        if status:
            conditions.append("status = ?")
            values.append(status)
        if kind:
            conditions.append("kind = ?")
            values.append(kind)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY created_at, id", values).fetchall()
        return [dict(row) for row in rows]

    #------------------------------------------------------------------
    # 상태 바꾸기 + 이력. 지금 상태가 from_status 일 때만 (두 사람이 동시에 눌러도 한 번만 되게)
    # -out: changed:bool
    #------------------------------------------------------------------
    def change_status(self, row:dict, from_status:str, to_status:str, action:str, actor:str, reason:str) -> bool:
        changed_at = now_iso()
        with self._connect() as conn:
            if to_status == STATUS_ACTIVE:
                cursor = conn.execute("UPDATE fingerprints SET status = ?, approved_by = ?, approved_at = ?, updated_at = ? "
                                      "WHERE id = ? AND status = ?",
                                      (to_status, actor, changed_at, changed_at, row["id"], from_status))
            else:
                cursor = conn.execute("UPDATE fingerprints SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
                                      (to_status, changed_at, row["id"], from_status))
            if cursor.rowcount != 1:
                return False
            self._add_history(conn, row=row, action=action, actor=actor, reason=reason)
        return True

    #------------------------------------------------------------------
    # 지우기 : 지문 줄(해시 포함)을 지우고 이력만 남김
    #------------------------------------------------------------------
    def delete(self, row:dict, actor:str, reason:str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM fingerprints WHERE id = ?", (row["id"],))
            if cursor.rowcount != 1:
                return False
            self._add_history(conn, row=row, action="delete", actor=actor, reason=reason)
        return True

    def add_history(self, row:dict, action:str, actor:str, reason:str):
        with self._connect() as conn:
            self._add_history(conn, row=row, action=action, actor=actor, reason=reason)

    def history(self, fingerprint_id:str) -> list:
        with self._connect() as conn:
            rows = conn.execute("SELECT fp_id, name, grade, action, actor, reason, at FROM fingerprint_history "
                                "WHERE fp_id = ? ORDER BY id", (fingerprint_id,)).fetchall()
        return [dict(row) for row in rows]


#######################################################################################################
# 분류 때 쓰는 상태 한 벌 (만든 뒤 고치지 않음 — 바뀌면 새로 만들어 한 번에 바꿔 끼움, 분류 스레드가 잠금 없이 읽게)
#######################################################################################################
class ActiveState:

    # [bong][2026-12-24] MD-034 : public_index · public_sources 추가 (기밀 원본 색인과 섞지 않음, FR-001)
    def __init__(self, key:bytes, boilerplate:frozenset, index:FingerprintIndex, sources:dict,
                 public_index:FingerprintIndex, public_sources:dict):
        self.key = key                   # 해시 키 (메모리에만)
        self.boilerplate = boilerplate   # 뺄 조각 (메모리에만)
        self.index = index               # active 지문 색인
        self.sources = sources           # 지문 ID → {name, grade}
        self.public_index = public_index       # 사용 중인 공표 원문 색인
        self.public_sources = public_sources   # 공표 원문 ID → {name, published_ref, published_on}


#######################################################################################################
# FingerprintService — 서버에 하나 (app._g_fingerprint)
#######################################################################################################
class FingerprintService:

    #------------------------------------------------------------------
    # -in : settings_fn = settings.yaml 전체를 돌려주는 함수
    # -in : registry_fn = 정책 지문 등록부(PolicyRegistry)를 돌려주는 함수
    # -in : extract_fn(path) = 전체 글 추출 → (full_text, stats, error_message)
    # -in : result_store_fn = 분류 결과 저장소를 돌려주는 함수 (request_id 등록 · /test sample)
    # -in : base_dir:str = 상대 경로 기준 (moai_decide)
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, registry_fn:Callable, extract_fn:Callable, result_store_fn:Callable, base_dir:str):
        self.settings_fn = settings_fn
        self.registry_fn = registry_fn
        self.extract_fn = extract_fn
        self.result_store_fn = result_store_fn
        self.base_dir = base_dir

        self.store:Optional[FingerprintStore] = None   # 열린 저장소 (꺼짐 · 오류면 None)
        self.state:Optional[ActiveState] = None        # 분류 때 쓰는 상태 (꺼짐 · 오류면 None)
        self.error:str = ""                            # 켜져 있는데 못 쓰는 이유
        self.write_lock = threading.RLock()            # 등록 · 승인 · 끄기 · 지우기 · 다시 읽기를 한 번에 하나씩
        self.lookup_trace = threading.local()          # 이 스레드가 마지막으로 조회한 요청 ID (policy_components 용)

    #------------------------------------------------------------------
    # FINGERPRINT 설정 (빠진 키는 기본값)
    #------------------------------------------------------------------
    def settings(self) -> dict:
        merged:dict = dict(DEFAULT_FINGERPRINT_SETTINGS)
        for key, value in ((self.settings_fn() or {}).get("FINGERPRINT") or {}).items():
            if value is not None:
                merged[key] = value
        return merged

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : PUBLIC_REGISTRY 설정 (빠진 키는 기본값)
    #------------------------------------------------------------------
    def public_settings(self) -> dict:
        merged:dict = dict(DEFAULT_PUBLIC_SETTINGS)
        for key, value in ((self.settings_fn() or {}).get("PUBLIC_REGISTRY") or {}).items():
            if value is not None:
                merged[key] = value
        return merged

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 서버 시작 때 설정값 검사 (틀리면 예외 → 서버가 시작하지 않음)
    #   => MODE 를 'confirm' 처럼 적고 자동 확정되는 줄 아는 일, 문턱 0 으로 모든 문서에 제안이 붙는 일을 막음
    #------------------------------------------------------------------
    def check_public_settings(self):
        settings = self.public_settings()
        if settings["MODE"] != PUBLIC_MODE_SUGGEST:
            raise ValueError(f"PUBLIC_REGISTRY.MODE 는 '{PUBLIC_MODE_SUGGEST}' 만 쓸 수 있습니다: {settings['MODE']}")
        threshold = float(settings["MATCH_CONTAINMENT"])
        if threshold <= 0 or threshold > 1:
            raise ValueError(f"PUBLIC_REGISTRY.MATCH_CONTAINMENT 는 0 보다 크고 1 이하여야 합니다: {threshold}")

    def _is_kind_enabled(self, kind:str) -> bool:
        if kind == KIND_PUBLIC:
            return bool(self.public_settings()["ENABLED"])
        return bool(self.settings()["ENABLED"])

    # 둘 중 하나라도 켜져 있으면 DB 를 엶
    def _is_any_enabled(self) -> bool:
        return self._is_kind_enabled(KIND_SOURCE) or self._is_kind_enabled(KIND_PUBLIC)

    def _resolve_path(self, path:str) -> str:
        if os.path.isabs(path):
            return path
        return os.path.normpath(os.path.join(self.base_dir, path))

    #------------------------------------------------------------------
    # 분류 때 조회할지 : 켜짐 + 정상 + active 1개 이상 (아니면 전체 글 추출도 하지 않음 → 예전과 같음)
    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 기밀 원본과 공표 원문 중 하나라도 견줄 것이 있으면 True
    def is_active(self) -> bool:
        return self.is_source_active() or self.is_public_active()

    def is_source_active(self) -> bool:
        state = self.state
        return state is not None and len(state.index) > 0 and self._is_kind_enabled(KIND_SOURCE)

    def is_public_active(self) -> bool:
        state = self.state
        return state is not None and len(state.public_index) > 0 and self._is_kind_enabled(KIND_PUBLIC)

    def max_pages(self) -> int:
        return int(self.settings()["MAX_PAGES"])

    #------------------------------------------------------------------
    # 시작 · POST /policy/reload · 지문 변경 뒤에 부른다. DB 를 읽어 색인 · 정책 지문을 새로 만든다.
    #   => 무엇이 잘못돼도 예외를 던지지 않는다 (이 기능만 꺼지고 분류는 계속)
    # -out: error:str = '' 이면 정상 (꺼짐도 '')
    #------------------------------------------------------------------
    def load(self) -> str:
        with self.write_lock:
            self.store = None
            self.error = ""
            settings = self.settings()
            if not self._is_any_enabled():   # [bong][2026-12-24] MD-034 : 둘 다 꺼져 있을 때만
                self.state = None
                self._unregister_components()
                return ""
            try:
                self.store = FingerprintStore(db_path=self._resolve_path(str(settings["DB_PATH"])))
                self._rebuild(settings=settings)
                if self._is_kind_enabled(KIND_SOURCE):
                    print(f"*원본 지문: 사용 중 {len(self.state.index)}개 (문턱 {settings['MATCH_CONTAINMENT']})")
                if self._is_kind_enabled(KIND_PUBLIC):   # [bong][2026-12-24] MD-034
                    print(f"*공표 원문: 사용 중 {len(self.state.public_index)}개 "
                          f"(문턱 {self.public_settings()['MATCH_CONTAINMENT']}, 제안만)")
            except FingerprintError as e:
                self._turn_off(reason=e.message)
            except (sqlite3.Error, ValueError, OSError) as e:
                # 깨진 DB · 깨진 지문 줄 · 못 여는 파일 (메시지는 종류만 — 내용이 섞이지 않게)
                self._turn_off(reason=f"지문 DB 를 읽지 못함 ({type(e).__name__})")
            return self.error

    def _turn_off(self, reason:str):
        self.store = None
        self.state = None
        self.error = reason
        self._unregister_components()
        print(f"[warn]원본 지문 기능을 끕니다 (분류는 계속) => {reason}")

    def _unregister_components(self):
        self.registry_fn().unregister(COMPONENT_NAME)
        self.registry_fn().unregister(COMPONENT_PUBLIC)   # [bong][2026-12-24] MD-034
        self.registry_fn().unregister(COMPONENT_BOILERPLATE)

    #------------------------------------------------------------------
    # 해시 키를 준비하고 DB 의 키 확인값과 견준다.
    #------------------------------------------------------------------
    def _prepare_key(self, settings:dict) -> bytes:
        secret = resolve_secret(settings["HASH_KEY"]).strip()
        if len(secret) < MIN_SECRET_LENGTH:
            raise FingerprintError(503, f"FINGERPRINT.HASH_KEY 비밀값이 없거나 {MIN_SECRET_LENGTH}자보다 짧음 "
                                        "(기본은 환경변수 MOAI_FINGERPRINT_KEY)")
        key = derive_key(secret)
        saved_check = self.store.get_meta("key_check")
        if saved_check is None:
            self.store.set_meta("key_check", key_check_value(key))
        elif saved_check != key_check_value(key):
            raise FingerprintError(503, "해시 비밀값이 지문을 등록할 때와 다름 — 원래 값으로 되돌리거나 새 DB 로 다시 등록해야 함")
        return key

    #------------------------------------------------------------------
    # active 지문으로 색인 · 정책 지문을 새로 만들어 바꿔 끼운다.
    #------------------------------------------------------------------
    def _rebuild(self, settings:dict):
        # 1) 키 · 공통 문구
        key = self._prepare_key(settings=settings)
        boilerplate_path = self._resolve_path(str(settings["BOILERPLATE_FILE"] or ""))
        phrases, boilerplate_error = load_boilerplate(boilerplate_path) if settings["BOILERPLATE_FILE"] else ([], "")
        if boilerplate_error:
            # 공통 문구를 못 읽으면 빼지 않고 견준다 (오탐이 늘 수 있지만 놓치지는 않음)
            print(f"[warn]원본 지문 공통 문구 => {boilerplate_error} (빼지 않고 견줌)")
        boilerplate = boilerplate_shingles(phrases=phrases, shingle_chars=int(settings["SHINGLE_CHARS"]))

        # 2) 사용 중 지문 색인 두 개 (조각 크기 · 표본 간격 · 정규화 판이 지금 설정과 다른 지문은 견줄 수 없음)
        # [bong][2026-12-24] MD-034 : 종류마다 따로 만들고, 꺼진 종류는 빈 색인
        index, rows = self._build_index(kind=KIND_SOURCE, settings=settings)
        sources:dict = {}
        for row in rows:
            sources[row["id"]] = {"name": row["name"], "grade": row["grade"]}
        public_index, public_rows = self._build_index(kind=KIND_PUBLIC, settings=settings)
        public_sources:dict = {}
        for row in public_rows:
            public_sources[row["id"]] = {"name": row["name"], "published_ref": row["published_ref"],
                                         "published_on": row["published_on"]}
        self.state = ActiveState(key=key, boilerplate=boilerplate, index=index, sources=sources,
                                 public_index=public_index, public_sources=public_sources)

        # 3) 정책 지문 : 사용 중인 것이 없으면 등록하지 않음 (켜기만 해서는 policy_version 이 바뀌지 않게, SC-005 · MD-034 SC-004)
        self._unregister_components()
        shared_names = ["SHINGLE_CHARS", "SAMPLE_MODULUS", "MIN_CHARS", "MAX_PAGES"]
        shared_values = {name: settings[name] for name in shared_names}
        if len(index) > 0:
            active_list = [{"id": source_id, "grade": sources[source_id]["grade"]} for source_id in sorted(sources)]
            self.registry_fn().register_settings(
                name=COMPONENT_NAME, section="FINGERPRINT (active 지문 목록)",
                values={"active": active_list, **shared_values, "MATCH_CONTAINMENT": settings["MATCH_CONTAINMENT"]})
        if len(public_index) > 0:
            self.registry_fn().register_settings(
                name=COMPONENT_PUBLIC, section="PUBLIC_REGISTRY (사용 중인 공표 원문 목록)",
                values={"active": sorted(public_sources), **shared_values,
                        "MATCH_CONTAINMENT": self.public_settings()["MATCH_CONTAINMENT"]})
        if len(index) > 0 or len(public_index) > 0:
            self.registry_fn().register_file(name=COMPONENT_BOILERPLATE, path=boilerplate_path)

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 한 종류의 사용 중 지문으로 색인을 만든다. (꺼진 종류면 빈 색인)
    # -in : kind:str = 'source' | 'public'
    # -out: index:FingerprintIndex · used_rows:list = 색인에 넣은 DB 줄
    #------------------------------------------------------------------
    def _build_index(self, kind:str, settings:dict):
        index = FingerprintIndex()
        used_rows:list = []
        if self._is_kind_enabled(kind):
            for row in self.store.list_rows(status=STATUS_ACTIVE, kind=kind):
                if not self._is_usable(row=row, settings=settings):
                    print(f"[warn]{KIND_NAMES[kind]} 지문 {row['id']} 은 지금 설정(SHINGLE_CHARS · SAMPLE_MODULUS)과 달라 쓰지 않음 — 다시 등록 필요")
                    continue
                index.add(row["id"], blob_to_hashes(row["sketch"]))
                used_rows.append(row)
        index.build()
        return index, used_rows

    def _is_usable(self, row:dict, settings:dict) -> bool:
        same_shingle = row["shingle_chars"] == int(settings["SHINGLE_CHARS"])
        same_modulus = row["sample_modulus"] == int(settings["SAMPLE_MODULUS"])
        same_normalize = row["normalize_version"] == NORMALIZE_VERSION
        return same_shingle and same_modulus and same_normalize

    #------------------------------------------------------------------
    # 글 → 지문 (지금 설정 · 키 · 공통 문구로)
    #------------------------------------------------------------------
    def _sketch(self, text:str, state:ActiveState, settings:dict) -> Sketch:
        return make_sketch(text=text, key=state.key, boilerplate=state.boilerplate,
                           shingle_chars=int(settings["SHINGLE_CHARS"]), sample_modulus=int(settings["SAMPLE_MODULUS"]))

    #------------------------------------------------------------------
    # 글이 짧아 견줄 수 없는지 (짧은 글은 우연히 많이 겹침)
    #   => 전체 글이 MIN_CHARS 미만이거나, 공통 문구를 빼면 그 절반도 안 남는 경우
    #------------------------------------------------------------------
    def _is_too_short(self, text:str, sketch:Sketch, settings:dict) -> bool:
        min_chars = int(settings["MIN_CHARS"])
        is_text_short = len(text.strip()) < min_chars
        is_body_short = sketch.body_count < min_chars * MIN_BODY_RATE
        return is_text_short or is_body_short or len(sketch.hashes) == 0

    #######################################################################################################
    # 분류 연결
    #######################################################################################################

    #------------------------------------------------------------------
    # 문서 하나의 전체 글을 active 지문과 견준다. (_classify_document 가 부름 — 등급은 여기서 바꾸지 않음)
    # -in : request_id:str = 'uuid' 또는 컨테이너 하위 'uuid#3'
    # -in : full_text:str|None = _extract_document_text(keep_full=True) 의 stats['full_text']
    # -out: match:dict|None = {id, name, grade, containment, jaccard, others:[id]} (일치 없음 · 꺼짐 · 오류면 None)
    #------------------------------------------------------------------
    def match_document(self, request_id:str, full_text:Optional[str]) -> Optional[dict]:
        source_match, _public_match = self.match_all(request_id=request_id, full_text=full_text)
        return source_match

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 기밀 원본과 공표 원문을 한 번에 견준다. (지문 계산은 한 번만)
    # -in : request_id · full_text = match_document 와 같음
    # -option : is_cut:bool = 쪽 상한(FINGERPRINT.MAX_PAGES) 때문에 글 뒤쪽을 못 봤는지 (default=False)
    # -out: source_match:dict|None = match_document 와 같음
    # -out: public_match:dict|None = {id, name, published_ref, published_on, containment, rest_chars, others, suggested_grade, note}
    #       => suggested_grade · note 는 최종 등급이 정해진 뒤 apply_public 이 채움 (여기서는 None)
    #------------------------------------------------------------------
    def match_all(self, request_id:str, full_text:Optional[str], is_cut:bool = False):
        state = self.state   # 견주는 동안 색인이 바뀌어도 한 벌만 쓰게 먼저 잡아 둠
        is_source_on = self.is_source_active()
        is_public_on = self.is_public_active()
        if not full_text or state is None or not (is_source_on or is_public_on):
            return None, None
        try:
            settings = self.settings()
            # 이 요청은 지문 목록에 따라 결과가 달라질 수 있음 → 무엇과 견줬는지 기록 (component_names 가 씀)
            self.lookup_trace.request_id = request_id.split("#")[0]
            names:list = []
            if is_source_on:
                names.append(COMPONENT_NAME)
            if is_public_on:
                names.append(COMPONENT_PUBLIC)
            names.append(COMPONENT_BOILERPLATE)
            self.lookup_trace.names = names

            sketch = self._sketch(text=full_text, state=state, settings=settings)
            if self._is_too_short(text=full_text, sketch=sketch, settings=settings):
                return None, None
            source_match = None
            public_match = None
            if is_source_on:
                source_match = self._match_source(sketch=sketch, state=state, settings=settings)
            if is_public_on:
                public_match = self._match_public(sketch=sketch, state=state, is_cut=is_cut)
            return source_match, public_match
        except Exception as e:
            # 지문 조회가 실패해도 내용 판정은 살린다. 본문이 섞이지 않게 예외 종류만 남김
            print(f"[error]FingerprintService.match_all=>{type(e).__name__}")
            return None, None

    # 기밀 원본 : 등급 높은 것 → 포함률 높은 것 하나를 근거로 (query 가 포함률 순이라 같은 등급이면 앞의 것)
    def _match_source(self, sketch:Sketch, state:ActiveState, settings:dict) -> Optional[dict]:
        matches = state.index.query(new_hashes=sketch.hashes, min_containment=float(settings["MATCH_CONTAINMENT"]))
        if not matches:
            return None
        best = max(matches, key=lambda match: GRADE_RANK[state.sources[match["id"]]["grade"]])
        source = state.sources[best["id"]]
        other_ids = [match["id"] for match in matches if match["id"] != best["id"]]
        return {"id": best["id"], "name": source["name"], "grade": source["grade"],
                "containment": round(best["containment"], RATIO_DIGITS), "jaccard": round(best["jaccard"], RATIO_DIGITS),
                "others": other_ids}

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 공표 원문 중 가장 많이 겹치는 것 하나. (여러 건을 합쳐 세지는 않음 — 2단계)
    #   => rest_chars(겹치지 않은 글자 수)는 표본으로 어림한 값이라 0 이어도 '똑같은 글' 이라는 뜻은 아님
    #------------------------------------------------------------------
    def _match_public(self, sketch:Sketch, state:ActiveState, is_cut:bool) -> Optional[dict]:
        threshold = float(self.public_settings()["MATCH_CONTAINMENT"])
        matches = state.public_index.query(new_hashes=sketch.hashes, min_containment=threshold)
        if not matches:
            return None
        best = matches[0]   # 포함률이 가장 큰 것
        source = state.public_sources[best["id"]]
        rest_chars = round(sketch.body_count * (1 - best["containment"]))
        return {"id": best["id"], "name": source["name"], "published_ref": source["published_ref"],
                "published_on": source["published_on"], "containment": round(best["containment"], RATIO_DIGITS),
                "rest_chars": rest_chars, "others": [match["id"] for match in matches[1:]],
                "is_cut": is_cut, "suggested_grade": None, "note": None}

    #------------------------------------------------------------------
    # 일치한 지문의 등급으로 최종 등급을 올린다. (상향만, FR-005)
    #   => 업무 · 탐지기 · 이미지 예시 상향 뒤, 트리아지 앞. code · probs · confidence 는 건드리지 않음
    #   => 컨테이너(압축 · 메일)면 하위 항목의 일치 중 가장 높은 것을 겉 결과에 올림
    # -out: raised:bool
    #------------------------------------------------------------------
    def apply_grade(self, response) -> bool:
        try:
            if response is None or response.result is None:
                return False
            result = response.result
            if result.fingerprint is None and result.children:
                result.fingerprint = self._best_child_match(children=result.children)
            match = result.fingerprint
            if match is None:
                return False

            current_grade = result.final_grade or result.code
            is_higher = GRADE_RANK[match["grade"]] > GRADE_RANK[current_grade]
            match_text = f"원본 지문 {match['id']}({match['name']}) 과 {match['containment'] * 100:.0f}% 겹침"
            if match.get("path_in_container"):
                match_text = f"하위 항목 {match['path_in_container']} : {match_text}"
            if is_higher:
                result.final_grade = match["grade"]
                result.grade_source = SOURCE_FINGERPRINT
                match_text += f" — 원본 등급 {match['grade']} 로 상향 ({current_grade}→{match['grade']})"
            else:
                match_text += f" — 원본 등급 {match['grade']} (이미 같거나 높음)"
                if result.grade_source is None:
                    result.grade_source = SOURCE_CONTENT   # 업무 상속이 꺼져 있으면 비어 있음 → 내용 판정이 정했음을 밝힘
            if result.rationale is not None:
                result.rationale.detail = f"{result.rationale.detail} | {match_text}".lstrip(" |")
            return is_higher
        except Exception as e:
            print(f"[error]FingerprintService.apply_grade=>{type(e).__name__}")
            traceback.print_exc()
            return False

    #######################################################################################################
    # [bong][2026-12-24] MD-034 공표 원문 제안 (등급 · 확률 · 출처는 바꾸지 않음, FR-004)
    #######################################################################################################

    #------------------------------------------------------------------
    # 제안하지 않는 까닭을 찾는다. (FR-005 — 하나라도 있으면 겹친 사실만 참고로 남김)
    # -in : result:ClassifyResult = 다른 상향이 모두 끝난 결과
    # -out: note:str = '' 이면 O 를 제안해도 됨
    #------------------------------------------------------------------
    def _no_suggest_reason(self, result) -> str:
        final_grade = result.final_grade or result.code
        if final_grade == PUBLIC_GRADE:
            return f"이미 {PUBLIC_GRADE}"
        if final_grade == "C":
            return "최종 등급 C 는 제안하지 않음"
        if result.fingerprint is not None:
            return "기밀 원본과도 겹쳐 제안하지 않음"
        if result.code != final_grade:
            return "내용 판정보다 올라간 등급이라 제안하지 않음"   # 업무 · 탐지기 · 이미지 예시 상향
        if result.business_default in ("S", "C"):
            return f"업무 기본등급이 {result.business_default} 라 제안하지 않음"   # 내려도 업무 등급 아래로는 못 감
        detector = (result.taxonomy_result or {}).get("detector") or {}
        if detector.get("applied") and detector.get("default_grade") in ("S", "C"):
            return "탐지기 기본 등급이 있어 제안하지 않음"

        # C 일 가능성이 트리아지 문턱 이상 → 과소 분류 위험이 먼저 (검토 사유 underclass_risk_c)
        triage_settings = merge_triage_settings((self.settings_fn() or {}).get("TRIAGE"))
        c_prob = probs_by_code(result.probs)["C"]
        if c_prob >= float(triage_settings["C_RISK_THRESHOLD"]):
            return "C 일 가능성이 있어 제안하지 않음"
        if result.public_match.get("is_cut"):
            return "쪽 상한 때문에 뒤쪽 글을 견주지 못해 제안하지 않음"
        return ""

    #------------------------------------------------------------------
    # 겹친 공표 원문에 제안 등급 · 까닭을 채운다. (압축 · 메일 하위 항목도 이 함수를 씀)
    # -out: suggested:bool
    #------------------------------------------------------------------
    def judge_public(self, result) -> bool:
        if result is None or result.public_match is None:
            return False
        note = self._no_suggest_reason(result=result)
        judged = dict(result.public_match)
        judged.pop("is_cut", None)   # 안에서만 쓰는 값
        judged["suggested_grade"] = None if note else PUBLIC_GRADE
        judged["note"] = note or None
        result.public_match = judged
        return not note

    #------------------------------------------------------------------
    # 분류 결과에 제안과 근거 글을 붙인다. (상향들 뒤 · 트리아지 앞)
    #   => 압축 · 메일의 겉 결과에는 public_match 가 없어 아무것도 하지 않음 (다른 항목이 민감할 수 있음)
    # -out: suggested:bool
    #------------------------------------------------------------------
    def apply_public(self, response) -> bool:
        try:
            if response is None or response.result is None or response.result.public_match is None:
                return False
            result = response.result
            is_suggested = self.judge_public(result=result)
            match = result.public_match
            # 사람이 먼저 봐야 하는 '겹치지 않은 글' 을 맨 앞에
            match_text = (f"겹치지 않은 글 약 {match['rest_chars']}자 · 공표 원문 {match['id']}({match['name']}) 과 "
                          f"{match['containment'] * 100:.0f}% 겹침 — ")
            match_text += SUGGEST_TEXT if is_suggested else match["note"]
            if result.rationale is not None:
                result.rationale.detail = f"{result.rationale.detail} | {match_text}".lstrip(" |")
            return is_suggested
        except Exception as e:
            print(f"[error]FingerprintService.apply_public=>{type(e).__name__}")
            if response is not None and response.result is not None:
                response.result.public_match = None   # 반쯤 채운 제안을 내보내지 않음
            return False

    #------------------------------------------------------------------
    # 같은 문서의 등급을 사람이 이미 정했으면 제안을 거둔다. (응답 객체와 저장용 dict 양쪽)
    #------------------------------------------------------------------
    def withdraw_public(self, response, response_dict:dict):
        match = response.result.public_match
        if match is None or match["suggested_grade"] is None:
            return
        note = "사람이 이미 등급을 정해 제안하지 않음"
        withdrawn = {**match, "suggested_grade": None, "note": note}
        response.result.public_match = withdrawn
        response_dict["result"]["public_match"] = dict(withdrawn)
        if response.result.rationale is not None:
            detail = response.result.rationale.detail.replace(SUGGEST_TEXT, note)
            response.result.rationale.detail = detail
            response_dict["result"]["rationale"]["detail"] = detail

    #------------------------------------------------------------------
    # 저장할 dict 의 processing 에 제안을 넣는다. (MD-026 구간 요약과 같은 방식 — DB 칸을 늘리지 않음)
    #   => 검토자가 GET /results/{id} 로 보고, GET /triage/stats 가 받아들인 수를 셈
    #------------------------------------------------------------------
    def store_public_info(self, response_dict:dict):
        result = response_dict.get("result") or {}
        if result.get("public_match") is None:
            return
        processing = dict(result.get("processing") or {})
        processing["public_match"] = result["public_match"]
        result["processing"] = processing

    def _best_child_match(self, children:list) -> Optional[dict]:
        best_child = None
        best_key = None
        for child in children:
            match = child.get("fingerprint")
            if not match:
                continue
            child_key = (GRADE_RANK[match["grade"]], match["containment"])   # 등급 먼저, 같으면 포함률
            if best_key is None or child_key > best_key:
                best_key = child_key
                best_child = child
        if best_child is None:
            return None
        return {**best_child["fingerprint"], "path_in_container": best_child["path_in_container"]}

    #------------------------------------------------------------------
    # 이 결과에 쓰인 정책 구성 요소 이름 (조회했으면 — 일치가 없어도 목록이 바뀌면 결과가 달라질 수 있으므로)
    #------------------------------------------------------------------
    def component_names(self, request_id:str) -> list:
        if getattr(self.lookup_trace, "request_id", None) != request_id:
            return []
        return list(self.lookup_trace.names)   # [bong][2026-12-24] MD-034 : 실제로 견준 종류만

    #######################################################################################################
    # 관리 (등록 · 승인 · 시험 · 끄기 · 지우기 · 목록)
    #######################################################################################################

    #------------------------------------------------------------------
    # 관리 API 를 쓸 수 있는지 (꺼짐 · 오류면 503)
    #------------------------------------------------------------------
    def _require_ready(self):
        if not self._is_any_enabled():
            raise FingerprintError(503, "원본 지문이 꺼져 있습니다 (FINGERPRINT.ENABLED=false).")
        if self.store is None or self.state is None:
            raise FingerprintError(503, f"원본 지문을 쓸 수 없습니다: {self.error or '서버 시작 때 읽지 않음'}")

    # [bong][2026-12-24] MD-034 : 등록 · 승인은 그 종류가 켜져 있을 때만 (목록 · 끄기 · 지우기는 하나만 켜져 있어도 됨)
    def _require_kind(self, kind:str):
        self._require_ready()
        if not self._is_kind_enabled(kind):
            section = "PUBLIC_REGISTRY" if kind == KIND_PUBLIC else "FINGERPRINT"
            raise FingerprintError(503, f"{KIND_NAMES[kind]} 기능이 꺼져 있습니다 ({section}.ENABLED=false).")

    def _get_row(self, fingerprint_id:str) -> dict:
        self._require_ready()
        row = self.store.get(fingerprint_id)
        if row is None:
            raise FingerprintError(404, f"지문이 없습니다: {fingerprint_id}")
        return row

    #------------------------------------------------------------------
    # 등록할 파일 정하기 : path 또는 request_id 중 하나
    #   => 분류 결과에는 글이 없으므로 request_id 면 그때 기록한 경로의 파일을 다시 읽는다 (sha256 이 같아야 함)
    # -out: path:str · expected_sha256:str|None
    #------------------------------------------------------------------
    def _resolve_source(self, path:str, request_id:str):
        if bool(path) == bool(request_id):
            raise FingerprintError(400, "path 와 request_id 중 하나만 주세요.")
        if path:
            return path, None

        result = self.result_store_fn().get_result(request_id)
        if result is None:
            raise FingerprintError(404, f"분류 결과가 없습니다: {request_id}")
        if result.get("status") != "success" or result.get("source_type") != "document":
            raise FingerprintError(400, "성공한 문서 분류 결과만 등록할 수 있습니다.")
        if not result.get("content_sha256"):
            raise FingerprintError(409, "이 결과에는 파일 해시가 없어(URL 입력 등) 같은 파일인지 확인할 수 없습니다. path 로 등록하세요.")
        return result["input_path"], result["content_sha256"]

    #------------------------------------------------------------------
    # 파일 하나를 읽어 지문을 만든다. (경로 검사는 /classify 와 같은 validate_source_path)
    # -out: sketch:Sketch · stats:dict · sha256_hex:str|None (URL 이면 None)
    #------------------------------------------------------------------
    def _read_and_sketch(self, path:str, expected_sha256:Optional[str] = None):
        path_ok, path_message = validate_source_path(path=path, settings=self.settings_fn())
        if not path_ok:
            raise FingerprintError(403, path_message)

        # 1) 파일이 그대로인지 (request_id 등록 : 분류한 뒤 바뀐 파일이면 거부)
        sha256_hex = None
        if not is_url(path):
            if not os.path.isfile(path):
                raise FingerprintError(404, "파일이 없습니다.")
            sha256_hex = file_sha256(path)
        if expected_sha256 is not None and sha256_hex != expected_sha256:
            raise FingerprintError(409, "분류한 뒤 파일 내용이 바뀌었습니다 (sha256 다름). 다시 분류하거나 path 로 등록하세요.")

        # 2) 전체 글
        full_text, stats, error_message = self.extract_fn(path)
        if error_message:
            raise FingerprintError(400, f"글을 추출하지 못했습니다: {error_message}")
        if sha256_hex is not None and file_sha256(path) != sha256_hex:
            raise FingerprintError(409, "읽는 동안 파일이 바뀌었습니다. 다시 시도하세요.")

        # 3) 지문
        settings = self.settings()
        sketch = self._sketch(text=full_text, state=self.state, settings=settings)
        if self._is_too_short(text=full_text, sketch=sketch, settings=settings):
            raise FingerprintError(400, f"지문을 만들기에 글이 짧음 (공통 문구를 뺀 글이 모자라거나 {settings['MIN_CHARS']}자 미만)")
        return sketch, stats, sha256_hex

    #------------------------------------------------------------------
    # 등록 → pending_approval (US1)
    # -out: row:dict
    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : kind · published_ref · published_on 추가 (공표 원문이면 등급은 늘 O)
    def register(self, path:str, request_id:str, name:str, grade:str, reason:str, registered_by:str,
                 kind:str = KIND_SOURCE, published_ref:str = "", published_on:str = "") -> dict:
        if kind not in FINGERPRINT_KINDS:
            raise FingerprintError(400, f"kind 는 {' · '.join(FINGERPRINT_KINDS)} 중 하나여야 합니다.")
        self._require_kind(kind)
        is_public = kind == KIND_PUBLIC
        if is_public:
            if grade not in ("", PUBLIC_GRADE):
                raise FingerprintError(400, "공표 원문에는 grade 를 적지 않습니다 (늘 O).")
            grade = PUBLIC_GRADE
            self._check_published(published_ref=published_ref, published_on=published_on)
        elif grade not in REGISTER_GRADES:
            raise FingerprintError(400, "grade 는 C 또는 S 여야 합니다.")
        elif published_ref.strip() or published_on.strip():
            raise FingerprintError(400, "published_ref · published_on 은 공표 원문(kind=public)에만 적습니다.")
        if not reason.strip():
            raise FingerprintError(400, "reason(등록 사유)이 필요합니다.")
        if not registered_by.strip():
            raise FingerprintError(400, "registered_by(등록자)가 필요합니다.")

        source_path, expected_sha256 = self._resolve_source(path=path.strip(), request_id=request_id.strip())
        sketch, stats, sha256_hex = self._read_and_sketch(path=source_path, expected_sha256=expected_sha256)
        settings = self.settings()

        with self.write_lock:
            self._require_ready()
            for existing in self.store.find_by_sha(sha256_hex) if sha256_hex else []:
                if existing["status"] != STATUS_DISABLED:
                    if existing["kind"] != kind:   # [bong][2026-12-24] MD-034 : 같은 파일이 기밀이면서 공표일 수는 없음 (FR-003)
                        raise FingerprintError(409, f"같은 파일이 {KIND_NAMES[existing['kind']]}으로 등록되어 있습니다: "
                                                    f"{existing['id']} ({existing['status']}). 어느 쪽이 맞는지 확인하고 그쪽을 먼저 끄거나 지우세요.")
                    raise FingerprintError(409, f"같은 파일이 이미 등록되어 있습니다: {existing['id']} ({existing['status']})")
            row = {
                "id": (PUBLIC_ID_PREFIX if is_public else FINGERPRINT_ID_PREFIX) + secrets.token_hex(6),
                "kind": kind, "published_ref": published_ref.strip() or None, "published_on": published_on.strip() or None,
                "name": name.strip() or os.path.basename(source_path), "grade": grade, "reason": reason.strip(),
                "status": STATUS_PENDING, "sketch": hashes_to_blob(sketch.hashes),
                "shingle_count": sketch.shingle_count, "char_count": sketch.char_count,
                "shingle_chars": int(settings["SHINGLE_CHARS"]), "sample_modulus": int(settings["SAMPLE_MODULUS"]),
                "normalize_version": NORMALIZE_VERSION, "source_path": source_path, "source_sha256": sha256_hex,
                "source_kind": SOURCE_KIND_OCR if stats.get("has_ocr_blocks") else SOURCE_KIND_TEXT,
                "source_request_id": request_id.strip() or None, "registered_by": registered_by.strip(),
            }
            self.store.insert(row)
        return self.store.get(row["id"])

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 공표처 · 공표일 검사 (FR-002)
    #   => 공표일이 오늘 뒤면 거부 : 엠바고가 걸린 보도자료는 아직 공표된 자료가 아님
    #------------------------------------------------------------------
    def _check_published(self, published_ref:str, published_on:str):
        if not published_ref.strip():
            raise FingerprintError(400, "published_ref(공표처 — 주소나 문서 번호)가 필요합니다.")
        published_text = published_on.strip()
        try:
            published_date = datetime.strptime(published_text, DATE_FORMAT).date()
        except ValueError:
            published_date = None
        if published_date is None or len(published_text) != DATE_LENGTH:
            raise FingerprintError(400, "published_on(공표일)은 'YYYY-MM-DD' 여야 합니다.")
        if published_date > date.today():
            raise FingerprintError(400, "공표일이 오늘보다 뒤입니다. 공표한 뒤에 등록하세요.")

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-034 : 공표 원문이 사용 중인 기밀 원본과 겹치는지 (FR-003)
    #   => 두 방향 모두 봄. 긴 공표 원문 속에 짧은 기밀 원본이 통째로 들어 있으면
    #      '공표 원문 중 기밀에 있는 비율' 은 낮지만 '기밀 중 공표 원문에 있는 비율' 은 높다.
    #   => 원본 지문 기능(FINGERPRINT.ENABLED)이 꺼져 있어도 DB 에 남은 기밀 원본과 견줌
    # -out: conflict:dict|None = {id, ratio}
    #------------------------------------------------------------------
    def _find_source_conflict(self, row:dict, settings:dict) -> Optional[dict]:
        threshold = float(settings["MATCH_CONTAINMENT"])
        public_hashes = set(blob_to_hashes(row["sketch"]))
        for source_row in self.store.list_rows(status=STATUS_ACTIVE, kind=KIND_SOURCE):
            if not self._is_usable(row=source_row, settings=settings):
                continue
            source_hashes = blob_to_hashes(source_row["sketch"])
            shorter_count = min(len(public_hashes), len(source_hashes))
            if shorter_count == 0:
                continue
            matched_count = len(public_hashes.intersection(source_hashes))
            ratio = matched_count / shorter_count   # 짧은 쪽 기준 = 두 방향 비율 중 큰 값
            if ratio >= threshold:
                return {"id": source_row["id"], "ratio": ratio}
        return None

    #------------------------------------------------------------------
    # 승인 : pending_approval → active (등록자와 다른 사람, REQUIRE_SEPARATE_APPROVER)
    #------------------------------------------------------------------
    def approve(self, fingerprint_id:str, approver:str, reason:str = "") -> dict:
        with self.write_lock:
            row = self._get_row(fingerprint_id)
            self._require_kind(row["kind"])   # [bong][2026-12-24] MD-034
            settings = self.settings()
            is_same_person = approver.strip().casefold() == row["registered_by"].strip().casefold()
            if is_same_person and settings["REQUIRE_SEPARATE_APPROVER"]:
                raise FingerprintError(403, "등록한 사람은 승인할 수 없습니다. 다른 승인자가 필요합니다 (REQUIRE_SEPARATE_APPROVER).")
            if not self._is_usable(row=row, settings=settings):
                raise FingerprintError(409, "등록한 뒤 지문 설정(SHINGLE_CHARS · SAMPLE_MODULUS)이 바뀌었습니다. 다시 등록하세요.")
            if row["kind"] == KIND_PUBLIC:   # [bong][2026-12-24] MD-034
                conflict = self._find_source_conflict(row=row, settings=settings)
                if conflict is not None:
                    raise FingerprintError(409, f"사용 중인 기밀 원본 {conflict['id']} 과 {conflict['ratio'] * 100:.0f}% 겹쳐 "
                                                "공표 원문으로 승인할 수 없습니다.")
            return self._change(row=row, from_status=STATUS_PENDING, to_status=STATUS_ACTIVE,
                                action="approve", actor=approver, reason=reason)

    #------------------------------------------------------------------
    # 끄기 : active → disabled (지문은 남음)
    #------------------------------------------------------------------
    def disable(self, fingerprint_id:str, actor:str, reason:str = "") -> dict:
        with self.write_lock:
            return self._change(row=self._get_row(fingerprint_id), from_status=STATUS_ACTIVE, to_status=STATUS_DISABLED,
                                action="disable", actor=actor, reason=reason)

    def _change(self, row:dict, from_status:str, to_status:str, action:str, actor:str, reason:str) -> dict:
        changed = self.store.change_status(row=row, from_status=from_status, to_status=to_status,
                                           action=action, actor=actor.strip(), reason=reason)
        if not changed:
            raise FingerprintError(409, f"지금 상태({row['status']})에서는 할 수 없습니다 ({from_status} 이어야 함).")
        self._rebuild(settings=self.settings())
        return self.store.get(row["id"])

    #------------------------------------------------------------------
    # 지우기 : 해시까지 지우고 이력만 남김 (어느 상태든)
    #------------------------------------------------------------------
    def delete(self, fingerprint_id:str, actor:str, reason:str = ""):
        with self.write_lock:
            row = self._get_row(fingerprint_id)
            self.store.delete(row=row, actor=actor.strip(), reason=reason)
            self._rebuild(settings=self.settings())

    # [bong][2026-12-24] MD-034 : kind 로 거르기
    def list_rows(self, status:str = "", kind:str = "") -> list:
        self._require_ready()
        if kind and kind not in FINGERPRINT_KINDS:
            raise FingerprintError(400, f"kind 는 {' · '.join(FINGERPRINT_KINDS)} 중 하나여야 합니다.")
        if status and status not in FINGERPRINT_STATUSES:
            raise FingerprintError(400, f"status 는 {' · '.join(FINGERPRINT_STATUSES)} 중 하나여야 합니다.")
        return self.store.list_rows(status=status, kind=kind)

    #------------------------------------------------------------------
    # 이력 (지운 지문도 볼 수 있음)
    #------------------------------------------------------------------
    def history(self, fingerprint_id:str) -> list:
        self._require_ready()
        rows = self.store.history(fingerprint_id)
        if not rows:
            raise FingerprintError(404, f"지문이 없습니다: {fingerprint_id}")
        return rows

    #------------------------------------------------------------------
    # 등록 전 시험 (US3) : 파일들과의 포함률 → 무관한 문서가 많이 걸리는지 미리 봄. 등급 · 상태는 바꾸지 않음
    # -in : paths:list = 견줄 파일 (비면 최근 문서 분류 결과에서 sample 개)
    # -out: report:dict = {id, threshold, tested, over_count, files:[{path, containment, jaccard, over}], errors, warnings, messages}
    #------------------------------------------------------------------
    def run_test(self, fingerprint_id:str, paths:list, sample:int, actor:str) -> dict:
        row = self._get_row(fingerprint_id)
        settings = self.settings()
        if not self._is_usable(row=row, settings=settings):
            raise FingerprintError(409, "등록한 뒤 지문 설정(SHINGLE_CHARS · SAMPLE_MODULUS)이 바뀌었습니다. 다시 등록하세요.")
        if bool(paths) == bool(sample):
            raise FingerprintError(400, "paths 와 sample 중 하나만 주세요.")
        if len(paths) > MAX_TEST_FILES or sample > MAX_TEST_FILES or sample < 0:
            raise FingerprintError(400, f"한 번에 {MAX_TEST_FILES}건까지 시험할 수 있습니다.")

        started = time.perf_counter()
        test_paths = list(paths) or self._sample_paths(sample=sample)
        threshold = float(settings["MATCH_CONTAINMENT"])
        if row["kind"] == KIND_PUBLIC:   # [bong][2026-12-24] MD-034 : 공표 원문은 자기 문턱으로
            threshold = float(self.public_settings()["MATCH_CONTAINMENT"])
        source_hashes = blob_to_hashes(row["sketch"])
        files:list = []
        errors:list = []
        for path in test_paths:
            try:
                sketch, _stats, sha256_hex = self._read_and_sketch(path=path)
            except FingerprintError as e:
                errors.append({"path": path, "error": e.message})
                continue
            if sha256_hex is not None and sha256_hex == row["source_sha256"]:
                errors.append({"path": path, "error": "원본과 같은 파일이라 뺌"})
                continue
            containment, jaccard = compare_sketches(new_sketch=sketch, source_hashes=source_hashes)
            files.append({"path": path, "containment": round(containment, RATIO_DIGITS), "jaccard": round(jaccard, RATIO_DIGITS),
                          "over": containment >= threshold})
        files.sort(key=lambda item: item["containment"], reverse=True)

        over_count = sum(1 for item in files if item["over"])
        warnings:list = []
        messages:list = []
        if files and over_count / len(files) >= MANY_MATCHES_RATE:
            warnings.append(WARNING_MANY_MATCHES)
            messages.append("시험한 문서의 10% 이상이 문턱을 넘었습니다. 무관한 문서라면 공통 양식 문구를 "
                            "FINGERPRINT.BOILERPLATE_FILE 에 더하거나 문턱을 올리세요.")
        self.store.add_history(row=row, action="test", actor=actor, reason=f"시험 {len(files)}건 중 {over_count}건이 문턱 이상")
        return {"id": row["id"], "threshold": threshold, "tested": len(files), "over_count": over_count, "files": files,
                "errors": errors, "warnings": warnings, "messages": messages,
                "elapsed_sec": round(time.perf_counter() - started, 3)}

    #------------------------------------------------------------------
    # 지난 결과에서 최근 문서 경로 고르기 (문서마다 하나, 지금도 파일이 있는 것만)
    #------------------------------------------------------------------
    def _sample_paths(self, sample:int) -> list:
        sampled:list = []
        for result in reversed(self.result_store_fn().list_latest_results()):   # 최근 것부터
            path = result.get("input_path") or ""
            if result.get("source_type") == "document" and path not in sampled and os.path.isfile(path):
                sampled.append(path)
            if len(sampled) >= sample:
                break
        return sampled


#------------------------------------------------------------------
# DB 줄 → 응답 (해시 배열은 내보내지 않음)
#------------------------------------------------------------------
def to_item(row:dict, policy_version:Optional[str] = None) -> FingerprintItem:
    shown = {name: value for name, value in row.items() if name in FingerprintItem.model_fields}
    return FingerprintItem(**shown, policy_version=policy_version)


#------------------------------------------------------------------
# /fingerprints* 라우트를 앱에 붙인다. (앱 전역 의존성 = API 키 검사가 그대로 붙음)
# -in : fastapi_app:FastAPI · service:FingerprintService
# -in : resolve_actor(body_value, header_value, field_name) = app._resolve_actor (본문 이름 또는 X-Reviewer 헤더, 없으면 400)
#------------------------------------------------------------------
def register_fingerprint_routes(fastapi_app, service:FingerprintService, resolve_actor:Callable):

    # 처리 오류 → HTTP 오류. DB 가 쓰는 중에 깨지면 기능만 끄고 503
    @contextmanager
    def http_errors():
        try:
            yield
        except FingerprintError as e:
            raise HTTPException(status_code=e.status_code, detail=e.message)
        except sqlite3.OperationalError as e:
            # 잠김 · 디스크 부족 등 잠깐의 문제 : 이미 메모리에 있는 색인은 계속 씀
            print(f"[error]fingerprints API=>{type(e).__name__}")
            raise HTTPException(status_code=503, detail="지문 DB 에 쓰지 못했습니다. 잠시 뒤 다시 시도하세요.")
        except (sqlite3.DatabaseError, ValueError) as e:
            service._turn_off(reason=f"지문 DB 오류 ({type(e).__name__})")
            raise HTTPException(status_code=503, detail="지문 DB 가 깨져 원본 지문 기능을 껐습니다.")

    def policy_version() -> Optional[str]:
        return service.registry_fn().version or None

    def create_fingerprint(body:FingerprintCreate, x_reviewer:Optional[str] = Header(default=None)):
        registered_by = resolve_actor(body.registered_by, x_reviewer, "registered_by")
        with http_errors():
            row = service.register(path=body.path, request_id=body.request_id, name=body.name, grade=body.grade,
                                   reason=body.reason, registered_by=registered_by, kind=body.kind,
                                   published_ref=body.published_ref, published_on=body.published_on)   # [bong][2026-12-24] MD-034
            return to_item(row)

    def list_fingerprints(status:str = "", kind:str = ""):   # [bong][2026-12-24] MD-034 : kind 추가
        with http_errors():
            rows = service.list_rows(status=status, kind=kind)
            return {"count": len(rows), "fingerprints": [to_item(row) for row in rows]}

    def get_fingerprint_history(fingerprint_id:str):
        with http_errors():
            return {"id": fingerprint_id, "history": service.history(fingerprint_id)}

    def fingerprint_test(fingerprint_id:str, body:FingerprintTest, x_reviewer:Optional[str] = Header(default=None)):
        with http_errors():
            return service.run_test(fingerprint_id=fingerprint_id, paths=body.paths, sample=body.sample,
                                    actor=(body.actor or x_reviewer or "api").strip())

    def approve_fingerprint(fingerprint_id:str, body:FingerprintApprove, x_reviewer:Optional[str] = Header(default=None)):
        approver = resolve_actor(body.approver, x_reviewer, "approver")
        with http_errors():
            row = service.approve(fingerprint_id=fingerprint_id, approver=approver, reason=body.reason)
            return to_item(row, policy_version=policy_version())

    def disable_fingerprint(fingerprint_id:str, body:FingerprintAction, x_reviewer:Optional[str] = Header(default=None)):
        actor = resolve_actor(body.actor, x_reviewer, "actor")
        with http_errors():
            row = service.disable(fingerprint_id=fingerprint_id, actor=actor, reason=body.reason)
            return to_item(row, policy_version=policy_version())

    def delete_fingerprint(fingerprint_id:str, body:FingerprintAction, x_reviewer:Optional[str] = Header(default=None)):
        actor = resolve_actor(body.actor, x_reviewer, "actor")
        with http_errors():
            service.delete(fingerprint_id=fingerprint_id, actor=actor, reason=body.reason)
            return {"id": fingerprint_id, "deleted": True, "policy_version": policy_version()}

    fastapi_app.add_api_route("/fingerprints", create_fingerprint, methods=["POST"], response_model=FingerprintItem)
    fastapi_app.add_api_route("/fingerprints", list_fingerprints, methods=["GET"])
    fastapi_app.add_api_route("/fingerprints/{fingerprint_id}/history", get_fingerprint_history, methods=["GET"])
    fastapi_app.add_api_route("/fingerprints/{fingerprint_id}/test", fingerprint_test, methods=["POST"])
    fastapi_app.add_api_route("/fingerprints/{fingerprint_id}/approve", approve_fingerprint, methods=["POST"], response_model=FingerprintItem)
    fastapi_app.add_api_route("/fingerprints/{fingerprint_id}/disable", disable_fingerprint, methods=["POST"], response_model=FingerprintItem)
    fastapi_app.add_api_route("/fingerprints/{fingerprint_id}", delete_fingerprint, methods=["DELETE"])
