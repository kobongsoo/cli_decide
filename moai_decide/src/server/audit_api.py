#----------------------------------------------------------------------
# MD-012 등록부 점검 API — POST /audit/batch · GET /audit/{audit_id} · GET /audit/{audit_id}/report
# - 설치 : pip install fastapi pydantic (서버와 같음, 새 패키지 없음)
# - 실행 : app.py 끝에서 register_audit_routes(...) 로 라우트를 붙인다 (API 키 검사 등 앱 전역 의존성이 그대로 붙음)
# - 출처 : cli_decide/specs/MD-012-registry-audit/plan.md (API 계약)
#----------------------------------------------------------------------
# 왜 app.py 밖에 두나:
#   - app.py 는 여러 기능(MD-015 · MD-016 …)이 함께 고치는 파일이라 점검 코드는 이 파일에 모으고,
#     app.py 에서는 판정 · 설정 · 저장소 함수만 넘겨 받는다 (순환 import 없음).
#   - python-multipart 가 서버 환경에 없어 파일 업로드(multipart) 대신 JSON 본문으로 받는다 :
#       registry_path (서버가 읽을 등록부 CSV 경로, 허용 폴더 안) | csv_text (CSV 글) | rows (행 목록) 중 하나
#----------------------------------------------------------------------
# 호출 예시
# curl -s -X POST http://127.0.0.1:9117/audit/batch -H 'Content-Type: application/json' \
#      -d '{"registry_path": "/Volumes/데이터/dataset/등록부/등록부.csv", "registry_name": "서울 99행"}'
# curl -s http://127.0.0.1:9117/audit/<audit_id>
# curl -s 'http://127.0.0.1:9117/audit/<audit_id>/report?format=html' -o report.html
#----------------------------------------------------------------------

import os
import time
from typing import Callable, List, Optional, Union
from urllib.parse import quote as url_quote
from uuid import uuid4

from fastapi import FastAPI, HTTPException  # pip install fastapi
from fastapi.responses import Response
from pydantic import BaseModel, Field  # pip install pydantic

from src.server.audit_report import build_csv, build_html, REPORT_NOTE
from src.server.audit_store import AuditStore
from src.server.registry_audit import (
    MISMATCH_LABELS, load_audit_settings, decode_registry_bytes, read_registry, rows_from_json,
    run_audit, judged_from_result, pick_reusable,
)
from src.server.schemas import ClassifyRequest
# [bong][2026-12-21] MD-024 등록부 보존기간 점검 (공개구분 유형은 그대로 두고 retention_* 칸만 덧붙임)
from src.server.retention_audit import apply_retention_checks, summarize_retention
from src.server.security import validate_source_path

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
AUDIT_ID_PREFIX = "audit-"   # 점검 ID 머리 — 점검 때문에 새로 판정한 결과의 classify_results.batch_id 에도 그대로 남음 (점검 출처 표시, FR-004)

