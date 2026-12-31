#----------------------------------------------------------------------
# moai_decide 결과 저장소 — SQLite 기반 분류 결과 저장
# - 설치 : 없음 (Python 내장 sqlite3 모듈 사용)
# - 실행 : from src.server.result_store import ResultStore
# - 출처 : cli_decide/doc/design.md Phase 4 (일괄 처리 & 결과 관리)
#----------------------------------------------------------------------
# 기능 개요:
#   - POST /classify 결과를 SQLite에 저장
#   - 요청 ID로 결과 조회
#   - 전체 결과 목록 조회 (페이지네이션)
#   - 통계 조회 (등급별 건수, 평균 처리 시간)
#   - [bong][2026-12-17] MD-015 정보시스템 · 저장소 태그 저장, 시스템별 등급 집계용 묶음 수 (get_system_group_counts)
#   - [bong][2026-12-17] MD-015 US3 리포트 : 근거 표본 · 문서 행 · 모델 수 · 하향 이력 (get_grade_samples 등)
#   - [bong][2026-12-17] MD-015 US4 기존 결과 태그 일괄 지정 · 되돌리기 (assign_tags · undo_tag_assignment)
#   - [bong][2026-12-18] MD-021 사용자 정의 탐지기 · 이력 (detectors · detector_history 표)
#----------------------------------------------------------------------
# 사용 예시:
#   from src.server.result_store import ResultStore
#   store = ResultStore("data/results.db")
#   store.save_result(response_dict)  # ClassifyResponse를 dict로 저장
#   result = store.get_result(request_id)  # 요청 ID로 조회
#----------------------------------------------------------------------

import os
import re   # [bong][2026-12-24] MD-028 프로파일 이름 검사
import sqlite3
import json
from datetime import datetime
from typing import Optional

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 기본 DB 파일 경로
DEFAULT_DB_PATH = "data/moai_decide_results.db"

# 테이블 스키마
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS classify_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT UNIQUE NOT NULL,
    batch_id TEXT,
    source_type TEXT NOT NULL,
    input_path TEXT NOT NULL,
    status TEXT NOT NULL,
    label TEXT,
    code TEXT,
    confidence REAL,
    probs_json TEXT,
    rationale_json TEXT,
    processing_json TEXT,
    error_code TEXT,
    error_message TEXT,
    elapsed_ms INTEGER,
    created_at TEXT NOT NULL
)
"""

CREATE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_request_id ON classify_results(request_id);
CREATE INDEX IF NOT EXISTS idx_batch_id ON classify_results(batch_id);
CREATE INDEX IF NOT EXISTS idx_created_at ON classify_results(created_at);
CREATE INDEX IF NOT EXISTS idx_status ON classify_results(status);
CREATE INDEX IF NOT EXISTS idx_label ON classify_results(label);
"""

# [bong][2026-12-16] MD-001 비동기 분류 : 나중에 추가한 컬럼 (기존 DB 는 _init_db 에서 ALTER 로 붙임)
#   => doc_id : 문서중앙화가 보낸 문서 고유 ID, job_id : 비동기 작업 ID (동기 /classify 결과는 둘 다 NULL)
# [bong][2026-12-16] MD-002 등급 라벨 : content_sha256(본문 해시) · policy_version(정책 파일 해시) · engine_version(판정 엔진) 추가
#   => 라벨 묶음은 '분류한 그때'의 정책 · 엔진 값을 담아야 해서 분류 때 함께 저장한다 (나중에 만들면 바뀐 값이 들어감).
#   => content_sha256 은 로컬 파일 입력만 채움 (URL 입력 · 예전 행은 NULL)
ADDED_COLUMNS = [
    ("doc_id", "TEXT"),
    ("job_id", "TEXT"),
    ("content_sha256", "TEXT"),
    ("policy_version", "TEXT"),
    ("engine_version", "TEXT"),
    # [bong][2026-12-16] MD-003 트리아지 · 사람 검토
    #   => review_status : auto_confirmed | needs_review | reviewed | pending_approval (트리아지 전 결과는 NULL)
    #   => review_reason : 검토로 보낸 이유 (사람이 검토한 뒤에도 남겨 표본 · 사유별 통계에 씀)
    #   => provisional_grade : 검토 대기 중 잠정 등급 (판정 · 상향 위험 등급 중 높은 쪽)
    #   => final_grade : 지금 최종 등급 (처음은 판정 등급, 사람이 바꾸면 그 등급)
    #   => manual_override : 1 이면 사람이 정한 등급 (다시 자동 분류해도 덮어쓰지 않음, US3)
    #   => pending_grade : 승인을 기다리는 하향 등급
    ("review_status", "TEXT"),
    ("review_reason", "TEXT"),
    ("provisional_grade", "TEXT"),
    ("final_grade", "TEXT"),
    ("manual_override", "INTEGER DEFAULT 0"),
    ("reviewer", "TEXT"),
    ("reviewed_at", "TEXT"),
    ("pending_grade", "TEXT"),
    # [bong][2026-12-16] MD-004 택소노미 판정 결과 JSON (options.taxonomy 가 있을 때만)
    ("taxonomy_json", "TEXT"),
    # [bong][2026-12-16] MD-005 업무 기본등급 상속 (final_grade 는 MD-003 컬럼을 같이 씀)
    ("grade_source", "TEXT"),
    ("business_default", "TEXT"),
    ("business_key_json", "TEXT"),
    ("business_inferred_candidate_json", "TEXT"),
    # [bong][2026-12-16] MD-006 정책 · 모델 기록 (policy_version 은 MD-002 컬럼을 같이 씀 — 이제 '정책 묶음 지문')
    #   => policy_components_json : 이 결과에 실제로 적용된 구성 요소 지문 {이름: 'sha256:…'}
    #   => models_json : 판정에 실제로 부른 모델 {llm, lora, vlm}
    #   => options_json : 요청 옵션 (업무 코드 · 택소노미 등) — 재분류 때 같은 옵션으로 다시 보내려고
    ("policy_components_json", "TEXT"),
    ("models_json", "TEXT"),
    ("policy_loaded_at", "TEXT"),
    ("options_json", "TEXT"),
    # [bong][2026-12-16] MD-011 컨테이너(압축 · 메일) 결과 {children, partial, probs_combined, container} — 컨테이너만, 그 밖은 NULL
    ("container_json", "TEXT"),
    # [bong][2026-12-17] MD-015 정보시스템 · 저장소 태그 (요청 options.system_id · repository, 없으면 NULL)
    #   => options_json 에도 남지만 GROUP BY · 인덱스를 쓰려고 전용 컬럼에 따로 저장 (plan Phase 0)
    ("system_id", "TEXT"),
    ("repository", "TEXT"),
    # [bong][2026-12-17] MD-016 기관 세부기준 매칭 (rationale.agency · criteria_id, 매칭 안 함 · 없음이면 NULL)
    #   => rationale_json 에도 있지만 통계 GROUP BY 용 전용 컬럼. INSERT 뒤 같은 트랜잭션의 UPDATE 로 채움
    ("agency", "TEXT"),
    ("criteria_id", "TEXT"),
    # [bong][2026-12-29] MD-043 망 등급 점검 (저장할 때 적용한 허용 등급 · 위반 0/1, 점검하지 않았으면 NULL)
    ("zone_max_grade", "TEXT"),
    ("zone_violated", "INTEGER"),
]
# [bong][2026-12-16] MD-006 등급 변경 원인
CAUSE_POLICY_CHANGE = "policy_change"     # 판정 구성 요소(정책 · 문턱 · 매핑 · 택소노미) 지문이 직전과 다름
CAUSE_MODEL_CHANGE = "model_change"       # 모델(LLM · LoRA · VLM)이 직전과 다름
CAUSE_RECLASSIFY = "reclassify"           # POST /reclassify 배치로 다시 분류
CAUSE_REVIEW = "review"                   # 사람 검토로 최종 등급을 바꿈
CAUSE_CONTENT_CHANGE = "content_change"   # 같은 문서의 본문이 바뀜
CAUSE_OTHER = "other"                     # 그 밖 (같은 조건인데 판정이 흔들림 등)
GRADE_RANK = {"O": 1, "S": 2, "C": 3}     # 올라감 · 내려감 판단용 (C 가 가장 높음)

# [bong][2026-12-17] MD-015 US3 리포트용 SQL 조각 (상수 문자열만 — 사용자 입력 아님, 값은 늘 ? 바인딩)
#   => EFFECTIVE_GRADE_SQL : 현재 등급 = grades.effective_grade 와 같은 규칙
#        final_grade 가 올바르면 그것, 아니면 code → 검토 · 승인 대기면 잠정 등급(provisional_grade)과 비교해 높은 쪽
#      (표본을 SQL 에서 등급으로 거르고 LIMIT 하려고 SQL 로 옮김. 같음은 test_n2sf_report 가 모든 조합으로 확인)
_BASE_GRADE_SQL = ("(CASE WHEN final_grade IN ('C','S','O') THEN final_grade "
                   "WHEN code IN ('C','S','O') THEN code ELSE NULL END)")
_BASE_RANK_SQL = f"(CASE {_BASE_GRADE_SQL} WHEN 'C' THEN 3 WHEN 'S' THEN 2 WHEN 'O' THEN 1 ELSE 0 END)"
_PROVISIONAL_RANK_SQL = "(CASE provisional_grade WHEN 'C' THEN 3 WHEN 'S' THEN 2 WHEN 'O' THEN 1 ELSE 0 END)"
EFFECTIVE_GRADE_SQL = (
    "CASE WHEN review_status IN ('needs_review','pending_approval') AND provisional_grade IN ('C','S','O') "
    f"AND {_PROVISIONAL_RANK_SQL} > {_BASE_RANK_SQL} THEN provisional_grade ELSE {_BASE_GRADE_SQL} END"
)
DOC_KEY_SQL = "(CASE WHEN doc_id IS NULL OR doc_id = '' THEN input_path ELSE doc_id END)"   # grade_history.doc_key 와 같은 규칙
GRADE_RANK_SQL_FROM = "(CASE h.from_grade WHEN 'C' THEN 3 WHEN 'S' THEN 2 WHEN 'O' THEN 1 ELSE 0 END)"
GRADE_RANK_SQL_TO = "(CASE h.to_grade WHEN 'C' THEN 3 WHEN 'S' THEN 2 WHEN 'O' THEN 1 ELSE 9 END)"   # 모르는 등급은 하향 아님(9)
GRADE_PROB_KEY = {"C": "critical", "S": "secure", "O": "open"}   # probs_json 의 키 (등급 코드 → 라벨)
LOWERING_REVIEW_ACTIONS = ["downgrade", "request_downgrade", "approve", "reject"]   # 리포트 하향 절에 넣는 검토 행위 (plan)