# 확장자 → 분류 입력 유형 (그 밖은 document — CAD 확장자는 서버가 알아서 CAD 로 보냄)
IMAGE_EXTENSIONS:list = [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic"]
VIDEO_EXTENSIONS:list = [".mp4", ".mov", ".avi", ".mkv", ".wmv", ".webm", ".m4v"]

REPORT_FORMATS:list = ["csv", "html"]

# 요청 병렬 수 범위 (/classify/batch 와 같음)
MIN_PARALLEL = 1
MAX_PARALLEL = 10

# 점검 저장소 (DB 경로마다 한 개, 테이블 생성은 처음 한 번)
_g_audit_stores:dict = {}


#------------------------------------------------------------------
# JSON 요청의 등록부 한 행
#------------------------------------------------------------------
class AuditRowIn(BaseModel):
    path:str = Field(description="문서 경로 (로컬 · URL, 상대 경로는 base_dir 기준)")
    disclosure:str = Field(description="공개구분 원문 (공개 · 부분공개 · 비공개, '비공개(7)' 처럼 호수를 붙여도 됨)")
    items:Optional[Union[str, List[str]]] = Field(default=None, description="비공개 호수 ('5,7호' 또는 ['5','7'])")
    register_no:Optional[str] = Field(default=None, description="등록번호 · 문서번호")
    title:Optional[str] = Field(default=None, description="제목")
    # [bong][2026-12-21] MD-024 보존기간 점검 (retention 이 없으면 그 행은 not_checked)
    retention:Optional[str] = Field(default=None, description="등록부 보존기간 ('10년' · '10 년' · '10Y' · '준영구' …)")
    business_code:Optional[str] = Field(default=None, description="업무(단위과제) 코드 → retention_rules.yaml BY_CODE")
    dc_id:Optional[str] = Field(default=None, description="문서분류 dc_id → BY_DC_ID (조상 상속)")
    folder_path:Optional[str] = Field(default=None, description="저장 폴더 → BY_FOLDER (가장 긴 접두)")


#------------------------------------------------------------------
# POST /audit/batch 요청 본문
#------------------------------------------------------------------
class AuditBatchRequest(BaseModel):
    registry_path:Optional[str] = Field(default=None, description="서버가 읽을 등록부 CSV 경로 (허용 폴더 안). 상대 문서 경로는 이 CSV 폴더 기준")
    csv_text:Optional[str] = Field(default=None, description="등록부 CSV 글 (registry_path 대신)")
    rows:Optional[List[AuditRowIn]] = Field(default=None, description="등록부 행 목록 (CSV 대신)")
    base_dir:Optional[str] = Field(default=None, description="상대 문서 경로의 기준 폴더 (csv_text · rows 일 때, registry_path 면 기본 = CSV 폴더)")
    registry_name:str = Field(default="", description="등록부 이름 (리포트 머리에 표시)")
    reuse_existing:Optional[bool] = Field(default=None, description="같은 본문 · 같은 정책 지문의 기존 판정을 재사용 (기본 AUDIT.REUSE_EXISTING)")
    parallel:int = Field(default=1, ge=MIN_PARALLEL, le=MAX_PARALLEL, description="동시에 판정할 수 (1~10, AUDIT.MAX_PARALLEL 로 다시 제한)")
    include_items:bool = Field(default=True, description="false 면 응답에 항목 없이 요약만 (GET /audit/{id} 로 조회)")


#------------------------------------------------------------------
# 경로 확장자로 분류 입력 유형을 고른다.
# -in : path:str = '/a/b.hwpx'
# -out: source_type:str = 'document' | 'image' | 'video'
#------------------------------------------------------------------
def source_type_of(path:str) -> str:
    path_without_query = path.split("?", 1)[0]
    extension = os.path.splitext(path_without_query)[1].lower()
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    return "document"


#------------------------------------------------------------------
# 점검 저장소를 얻는다. (분류 결과와 같은 DB 파일)
# -in : db_path:str = ResultStore.db_path
# -out: store:AuditStore
#------------------------------------------------------------------
def get_audit_store(db_path:str) -> AuditStore:
    assert db_path, f'db_path is empty'
    if db_path not in _g_audit_stores:
        _g_audit_stores[db_path] = AuditStore(db_path=db_path)
    return _g_audit_stores[db_path]


#------------------------------------------------------------------
# 응답용 항목 : 유형 이름(mismatch_label)을 붙임
#------------------------------------------------------------------
def _with_labels(items:list) -> list:
    labeled_items:list = []
    for item in items:
        labeled_item = dict(item)
        labeled_item["mismatch_label"] = MISMATCH_LABELS.get(item.get("mismatch_type"), item.get("mismatch_type"))
        labeled_items.append(labeled_item)
    return labeled_items


#------------------------------------------------------------------
# 등록부 CSV 파일(서버 경로)을 읽는다. (허용 폴더 · 크기 · 확장자 검사)
# -in : registry_path:str, settings:dict, audit_settings:dict
# -out: csv_text:str — 문제가 있으면 HTTPException 400
#------------------------------------------------------------------
def _read_registry_file(registry_path:str, settings:dict, audit_settings:dict) -> str:
    # 1) 허용 폴더 (FR-005 — 분류 입력과 같은 규칙)
    path_ok, path_message = validate_source_path(path=registry_path, settings=settings)
    if not path_ok:
        raise HTTPException(status_code=400, detail=f"등록부 경로가 허용되지 않습니다: {path_message}")

    # 2) 로컬 CSV 파일만 (URL 등록부는 받지 않음)
    lower_path = registry_path.lower()
    if lower_path.startswith("http://") or lower_path.startswith("https://"):
        raise HTTPException(status_code=400, detail="등록부는 서버의 로컬 CSV 파일 경로로 주세요 (URL 불가).")
    if not lower_path.endswith(".csv"):
        raise HTTPException(status_code=400, detail=f"등록부는 .csv 파일이어야 합니다: {registry_path}")
    if not os.path.isfile(registry_path):
        raise HTTPException(status_code=400, detail=f"등록부 파일이 없습니다: {registry_path}")

    # 3) 크기
    max_bytes = int(audit_settings.get("MAX_CSV_BYTES") or 0)
    file_size = os.path.getsize(registry_path)
    if max_bytes > 0 and file_size > max_bytes:
        raise HTTPException(status_code=400, detail=f"등록부가 너무 큽니다 ({file_size} 바이트 > {max_bytes}).")

    # 4) 인코딩 차례로 시도
    with open(registry_path, "rb") as registry_file:
        raw = registry_file.read()
    try:
        csv_text, used_encoding = decode_registry_bytes(raw=raw, encodings=audit_settings.get("ENCODINGS") or ["utf-8-sig"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    print(f"*[audit] 등록부 읽음 : {registry_path} ({used_encoding}, {file_size} 바이트)")
    return csv_text


#------------------------------------------------------------------
# 점검 라우트를 앱에 붙인다.
# -in : fastapi_app:FastAPI = app.py 의 app (전역 의존성 = API 키 검사가 그대로 붙음)
# -in : settings_fn:Callable[[], dict] = 설정 (app._load_settings)
# -in : classify_fn:Callable[[ClassifyRequest, str], ClassifyResponse] = 판정 + 저장 (app._classify_and_save 를 감싼 것)
# -in : result_store_fn:Callable[[], ResultStore] = 분류 결과 저장소 (find_by_hash · db_path)
# -in : policy_version_fn:Callable[[], str] = 지금 정책 묶음 지문
# -in : sha256_fn:Callable[[str], Optional[str]] = 파일 본문 sha256 (app._content_sha256_of)
# -option : retention_fn:Callable[[], Optional[RetentionRuleTable]] = 보존 규칙표 ([bong][2026-12-21] MD-024,
#           None 을 돌려주면 보존기간 점검 안 함 — default=None 이면 늘 점검 안 함)
#------------------------------------------------------------------
def register_audit_routes(fastapi_app:FastAPI, settings_fn:Callable, classify_fn:Callable, result_store_fn:Callable,
                          policy_version_fn:Callable, sha256_fn:Callable, retention_fn:Optional[Callable]=None):
    assert fastapi_app is not None, f'fastapi_app is empty'

    #------------------------------------------------------------------
    # 점검 기능이 켜져 있는지 확인 → 꺼져 있으면 503
    # -out: (settings:dict, audit_settings:dict)
    #------------------------------------------------------------------
    def require_audit():
        settings = settings_fn() or {}
        audit_settings = load_audit_settings(settings=settings)
        if not audit_settings.get("ENABLED"):
            raise HTTPException(status_code=503, detail="등록부 점검 기능이 꺼져 있습니다 (settings AUDIT.ENABLED=false).")
        return settings, audit_settings

    #------------------------------------------------------------------
    # POST /audit/batch — 등록부를 받아 행마다 판정 · 비교하고 점검 결과를 저장한다.
    # -out: {audit_id, registry_name, total, counts, summary, reused, elapsed_ms, policy_version, note, items[...]}
    #       400 : 입력 없음 · 둘 이상 · 열 누락 · 행 수 초과 · CSV 경로 거부 / 503 : AUDIT.ENABLED=false
    #------------------------------------------------------------------
    def audit_batch(request:AuditBatchRequest):
        start_time = time.time()
        settings, audit_settings = require_audit()

        #==============================================================
        # 1) 입력 하나만 받음 (registry_path | csv_text | rows)
        #==============================================================
        given_inputs:list = []
        if request.registry_path:
            given_inputs.append("registry_path")
        if request.csv_text:
            given_inputs.append("csv_text")
        if request.rows:
            given_inputs.append("rows")
        if len(given_inputs) != 1:
            raise HTTPException(status_code=400,
                                detail=f"registry_path · csv_text · rows 중 하나만 주세요 (받은 것: {', '.join(given_inputs) or '없음'}).")

        #==============================================================
        # 2) 등록부 행 만들기
        #==============================================================
        base_dir = request.base_dir or ""
        registry_name = request.registry_name
        if request.registry_path:
            csv_text = _read_registry_file(registry_path=request.registry_path, settings=settings, audit_settings=audit_settings)
            if not base_dir:
                base_dir = os.path.dirname(os.path.abspath(request.registry_path))   # 상대 경로 = CSV 폴더 기준
            if not registry_name:
                registry_name = os.path.basename(request.registry_path)
            rows, read_error = read_registry(csv_text=csv_text, audit_settings=audit_settings, base_dir=base_dir)
        elif request.csv_text:
            rows, read_error = read_registry(csv_text=request.csv_text, audit_settings=audit_settings, base_dir=base_dir)
        else:
            json_rows:list = []
            for row_in in request.rows:
                json_rows.append(row_in.model_dump())
            rows = rows_from_json(json_rows=json_rows, audit_settings=audit_settings, base_dir=base_dir)
            read_error = ""
        if read_error:
            raise HTTPException(status_code=400, detail=read_error)
        if not rows:
            raise HTTPException(status_code=400, detail="등록부에 데이터 행이 없습니다.")

        # 3) 행 수 상한 (동기 API — 넘으면 나눠 올리라고 안내)
        max_rows = int(audit_settings["MAX_ROWS"])
        if len(rows) > max_rows:
            raise HTTPException(status_code=400,
                                detail=f"한 번에 최대 {max_rows}행까지 점검합니다 (받은 행 {len(rows)}). 등록부를 {max_rows}행씩 나눠 올려 주세요.")

        # 4) 옵션
        reuse_existing = request.reuse_existing
        if reuse_existing is None:
            reuse_existing = bool(audit_settings.get("REUSE_EXISTING", True))
        parallel_count = min(int(request.parallel), int(audit_settings.get("MAX_PARALLEL") or MAX_PARALLEL))
        parallel_count = max(MIN_PARALLEL, parallel_count)
        audit_id = f"{AUDIT_ID_PREFIX}{uuid4()}"
        policy_version = policy_version_fn() or None

        print("=" * 80)
        print(f"*[audit] 점검 시작 audit_id={audit_id} rows={len(rows)} reuse={reuse_existing} parallel={parallel_count}")

        #==============================================================
        # 5) 판정 · 재사용 · 경로 검사 함수 (run_audit 에 넣어 줌)
        #==============================================================
        def judge_path(path:str) -> dict:
            classify_request = ClassifyRequest(source_type=source_type_of(path), path=path)
            classify_response = classify_fn(classify_request, audit_id)   # batch_id = 점검 ID (점검 출처 표시)
            return judged_from_result(result_dict=classify_response.model_dump(mode="json"), reused=False)

        def reuse_path(path:str) -> Optional[dict]:
            content_sha256 = sha256_fn(path)
            if not content_sha256:
                return None   # URL 등 해시를 모르면 재사용 안 함
            stored_results = result_store_fn().find_by_hash(content_sha256)
            chosen = pick_reusable(stored_results=stored_results, policy_version=policy_version)
            if chosen is None:
                return None   # 같은 정책 지문의 결과가 없음 → 새로 판정 (US3 시나리오 2)
            return judged_from_result(result_dict=chosen, reused=True)

        def check_path(path:str):
            return validate_source_path(path=path, settings=settings)

        # 6) 점검 실행
        items, summary = run_audit(rows=rows, audit_settings=audit_settings, judge_fn=judge_path,
                                   path_check_fn=check_path, reuse_fn=reuse_path,
                                   reuse_existing=reuse_existing, parallel=parallel_count)

        #==============================================================
        # [bong][2026-12-21] MD-024 보존기간 점검 : 공개구분 유형(mismatch_type)은 그대로, retention_* 칸 · 요약만 더함
        #==============================================================
        retention_table = None
        if retention_fn is not None:
            retention_table = retention_fn()
        apply_retention_checks(items=items, rows=rows, table=retention_table)
        summary["retention_summary"] = summarize_retention(items=items)
        #==============================================================
        elapsed_ms = int((time.time() - start_time) * 1000)

        # 7) 저장 (classify_results 는 건드리지 않음 — 점검 테이블만)
        audit_record:dict = {
            "audit_id": audit_id,
            "registry_name": registry_name,
            "total": len(items),
            "policy_version": policy_version,
            "counts": summary["counts"],
            "summary": summary,
            "options": {"reuse_existing": reuse_existing, "parallel": parallel_count, "base_dir": base_dir,
                        "disclosure_map": audit_settings.get("DISCLOSURE_MAP"),
                        "item_to_grade": audit_settings.get("ITEM_TO_GRADE"),
                        "private_without_item": audit_settings.get("PRIVATE_WITHOUT_ITEM"),
                        "partial_without_item": audit_settings.get("PARTIAL_WITHOUT_ITEM"),
                        "min_item_prob": audit_settings.get("MIN_ITEM_PROB")},
            "elapsed_ms": elapsed_ms,
        }
        audit_store = get_audit_store(db_path=result_store_fn().db_path)
        saved = audit_store.save_audit(audit=audit_record, items=items)
        if not saved:
            print(f"[error][audit] 점검 결과 저장 실패 audit_id={audit_id}")

        print(f"*[audit] 점검 끝 audit_id={audit_id} counts={summary['counts']} reused={summary['reused']} "
              f"judged_new={summary['judged_new']} elapsed={elapsed_ms}ms (판정 합 {summary['judge_elapsed_ms_sum']}ms)")
        print("=" * 80)

        # 8) 응답
        response_body:dict = dict(audit_record)
        response_body["saved"] = saved
        response_body["reused"] = summary["reused"]
        response_body["retention_summary"] = summary["retention_summary"]   # [bong][2026-12-21] MD-024
        response_body["note"] = REPORT_NOTE
        if request.include_items:
            response_body["items"] = _with_labels(items=items)
        else:
            response_body["items"] = []
        return response_body

    #------------------------------------------------------------------
    # GET /audit/{audit_id} — 점검 결과 다시 조회
    # -option : limit:int = 돌려줄 최대 항목 수 (default = AUDIT.ITEMS_LIMIT)
    #------------------------------------------------------------------
    def get_audit(audit_id:str, limit:Optional[int] = None):
        _, audit_settings = require_audit()
        item_limit = limit
        if item_limit is None:
            item_limit = int(audit_settings.get("ITEMS_LIMIT") or 1000)
        audit = get_audit_store(db_path=result_store_fn().db_path).get_audit(audit_id=audit_id, item_limit=max(0, item_limit))
        if audit is None:
            raise HTTPException(status_code=404, detail=f"점검을 찾을 수 없습니다: {audit_id}")
        audit["items"] = _with_labels(items=audit["items"])
        audit["note"] = REPORT_NOTE
        return audit

    #------------------------------------------------------------------
    # GET /audit/{audit_id}/report?format=csv|html — 리포트 내려받기
    #------------------------------------------------------------------
    def get_audit_report(audit_id:str, format:str = "html"):
        require_audit()
        report_format = (format or "").lower()
        if report_format not in REPORT_FORMATS:
            raise HTTPException(status_code=400, detail=f"format 은 {' · '.join(REPORT_FORMATS)} 중 하나입니다: {format}")

        # 1) 항목 전부 (리포트는 자르지 않음 — 행 수 = 등록부 행 수, SC-004)
        audit_store = get_audit_store(db_path=result_store_fn().db_path)
        audit_head = audit_store.get_audit(audit_id=audit_id, item_limit=0)
        if audit_head is None:
            raise HTTPException(status_code=404, detail=f"점검을 찾을 수 없습니다: {audit_id}")
        audit = audit_store.get_audit(audit_id=audit_id, item_limit=max(1, int(audit_head["total"])))

        # 2) 파일 이름 (한글 → RFC 5987 filename*)
        file_name = f"registry_audit_{audit_id}.{report_format}"
        headers = {"Content-Disposition": f"attachment; filename=\"{file_name}\"; filename*=UTF-8''{url_quote(file_name)}"}

        if report_format == "csv":
            csv_text = build_csv(audit=audit)
            return Response(content=csv_text.encode("utf-8-sig"), media_type="text/csv; charset=utf-8", headers=headers)
        html_text = build_html(audit=audit)
        return Response(content=html_text.encode("utf-8"), media_type="text/html; charset=utf-8", headers=headers)

    # 라우트 등록 (app.add_api_route → 앱 전역 의존성(API 키)이 붙음)
    fastapi_app.add_api_route("/audit/batch", audit_batch, methods=["POST"])
    fastapi_app.add_api_route("/audit/{audit_id}/report", get_audit_report, methods=["GET"])
    fastapi_app.add_api_route("/audit/{audit_id}", get_audit, methods=["GET"])
    print("*[audit] 등록부 점검 라우트 등록 : POST /audit/batch · GET /audit/{audit_id} · GET /audit/{audit_id}/report")