# [bong][2026-12-17] MD-015 US4 : 태그 일괄 지정 기록 (되돌리기용)
#   => tag_assignments : 한 번 실행에 한 줄 (조건 · 붙인 태그 · 실행자 · 건수 · 되돌린 시각)
#   => tag_assignment_items : 바꾼 행마다 이전 태그 · 이전 options_json (되돌릴 때 그대로 복원)
CREATE_TAG_ASSIGN_SQL = [
    """
    CREATE TABLE IF NOT EXISTS tag_assignments (
        batch_id TEXT PRIMARY KEY,
        criteria_json TEXT NOT NULL,
        system_id TEXT NOT NULL,
        repository TEXT,
        overwrite INTEGER NOT NULL DEFAULT 0,
        actor TEXT,
        matched INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        undone_at TEXT,
        undone_by TEXT,
        undone_count INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tag_assignment_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        old_system_id TEXT,
        old_repository TEXT,
        old_options_json TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tag_assignment_items_batch ON tag_assignment_items(batch_id)",
]
TAG_ACTION_UPDATE = "update"         # 태그를 바꿀 행
TAG_ACTION_UNCHANGED = "unchanged"   # 이미 같은 태그
TAG_ACTION_SKIP = "skip"             # 다른 태그가 붙어 있어 건너뜀 (overwrite=False)
TAG_ERROR_EXPECTED_MISMATCH = "expected_mismatch"   # 미리보기 뒤 대상이 바뀜 (expected_updates 와 다름)
TAG_ERROR_TOO_MANY = "too_many"                     # 한 번에 바꿀 수 있는 행 수 초과
TAG_ERROR_NOT_FOUND = "not_found"                   # 되돌릴 배치 없음
TAG_ERROR_ALREADY_UNDONE = "already_undone"         # 이미 되돌린 배치
TAG_ERROR_DB = "db_error"

# [bong][2026-12-18] MD-021 : 사용자 정의 문서유형 탐지기 (src/server/detectors.py 가 씀)
#   => detectors : 탐지기 한 개에 한 줄. status = draft(초안) | active(승인 · 판정에 쓰임) | disabled(끔)
#      keywords_json · last_test_json 은 JSON 글 (목록 · 마지막 사전 시험 결과)
#   => detector_history : 생성 · 시험 · 승인 · 끄기를 지우지 않고 쌓음 (FR-005)
#      file_sha_before · file_sha_after : custom 분류체계 파일 지문 (파일을 쓰지 않은 행위는 NULL, 파일이 없으면 '')
#      → 마지막 '파일 쓰기' 행의 file_sha_after 와 지금 파일 지문이 다르면 누가 손으로 고친 것 (덮어쓰기 방지 409)
CREATE_DETECTOR_SQL = [
    """
    CREATE TABLE IF NOT EXISTS detectors (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        description TEXT,
        keywords_json TEXT,
        sample_path TEXT,
        sample_sha256 TEXT,
        default_grade TEXT,
        status TEXT NOT NULL,
        last_test_json TEXT,
        created_at TEXT NOT NULL,
        approved_at TEXT,
        updated_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS detector_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        detector_id TEXT NOT NULL,
        action TEXT NOT NULL,
        at TEXT NOT NULL,
        actor TEXT,
        file_sha_before TEXT,
        file_sha_after TEXT,
        policy_version TEXT,
        note TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_detector_history_detector ON detector_history(detector_id)",
]
# [bong][2026-12-29] MD-043 : 망 등급 위반 경보 기록 (src/server/zone_check.py 가 씀). alert_key 가 고유라 같은 위반은 한 번만
CREATE_ZONE_SQL:list = [
    """
    CREATE TABLE IF NOT EXISTS zone_alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        alert_key TEXT NOT NULL UNIQUE,
        request_id TEXT NOT NULL,
        doc_id TEXT,
        system_id TEXT NOT NULL,
        repository TEXT,
        max_grade TEXT NOT NULL,
        grade TEXT NOT NULL,
        status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_zone_alerts_created ON zone_alerts(created_at)",
]
DETECTOR_ID_PREFIX = "det_"   # 탐지기 id 앞머리 (det_001, det_002 …)

ADDED_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_doc_id ON classify_results(doc_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_id ON classify_results(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_content_sha256 ON classify_results(content_sha256)",   # [bong][2026-12-16] 해시로 라벨 다시 찾기
    "CREATE INDEX IF NOT EXISTS idx_review_status ON classify_results(review_status)",     # [bong][2026-12-16] 검토 대기 목록
    "CREATE INDEX IF NOT EXISTS idx_input_path ON classify_results(input_path)",           # [bong][2026-12-16] MD-006 doc_id 없는 결과의 직전 결과 찾기
    "CREATE INDEX IF NOT EXISTS idx_system_id ON classify_results(system_id)",             # [bong][2026-12-17] MD-015 시스템별 집계
]

# [bong][2026-12-16] MD-006 : 등급 변경 이력 (같은 문서의 최종 등급이 바뀔 때마다, FR-004)
#   => doc_key : doc_id (없으면 input_path — key_weak=1 '키 약함')
#   => cause : policy_change | model_change | reclassify | review | content_change | other
#   => changed_components · changed_models : 직전 결과와 지문이 다른 구성 요소 · 모델 이름 (JSON 목록)
CREATE_GRADE_HISTORY_SQL = """
CREATE TABLE IF NOT EXISTS grade_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_key TEXT NOT NULL,
    key_weak INTEGER NOT NULL DEFAULT 0,
    from_grade TEXT,
    to_grade TEXT NOT NULL,
    cause TEXT NOT NULL,
    changed_components_json TEXT,
    changed_models_json TEXT,
    request_id TEXT NOT NULL,
    previous_request_id TEXT,
    batch_id TEXT,
    created_at TEXT NOT NULL
)
"""
CREATE_GRADE_HISTORY_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_grade_history_key ON grade_history(doc_key)",
    "CREATE INDEX IF NOT EXISTS idx_grade_history_created ON grade_history(created_at)",
]

# [bong][2026-12-16] MD-006 : 재분류 배치 · 대상 (POST /reclassify)
#   => 대상마다 비동기 작업(classify_jobs) 하나. 원본 파일이 없으면 job_id 없이 status='missing'
CREATE_RECLASSIFY_SQL = [
    """
    CREATE TABLE IF NOT EXISTS reclassify_batches (
        batch_id TEXT PRIMARY KEY,
        criteria_json TEXT NOT NULL,
        policy_version TEXT,
        total INTEGER NOT NULL,
        queued INTEGER NOT NULL,
        missing INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reclassify_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id TEXT NOT NULL,
        source_request_id TEXT NOT NULL,
        doc_key TEXT NOT NULL,
        key_weak INTEGER NOT NULL DEFAULT 0,
        job_id TEXT,
        status TEXT NOT NULL,
        message TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_reclassify_items_batch ON reclassify_items(batch_id)",
]

# [bong][2026-12-16] MD-003 : 사람 검토 이력 (모든 검토 행위를 지우지 않고 쌓음, FR-005)
#   => action : confirm | upgrade | downgrade | request_downgrade | approve | reject | override_kept
#   => from_grade · to_grade : 행위 전후 최종 등급 (승인 요청은 to_grade 에 요청한 등급)
CREATE_REVIEW_HISTORY_SQL = """
CREATE TABLE IF NOT EXISTS review_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    action TEXT NOT NULL,
    from_grade TEXT,
    to_grade TEXT,
    from_status TEXT,
    to_status TEXT,
    reason TEXT,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""
CREATE_REVIEW_HISTORY_INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_review_history_request_id ON review_history(request_id)"

# [bong][2026-12-16] GET /results?review_status=needs_review 를 위험한 사유부터 보이게 하는 순서
#   => 상수 문자열만 쓰므로 SQL 에 그대로 넣어도 안전 (사용자 입력 아님)
REVIEW_REASON_ORDER_SQL = (
    "CASE review_reason "
    "WHEN 'underclass_risk_c' THEN 0 WHEN 'underclass_risk_s' THEN 1 "
    "WHEN 'container_encrypted' THEN 1 WHEN 'container_partial' THEN 1 "   # [bong][2026-12-16] MD-011 못 본 내용 (과소 분류 위험)
    "WHEN 'marking_mismatch_over' THEN 1 WHEN 'marking_mismatch_under' THEN 2 "   # [bong][2026-12-29] MD-041 문서 표시 ≠ 판정 (표시가 높은 쪽이 먼저)
    "WHEN 'secret_detected' THEN 1 WHEN 'zone_violation' THEN 2 "                    # [bong][2026-12-29] MD-044 비밀값 · MD-043 저장소 허용 등급보다 높음
    "WHEN 'always_review_grade' THEN 2 "
    "WHEN 'low_resolution_preview' THEN 3 "    # [bong][2026-12-16] MD-008 저해상도 미리보기 (과소 분류 위험)
    "WHEN 'inferred_business_raise' THEN 4 WHEN 'detector_raise' THEN 4 "   # [bong][2026-12-16] MD-005 · [bong][2026-12-18] MD-021 탐지기 상향
    "WHEN 'fewshot_raise' THEN 4 "             # [bong][2026-12-18] MD-022 이미지 유형 예시 상향
    "WHEN 'fingerprint_raise' THEN 4 "         # [bong][2026-12-22] MD-027 원본 지문 일치 상향
    "WHEN 'doc_chunks_truncated' THEN 5 "      # [bong][2026-12-22] MD-026 긴 문서를 상한까지만 봄
    "WHEN 'low_confidence' THEN 5 WHEN 'low_margin' THEN 6 "
    "WHEN 'cluster_propagated' THEN 7 "        # [bong][2026-12-22] MD-013 군집 전파 표본 점검
    "WHEN 'sample_audit' THEN 7 ELSE 8 END"
)

# 검토 상태가 바뀌는 사이 다른 요청이 먼저 바꿨을 때 (update_review 가 돌려주는 값)
REVIEW_UPDATE_OK = 0
REVIEW_UPDATE_CONFLICT = 1009
REVIEW_UPDATE_ERROR = 1010

# [bong][2026-12-22] MD-013 : update_review 의 plan 에 들어 있으면 함께 바꾸는 칸 (군집 전파 · 되돌리기만 씀, 기존 검토는 넣지 않음)
REVIEW_EXTRA_COLUMNS = ["review_reason", "provisional_grade", "grade_source", "reviewer", "reviewed_at"]


#######################################################################################################
# ResultStore 클래스 — SQLite 기반 결과 저장소
#######################################################################################################
class ResultStore:
    """SQLite 기반 분류 결과 저장소"""

    #######################################################################################################
    # __init__ — 초기화
    #######################################################################################################
    def __init__(self, db_path:str = DEFAULT_DB_PATH):
        """
        결과 저장소를 초기화한다.

        -in : db_path:str = DB 파일 경로 (기본값: "data/moai_decide_results.db")
        """
        self.db_path = db_path
        self._ensure_db_directory()
        self._init_db()

    #######################################################################################################
    # _ensure_db_directory — DB 디렉터리 생성
    #######################################################################################################
    def _ensure_db_directory(self):
        """DB 파일의 디렉터리가 없으면 생성한다."""
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
            print(f"*ResultStore=>DB 디렉터리 생성: {db_dir}")

    #######################################################################################################
    # _init_db — DB 초기화 (테이블 생성)
    #######################################################################################################
    def _init_db(self):
        """SQLite DB를 초기화한다. 테이블이 없으면 생성."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # 테이블 생성
        cursor.execute(CREATE_TABLE_SQL)

        # 인덱스 생성 (개별 실행 — sqlite3는 한 번에 하나의 statement만 허용)
        # CREATE_INDEX_SQL은 여러 CREATE INDEX 문을 포함하므로 각 문을 분리해서 실행
        index_statements = [stmt.strip() for stmt in CREATE_INDEX_SQL.split(";") if stmt.strip()]
        for index_stmt in index_statements:
            cursor.execute(index_stmt)

        #==============================================================
        # [bong][2026-12-16] MD-001 : doc_id · job_id 컬럼이 없으면 추가 (기존 DB 자동 마이그레이션)
        #   => 기존 행은 두 컬럼이 NULL 로 남아 예전 조회 결과와 똑같이 동작한다.
        #==============================================================
        self._add_missing_columns(cursor=cursor)

        # [bong][2026-12-16] MD-003 : 검토 이력 테이블
        cursor.execute(CREATE_REVIEW_HISTORY_SQL)
        cursor.execute(CREATE_REVIEW_HISTORY_INDEX_SQL)

        # [bong][2026-12-16] MD-006 : 등급 변경 이력 · 재분류 배치 테이블
        cursor.execute(CREATE_GRADE_HISTORY_SQL)
        for index_sql in CREATE_GRADE_HISTORY_INDEX_SQL:
            cursor.execute(index_sql)
        for table_sql in CREATE_RECLASSIFY_SQL:
            cursor.execute(table_sql)

        # [bong][2026-12-17] MD-015 US4 : 태그 일괄 지정 기록 테이블
        for table_sql in CREATE_TAG_ASSIGN_SQL:
            cursor.execute(table_sql)

        # [bong][2026-12-18] MD-021 : 사용자 정의 탐지기 · 이력 테이블
        for table_sql in CREATE_DETECTOR_SQL:
            cursor.execute(table_sql)

        # [bong][2026-12-29] MD-043 : 망 등급 위반 경보 기록 테이블
        for table_sql in CREATE_ZONE_SQL:
            cursor.execute(table_sql)

        conn.commit()
        conn.close()

        print(f"*ResultStore=>DB 초기화 완료: {self.db_path}")

    #######################################################################################################
    # _add_missing_columns — 나중에 추가한 컬럼(doc_id · job_id)이 없으면 ALTER TABLE 로 붙인다
    # [bong][2026-12-16] 새로 추가 (MD-001)
    # -in : cursor = 열린 sqlite3 커서 (commit 은 부르는 쪽이 함)
    #######################################################################################################
    def _add_missing_columns(self, cursor):
        # 1) 지금 테이블에 있는 컬럼 이름 목록
        cursor.execute("PRAGMA table_info(classify_results)")
        existing_columns:list = []
        for column_row in cursor.fetchall():
            existing_columns.append(column_row[1])   # table_info 결과 (cid, name, type, ...) 에서 name 만

        # 2) 없는 컬럼만 추가 (컬럼 이름 · 형식은 위 상수라 f-string 으로 넣어도 안전 — 사용자 입력 아님)
        for column_name, column_type in ADDED_COLUMNS:
            if column_name not in existing_columns:
                cursor.execute(f"ALTER TABLE classify_results ADD COLUMN {column_name} {column_type}")
                print(f"*ResultStore=>컬럼 추가: {column_name}")

        # 3) 새 컬럼 인덱스
        for index_sql in ADDED_INDEX_SQL:
            cursor.execute(index_sql)

    #######################################################################################################
    # save_result — 분류 결과 저장
    #######################################################################################################
    # [bong][2026-12-16] doc_id · job_id 인자 추가 (MD-001 비동기 분류에서 넘김, 기본 None 이라 기존 호출 그대로)
    # [bong][2026-12-16] content_sha256 · policy_version · engine_version 인자 추가 (MD-002 등급 라벨)
    def save_result(self, response_dict:dict, batch_id:Optional[str] = None,
                    doc_id:Optional[str] = None, job_id:Optional[str] = None,
                    content_sha256:Optional[str] = None, policy_version:Optional[str] = None,
                    engine_version:Optional[str] = None, review:Optional[dict] = None,
                    options:Optional[dict] = None, history_cause:Optional[str] = None,
                    reclassify_batch_id:Optional[str] = None) -> int:
        # [bong][2026-12-16] MD-006 : options(요청 옵션) 인자 추가, 정책 · 모델 기록은 result.processing 에서 읽음
        """
        분류 결과를 DB에 저장한다.

        -in : response_dict:dict = ClassifyResponse를 dict로 변환한 것
             {
                 "request_id": "uuid",
                 "source_type": "document",
                 "input_path": "/path/to/file.pdf",
                 "status": "success",
                 "result": {
                     "label": "secure",
                     "code": "S",
                     "confidence": 0.87,
                     "probs": {"critical": 0.04, "secure": 0.87, "open": 0.09},
                     "rationale": {...},
                     "processing": {...}
                 },
                 "error": null,
                 "elapsed_ms": 1523,
                 "timestamp": "2026-12-08T10:30:00Z"
             }
        -option : batch_id:Optional[str] = 배치 식별자 (기본값: None)
        -option : doc_id:Optional[str] = 문서중앙화 문서 ID (비동기 요청만, 기본값: None)
        -option : job_id:Optional[str] = 비동기 작업 ID (비동기 요청만, 기본값: None)
        -option : content_sha256:Optional[str] = 입력 파일 본문 sha256 16진수 64자 (로컬 파일만, 기본값: None)
        -option : policy_version:Optional[str] = 분류 기준 파일 해시 'sha256:…' (기본값: None)
        -option : engine_version:Optional[str] = 판정 엔진 'moai_decide 0.1.0 / llm=… / vlm=…' (기본값: None)
        -option : review:Optional[dict] = 트리아지 결과 (MD-003, 기본값: None → 검토 컬럼 NULL)
             {"review_status":"needs_review", "review_reason":"low_confidence", "provisional_grade":"S",
              "final_grade":"S", "manual_override":False, "reviewer":None, "reviewed_at":None}
        -out: int = 저장된 레코드의 id (실패 시 -1)
        """
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            # request_id 추출
            request_id = response_dict.get("request_id", "")
            if not request_id:
                print(f"[error]ResultStore.save_result=>request_id 없음")
                return -1

            # source_type, input_path, status 추출
            source_type = response_dict.get("source_type", "")
            input_path = response_dict.get("input_path", "")
            status = response_dict.get("status", "")

            # result 추출 (성공한 경우)
            result = response_dict.get("result")
            label = None
            code = None
            confidence = None
            probs_json = None
            rationale_json = None
            processing_json = None

            if result:
                label = result.get("label")
                code = result.get("code")
                confidence = result.get("confidence")
                probs_json = json.dumps(result.get("probs", {}), ensure_ascii=False)
                rationale_json = json.dumps(result.get("rationale", {}), ensure_ascii=False)
                processing_json = json.dumps(result.get("processing", {}), ensure_ascii=False)

            # error 추출 (실패한 경우)
            error = response_dict.get("error")
            error_code = None
            error_message = None

            if error:
                error_code = error.get("code")
                error_message = error.get("message")

            # elapsed_ms, timestamp 추출
            elapsed_ms = response_dict.get("elapsed_ms", 0)
            created_at = response_dict.get("timestamp", datetime.now().isoformat())

            # [bong][2026-12-16] MD-004 : 택소노미 판정 결과 (없으면 NULL)
            taxonomy_json = None
            if result and result.get("taxonomy_result"):
                taxonomy_json = json.dumps(result["taxonomy_result"], ensure_ascii=False)

            # [bong][2026-12-16] MD-011 : 컨테이너 결과 (하위 항목 목록 등, 컨테이너가 아니면 NULL)
            container_json = None
            if result and result.get("container"):
                container_value = {
                    "children": result.get("children"),
                    "partial": result.get("partial"),
                    "probs_combined": result.get("probs_combined"),
                    "container": result.get("container"),
                }
                container_json = json.dumps(container_value, ensure_ascii=False)

            # [bong][2026-12-16] MD-003 : 검토 컬럼 값 (없으면 NULL, manual_override 는 0)
            if review is None:
                review = {}
            manual_override_value = 0
            if review.get("manual_override"):
                manual_override_value = 1

            # [bong][2026-12-16] MD-006 : 정책 · 모델 기록은 result.processing 에서 (실패 결과는 policy_version 만)
            policy_components_json = None
            models_json = None
            policy_loaded_at = None
            processing = (result or {}).get("processing") or {}
            if processing.get("policy_components") is not None:
                policy_components_json = json.dumps(processing["policy_components"], ensure_ascii=False, sort_keys=True)
            if processing.get("models") is not None:
                models_json = json.dumps(processing["models"], ensure_ascii=False, sort_keys=True)
            policy_loaded_at = processing.get("policy_loaded_at")
            options_json = None
            if options is not None:
                options_json = json.dumps(options, ensure_ascii=False, sort_keys=True)

            # [bong][2026-12-17] MD-015 : 요청 옵션의 정보시스템 · 저장소 태그를 전용 컬럼으로 (없으면 NULL)
            #   => 재분류(MD-006)는 저장된 options 를 그대로 다시 보내므로 태그가 저절로 이어진다 (FR-003)
            system_id_value = None
            repository_value = None
            if options is not None:
                system_id_value = options.get("system_id")
                repository_value = options.get("repository")

            # [bong][2026-12-16] MD-005 : 업무 기본등급 칸은 응답 result 에서 읽음
            #   => 트리아지가 꺼져 review 가 없어도 최종 등급(final_grade)은 저장
            final_grade_value = review.get("final_grade")
            grade_source_value = None
            business_default_value = None
            business_key_json = None
            business_candidate_json = None
            if result:
                if final_grade_value is None:
                    final_grade_value = result.get("final_grade")
                grade_source_value = result.get("grade_source")
                business_default_value = result.get("business_default")
                if result.get("business_key"):
                    business_key_json = json.dumps(result["business_key"], ensure_ascii=False)
                if result.get("business_inferred_candidate"):
                    business_candidate_json = json.dumps(result["business_inferred_candidate"], ensure_ascii=False)

            # INSERT 쿼리 실행
            # [bong][2026-12-16] doc_id · job_id 컬럼 추가 (MD-001), 검토 컬럼 추가 (MD-003)
            insert_sql = """
            INSERT INTO classify_results (
                request_id, batch_id, source_type, input_path, status,
                label, code, confidence, probs_json, rationale_json, processing_json,
                error_code, error_message, elapsed_ms, created_at, doc_id, job_id,
                content_sha256, policy_version, engine_version,
                review_status, review_reason, provisional_grade, final_grade, manual_override, reviewer, reviewed_at,
                taxonomy_json, grade_source, business_default, business_key_json, business_inferred_candidate_json,
                policy_components_json, models_json, policy_loaded_at, options_json, container_json,
                system_id, repository
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            # [bong][2026-12-17] MD-015 : system_id · repository 컬럼 추가 (자리표시자 37 → 39개)

            cursor.execute(insert_sql, (
                request_id, batch_id, source_type, input_path, status,
                label, code, confidence, probs_json, rationale_json, processing_json,
                error_code, error_message, elapsed_ms, created_at, doc_id, job_id,
                content_sha256, policy_version, engine_version,
                review.get("review_status"), review.get("review_reason"), review.get("provisional_grade"),
                final_grade_value, manual_override_value, review.get("reviewer"), review.get("reviewed_at"),
                taxonomy_json, grade_source_value, business_default_value, business_key_json, business_candidate_json,
                policy_components_json, models_json, policy_loaded_at, options_json,
                container_json,   # [bong][2026-12-16] MD-011
                system_id_value, repository_value,   # [bong][2026-12-17] MD-015
            ))

            last_id = cursor.lastrowid

            # [bong][2026-12-17] MD-016 : 기관 세부기준 매칭 값 (rationale 에 있을 때만, 같은 트랜잭션)
            #   => INSERT 자리표시자를 늘리지 않으려고 따로 UPDATE (다른 기능이 INSERT 를 고쳐도 겹치지 않게)
            rationale_for_criteria = (result or {}).get("rationale") or {}
            agency_value = rationale_for_criteria.get("agency") or None
            criteria_id_value = rationale_for_criteria.get("criteria_id") or None
            if agency_value or criteria_id_value:
                cursor.execute("UPDATE classify_results SET agency = ?, criteria_id = ? WHERE id = ?",
                               (agency_value, criteria_id_value, last_id))

            # [bong][2026-12-29] MD-043 : 저장할 때의 망 등급 점검 결과 (점검했을 때만)
            zone_check = (result or {}).get("zone_check")
            if zone_check:
                cursor.execute("UPDATE classify_results SET zone_max_grade = ?, zone_violated = ? WHERE id = ?",
                               (zone_check["max_grade"], int(zone_check["violated"]), last_id))

            #==============================================================
            # [bong][2026-12-16] MD-006 : 같은 문서의 직전 결과와 최종 등급이 다르면 등급 변경 이력 (FR-004)
            #   => 같은 연결 · 같은 트랜잭션 안이라 결과와 이력이 함께 저장되거나 함께 빠짐
            #==============================================================
            if status == "success" and result:
                new_grade = final_grade_value or code
                self._record_grade_change(cursor=cursor, new_id=last_id, request_id=request_id, doc_id=doc_id,
                                          input_path=input_path, new_grade=new_grade,
                                          new_components=processing.get("policy_components"),
                                          new_models=processing.get("models"), new_content_sha256=content_sha256,
                                          history_cause=history_cause, reclassify_batch_id=reclassify_batch_id)

            conn.commit()
            conn.close()

            print(f"*ResultStore=>결과 저장 완료: request_id={request_id}, id={last_id}")
            return last_id

        except Exception as e:
            print(f"[error]ResultStore.save_result=>{e}")
            return -1

    #######################################################################################################
    # get_result — 요청 ID로 결과 조회
    #######################################################################################################
    def get_result(self, request_id:str) -> Optional[dict]:
        """
        요청 ID로 분류 결과를 조회한다.

        -in : request_id:str = 조회할 요청의 ID (UUID)
        -out: Optional[dict] = 결과 dict. 없으면 None.
             {
                 "id": 1,
                 "request_id": "uuid",
                 "batch_id": "uuid",
                 "source_type": "document",
                 "input_path": "/path/to/file.pdf",
                 "status": "success",
                 "label": "secure",
                 "code": "S",
                 "confidence": 0.87,
                 "probs": {"critical": 0.04, "secure": 0.87, "open": 0.09},
                 "rationale": {...},
                 "processing": {...},
                 "error_code": null,
                 "error_message": null,
                 "elapsed_ms": 1523,
                 "created_at": "2026-12-08T10:30:00Z"
             }
        """
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row  # dict 형태로 결과 받기
            cursor = conn.cursor()

            select_sql = "SELECT * FROM classify_results WHERE request_id = ?"
            cursor.execute(select_sql, (request_id,))

            row = cursor.fetchone()
            conn.close()

            if not row:
                return None

            # Row를 dict로 변환
            result_dict = dict(row)

            # JSON 문자열을 dict로 변환
            if result_dict.get("probs_json"):
                result_dict["probs"] = json.loads(result_dict.pop("probs_json"))
            if result_dict.get("rationale_json"):
                result_dict["rationale"] = json.loads(result_dict.pop("rationale_json"))
            if result_dict.get("processing_json"):
                result_dict["processing"] = json.loads(result_dict.pop("processing_json"))

            # probs_json, rationale_json, processing_json 키 제거
            result_dict.pop("probs_json", None)
            result_dict.pop("rationale_json", None)
            result_dict.pop("processing_json", None)

            # [bong][2026-12-16] MD-004 : 택소노미 결과 JSON → dict ('taxonomy_result')
            taxonomy_text = result_dict.pop("taxonomy_json", None)
            result_dict["taxonomy_result"] = json.loads(taxonomy_text) if taxonomy_text else None

            _decode_business_columns(result_dict)   # [bong][2026-12-16] MD-005
            _decode_container_column(result_dict)   # [bong][2026-12-16] MD-011

            return result_dict

        except Exception as e:
            print(f"[error]ResultStore.get_result=>{e}")
            return None

    #######################################################################################################
    # list_results — 전체 결과 목록 조회 (페이지네이션)
    #######################################################################################################
    # [bong][2026-12-16] review_status · review_reason 필터 추가 (MD-003 검토 대기 목록)
    #   => 검토 상태로 거르면 위험한 사유(C 과소 분류 위험)부터, 같은 사유 안에서는 오래된 것부터 (먼저 온 것 먼저 검토)
    def list_results(self, limit:int = 100, offset:int = 0,
                     review_status:str = "", review_reason:str = "") -> list[dict]:
        """
        전체 결과 목록을 조회한다. (페이지네이션)

        -option : limit:int = 조회할 최대 개수 (기본값: 100)
        -option : offset:int = 건너뛸 레코드 수 (기본값: 0)
        -option : review_status:str = 'needs_review' 등 (빈 값이면 거르지 않음)
        -option : review_reason:str = 'underclass_risk_c' 등 (빈 값이면 거르지 않음)
        -out: list[dict] = 결과 목록. 각 항목은 get_result()와 동일한 형식.
        """
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            where_sql, where_values = self._review_where(review_status=review_status, review_reason=review_reason)
            if where_sql:
                # [bong][2026-12-28] MD-039 : 라벨 불일치끼리는 기존 라벨이 더 높은 것(잠정 등급이 최종보다 높음)을 먼저 — 과소 분류일 수 있음
                label_order_sql = "CASE WHEN review_reason = 'label_mismatch' AND provisional_grade = COALESCE(final_grade, code) THEN 1 ELSE 0 END"
                order_sql = f"{REVIEW_REASON_ORDER_SQL}, {label_order_sql}, created_at ASC, id ASC"
            else:
                order_sql = "created_at DESC"
            select_sql = f"SELECT * FROM classify_results {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
            cursor.execute(select_sql, tuple(where_values) + (limit, offset))

            rows = cursor.fetchall()
            conn.close()

            results = []
            for row in rows:
                result_dict = dict(row)

                # JSON 문자열을 dict로 변환
                if result_dict.get("probs_json"):
                    result_dict["probs"] = json.loads(result_dict.pop("probs_json"))
                if result_dict.get("rationale_json"):
                    result_dict["rationale"] = json.loads(result_dict.pop("rationale_json"))
                if result_dict.get("processing_json"):
                    result_dict["processing"] = json.loads(result_dict.pop("processing_json"))

                # probs_json, rationale_json, processing_json 키 제거
                result_dict.pop("probs_json", None)
                result_dict.pop("rationale_json", None)
                result_dict.pop("processing_json", None)

                # [bong][2026-12-16] MD-004 : 택소노미 결과 JSON → dict
                taxonomy_text = result_dict.pop("taxonomy_json", None)
                result_dict["taxonomy_result"] = json.loads(taxonomy_text) if taxonomy_text else None

                _decode_business_columns(result_dict)   # [bong][2026-12-16] MD-005
                _decode_container_column(result_dict)   # [bong][2026-12-16] MD-011

                results.append(result_dict)

            return results

        except Exception as e:
            print(f"[error]ResultStore.list_results=>{e}")
            return []

    #######################################################################################################
    # find_by_hash — 본문 sha256 으로 성공한 분류 결과를 찾는다 (doc_id 마다 최신 1건, 최신 순)
    # [bong][2026-12-16] 새로 추가 (MD-002 GET /label/by-hash)
    #   => 같은 본문을 여러 문서(doc_id)가 공유할 수 있어(복사본) 목록으로 돌려주고, 가장 최근 판정을 맨 앞에 둔다.
    #   => doc_id 가 없는 결과(동기 /classify)는 doc_id=None 한 묶음으로 본다.
    # -in : content_sha256:str = 'a3f5…' (16진수 64자, 소문자)
    # -out: results:list = get_result() 와 같은 모양의 dict 목록 (없으면 [])
    #######################################################################################################
    def find_by_hash(self, content_sha256:str) -> list:
        assert content_sha256, f'content_sha256 is empty'

        results:list = []
        seen_doc_ids:list = []   # 이미 담은 doc_id (doc_id 마다 최신 1건만)
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT request_id, doc_id FROM classify_results "
                "WHERE content_sha256 = ? AND status = 'success' ORDER BY created_at DESC, id DESC",
                (content_sha256,),
            ).fetchall()
            conn.close()

            for row in rows:
                if row["doc_id"] in seen_doc_ids:
                    continue   # 이 문서의 더 최근 결과를 이미 담음
                seen_doc_ids.append(row["doc_id"])
                result_dict = self.get_result(row["request_id"])
                if result_dict is not None:
                    results.append(result_dict)
        except Exception as e:
            print(f"[error]ResultStore.find_by_hash=>{e}")
        return results

    #######################################################################################################
    # latest_by_sha256 — 본문 해시마다 가장 최근에 성공한 판정 (PC 에이전트의 해시 조회)
    # [bong][2026-12-31] MD-040 새로 추가
    #   => 짧은 글 판정(source_type='text')은 파일이 아니므로 뺌
    # -in : hashes:list = ['3f9a…', …] (소문자 64자)
    # -out: rows:dict = {해시: {code, final_grade, provisional_grade, review_status, confidence, policy_version, created_at, estimated_item, policy_item}}
    #######################################################################################################
    def latest_by_sha256(self, hashes:list) -> dict:
        found:dict = {}
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            for start in range(0, len(hashes), 500):                 # 한 문장에 넣을 수 있는 ? 개수에 한도가 있어 나눔
                part = hashes[start:start + 500]
                marks = ", ".join("?" for _hash in part)
                rows = conn.execute(
                    "SELECT content_sha256, code, final_grade, provisional_grade, review_status, confidence, policy_version, created_at, "
                    "json_extract(rationale_json, '$.estimated_item') AS estimated_item, json_extract(rationale_json, '$.policy_item') AS policy_item "
                    "FROM classify_results WHERE id IN (SELECT MAX(id) FROM classify_results "
                    f"WHERE content_sha256 IN ({marks}) AND status = 'success' AND source_type != 'text' GROUP BY content_sha256)", part).fetchall()
                found.update({row["content_sha256"]: dict(row) for row in rows})
        finally:
            conn.close()
        return found

    #######################################################################################################
    # count_results — 저장된 전체 결과 수
    # [bong][2026-12-09] 새로 추가 => GET /results 의 total 을 전체 건수로 돌려주기 위해
    # -out: count:int = 전체 결과 수 (실패하면 0)
    #######################################################################################################
    # [bong][2026-12-16] review_status · review_reason 필터 추가 (MD-003) — list_results 와 같은 조건으로 셈
    def count_results(self, review_status:str = "", review_reason:str = "") -> int:
        count:int = 0
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            where_sql, where_values = self._review_where(review_status=review_status, review_reason=review_reason)
            cursor.execute(f"SELECT COUNT(*) FROM classify_results {where_sql}", tuple(where_values))   # 조건에 맞는 행 수
            count = cursor.fetchone()[0]
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.count_results=>{e}")
        return count

    #######################################################################################################
    # _review_where — 검토 상태 · 사유 필터를 WHERE 절과 바인딩 값으로 만든다
    # [bong][2026-12-16] 새로 추가 (MD-003)
    # -out: where_sql:str = '' 또는 'WHERE review_status = ? AND review_reason = ?'
    # -out: where_values:list = ['needs_review', ...] (값은 ? 바인딩 — SQL 인젝션 방지)
    #######################################################################################################
    def _review_where(self, review_status:str = "", review_reason:str = ""):
        conditions:list = []
        where_values:list = []
        if review_status:
            conditions.append("review_status = ?")
            where_values.append(review_status)
        if review_reason:
            conditions.append("review_reason = ?")
            where_values.append(review_reason)
        if not conditions:
            return "", []
        return "WHERE " + " AND ".join(conditions), where_values

    #######################################################################################################
    # update_review — 검토 상태를 바꾸고 이력을 한 트랜잭션으로 남긴다
    # [bong][2026-12-16] 새로 추가 (MD-003 POST /results/{id}/review · /approve)
    #   => 읽은 뒤 다른 요청이 먼저 바꿨으면 바꾸지 않는다 (WHERE review_status IS ? 로 지금 상태를 함께 확인).
    # -in : request_id:str = 결과 요청 ID
    # -in : expected_status:str|None = 읽었을 때의 review_status (다르면 충돌)
    # -in : plan:dict = triage.validate_review_action() 결과
    #       {"history_action", "new_status", "final_grade", "pending_grade", "manual_override"}
    # -in : actor:str = 검토자 · 승인자
    # -in : from_grade:str = 행위 전 최종 등급
    # -option : reason:str = 사유
    # -option : set_reviewer:bool = True 면 reviewer · reviewed_at 를 이 사람 · 지금으로 (default=True)
    # -out: history_id:int = 새 이력 id (실패면 -1)
    # -out: error:int = 0 성공, 1009 충돌(다른 요청이 먼저 바꿈), 1010 DB 오류
    #######################################################################################################
    def update_review(self, request_id:str, expected_status, plan:dict, actor:str, from_grade:str,
                      reason:str = "", set_reviewer:bool = True):
        assert request_id, f'request_id is empty'
        assert actor, f'actor is empty'
        assert plan, f'plan is empty'

        now_text = datetime.now().astimezone().isoformat()
        manual_override_value = 0
        if plan.get("manual_override"):
            manual_override_value = 1

        # 승인 요청이면 이력의 to_grade = 요청한 하향 등급, 그 밖에는 바뀐 최종 등급
        to_grade = plan.get("final_grade")
        if plan.get("pending_grade"):
            to_grade = plan["pending_grade"]

        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.execute("BEGIN IMMEDIATE")   # 쓰기 잠금을 먼저 잡아 두 검토가 엇갈리지 않게

            #==============================================================
            # [bong][2026-12-22] MD-013 : 군집 전파는 '사람이 정하지 않았고 등급이 계산할 때 그대로'일 때만 반영
            #   => 쓰기 잠금 안에서 확인하므로, 계산과 반영 사이에 들어온 사람 결정을 덮어쓰지 않는다
            #==============================================================
            if plan.get("guard_not_manual"):
                guard_row = conn.execute("SELECT COALESCE(manual_override, 0), COALESCE(final_grade, code) "
                                         "FROM classify_results WHERE request_id = ?", (request_id,)).fetchone()
                if guard_row is None or guard_row[0] != 0 or guard_row[1] != from_grade:
                    conn.rollback()
                    return -1, REVIEW_UPDATE_CONFLICT

            # 1) 지금 상태가 읽었을 때와 같을 때만 바꿈 (IS : NULL 끼리도 같다고 봄)
            if set_reviewer:
                update_sql = ("UPDATE classify_results SET review_status = ?, final_grade = ?, pending_grade = ?, "
                              "manual_override = ?, reviewer = ?, reviewed_at = ?, provisional_grade = NULL "
                              "WHERE request_id = ? AND review_status IS ?")
                update_values = (plan["new_status"], plan["final_grade"], plan.get("pending_grade"),
                                 manual_override_value, actor, now_text, request_id, expected_status)
            else:
                update_sql = ("UPDATE classify_results SET review_status = ?, final_grade = ?, pending_grade = ?, "
                              "manual_override = ? WHERE request_id = ? AND review_status IS ?")
                update_values = (plan["new_status"], plan["final_grade"], plan.get("pending_grade"),
                                 manual_override_value, request_id, expected_status)
            cursor = conn.execute(update_sql, update_values)
            if cursor.rowcount != 1:
                conn.rollback()
                return -1, REVIEW_UPDATE_CONFLICT

            # [bong][2026-12-22] MD-013 : 전파 사유 · 등급 출처 등 (칸 이름은 위 상수라 f-string 으로 넣어도 안전)
            for column_name in REVIEW_EXTRA_COLUMNS:
                if column_name in plan:
                    conn.execute(f"UPDATE classify_results SET {column_name} = ? WHERE request_id = ?",
                                 (plan[column_name], request_id))

            # 2) 이력
            history_cursor = conn.execute(
                "INSERT INTO review_history (request_id, action, from_grade, to_grade, from_status, to_status, "
                "reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, plan["history_action"], from_grade, to_grade, expected_status, plan["new_status"],
                 reason, actor, now_text),
            )
            history_id = history_cursor.lastrowid

            # [bong][2026-12-16] MD-006 : 사람 검토로 최종 등급이 실제로 바뀌면 등급 변경 이력 (승인 대기는 아직 안 바뀜)
            if plan.get("final_grade") and from_grade and plan["final_grade"] != from_grade:
                key_row = conn.execute("SELECT doc_id, input_path FROM classify_results WHERE request_id = ?",
                                       (request_id,)).fetchone()
                doc_key = key_row[0] or key_row[1]
                key_weak = 0
                if not key_row[0]:
                    key_weak = 1
                conn.execute(
                    "INSERT INTO grade_history (doc_key, key_weak, from_grade, to_grade, cause, changed_components_json, "
                    "changed_models_json, request_id, previous_request_id, batch_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, '[]', '[]', ?, ?, NULL, ?)",
                    (doc_key, key_weak, from_grade, plan["final_grade"], CAUSE_REVIEW, request_id, request_id, now_text),
                )
            conn.commit()
            return history_id, REVIEW_UPDATE_OK

        except Exception as e:
            print(f"[error]ResultStore.update_review=>{e}")
            if conn is not None:
                conn.rollback()
            return -1, REVIEW_UPDATE_ERROR
        finally:
            if conn is not None:
                conn.close()

    #######################################################################################################
    # add_review_history — 이력 한 줄만 남긴다 (상태 변경 없이, 예 : 사람 확정 유지 override_kept)
    # [bong][2026-12-16] 새로 추가 (MD-003)
    # -out: history_id:int = 새 이력 id (실패면 -1)
    #######################################################################################################
    def add_review_history(self, request_id:str, action:str, actor:str, from_grade=None, to_grade=None,
                           from_status=None, to_status=None, reason:str = "") -> int:
        assert request_id, f'request_id is empty'
        try:
            now_text = datetime.now().astimezone().isoformat()
            conn = sqlite3.connect(self.db_path, timeout=10)
            cursor = conn.execute(
                "INSERT INTO review_history (request_id, action, from_grade, to_grade, from_status, to_status, "
                "reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, action, from_grade, to_grade, from_status, to_status, reason, actor, now_text),
            )
            history_id = cursor.lastrowid
            conn.commit()
            conn.close()
            return history_id
        except Exception as e:
            print(f"[error]ResultStore.add_review_history=>{e}")
            return -1

    #######################################################################################################
    # list_review_history — 결과 하나의 검토 이력 (오래된 것부터)
    # [bong][2026-12-16] 새로 추가 (MD-003)
    #######################################################################################################
    def list_review_history(self, request_id:str) -> list:
        history:list = []
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM review_history WHERE request_id = ? ORDER BY id ASC",
                                (request_id,)).fetchall()
            conn.close()
            for row in rows:
                history.append(dict(row))
        except Exception as e:
            print(f"[error]ResultStore.list_review_history=>{e}")
        return history

    #######################################################################################################
    # find_manual_override — 같은 문서의 가장 최근 '사람이 정한 등급' 결과를 찾는다 (US3)
    # [bong][2026-12-16] 새로 추가 (MD-003)
    #   => 같은 문서 = doc_id 가 같음 (문서중앙화 문서 ID). doc_id 가 없으면 본문 sha256 이 같음.
    #   => 승인 대기(pending_approval)도 이미 사람이 한 번 확정한 등급(manual_override=1)이 있으면 그 값을 씀.
    # -option : doc_id:str = 'DOC-123'
    # -option : content_sha256:str = 'a3f5…'
    # -out: result:dict|None = get_result() 와 같은 모양 (없으면 None)
    #######################################################################################################
    def find_manual_override(self, doc_id:Optional[str] = None, content_sha256:Optional[str] = None) -> Optional[dict]:
        if doc_id:
            where_sql = "doc_id = ?"
            where_value = doc_id
        elif content_sha256:
            where_sql = "content_sha256 = ?"
            where_value = content_sha256
        else:
            return None

        try:
            conn = sqlite3.connect(self.db_path)
            row = conn.execute(
                f"SELECT request_id FROM classify_results WHERE {where_sql} AND manual_override = 1 "
                "AND final_grade IS NOT NULL ORDER BY reviewed_at DESC, id DESC LIMIT 1",
                (where_value,),
            ).fetchone()
            conn.close()
            if row is None:
                return None
            return self.get_result(row[0])
        except Exception as e:
            print(f"[error]ResultStore.find_manual_override=>{e}")
            return None

    #######################################################################################################
    # get_triage_stats — 트리아지 통계 (GET /triage/stats)
    # [bong][2026-12-16] 새로 추가 (MD-003 US4)
    # -out: stats:dict = {
    #     "by_status": {"auto_confirmed": 950, "needs_review": 40, ...},
    #     "pending_by_reason": {"underclass_risk_c": 12, ...},          # 지금 needs_review 인 것만
    #     "pending_approval": 3,
    #     "review_rate_excluding_sample": 0.04,                          # (표본 아닌 검토 대상) / 트리아지한 전체
    #     "sample_audit": {"total": 50, "reviewed": 30, "by_grade": {"C": {"reviewed":10, "changed":1, "error_rate":0.1}, ...},
    #                      "c_missed": 1, "c_miss_rate": 0.0333}
    #   }
    #######################################################################################################
    def get_triage_stats(self) -> dict:
        stats:dict = {}
        try:
            conn = sqlite3.connect(self.db_path)

            # 1) 상태별 건수 (트리아지한 성공 결과만)
            by_status:dict = {}
            for status_value, count in conn.execute(
                    "SELECT review_status, COUNT(*) FROM classify_results "
                    "WHERE status = 'success' AND review_status IS NOT NULL GROUP BY review_status").fetchall():
                by_status[status_value] = count
            triaged_total = sum(by_status.values())

            # 2) 지금 검토 대기의 사유별 건수
            pending_by_reason:dict = {}
            for reason_value, count in conn.execute(
                    "SELECT review_reason, COUNT(*) FROM classify_results "
                    "WHERE review_status = 'needs_review' GROUP BY review_reason").fetchall():
                pending_by_reason[reason_value] = count

            # 3) 검토로 보낸 비율 (표본 · 사람 확정 유지 제외, 이미 검토한 것도 포함 — 트리아지 당시 기준)
            routed_count = conn.execute(
                "SELECT COUNT(*) FROM classify_results WHERE status = 'success' AND review_status IS NOT NULL "
                "AND review_reason IS NOT NULL AND review_reason NOT IN ('sample_audit', 'manual_override_kept', "
                "'cluster_propagated')"   # [bong][2026-12-22] MD-013 : 전파는 트리아지가 보낸 것이 아님
            ).fetchone()[0]

            # [bong][2026-12-22] MD-013 : 군집 전파로 반영된 결과의 상태별 건수 (needs_review = 표본 점검 대기)
            cluster_by_status:dict = {}
            for status_value, count in conn.execute(
                    "SELECT review_status, COUNT(*) FROM classify_results "
                    "WHERE review_reason = 'cluster_propagated' GROUP BY review_status").fetchall():
                cluster_by_status[status_value] = count
            review_rate = 0.0
            if triaged_total:
                review_rate = routed_count / triaged_total

            # 4) 표본 점검 결과 : 판정(code)과 사람이 정한 최종 등급(final_grade) 비교
            sample_total = conn.execute(
                "SELECT COUNT(*) FROM classify_results WHERE review_reason = 'sample_audit'").fetchone()[0]
            # [bong][2026-12-24] MD-034 : 공표 원문 제안이 붙은 결과 (사람이 전에 정한 등급 · 군집 전파로 정해진 것은 이 제안을 보고 정한 게 아니라 뺌)
            public_rows = conn.execute(
                "SELECT review_status, final_grade, processing_json FROM classify_results "
                "WHERE status = 'success' AND processing_json LIKE '%\"public_match\"%' "
                "AND COALESCE(review_reason, '') NOT IN ('manual_override_kept', 'cluster_propagated')").fetchall()
            sample_rows = conn.execute(
                "SELECT code, final_grade FROM classify_results "
                "WHERE review_reason = 'sample_audit' AND review_status = 'reviewed' AND manual_override = 1"
            ).fetchall()
            conn.close()

            by_grade:dict = {}
            c_truth_count:int = 0
            c_missed_count:int = 0
            for judged_code, final_grade in sample_rows:
                grade_stats = by_grade.setdefault(judged_code, {"reviewed": 0, "changed": 0, "error_rate": 0.0})
                grade_stats["reviewed"] += 1
                if final_grade != judged_code:
                    grade_stats["changed"] += 1
                # C 놓침 : 사람이 C 로 정했는데 판정은 S·O 였음
                if final_grade == "C":
                    c_truth_count += 1
                    if judged_code != "C":
                        c_missed_count += 1
            for grade_stats in by_grade.values():
                grade_stats["error_rate"] = round(grade_stats["changed"] / grade_stats["reviewed"], 4)

            c_miss_rate = 0.0
            if c_truth_count:
                c_miss_rate = round(c_missed_count / c_truth_count, 4)

            stats = {
                "triaged_total": triaged_total,
                "by_status": by_status,
                "pending_by_reason": pending_by_reason,
                "pending_approval": by_status.get("pending_approval", 0),
                "review_rate_excluding_sample": round(review_rate, 4),
                "cluster_propagated": {"total": sum(cluster_by_status.values()), "by_status": cluster_by_status},   # [bong][2026-12-22] MD-013
                "public_match": count_public_suggestions(public_rows),   # [bong][2026-12-24] MD-034
                "sample_audit": {
                    "total": sample_total,
                    "reviewed": len(sample_rows),
                    "by_grade": by_grade,
                    "c_truth": c_truth_count,
                    "c_missed": c_missed_count,
                    "c_miss_rate": c_miss_rate,
                },
            }
        except Exception as e:
            print(f"[error]ResultStore.get_triage_stats=>{e}")
        return stats

    #######################################################################################################
    # get_statistics — 통계 조회
    #######################################################################################################
    #######################################################################################################
    # _record_grade_change — 직전 결과와 최종 등급이 다르면 grade_history 에 한 줄 (save_result 안에서 부름)
    # [bong][2026-12-16] 새로 추가 (MD-006 US3)
    # => 문서 키 : doc_id (없으면 input_path — key_weak=1 '키 약함', 같은 경로에 다른 파일이 올 수 있음)
    # => 원인(cause) 고르는 순서 :
    #      history_cause 를 넘겼으면 그것 (재분류 배치 = 'reclassify')
    #      → 직전과 지문이 다른 구성 요소가 있으면 'policy_change'
    #      → 모델이 다르면 'model_change' → 본문 해시가 다르면 'content_change' → 그 밖 'other'
    #   (재분류여도 바뀐 구성 요소 · 모델 이름은 함께 남김 — 리포트에서 '무엇 때문에' 를 보려고)
    # -in : cursor = save_result 의 열린 커서 (commit 은 부르는 쪽)
    # -out: changed:bool = 이력을 남겼는지
    #######################################################################################################
    def _record_grade_change(self, cursor, new_id:int, request_id:str, doc_id, input_path, new_grade,
                             new_components, new_models, new_content_sha256, history_cause, reclassify_batch_id) -> bool:
        if not new_grade:
            return False

        # 1) 문서 키
        key_weak = 0
        if doc_id:
            key_sql = "doc_id = ?"
            doc_key = doc_id
        elif input_path:
            key_sql = "doc_id IS NULL AND input_path = ?"
            doc_key = input_path
            key_weak = 1
        else:
            return False

        # 2) 직전 성공 결과 (방금 넣은 행보다 앞)
        cursor.execute(
            f"SELECT request_id, code, final_grade, policy_components_json, models_json, content_sha256 "
            f"FROM classify_results WHERE {key_sql} AND status = 'success' AND id < ? ORDER BY id DESC LIMIT 1",
            (doc_key, new_id),
        )
        previous_row = cursor.fetchone()
        if previous_row is None:
            return False   # 처음 분류한 문서 — 바뀐 것이 없음
        previous_request_id, previous_code, previous_final, previous_components_text, previous_models_text, previous_sha = previous_row
        previous_grade = previous_final or previous_code
        if previous_grade == new_grade:
            return False

        # 3) 바뀐 구성 요소 · 모델 이름
        previous_components = json.loads(previous_components_text) if previous_components_text else {}
        previous_models = json.loads(previous_models_text) if previous_models_text else {}
        changed_components = diff_names(old_map=previous_components, new_map=new_components or {})
        changed_models = diff_names(old_map=previous_models, new_map=new_models or {})

        # 4) 원인
        if history_cause:
            cause = history_cause
        elif changed_components:
            cause = CAUSE_POLICY_CHANGE
        elif changed_models:
            cause = CAUSE_MODEL_CHANGE
        elif previous_sha and new_content_sha256 and previous_sha != new_content_sha256:
            cause = CAUSE_CONTENT_CHANGE
        else:
            cause = CAUSE_OTHER

        cursor.execute(
            "INSERT INTO grade_history (doc_key, key_weak, from_grade, to_grade, cause, changed_components_json, "
            "changed_models_json, request_id, previous_request_id, batch_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_key, key_weak, previous_grade, new_grade, cause, json.dumps(changed_components, ensure_ascii=False),
             json.dumps(changed_models, ensure_ascii=False), request_id, previous_request_id, reclassify_batch_id,
             datetime.now().astimezone().isoformat()),
        )
        print(f"*ResultStore=>등급 변경 이력: {doc_key} {previous_grade}→{new_grade} ({cause})")
        return True

    #######################################################################################################
    # list_latest_results — 문서마다 가장 최근 결과 하나씩 (재분류 대상 고르기용)
    # [bong][2026-12-16] 새로 추가 (MD-006 US2)
    # => 문서 키 = doc_id, 없으면 input_path (key_weak=True). 같은 문서의 옛 결과는 이미 새 결과로 덮였으므로 대상 아님
    # -option : include_errors:bool = 분류 실패 결과도 (default=False)
    # -out: rows:list = [{request_id, doc_id, doc_key, key_weak, source_type, input_path, status, grade, created_at,
    #                     policy_version, policy_components, models, options, content_sha256, manual_override}]
    #######################################################################################################
    def list_latest_results(self, include_errors:bool = False) -> list:
        rows:list = []
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            # 문서 키마다 가장 큰 id (= 가장 나중에 저장한 결과)
            latest_sql = (
                "SELECT * FROM classify_results WHERE id IN ("
                " SELECT MAX(id) FROM classify_results GROUP BY COALESCE(doc_id, 'path:' || input_path)"
                ") ORDER BY id"
            )
            for db_row in conn.execute(latest_sql).fetchall():
                row = dict(db_row)
                if row.get("status") != "success" and not include_errors:
                    continue
                key_weak = not row.get("doc_id")
                doc_key = row.get("doc_id")
                if key_weak:
                    doc_key = row.get("input_path")
                grade = row.get("final_grade") or row.get("code")
                rows.append({
                    "request_id": row["request_id"], "doc_id": row.get("doc_id"), "doc_key": doc_key, "key_weak": key_weak,
                    "source_type": row.get("source_type"), "input_path": row.get("input_path"), "status": row.get("status"),
                    "grade": grade, "created_at": row.get("created_at"), "policy_version": row.get("policy_version"),
                    "policy_components": _json_or_none(row.get("policy_components_json")),
                    "models": _json_or_none(row.get("models_json")),
                    "options": _json_or_none(row.get("options_json")),
                    "content_sha256": row.get("content_sha256"),
                    "manual_override": bool(row.get("manual_override")),
                })
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.list_latest_results=>{e}")
        return rows

    #######################################################################################################
    # get_latest_by_doc_ids — 문서 ID 목록의 문서마다 가장 최근 결과 하나 (GET /grades)
    # [bong][2026-12-17] 새로 추가 (MD-007 등급 조회)
    # => 읽기만 한다. idx_doc_id 를 쓰고, 문서마다 MAX(id) = 가장 나중에 저장한 결과 (list_latest_results 와 같은 기준)
    # => SQL 값은 모두 ? 바인딩 (자리표시자 개수만 ID 수에 맞춰 만듦 — 값은 문자열에 넣지 않음)
    # -in : doc_ids:list = ['DOC-1', 'DOC-2']
    # -option : success_only:bool = True 면 성공한 결과 중 최신 (최신이 실패일 때 직전 성공 찾기용, default=False)
    # -out: rows:dict = {doc_id: {doc_id, request_id, status, code, final_grade, provisional_grade, manual_override,
    #                             review_status, grade_source, confidence, policy_version, created_at, error_code}}
    #                   => 결과가 없는 doc_id 는 키가 없음
    #######################################################################################################
    def get_latest_by_doc_ids(self, doc_ids:list, success_only:bool = False) -> dict:
        assert doc_ids is not None, f'doc_ids is empty'
        rows:dict = {}
        if len(doc_ids) == 0:
            return rows

        # 한 번에 넣는 자리표시자 수 (SQLite 변수 개수 한도보다 충분히 작게, 넘으면 나눠서 조회)
        CHUNK_SIZE = 500
        select_columns = ("doc_id, request_id, status, code, final_grade, provisional_grade, manual_override, "
                          "review_status, grade_source, confidence, policy_version, created_at, error_code")
        # 성공만 볼 때는 안쪽 MAX(id) 를 성공 행에서만 고름
        status_filter_sql = ""
        if success_only:
            status_filter_sql = " AND status = 'success'"

        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for start_index in range(0, len(doc_ids), CHUNK_SIZE):
                chunk_ids = doc_ids[start_index:start_index + CHUNK_SIZE]
                placeholders = ",".join(["?"] * len(chunk_ids))   # '?,?,?' (값이 아니라 자리표시자만)
                select_sql = (
                    f"SELECT {select_columns} FROM classify_results WHERE id IN ("
                    f" SELECT MAX(id) FROM classify_results WHERE doc_id IN ({placeholders}){status_filter_sql}"
                    " GROUP BY doc_id)"
                )
                for db_row in conn.execute(select_sql, chunk_ids).fetchall():
                    row = dict(db_row)
                    rows[row["doc_id"]] = row
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_latest_by_doc_ids=>{e}")
        return rows

    #######################################################################################################
    # 재분류 배치 저장 · 조회 (MD-006 US2)
    # [bong][2026-12-16] 새로 추가
    #######################################################################################################
    def create_reclassify_batch(self, batch_id:str, criteria:dict, policy_version, items:list) -> bool:
        assert batch_id, f'batch_id is empty'
        queued_count = 0
        missing_count = 0
        for item in items:
            if item.get("job_id"):
                queued_count += 1
            else:
                missing_count += 1
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.execute(
                "INSERT INTO reclassify_batches (batch_id, criteria_json, policy_version, total, queued, missing, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (batch_id, json.dumps(criteria, ensure_ascii=False, sort_keys=True), policy_version, len(items),
                 queued_count, missing_count, datetime.now().astimezone().isoformat()),
            )
            for item in items:
                conn.execute(
                    "INSERT INTO reclassify_items (batch_id, source_request_id, doc_key, key_weak, job_id, status, message) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (batch_id, item["source_request_id"], item["doc_key"], int(bool(item.get("key_weak"))),
                     item.get("job_id"), item["status"], item.get("message", "")),
                )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"[error]ResultStore.create_reclassify_batch=>{e}")
            return False

    #------------------------------------------------------------------
    # 배치 진행률 : 대상마다 작업 상태(classify_jobs)를 붙여 셈
    # -out: batch:Optional[dict] = {batch_id, criteria, policy_version, total, created_at,
    #        progress{queued, running, done, error, missing}, finished:bool, grade_changes:int, items[...]}
    #------------------------------------------------------------------
    def get_reclassify_batch(self, batch_id:str, item_limit:int = 200) -> Optional[dict]:
        assert batch_id, f'batch_id is empty'
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            batch_row = conn.execute("SELECT * FROM reclassify_batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if batch_row is None:
                conn.close()
                return None
            batch = dict(batch_row)
            batch["criteria"] = json.loads(batch.pop("criteria_json") or "{}")

            # 작업 상태 붙이기 (원본 없음 = job_id 없음 → 'missing')
            item_rows = conn.execute(
                "SELECT i.source_request_id, i.doc_key, i.key_weak, i.job_id, i.status AS item_status, i.message, "
                "j.status AS job_status, j.request_id AS new_request_id, j.error_message "
                "FROM reclassify_items i LEFT JOIN classify_jobs j ON j.job_id = i.job_id "
                "WHERE i.batch_id = ? ORDER BY i.id",
                (batch_id,),
            ).fetchall()
            progress = {"queued": 0, "running": 0, "done": 0, "error": 0, "missing": 0}
            items:list = []
            for item_row in item_rows:
                item = dict(item_row)
                if not item.get("job_id"):
                    state = "missing"
                else:
                    state = item.get("job_status") or "queued"
                progress[state] = progress.get(state, 0) + 1
                item["state"] = state
                item["key_weak"] = bool(item.get("key_weak"))
                if len(items) < item_limit:
                    items.append(item)
            change_count = conn.execute("SELECT COUNT(*) FROM grade_history WHERE batch_id = ?", (batch_id,)).fetchone()[0]
            conn.close()

            batch["progress"] = progress
            batch["finished"] = (progress["queued"] + progress["running"]) == 0
            batch["grade_changes"] = change_count
            batch["items"] = items
            return batch
        except Exception as e:
            print(f"[error]ResultStore.get_reclassify_batch=>{e}")
            return None

    #######################################################################################################
    # get_change_report — 기간별 등급 변경 리포트 (GET /statistics/changes, MD-006 US3 · FR-005)
    # [bong][2026-12-16] 새로 추가
    # -option : since · until:str = 'YYYY-MM-DD' 또는 ISO 시각 (until 이 날짜만이면 그날 끝까지)
    # -option : cause:str = 원인 하나만 (default='' 전부)
    # -out: report:dict = {total, key_weak, by_cause, by_transition, by_component, by_model, raised, lowered, items[]}
    #######################################################################################################
    def get_change_report(self, since:str = "", until:str = "", cause:str = "", limit:int = 100) -> dict:
        where_parts:list = []
        values:list = []
        if since:
            where_parts.append("created_at >= ?")
            values.append(since)
        if until:
            if len(until) == 10:
                until = until + "T99"   # 날짜만 주면 그날 모든 시각이 포함되게 ('T99' 는 어떤 시각 글자보다 큼)
            where_parts.append("created_at <= ?")
            values.append(until)
        if cause:
            where_parts.append("cause = ?")
            values.append(cause)
        where_sql = ""
        if where_parts:
            where_sql = "WHERE " + " AND ".join(where_parts)

        report = {"total": 0, "key_weak": 0, "raised": 0, "lowered": 0, "by_cause": {}, "by_transition": {},
                  "by_component": {}, "by_model": {}, "items": []}
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            history_rows = conn.execute(f"SELECT * FROM grade_history {where_sql} ORDER BY id DESC", tuple(values)).fetchall()
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_change_report=>{e}")
            return report

        for history_row in history_rows:
            history = dict(history_row)
            history["changed_components"] = _json_or_none(history.pop("changed_components_json")) or []
            history["changed_models"] = _json_or_none(history.pop("changed_models_json")) or []
            history["key_weak"] = bool(history.get("key_weak"))

            report["total"] += 1
            if history["key_weak"]:
                report["key_weak"] += 1
            _count_up(report["by_cause"], history["cause"])
            _count_up(report["by_transition"], f"{history.get('from_grade')}→{history['to_grade']}")
            for component_name in history["changed_components"]:
                _count_up(report["by_component"], component_name)
            for model_name in history["changed_models"]:
                _count_up(report["by_model"], model_name)
            # 올라감 · 내려감 (C 가 가장 높음)
            from_rank = GRADE_RANK.get(history.get("from_grade") or "", 0)
            to_rank = GRADE_RANK.get(history["to_grade"], 0)
            if to_rank > from_rank:
                report["raised"] += 1
            elif to_rank < from_rank:
                report["lowered"] += 1
            if len(report["items"]) < limit:
                report["items"].append(history)
        return report

    #######################################################################################################
    # get_system_group_counts — 정보시스템별 등급 집계용 '묶음 수' (GET /reports/n2sf, MD-015 US2)
    # [bong][2026-12-17] 새로 추가
    # => 1) 기간 · 입력 유형으로 거른 결과 중 문서 키(doc_id, 없으면 'path:'+입력 경로)마다 가장 큰 id = 문서 단위 최신 결과
    #       (list_latest_results 와 같은 기준. 같은 문서가 여러 시스템에 있으면 가장 최근 결과의 태그 하나만 — 사용자 결정 1)
    #    2) 그 최신 결과를 시스템 · 저장소로 거른 뒤, 등급 계산에 필요한 칸 조합마다 건수만 센다 (GROUP BY)
    #    => 행 수가 수십만이어도 돌려주는 줄은 '칸 조합' 수만큼이라 작다. 등급 계산(잠정 등급 비교 등)은 report_n2sf.py 가 함
    # => SQL 값은 모두 ? 바인딩 (자리표시자 개수만 입력 유형 수에 맞춰 만듦)
    # -option : system_id:str = 'HR-01' 이면 그 시스템만 (default=None 전부)
    # -option : unassigned_only:bool = True 면 태그 없는 결과만 ('(미지정)' 묶음, default=False)
    # -option : repository:str = 'nas1' 이면 그 저장소만 (default=None)
    # -option : since · until:str = 'YYYY-MM-DD' 또는 ISO 시각, 결과를 만든 시각(created_at) 기준 (until 이 날짜만이면 그날 끝까지)
    # -option : exclude_source_types:list = ['text'] — 집계에서 뺄 입력 유형 (default=None 빼지 않음)
    # -out: rows:list = [{system_id, repository, status, review_status, code, final_grade, provisional_grade,
    #                     key_weak(0|1), policy_version, doc_count}]   (오류면 [])
    #######################################################################################################
    def get_system_group_counts(self, system_id:Optional[str] = None, unassigned_only:bool = False,
                                repository:Optional[str] = None, since:str = "", until:str = "",
                                exclude_source_types:Optional[list] = None) -> list:
        rows:list = []

        # [bong][2026-12-17] MD-015 US3 : 범위(최신 결과 · 시스템 · 저장소) 조건을 _system_scope_where 로 옮김
        #   => 표본 · 문서 행 · 모델 수 조회도 같은 범위를 써서 집계와 리포트가 서로 다른 문서를 보지 않게
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, unassigned_only=unassigned_only,
                                                                 repository=repository, since=since, until=until,
                                                                 exclude_source_types=exclude_source_types)

        #==============================================================
        # 문서 단위 최신 결과 → 칸 조합마다 건수
        #==============================================================
        select_sql = (
            "SELECT system_id, repository, status, review_status, code, final_grade, provisional_grade, "
            "CASE WHEN doc_id IS NULL OR doc_id = '' THEN 1 ELSE 0 END AS key_weak, policy_version, COUNT(*) AS doc_count "
            f"FROM classify_results WHERE {scope_where_sql} "
            "GROUP BY system_id, repository, status, review_status, code, final_grade, provisional_grade, key_weak, policy_version"
        )
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(select_sql, scope_values).fetchall():
                rows.append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_system_group_counts=>{e}")
        return rows

    #######################################################################################################
    # _system_scope_where — '그 시스템의 문서 단위 최신 결과' 를 고르는 WHERE 조건 (MD-015 공용)
    # [bong][2026-12-17] 새로 추가 (MD-015 US3, get_system_group_counts 에 있던 조건을 옮김)
    # => 1) 안쪽 : 기간 · 입력 유형으로 거른 결과 중 문서 키(doc_id, 없으면 'path:'+입력 경로)마다 가장 큰 id
    #    2) 바깥 : 그 최신 결과에 붙은 태그(시스템 · 저장소)로 거름 — 같은 문서는 최신 결과의 태그 하나만 (사용자 결정 1)
    # => SQL 에 들어가는 것은 상수 조각과 ? 자리표시자뿐, 값은 모두 scope_values 로 바인딩
    # -option : system_id · unassigned_only · repository · since · until · exclude_source_types (get_system_group_counts 와 같음)
    # -option : include_removed:bool = True 면 공유폴더에서 지워진 파일도 넣음 (하향 이력용, default=False)
    #           [bong][2026-12-23] MD-031 : 지워진 파일은 기록은 남기고 집계에서만 뺌 (사용자 결정 3)
    # -out: scope_where_sql:str = "id IN (SELECT MAX(id) …) AND system_id = ?"
    # -out: scope_values:tuple = 바인딩 값 (안쪽 → 바깥 순서)
    #######################################################################################################
    def _system_scope_where(self, system_id:Optional[str] = None, unassigned_only:bool = False,
                            repository:Optional[str] = None, since:str = "", until:str = "",
                            exclude_source_types:Optional[list] = None, include_removed:bool = False):
        #==============================================================
        # 1) 안쪽 조건 (최신 결과를 고르기 전에 거름) : 기간 · 입력 유형
        #==============================================================
        inner_parts:list = []
        inner_values:list = []
        if since:
            inner_parts.append("created_at >= ?")
            inner_values.append(since)
        if until:
            until_value = until
            if len(until_value) == 10:
                until_value = until_value + "T99"   # 날짜만 주면 그날 모든 시각 포함 ('T99' 는 어떤 시각 글자보다 큼, get_change_report 와 같음)
            inner_parts.append("created_at <= ?")
            inner_values.append(until_value)
        if exclude_source_types:
            placeholders = ",".join(["?"] * len(exclude_source_types))   # '?,?' (값이 아니라 자리표시자만)
            inner_parts.append(f"source_type NOT IN ({placeholders})")
            for source_type in exclude_source_types:
                inner_values.append(source_type)
        inner_where_sql = ""
        if inner_parts:
            inner_where_sql = "WHERE " + " AND ".join(inner_parts)

        #==============================================================
        # 2) 바깥 조건 (최신 결과에 붙은 태그로 거름) : 시스템 · 저장소
        #==============================================================
        outer_parts:list = []
        outer_values:list = []
        if unassigned_only:
            outer_parts.append("system_id IS NULL")
        elif system_id:
            outer_parts.append("system_id = ?")
            outer_values.append(system_id)
        if repository:
            outer_parts.append("repository = ?")
            outer_values.append(repository)

        #==============================================================
        # [bong][2026-12-23] MD-031 : 공유폴더에서 지워진 파일의 결과 빼기
        #   => 옮긴 파일 · 사본처럼 지금 있는 다른 파일이 이 문서의 판정에 기대고 있으면(source_doc_id) 남긴다.
        #   => 스캔을 한 번도 켜지 않은 DB 에는 scan_snapshots 가 없으므로 조건을 붙이지 않는다 (예전과 같음).
        #==============================================================
        if not include_removed and self._has_scan_table():
            outer_parts.append(
                "NOT EXISTS (SELECT 1 FROM scan_snapshots gone WHERE gone.doc_id = classify_results.doc_id "
                "AND gone.removed_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM scan_snapshots live "
                "WHERE live.source_doc_id = gone.doc_id AND live.removed_at IS NULL))")

        # 3) 합치기
        scope_where_sql = (f"id IN (SELECT MAX(id) FROM classify_results {inner_where_sql} "
                           f"GROUP BY COALESCE(doc_id, 'path:' || input_path))")
        for outer_part in outer_parts:
            scope_where_sql = scope_where_sql + " AND " + outer_part
        scope_values = tuple(inner_values) + tuple(outer_values)
        return scope_where_sql, scope_values

    #######################################################################################################
    # _has_scan_table — 공유폴더 스캔 기록 테이블이 있는지 (MD-031, src/server/repo_scanner.py 가 만듦)
    # [bong][2026-12-23] 새로 추가
    #######################################################################################################
    def _has_scan_table(self) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scan_snapshots'").fetchone()
        finally:
            conn.close()
        return row is not None

    #######################################################################################################
    # get_grade_samples — 시스템 하나의 등급별 근거 표본 (리포트 ② 절, MD-015 US3 FR-006)
    # [bong][2026-12-17] 새로 추가
    # => 범위 : get_system_group_counts 와 같은 '문서 단위 최신 결과' 중 성공 결과
    # => 등급 : 현재 등급(EFFECTIVE_GRADE_SQL — MD-007 effective_grade 와 같은 규칙)이 grade 인 것
    # => 순서 : 그 등급의 확률(probs_json, 없으면 confidence) 높은 순 → 같으면 최근(id 큰) 순 (spec US3 수락 1)
    # -in : grade:str = 'C' | 'S' | 'O'
    # -in : limit:int = 10 (0 이면 빈 목록)
    # -option : include_pending:bool = False 면 검토 · 승인 대기 결과는 뺌 (PENDING_POLICY=exclude 일 때, default=True)
    # -option : 범위 인자 = _system_scope_where 와 같음
    # -out: samples:list = [{request_id, doc_id, input_path, repository, review_status, code, final_grade,
    #                        provisional_grade, confidence, grade_prob, rationale_json, policy_version, created_at, grade}]
    #######################################################################################################
    def get_grade_samples(self, grade:str, limit:int, include_pending:bool = True, system_id:Optional[str] = None,
                          unassigned_only:bool = False, repository:Optional[str] = None, since:str = "", until:str = "",
                          exclude_source_types:Optional[list] = None) -> list:
        assert grade in GRADE_RANK, f'grade is wrong'
        assert limit >= 0, f'limit is wrong'
        samples:list = []
        if limit == 0:
            return samples

        # 1) 범위 조건
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, unassigned_only=unassigned_only,
                                                                 repository=repository, since=since, until=until,
                                                                 exclude_source_types=exclude_source_types)
        pending_sql = ""
        if not include_pending:
            pending_sql = " AND (review_status IS NULL OR review_status NOT IN ('needs_review', 'pending_approval'))"

        # 2) 그 등급 확률을 꺼낼 JSON 경로 (probs 키는 critical · secure · open)
        prob_path = "$." + GRADE_PROB_KEY[grade]

        select_sql = (
            "SELECT request_id, doc_id, input_path, repository, review_status, code, final_grade, provisional_grade, "
            "confidence, rationale_json, policy_version, created_at, "
            f"({EFFECTIVE_GRADE_SQL}) AS grade, "
            "COALESCE(json_extract(probs_json, ?), confidence) AS grade_prob "
            f"FROM classify_results WHERE {scope_where_sql} AND status = 'success' AND ({EFFECTIVE_GRADE_SQL}) = ?{pending_sql} "
            "ORDER BY grade_prob DESC, id DESC LIMIT ?"
        )
        values = (prob_path,) + scope_values + (grade, limit)
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(select_sql, values).fetchall():
                samples.append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_grade_samples=>{e}")
        return samples

    #######################################################################################################
    # get_document_rows — 시스템 하나의 문서 단위 최신 결과 전부 (CSV 리포트, MD-015 US3)
    # [bong][2026-12-17] 새로 추가
    # => 실패 결과도 포함 (등급 칸은 비움). 등급 계산은 report_n2sf.py 가 effective_grade 로 함
    # -option : 범위 인자 = _system_scope_where 와 같음
    # -out: rows:list = [{request_id, doc_id, input_path, repository, status, error_code, review_status, code,
    #                     final_grade, provisional_grade, confidence, rationale_json, policy_version, created_at}] (저장 순)
    #######################################################################################################
    def get_document_rows(self, system_id:Optional[str] = None, unassigned_only:bool = False,
                          repository:Optional[str] = None, since:str = "", until:str = "",
                          exclude_source_types:Optional[list] = None) -> list:
        rows:list = []
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, unassigned_only=unassigned_only,
                                                                 repository=repository, since=since, until=until,
                                                                 exclude_source_types=exclude_source_types)
        select_sql = (
            "SELECT request_id, doc_id, input_path, repository, status, error_code, review_status, code, final_grade, "
            "provisional_grade, confidence, rationale_json, policy_version, created_at "
            f"FROM classify_results WHERE {scope_where_sql} ORDER BY id ASC"
        )
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(select_sql, scope_values).fetchall():
                rows.append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_document_rows=>{e}")
        return rows

    #######################################################################################################
    # get_zone_candidates — 망 등급을 점검할 문서 단위 최신 결과 (MD-043, 글 · 근거는 읽지 않음)
    # [bong][2026-12-29] 새로 추가
    # -option : 범위 인자 = _system_scope_where 와 같음 (system_id 가 없으면 태그가 붙은 결과 전부)
    # -out: rows:list = [{request_id, doc_id, input_path, system_id, repository, status, code, final_grade,
    #                     provisional_grade, review_status, created_at, zone_max_grade, zone_violated}]
    #       => 읽지 못하면 예외를 그대로 올림 (빈 목록을 '위반 없음'으로 잘못 알지 않게)
    #######################################################################################################
    def get_zone_candidates(self, system_id:Optional[str] = None, repository:Optional[str] = None, since:str = "",
                            until:str = "", exclude_source_types:Optional[list] = None) -> list:
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, repository=repository, since=since,
                                                                 until=until, exclude_source_types=exclude_source_types)
        select_sql = ("SELECT request_id, doc_id, input_path, system_id, repository, status, code, final_grade, provisional_grade, "
                      "review_status, created_at, zone_max_grade, zone_violated "
                      f"FROM classify_results WHERE {scope_where_sql} AND system_id IS NOT NULL")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.row_factory = sqlite3.Row
            return [dict(db_row) for db_row in conn.execute(select_sql, scope_values).fetchall()]
        finally:
            conn.close()

    #######################################################################################################
    # get_model_counts — 시스템 하나의 성공 결과가 쓴 모델 조합별 문서 수 (리포트 ④ 절, MD-015 US3)
    # [bong][2026-12-17] 새로 추가
    # -option : 범위 인자 = _system_scope_where 와 같음
    # -out: rows:list = [{models_json, doc_count}]  (models_json 이 NULL 인 옛 결과도 한 줄)
    #######################################################################################################
    def get_model_counts(self, system_id:Optional[str] = None, unassigned_only:bool = False,
                         repository:Optional[str] = None, since:str = "", until:str = "",
                         exclude_source_types:Optional[list] = None) -> list:
        rows:list = []
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, unassigned_only=unassigned_only,
                                                                 repository=repository, since=since, until=until,
                                                                 exclude_source_types=exclude_source_types)
        select_sql = (f"SELECT models_json, COUNT(*) AS doc_count FROM classify_results "
                      f"WHERE {scope_where_sql} AND status = 'success' GROUP BY models_json")
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(select_sql, scope_values).fetchall():
                rows.append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_model_counts=>{e}")
        return rows

    #######################################################################################################
    # [bong][2026-12-21] MD-025 get_model_history — 모델 기록(models_json)별 처음 · 마지막 결과 시각 (모델 카드 갱신 이력, 읽기만)
    # -out: rows:list = [{models_json, first_seen, last_seen, result_count}]  (성공 결과 중 models_json 이 있는 것, 오류면 [])
    #######################################################################################################
    def get_model_history(self) -> list:
        rows:list = []
        select_sql = ("SELECT models_json, MIN(created_at) AS first_seen, MAX(created_at) AS last_seen, "
                      "COUNT(*) AS result_count FROM classify_results "
                      "WHERE status = 'success' AND models_json IS NOT NULL AND models_json != '' GROUP BY models_json")
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(select_sql).fetchall():
                rows.append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_model_history=>{e}")
        return rows

    #######################################################################################################
    # get_lowering_history — 시스템 하나의 하향 · 변경 이력 (리포트 ③ 절, MD-015 US3 FR-007 · SC-004)
    # [bong][2026-12-17] 새로 추가
    # => 대상 문서 : 문서 단위 최신 결과가 그 시스템(· 저장소)에 있는 문서 (기간은 문서 고르기에 쓰지 않음 —
    #    사람 검토는 결과 행을 그 자리에서 고치므로, 결과를 만든 시각이 기간 밖이어도 하향은 기간 안일 수 있음)
    # => 이력 두 곳 (plan 결정) :
    #    review_history : action ∈ downgrade · request_downgrade · approve · reject (사람 검토 하향 · 승인 요청 · 승인 · 거절)
    #    grade_history  : to_grade 가 from_grade 보다 낮은 것 (정책 · 모델 변경, 재분류, 사람 검토 등 원인 무관)
    # => 기간(since · until)은 이력의 created_at 에 적용 (spec US3 수락 4)
    # -option : limit:int = 이력마다 최대 줄 수 (최근 순, default=500). limit+1 줄까지 읽어 넘쳤는지 알 수 있게 함
    # -option : 범위 인자 = _system_scope_where 와 같음 (since · until 은 이력 시각)
    # -out: history:dict = {"review": [{id, request_id, action, from_grade, to_grade, reason, actor, created_at, doc_key, input_path}],
    #                       "grade":  [{id, request_id, doc_key, key_weak, from_grade, to_grade, cause,
    #                                   changed_components_json, changed_models_json, created_at}]}
    #######################################################################################################
    def get_lowering_history(self, limit:int = 500, system_id:Optional[str] = None, unassigned_only:bool = False,
                             repository:Optional[str] = None, since:str = "", until:str = "",
                             exclude_source_types:Optional[list] = None) -> dict:
        assert limit >= 0, f'limit is wrong'
        history:dict = {"review": [], "grade": []}

        #==============================================================
        # 1) 대상 문서 키 (기간 없이 — 위 설명) : doc_id, 없으면 입력 경로 (grade_history.doc_key 와 같은 규칙)
        #==============================================================
        scope_where_sql, scope_values = self._system_scope_where(system_id=system_id, unassigned_only=unassigned_only,
                                                                 repository=repository,
                                                                 exclude_source_types=exclude_source_types,
                                                                 include_removed=True)   # [bong][2026-12-23] MD-031 이력은 지워진 파일도 남김
        members_sql = (f"SELECT {DOC_KEY_SQL} AS doc_key FROM classify_results WHERE {scope_where_sql}")

        # 2) 이력 시각 조건
        period_parts:list = []
        period_values:list = []
        if since:
            period_parts.append("h.created_at >= ?")
            period_values.append(since)
        if until:
            until_value = until
            if len(until_value) == 10:
                until_value = until_value + "T99"   # 날짜만 주면 그날 끝까지
            period_parts.append("h.created_at <= ?")
            period_values.append(until_value)
        period_sql = ""
        for period_part in period_parts:
            period_sql = period_sql + " AND " + period_part

        #==============================================================
        # 3) 사람 검토 이력 (결과 행의 문서 키로 대상 확인)
        #==============================================================
        action_placeholders = ",".join(["?"] * len(LOWERING_REVIEW_ACTIONS))
        review_key_sql = DOC_KEY_SQL.replace("doc_id", "r.doc_id").replace("input_path", "r.input_path")
        review_sql = (
            f"WITH members AS ({members_sql}) "
            "SELECT h.id, h.request_id, h.action, h.from_grade, h.to_grade, h.reason, h.actor, h.created_at, "
            f"{review_key_sql} AS doc_key, r.input_path "
            "FROM review_history h JOIN classify_results r ON r.request_id = h.request_id "
            f"WHERE h.action IN ({action_placeholders}) AND {review_key_sql} IN (SELECT doc_key FROM members){period_sql} "
            "ORDER BY h.id DESC LIMIT ?"
        )
        review_values = scope_values + tuple(LOWERING_REVIEW_ACTIONS) + tuple(period_values) + (limit + 1,)

        #==============================================================
        # 4) 등급 변경 이력 중 내려간 것 (C 3 > S 2 > O 1, from 이 없으면 처음 분류라 하향 아님)
        #==============================================================
        grade_sql = (
            f"WITH members AS ({members_sql}) "
            "SELECT h.id, h.request_id, h.doc_key, h.key_weak, h.from_grade, h.to_grade, h.cause, "
            "h.changed_components_json, h.changed_models_json, h.created_at "
            "FROM grade_history h "
            f"WHERE h.doc_key IN (SELECT doc_key FROM members) AND {GRADE_RANK_SQL_TO} < {GRADE_RANK_SQL_FROM}{period_sql} "
            "ORDER BY h.id DESC LIMIT ?"
        )
        grade_values = scope_values + tuple(period_values) + (limit + 1,)

        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute(review_sql, review_values).fetchall():
                history["review"].append(dict(db_row))
            for db_row in conn.execute(grade_sql, grade_values).fetchall():
                history["grade"].append(dict(db_row))
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.get_lowering_history=>{e}")
        return history


    #######################################################################################################
    # assign_tags — 이미 저장된 결과에 정보시스템 · 저장소 태그를 일괄로 붙인다 (POST /reports/tags, MD-015 US4)
    # [bong][2026-12-17] 새로 추가
    # => 바꾸는 칸은 system_id · repository · options_json 의 같은 두 키뿐. 등급 · 검토 상태 · 이력(grade_history ·
    #    review_history)은 건드리지 않는다 (FR-011). options_json 도 고치는 이유 : 재분류(MD-006)가 저장된 옵션을 그대로
    #    다시 보내므로, 여기만 안 고치면 재분류한 새 결과에서 태그가 다시 빠짐.
    # => 안전 장치 (운영 DB 에서 쓰려고) :
    #    1) dry_run=True 면 건수 · 표본만 돌려주고 아무것도 안 바꿈 (API 기본값)
    #    2) 실제 적용은 expected_updates(미리보기에서 본 '바꿀 행 수')가 지금 계산과 같을 때만 — 그 사이 결과가 늘었으면 거절
    #    3) 이미 다른 태그가 붙은 행은 overwrite=True 일 때만 바꿈 (기본은 건너뜀)
    #    4) 바꾼 행마다 이전 태그 · 이전 options_json 을 tag_assignment_items 에 남김 → undo_tag_assignment 로 되돌림
    #    5) 조회 · 계산 · 쓰기를 한 트랜잭션(BEGIN IMMEDIATE) 안에서 → 미리보기 뒤 끼어든 쓰기와 엇갈리지 않음
    # => 대상 : path_prefix 로 시작하는 입력 경로, 또는 doc_ids 안의 doc_id 인 결과 행 전부 (옛 결과 행 포함 —
    #    집계는 최신 행의 태그를 보지만, 옛 행도 같은 문서라 같이 붙여 둠). exclude_source_types 는 대상에서 뺌.
    # -in : system_id:str = 'HR-01' (붙일 태그)
    # -option : repository:str = 'nas1' (None 이면 저장소 칸은 그대로 둠)
    # -option : path_prefix:str = '/mnt/nas1/hr/' | doc_ids:list = ['DOC-1', …]  (둘 중 하나)
    # -option : overwrite:bool = 다른 태그가 붙은 행도 바꿀지 (default=False)
    # -option : dry_run:bool = True 면 미리보기만 (default=True)
    # -option : expected_updates:int = 실제 적용 때 미리보기의 to_update (dry_run=False 면 필수)
    # -option : max_rows:int = 한 번에 바꿀 수 있는 최대 행 (넘으면 거절, default=100000)
    # -option : actor:str = 실행한 사람 (실제 적용 때 이력에 남김)
    # -option : sample_limit:int = 돌려줄 표본 행 수 (default=20)
    # -out: (result:dict, error:str)
    #       result = {batch_id, dry_run, matched, to_update, unchanged, skipped_tagged, updated, documents, samples:[…]}
    #       error = '' (성공) | TAG_ERROR_EXPECTED_MISMATCH | TAG_ERROR_TOO_MANY | TAG_ERROR_DB
    #######################################################################################################
    def assign_tags(self, system_id:str, repository:Optional[str] = None, path_prefix:Optional[str] = None,
                    doc_ids:Optional[list] = None, overwrite:bool = False, dry_run:bool = True,
                    expected_updates:Optional[int] = None, max_rows:int = 100000, actor:str = "",
                    exclude_source_types:Optional[list] = None, sample_limit:int = 20, batch_id:str = ""):
        assert system_id, f'system_id is empty'
        has_prefix = bool(path_prefix)
        has_doc_ids = bool(doc_ids)
        assert has_prefix != has_doc_ids, f'path_prefix or doc_ids (one of them)'
        if not dry_run:
            assert expected_updates is not None, f'expected_updates is empty'
            assert batch_id, f'batch_id is empty'

        result:dict = {"batch_id": None, "dry_run": dry_run, "matched": 0, "to_update": 0, "unchanged": 0,
                       "skipped_tagged": 0, "updated": 0, "documents": 0, "samples": []}

        #==============================================================
        # 1) 대상 조건 (값은 모두 ? 바인딩)
        #==============================================================
        where_parts:list = []
        where_values:list = []
        if has_prefix:
            # LIKE 는 % · _ 가 와일드카드라 경로에 그 글자가 있으면 틀어짐 → 앞부분을 잘라 같은지 비교
            where_parts.append("substr(input_path, 1, ?) = ?")
            where_values.append(len(path_prefix))
            where_values.append(path_prefix)
        else:
            placeholders = ",".join(["?"] * len(doc_ids))   # '?,?,…' (자리표시자만)
            where_parts.append(f"doc_id IN ({placeholders})")
            for doc_id in doc_ids:
                where_values.append(doc_id)
        if exclude_source_types:
            placeholders = ",".join(["?"] * len(exclude_source_types))
            where_parts.append(f"source_type NOT IN ({placeholders})")
            for source_type in exclude_source_types:
                where_values.append(source_type)
        select_sql = ("SELECT id, request_id, doc_id, input_path, system_id, repository, options_json FROM classify_results "
                      f"WHERE {' AND '.join(where_parts)} ORDER BY id ASC")

        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.row_factory = sqlite3.Row
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")   # 쓰기 잠금을 먼저 — 조회 뒤 다른 쓰기가 끼어들지 않게

            #==============================================================
            # 2) 행마다 나누기 : 바꿈 / 이미 같음 / 다른 태그라 건너뜀
            #==============================================================
            update_rows:list = []
            document_keys = set()
            for db_row in conn.execute(select_sql, tuple(where_values)).fetchall():
                row = dict(db_row)
                result["matched"] += 1
                action = _tag_row_action(row=row, system_id=system_id, repository=repository, overwrite=overwrite)
                if action == TAG_ACTION_UNCHANGED:
                    result["unchanged"] += 1
                    continue
                if action == TAG_ACTION_SKIP:
                    result["skipped_tagged"] += 1
                    continue
                update_rows.append(row)
                doc_key = row.get("doc_id") or ("path:" + str(row.get("input_path")))
                document_keys.add(doc_key)
            result["to_update"] = len(update_rows)
            result["documents"] = len(document_keys)
            for row in update_rows[:sample_limit]:
                result["samples"].append({"request_id": row["request_id"], "doc_id": row.get("doc_id"),
                                          "input_path": row["input_path"], "old_system_id": row.get("system_id"),
                                          "old_repository": row.get("repository")})

            # 3) 미리보기면 여기서 끝 (아무것도 안 씀)
            if dry_run:
                conn.close()
                return result, ""

            # 4) 안전 장치 : 상한 · 미리보기 건수 확인
            if len(update_rows) > max_rows:
                conn.rollback()
                conn.close()
                return result, TAG_ERROR_TOO_MANY
            if len(update_rows) != expected_updates:
                conn.rollback()
                conn.close()
                return result, TAG_ERROR_EXPECTED_MISMATCH

            #==============================================================
            # 5) 쓰기 : 배치 한 줄 + 행마다 이전 값 + 태그 · options_json
            #==============================================================
            now_text = datetime.now().astimezone().isoformat()
            criteria = {"path_prefix": path_prefix, "doc_ids": doc_ids, "overwrite": overwrite,
                        "exclude_source_types": exclude_source_types or []}
            conn.execute(
                "INSERT INTO tag_assignments (batch_id, criteria_json, system_id, repository, overwrite, actor, matched, "
                "updated, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (batch_id, json.dumps(criteria, ensure_ascii=False), system_id, repository, 1 if overwrite else 0, actor,
                 result["matched"], len(update_rows), now_text),
            )
            item_values:list = []
            update_values:list = []
            for row in update_rows:
                item_values.append((batch_id, row["request_id"], row.get("system_id"), row.get("repository"),
                                    row.get("options_json")))
                new_repository = row.get("repository")
                if repository is not None:
                    new_repository = repository
                new_options_json = _options_with_tags(options_json=row.get("options_json"), system_id=system_id,
                                                      repository=new_repository)
                update_values.append((system_id, new_repository, new_options_json, row["id"]))
            conn.executemany(
                "INSERT INTO tag_assignment_items (batch_id, request_id, old_system_id, old_repository, old_options_json) "
                "VALUES (?, ?, ?, ?, ?)", item_values)
            conn.executemany("UPDATE classify_results SET system_id = ?, repository = ?, options_json = ? WHERE id = ?",
                             update_values)
            conn.commit()
            conn.close()
            result["batch_id"] = batch_id
            result["updated"] = len(update_rows)
            print(f"*ResultStore=>태그 일괄 지정: batch={batch_id} system_id={system_id} 바꿈 {len(update_rows)}행 "
                  f"(대상 {result['matched']} · 같음 {result['unchanged']} · 건너뜀 {result['skipped_tagged']})")
            return result, ""

        except Exception as e:
            print(f"[error]ResultStore.assign_tags=>{e}")
            if conn is not None:
                try:
                    conn.rollback()
                    conn.close()
                except Exception:
                    pass
            return result, TAG_ERROR_DB

    #######################################################################################################
    # undo_tag_assignment — 태그 일괄 지정 한 번을 되돌린다 (POST /reports/tags/{batch_id}/undo, MD-015 US4)
    # [bong][2026-12-17] 새로 추가
    # => 행마다 이전 태그 · 이전 options_json 으로 돌림. 단, 그 뒤 다른 지정 · 재분류 옵션 등으로 태그가 또 바뀐 행은
    #    덮어쓰지 않고 건너뜀 (지금 태그가 이 배치가 붙인 태그와 같을 때만 되돌림)
    # -in : batch_id:str, actor:str = 되돌린 사람
    # -out: (result:dict, error:str)
    #       result = {batch_id, restored, skipped_changed, undone_at}
    #       error = '' | TAG_ERROR_NOT_FOUND | TAG_ERROR_ALREADY_UNDONE | TAG_ERROR_DB
    #######################################################################################################
    def undo_tag_assignment(self, batch_id:str, actor:str):
        assert batch_id, f'batch_id is empty'
        result:dict = {"batch_id": batch_id, "restored": 0, "skipped_changed": 0, "undone_at": None}
        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")

            # 1) 배치 확인
            batch_row = conn.execute("SELECT * FROM tag_assignments WHERE batch_id = ?", (batch_id,)).fetchone()
            if batch_row is None:
                conn.rollback(); conn.close()
                return result, TAG_ERROR_NOT_FOUND
            if batch_row["undone_at"]:
                conn.rollback(); conn.close()
                return result, TAG_ERROR_ALREADY_UNDONE
            batch_system_id = batch_row["system_id"]
            batch_repository = batch_row["repository"]

            # 2) 행마다 : 지금 태그가 이 배치가 붙인 그대로면 되돌림
            item_rows = conn.execute(
                "SELECT i.request_id, i.old_system_id, i.old_repository, i.old_options_json, r.id AS row_id, "
                "r.system_id AS now_system_id, r.repository AS now_repository "
                "FROM tag_assignment_items i JOIN classify_results r ON r.request_id = i.request_id "
                "WHERE i.batch_id = ? ORDER BY i.id ASC", (batch_id,)).fetchall()
            restore_values:list = []
            for item_row in item_rows:
                same_system = item_row["now_system_id"] == batch_system_id
                same_repository = batch_repository is None or item_row["now_repository"] == batch_repository
                if not (same_system and same_repository):
                    result["skipped_changed"] += 1
                    continue
                restore_values.append((item_row["old_system_id"], item_row["old_repository"], item_row["old_options_json"],
                                       item_row["row_id"]))
            conn.executemany("UPDATE classify_results SET system_id = ?, repository = ?, options_json = ? WHERE id = ?",
                             restore_values)
            result["restored"] = len(restore_values)

            # 3) 배치에 되돌림 기록
            now_text = datetime.now().astimezone().isoformat()
            conn.execute("UPDATE tag_assignments SET undone_at = ?, undone_by = ?, undone_count = ? WHERE batch_id = ?",
                         (now_text, actor, len(restore_values), batch_id))
            conn.commit()
            conn.close()
            result["undone_at"] = now_text
            print(f"*ResultStore=>태그 일괄 지정 되돌림: batch={batch_id} 되돌림 {result['restored']}행 · 건너뜀 {result['skipped_changed']}행")
            return result, ""
        except Exception as e:
            print(f"[error]ResultStore.undo_tag_assignment=>{e}")
            if conn is not None:
                try:
                    conn.rollback()
                    conn.close()
                except Exception:
                    pass
            return result, TAG_ERROR_DB

    #######################################################################################################
    # list_tag_assignments — 태그 일괄 지정 기록 (최근 순, GET /reports/tags, MD-015 US4)
    # [bong][2026-12-17] 새로 추가
    # -option : limit:int = 50
    # -out: batches:list = [{batch_id, criteria, system_id, repository, overwrite, actor, matched, updated, created_at,
    #                        undone_at, undone_by, undone_count}]
    #######################################################################################################
    def list_tag_assignments(self, limit:int = 50) -> list:
        assert limit > 0, f'limit is wrong'
        batches:list = []
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            for db_row in conn.execute("SELECT * FROM tag_assignments ORDER BY created_at DESC, rowid DESC LIMIT ?",
                                       (limit,)).fetchall():
                batch = dict(db_row)
                batch["criteria"] = _json_or_none(batch.pop("criteria_json")) or {}
                batch["overwrite"] = bool(batch.get("overwrite"))
                batches.append(batch)
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.list_tag_assignments=>{e}")
        return batches

    #######################################################################################################
    # [bong][2026-12-18] MD-021 사용자 정의 탐지기 저장 · 조회 · 이력
    #######################################################################################################

    #------------------------------------------------------------------
    # 다음 탐지기 id 를 만든다. ('det_001' 다음은 'det_002', 지운 적이 없으므로 가장 큰 번호 + 1)
    # -out: detector_id:str = 'det_003'
    #------------------------------------------------------------------
    def next_detector_id(self) -> str:
        largest_number:int = 0
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            for (detector_id,) in conn.execute("SELECT id FROM detectors").fetchall():
                number_text = str(detector_id).replace(DETECTOR_ID_PREFIX, "", 1)
                if number_text.isdigit() and int(number_text) > largest_number:
                    largest_number = int(number_text)
        finally:
            conn.close()
        return f"{DETECTOR_ID_PREFIX}{largest_number + 1:03d}"

    #------------------------------------------------------------------
    # 탐지기 한 개를 새로 저장한다. (이름이 겹치면 실패)
    # -in : detector:dict = {id, name, description, keywords, sample_path, sample_sha256, default_grade, status, created_at}
    # -out: saved:bool = True 면 저장, False 면 이름 · id 중복 (UNIQUE 위반)
    #------------------------------------------------------------------
    def create_detector(self, detector:dict) -> bool:
        assert detector.get("id"), f'detector id is empty'
        assert detector.get("name"), f'detector name is empty'
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute(
                "INSERT INTO detectors (id, name, description, keywords_json, sample_path, sample_sha256, default_grade, "
                "status, last_test_json, created_at, approved_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (detector["id"], detector["name"], detector.get("description", ""),
                 json.dumps(detector.get("keywords") or [], ensure_ascii=False),
                 detector.get("sample_path", ""), detector.get("sample_sha256"), detector.get("default_grade"),
                 detector.get("status", "draft"), None, detector["created_at"], None, detector["created_at"]),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False   # 같은 이름(또는 id)이 이미 있음
        finally:
            conn.close()

    #------------------------------------------------------------------
    # DB 한 줄 → 탐지기 dict (JSON 칸을 풀어 줌)
    #------------------------------------------------------------------
    def _detector_from_row(self, db_row) -> dict:
        detector = dict(db_row)
        detector["keywords"] = _json_or_none(detector.pop("keywords_json")) or []
        detector["last_test"] = _json_or_none(detector.pop("last_test_json"))
        return detector

    #------------------------------------------------------------------
    # 탐지기 한 개 (id 로)
    # -out: detector:dict|None
    #------------------------------------------------------------------
    def get_detector(self, detector_id:str) -> Optional[dict]:
        assert detector_id, f'detector_id is empty'
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            db_row = conn.execute("SELECT * FROM detectors WHERE id = ?", (detector_id,)).fetchone()
        finally:
            conn.close()
        if db_row is None:
            return None
        return self._detector_from_row(db_row)

    #------------------------------------------------------------------
    # 이름으로 탐지기 찾기 (중복 등록 확인용)
    #------------------------------------------------------------------
    def get_detector_by_name(self, name:str) -> Optional[dict]:
        assert name, f'name is empty'
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            db_row = conn.execute("SELECT * FROM detectors WHERE name = ?", (name,)).fetchone()
        finally:
            conn.close()
        if db_row is None:
            return None
        return self._detector_from_row(db_row)

    #------------------------------------------------------------------
    # 탐지기 목록 (id 순)
    # -option : status:str = 'draft' | 'active' | 'disabled' (default='' → 전부)
    # -out: detectors:list
    #------------------------------------------------------------------
    def list_detectors(self, status:str = "") -> list:
        detectors:list = []
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            if status:
                db_rows = conn.execute("SELECT * FROM detectors WHERE status = ? ORDER BY id", (status,)).fetchall()
            else:
                db_rows = conn.execute("SELECT * FROM detectors ORDER BY id").fetchall()
        finally:
            conn.close()
        for db_row in db_rows:
            detectors.append(self._detector_from_row(db_row))
        return detectors

    #------------------------------------------------------------------
    # 탐지기 칸을 바꾼다. (바꿀 수 있는 칸만, updated_at 은 늘 지금)
    # -in : detector_id:str = 'det_001'
    # -in : changes:dict = {status, last_test, approved_at, description, …}
    # -out: updated:bool
    #------------------------------------------------------------------
    def update_detector(self, detector_id:str, changes:dict) -> bool:
        assert detector_id, f'detector_id is empty'
        # 칸 이름은 아래 고정 목록에서만 고름 (SQL 에 이름을 넣으므로 사용자 입력이 들어가면 안 됨)
        column_by_key = {"status": "status", "approved_at": "approved_at", "description": "description",
                         "default_grade": "default_grade", "last_test": "last_test_json", "keywords": "keywords_json"}
        set_parts:list = []
        values:list = []
        for key, value in changes.items():
            if key not in column_by_key:
                continue
            column_name = column_by_key[key]
            if column_name.endswith("_json"):
                value = json.dumps(value, ensure_ascii=False)
            set_parts.append(f"{column_name} = ?")
            values.append(value)
        set_parts.append("updated_at = ?")
        values.append(datetime.now().astimezone().isoformat(timespec="seconds"))
        values.append(detector_id)

        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            cursor = conn.execute(f"UPDATE detectors SET {', '.join(set_parts)} WHERE id = ?", values)
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    #------------------------------------------------------------------
    # 이력 한 줄을 남긴다. (FR-005)
    # -in : detector_id:str · action:str = 'create' | 'test' | 'approve' | 'disable' | 'approve_failed'
    # -option : actor:str = 누가 (API 는 'api', default='api')
    # -option : file_sha_before · file_sha_after = 파일을 쓴 행위만 (쓰지 않았으면 None)
    # -option : policy_version · note
    #------------------------------------------------------------------
    def add_detector_history(self, detector_id:str, action:str, actor:str = "api", file_sha_before:Optional[str] = None,
                             file_sha_after:Optional[str] = None, policy_version:Optional[str] = None, note:str = ""):
        assert detector_id, f'detector_id is empty'
        assert action, f'action is empty'
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute(
                "INSERT INTO detector_history (detector_id, action, at, actor, file_sha_before, file_sha_after, policy_version, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (detector_id, action, datetime.now().astimezone().isoformat(timespec="seconds"), actor,
                 file_sha_before, file_sha_after, policy_version, note),
            )
            conn.commit()
        finally:
            conn.close()

    #------------------------------------------------------------------
    # 탐지기 이력 (오래된 순, detector_id 가 비면 전부)
    #------------------------------------------------------------------
    def list_detector_history(self, detector_id:str = "") -> list:
        history:list = []
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            if detector_id:
                db_rows = conn.execute("SELECT * FROM detector_history WHERE detector_id = ? ORDER BY id", (detector_id,)).fetchall()
            else:
                db_rows = conn.execute("SELECT * FROM detector_history ORDER BY id").fetchall()
        finally:
            conn.close()
        for db_row in db_rows:
            history.append(dict(db_row))
        return history

    #------------------------------------------------------------------
    # 마지막으로 API 가 custom 분류체계 파일을 쓴 뒤의 파일 지문
    # -out: file_sha:str|None = None 이면 API 가 쓴 적 없음, '' 이면 API 가 마지막에 파일을 지웠음(탐지기 0개)
    #------------------------------------------------------------------
    def last_detector_file_sha(self) -> Optional[str]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            db_row = conn.execute("SELECT file_sha_after FROM detector_history WHERE file_sha_after IS NOT NULL "
                                  "ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            conn.close()
        if db_row is None:
            return None
        return db_row[0]

    def get_statistics(self) -> dict:
        """
        분류 결과를 통계를 조회한다.

        -out: dict = 통계 정보
             {
                 "total": 100,
                 "success": 95,
                 "failed": 5,
                 "by_label": {
                     "critical": 20,
                     "secure": 30,
                     "open": 45
                 },
                 "by_source_type": {
                     "document": 50,
                     "image": 30,
                     "video": 20
                 },
                 "avg_elapsed_ms": 1523.5
             }
        """
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            # 전체 건수
            cursor.execute("SELECT COUNT(*) FROM classify_results")
            total = cursor.fetchone()[0]

            # 성공/실패 건수
            cursor.execute("SELECT status, COUNT(*) FROM classify_results GROUP BY status")
            status_counts = dict(cursor.fetchall())
            success = status_counts.get("success", 0)
            failed = status_counts.get("error", 0)

            # 등급별 건수
            cursor.execute("SELECT label, COUNT(*) FROM classify_results WHERE status = 'success' GROUP BY label")
            label_counts = dict(cursor.fetchall())

            # 입력 유형별 건수
            cursor.execute("SELECT source_type, COUNT(*) FROM classify_results GROUP BY source_type")
            source_type_counts = dict(cursor.fetchall())

            # 평균 처리 시간
            cursor.execute("SELECT AVG(elapsed_ms) FROM classify_results")
            avg_elapsed = cursor.fetchone()[0] or 0.0

            # [bong][2026-12-16] MD-005 : 최종 등급 출처별 건수 · AI 추정 업무로 올라가 검토로 간 건수
            #   => 잘못된 매핑이 전체를 올리거나 AI 추정이 검토 목록을 채우는지 감시 (plan 위험과 대책)
            cursor.execute("SELECT grade_source, COUNT(*) FROM classify_results WHERE status = 'success' AND grade_source IS NOT NULL GROUP BY grade_source")
            grade_source_counts = dict(cursor.fetchall())
            cursor.execute("SELECT COUNT(*) FROM classify_results WHERE review_reason = ?", ("inferred_business_raise",))
            inferred_raise_count = cursor.fetchone()[0]
            # [bong][2026-12-16] MD-010 : CAD 표시는 있는데 최종 등급이 더 낮아 검토로 간 건수 (템플릿 표시로 검토가 폭증하는지 감시)
            cursor.execute("SELECT COUNT(*) FROM classify_results WHERE review_reason = ?", ("marking_not_supported",))
            marking_not_supported_count = cursor.fetchone()[0]
            # [bong][2026-12-16] MD-011 : 컨테이너 일부 · 암호를 못 봐 검토로 간 건수 (noisy-OR · partial 로 검토가 폭증하는지 감시)
            container_review_counts:dict = {}
            for container_reason in ["container_partial", "container_encrypted"]:
                cursor.execute("SELECT COUNT(*) FROM classify_results WHERE review_reason = ?", (container_reason,))
                container_review_counts[container_reason] = cursor.fetchone()[0]

            # [bong][2026-12-16] MD-006 : 정책 묶음 지문별 · 구성 요소 지문별 결과 수 (지문 없는 옛 결과는 '(없음)')
            policy_version_counts:dict = {}
            cursor.execute("SELECT COALESCE(policy_version, '(없음)'), COUNT(*) FROM classify_results "
                           "WHERE status = 'success' GROUP BY 1")
            for version_value, version_count in cursor.fetchall():
                policy_version_counts[version_value] = version_count
            component_counts:dict = {}
            cursor.execute("SELECT component.key, component.value, COUNT(*) FROM classify_results, "
                           "json_each(classify_results.policy_components_json) AS component "
                           "WHERE classify_results.status = 'success' AND classify_results.policy_components_json IS NOT NULL "
                           "GROUP BY 1, 2")
            for component_name, component_value, component_count in cursor.fetchall():
                component_counts.setdefault(component_name, {})[component_value] = component_count
            cursor.execute("SELECT COUNT(*) FROM classify_results WHERE status = 'success' AND policy_components_json IS NULL")
            no_fingerprint_count = cursor.fetchone()[0]
            # [bong][2026-12-17] MD-016 : 기관 세부항목별 결과 수 (매칭된 것만, 매칭 없음 · 안 함은 빼고)
            criteria_counts:dict = {}
            cursor.execute("SELECT criteria_id, COUNT(*) FROM classify_results "
                           "WHERE status = 'success' AND criteria_id IS NOT NULL GROUP BY criteria_id ORDER BY 2 DESC")
            for criteria_value, criteria_count in cursor.fetchall():
                criteria_counts[criteria_value] = criteria_count

            conn.close()

            statistics = {
                "total": total,
                "success": success,
                "failed": failed,
                "by_label": label_counts,
                "by_source_type": source_type_counts,
                "avg_elapsed_ms": round(avg_elapsed, 2),
                "by_grade_source": grade_source_counts,              # [bong][2026-12-16] MD-005
                "inferred_business_raise": inferred_raise_count,     # [bong][2026-12-16] MD-005
                "marking_not_supported": marking_not_supported_count,   # [bong][2026-12-16] MD-010
                "container_review": container_review_counts,            # [bong][2026-12-16] MD-011 {사유: 건수}
                "by_policy_version": policy_version_counts,          # [bong][2026-12-16] MD-006
                "by_policy_component": component_counts,             # [bong][2026-12-16] MD-006 {이름: {지문: 건수}}
                "no_policy_components": no_fingerprint_count,        # [bong][2026-12-16] MD-006 지문 없는 옛 결과
                "by_criteria_id": criteria_counts,                   # [bong][2026-12-17] MD-016 {'seoul:6-03': 건수}
            }

            return statistics

        except Exception as e:
            print(f"[error]ResultStore.get_statistics=>{e}")
            return {}


#------------------------------------------------------------------
# [bong][2026-12-16] MD-006 도우미
#------------------------------------------------------------------
#------------------------------------------------------------------
# [bong][2026-12-17] MD-015 US4 : 행 하나를 태그 일괄 지정에서 어떻게 할지
# -in : row:dict = {system_id, repository} (지금 태그), system_id:str = 붙일 태그
# -in : repository = 붙일 저장소 (None 이면 저장소는 보지 않고 그대로 둠), overwrite:bool
# -out: action:str = TAG_ACTION_UPDATE | TAG_ACTION_UNCHANGED | TAG_ACTION_SKIP
#------------------------------------------------------------------
def _tag_row_action(row:dict, system_id:str, repository, overwrite:bool) -> str:
    now_system_id = row.get("system_id")
    now_repository = row.get("repository")

    # 1) 이미 같은 태그 (저장소를 안 줬으면 시스템만 비교)
    same_system = now_system_id == system_id
    same_repository = repository is None or now_repository == repository
    if same_system and same_repository:
        return TAG_ACTION_UNCHANGED

    # 2) 다른 값이 이미 붙어 있음 (시스템이 다르거나, 저장소를 줬는데 다른 저장소) → overwrite 일 때만 바꿈
    has_other_system = now_system_id is not None and now_system_id != system_id
    has_other_repository = repository is not None and now_repository is not None and now_repository != repository
    if (has_other_system or has_other_repository) and not overwrite:
        return TAG_ACTION_SKIP
    return TAG_ACTION_UPDATE


#------------------------------------------------------------------
# [bong][2026-12-17] MD-015 US4 : 저장된 요청 옵션(options_json)에 태그 두 키를 넣은 새 JSON 글자
# => 재분류(MD-006)가 이 옵션을 그대로 다시 보내므로 태그가 유지됨. 다른 옵션 키는 그대로 둠
# -in : options_json = '{"business_code": "B-1"}' | None, system_id:str, repository
# -out: new_options_json:str
#------------------------------------------------------------------
def _options_with_tags(options_json, system_id:str, repository) -> str:
    options:dict = {}
    if options_json:
        try:
            loaded = json.loads(options_json)
            if isinstance(loaded, dict):
                options = loaded
        except Exception as e:
            print(f"[error]_options_with_tags=>{e}")
    options["system_id"] = system_id
    options["repository"] = repository
    return json.dumps(options, ensure_ascii=False, sort_keys=True)   # save_result 와 같은 모양 (키 정렬)


def _json_or_none(text):
    if not text:
        return None
    return json.loads(text)


def _count_up(counter:dict, key:str):
    counter[key] = counter.get(key, 0) + 1


#------------------------------------------------------------------
# 두 지문 표에서 달라진 이름 (값이 다르거나 한쪽에만 있음), 이름순
# -in : old_map = {'cso_policy':'sha256:a', 'triage':'sha256:b'} · new_map = {'cso_policy':'sha256:c'}
# -out: names:list = ['cso_policy', 'triage']
#------------------------------------------------------------------
def diff_names(old_map:dict, new_map:dict) -> list:
    names:list = []
    for name in sorted(set(old_map) | set(new_map)):
        if old_map.get(name) != new_map.get(name):
            names.append(name)
    return names


#------------------------------------------------------------------
# [bong][2026-12-24] MD-034 : 공표 원문 제안을 담당자가 얼마나 받아들였는지 센다. (GET /triage/stats 의 public_match)
# -in : rows:list = [(review_status, final_grade, processing_json), …]
# -out: counts:dict = {suggested: 제안 수, accepted: O 로 바꿈, kept: S 그대로 확정, raised: C 로 올림,
#                      pending: 아직 안 봄 · 승인 대기, accept_rate: accepted / 사람이 정한 수 (정한 것이 없으면 None)}
#------------------------------------------------------------------
def count_public_suggestions(rows:list) -> dict:
    counts:dict = {"suggested": 0, "accepted": 0, "kept": 0, "raised": 0, "pending": 0, "accept_rate": None}
    name_of_grade = {"O": "accepted", "S": "kept", "C": "raised"}
    for review_status, final_grade, processing_json in rows:
        public_match = json.loads(processing_json).get("public_match") or {}
        if not public_match.get("suggested_grade"):
            continue   # 겹쳤지만 제안하지 않은 결과
        counts["suggested"] += 1
        if review_status == "reviewed" and final_grade in name_of_grade:
            counts[name_of_grade[final_grade]] += 1
        else:
            counts["pending"] += 1
    decided_count = counts["accepted"] + counts["kept"] + counts["raised"]
    if decided_count:
        counts["accept_rate"] = round(counts["accepted"] / decided_count, 4)
    return counts


#------------------------------------------------------------------
# [bong][2026-12-16] MD-011 : 컨테이너 JSON 컬럼 → children · partial · probs_combined · container 키 (컨테이너가 아니면 키를 만들지 않음)
#------------------------------------------------------------------
def _decode_container_column(result_dict:dict):
    container_text = result_dict.pop("container_json", None)
    if not container_text:
        return
    try:
        container_value = json.loads(container_text)
    except Exception as e:
        print(f"[error]_decode_container_column=>{e}")
        return
    for key in ["children", "partial", "probs_combined", "container"]:
        result_dict[key] = container_value.get(key)


#------------------------------------------------------------------
# [bong][2026-12-16] MD-005 : 업무 기본등급 JSON 컬럼 → dict (조회 결과 하나를 제자리에서 바꿈)
#------------------------------------------------------------------
def _decode_business_columns(result_dict:dict):
    # [bong][2026-12-16] MD-006 : 정책 · 모델 · 옵션 JSON 컬럼도 여기서 함께 풂
    for column_name, field_name in [("policy_components_json", "policy_components"), ("models_json", "models"),
                                    ("options_json", "options")]:
        column_text = result_dict.pop(column_name, None)
        result_dict[field_name] = json.loads(column_text) if column_text else None

    key_text = result_dict.pop("business_key_json", None)
    result_dict["business_key"] = json.loads(key_text) if key_text else None
    candidate_text = result_dict.pop("business_inferred_candidate_json", None)
    result_dict["business_inferred_candidate"] = json.loads(candidate_text) if candidate_text else None
    # 사람이 등급을 정한 결과(MD-003 manual_override)는 출처가 사람
    if result_dict.get("manual_override"):
        result_dict["grade_source"] = "manual"


#######################################################################################################
# 전역 ResultStore 인스턴스 (app.py에서 사용)
#######################################################################################################
# [bong][2026-12-08] Phase 4: 전역 ResultStore 인스턴스 선언
_g_result_store:Optional[ResultStore] = None


#------------------------------------------------------------------
# get_result_store — 전역 ResultStore 인스턴스 반환
# -out: ResultStore = 전역 ResultStore 인스턴스. 없으면 생성해서 반환.
#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 정책 프로파일로 켠 서버는 결과 DB 파일을 따로 씀 (공공 기준 결과 · 사람 확정 등급과 섞이지 않게)
#   => 서버 시작 때 한 번, 저장소를 처음 쓰기 전에 부른다
# -in : profile:str = 'trade_secret' → data/moai_decide_results_trade_secret.db
def use_profile_db(profile:str):
    global _g_result_store
    assert re.fullmatch(r"[a-z0-9_]+", profile), f'profile is wrong: {profile}'
    _g_result_store = ResultStore(db_path=DEFAULT_DB_PATH.replace(".db", f"_{profile}.db"))
    print(f"*ResultStore=>정책 프로파일 결과 DB: {_g_result_store.db_path}")


def get_result_store() -> ResultStore:
    """전역 ResultStore 인스턴스를 반환한다. 없으면 생성해서 반환."""
    global _g_result_store

    if _g_result_store is None:
        _g_result_store = ResultStore()
        print(f"*ResultStore=>전역 인스턴스 생성: {_g_result_store.db_path}")

    return _g_result_store