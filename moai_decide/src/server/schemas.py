#----------------------------------------------------------------------
# 출력 JSON 스키마 — Pydantic 모델 정의
# - 설치 : pip install pydantic>=2.0
# - 실행 : from src.server.schemas import ClassifyRequest, ClassifyResponse
# - 출처 : cli_decide/doc/design.md 7-1절 (출력 JSON 스키마)
#----------------------------------------------------------------------
# 스키마 개요:
#   ClassifyRequest  — POST /classify 요청 본문
#   ClassifyResponse — POST /classify 응답 본문
#   Rationale        — 분류 근거 구조체
#   ProcessingInfo   — 처리 통계
#   ErrorResponse    — 오류 응답
#   [bong][2026-12-16] MD-001 비동기 분류
#   AsyncClassifyRequest  — POST /classify/async 요청 본문
#   AsyncAcceptResponse   — POST /classify/async 접수 응답 (202)
#   JobResponse           — GET /jobs/{job_id} 응답
#   JobListResponse       — GET /jobs 응답 (목록 + 통계)
#   [bong][2026-12-16] MD-002 등급 라벨
#   LabelBundle · LabelByHashResponse · LabelVerifyRequest · LabelVerifyResult · LabelApplyRequest · LabelApplyResult
#   [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류 : ClassifyResult.children · partial · probs_combined · container
#----------------------------------------------------------------------

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field


#------------------------------------------------------------------
# 열거형: 입력 유형
#----------------------------------------------------------------------
class SourceType(str, Enum):
    """입력 유형"""
    DOCUMENT = "document"   # 문서 (PDF, DOCX, TXT 등)
    IMAGE = "image"         # 이미지 (JPEG, PNG 등)
    VIDEO = "video"         # 동영상 (MP4, YouTube URL 등)
    CAD = "cad"             # [bong][2026-12-15] CAD 도면 · 모델 (DXF, DWG, STEP, IGES, STL) => 확장자가 CAD 면 document · image 로 보내도 CAD 로 처리


#------------------------------------------------------------------
# 열거형: 분류 등급
#----------------------------------------------------------------------
class Grade(str, Enum):
    """C/S/O 분류 등급"""
    CRITICAL = "critical"   # C: 제9조 1~4호
    SECURE = "secure"       # S: 제9조 5~8호
    OPEN = "open"           # O: 해당 없음


#------------------------------------------------------------------
# 열거형: 상태
#----------------------------------------------------------------------
class Status(str, Enum):
    """요청 처리 상태"""
    SUCCESS = "success"
    ERROR = "error"


#------------------------------------------------------------------
# 옵션: 요청 옵션
#----------------------------------------------------------------------
class ClassifyOptions(BaseModel):
    """분류 요청 시 선택 옵션"""
    max_pages:int = Field(default=20, description="문서 최대 처리 페이지 수")
    max_frames:int = Field(default=12, description="동영상 최대 장면 수")
    max_audio_sec:int = Field(default=1200, description="음성 최대 전사 시간(초)")
    # [bong][2026-12-09] 아직 구현되지 않았음을 설명에 밝힘 (M1) => 예전 설명만 보면 켜면 동작하는 것처럼 보였다.
    use_embedding:bool = Field(default=False, description="(미구현 — 값을 줘도 무시됨) 임베딩 기반 유사 문서 검색 활성화 여부")
    # [bong][2026-12-16] MD-004 택소노미 : 이름을 주면 C/S/O 와 함께 그 분류체계의 dc_id 판정 (문서 · CAD)
    taxonomy:Optional[str] = Field(default=None, description="판정할 분류체계 이름 (settings TAXONOMY.SETS 의 키, 예 'empower')")
    rule_candidates:list = Field(default_factory=list, description="외부 규칙 엔진이 낸 dc_id 목록 (MODE=fallback 이면 있으면 VLM 생략)")
    # [bong][2026-12-16] MD-005 업무 기본등급 : 문서를 저장한 시스템이 알려 주는 업무 정보 (우선순위 code > dc_id > folder)
    business_code:Optional[str] = Field(default=None, description="업무 코드 (BRM 단위과제 코드 등) → business_grades.yaml BY_CODE")
    dc_id:Optional[str] = Field(default=None, description="문서중앙화 문서분류체계 분류 → BY_DC_ID (하위 분류는 상위 값을 물려받음)")
    folder_path:Optional[str] = Field(default=None, description="저장 폴더 경로 → BY_FOLDER (가장 긴 접두 규칙)")


#------------------------------------------------------------------
# 요청 스키마: POST /classify
#----------------------------------------------------------------------
class ClassifyRequest(BaseModel):
    """POST /classify 요청 본문"""
    source_type:SourceType = Field(description="입력 유형 (document/image/video/cad)")  # [bong][2026-12-15] cad 추가
    path:str = Field(description="로컬 파일 경로 또는 HTTP/HTTPS URL")
    options:ClassifyOptions = Field(default_factory=ClassifyOptions, description="선택 옵션")


#------------------------------------------------------------------
# 분류 근거 구조체
#----------------------------------------------------------------------
class Rationale(BaseModel):
    """분류 근거"""
    primary_reason:str = Field(description="주 근거 한 줄 요약")
    detail:str = Field(default="", description="상세 근거 설명")
    # [bong][2026-12-09] 세부 호수는 판정하지 않으므로 범위로 표시하도록 설명 변경
    policy_item:str = Field(default="O", description="해당 조문 호수 범위 (critical=1~4, secure=5~8, 공개=O). 세부 호수는 판정하지 않음")
    keywords:list = Field(default_factory=list, description="감지된 핵심 키워드 목록")
    # [bong][2026-12-15] 세부 호수 추정 (참고용, 등급 판정과 별개) — settings.yaml ITEM_ESTIMATE
    estimated_item:str = Field(default="", description="추정 세부 호수 1위 (예: '7'). 공개(O) · 추정 안 함 · 실패면 빈 값. 참고용")
    estimated_items:list = Field(default_factory=list, description="호별 추정 확률, 높은 순 (예: [{'item':'7','prob':0.82}, …]). 참고용")


#------------------------------------------------------------------
# 처리 통계 구조체
#----------------------------------------------------------------------
class ProcessingInfo(BaseModel):
    """처리 통계"""
    extracted_text_length:int = Field(default=0, description="추출된 텍스트 글자 수")
    pages_processed:int = Field(default=0, description="처리된 페이지 수")
    frames_analyzed:int = Field(default=0, description="분석된 프레임 수")
    audio_transcribed:bool = Field(default=False, description="음성 전사 여부")
    embedding_matched_docs:int = Field(default=0, description="임베딩 검색으로 매칭된 문서 수")
    # [bong][2026-12-16] MD-006 : 어떤 정책 · 모델로 판정했는지 (재분류 대상 고르기 · 감사용)
    policy_version:Optional[str] = Field(default=None, description="정책 묶음 지문 'sha256:…' (서버에 적재된 모든 판정 구성 요소)")
    policy_components:Optional[dict] = Field(default=None, description="이 결과에 실제로 적용된 구성 요소 지문 {이름: 'sha256:…'}")
    policy_loaded_at:Optional[str] = Field(default=None, description="지문을 적재한 시각 (서버 시작 · POST /policy/reload)")
    models:Optional[dict] = Field(default=None, description="판정에 실제로 부른 모델 {llm, lora, vlm}")
    engine_version:Optional[str] = Field(default=None, description="판정 엔진 판 'moai_decide 0.2.0'")
    # [bong][2026-12-16] MD-008 : CAD 결과만 — DWG 를 어떻게 읽었는지 (dwg_source = dxf_libredwg | dxf_oda | embedded_preview)
    cad:Optional[dict] = Field(default=None, description="CAD 정보 {format, kind, dwg_backend, dwg_source, preview_px, preview_format, fallback_reason, titleblock_text_count, titleblock_crop, titleblock_crop_reason | titleblock_crop_skipped, titleblock_region, titleblock_ink_ratio, titleblock_reading, markings{marking_grade, review_grade, layers_flagged, xrefs, attr_tags_flagged, keywords_found, negated, step_security}, llm_text_truncated}")   # [bong][2026-12-16] MD-009 표제란 필드 추가 · MD-010 표시 신호


#------------------------------------------------------------------
# 분류 결과 구조체
#----------------------------------------------------------------------
class ClassifyResult(BaseModel):
    """분류 결과"""
    label:str = Field(description="critical / secure / open")
    code:str = Field(description="C / S / O")
    confidence:float = Field(description="최종 판정 등급의 확률 (0~1)")
    probs:dict = Field(description="세 등급 각각의 확률 (합 = 1.0)")
    rationale:Rationale = Field(description="분류 근거")
    processing:ProcessingInfo = Field(default_factory=ProcessingInfo, description="처리 통계")
    # [bong][2026-12-16] MD-003 트리아지 : 저장 직전에 채움 (TRIAGE.ENABLED 가 false 면 모두 null)
    review_status:Optional[str] = Field(default=None, description="auto_confirmed | needs_review | reviewed | pending_approval")
    review_reason:Optional[str] = Field(default=None, description="검토로 보낸 이유 (underclass_risk_c 등, 자동 확정이면 null)")
    provisional_grade:Optional[str] = Field(default=None, description="검토 대기 중 잠정 등급 (판정 · 상향 위험 등급 중 높은 쪽)")
    final_grade:Optional[str] = Field(default=None, description="지금 최종 등급 (처음은 판정 등급, 사람이 정했으면 그 등급)")
    manual_override:Optional[bool] = Field(default=None, description="true 면 같은 문서를 사람이 이미 정해 final_grade 가 그 등급 (US3)")
    # [bong][2026-12-16] MD-004 택소노미 판정 결과 (options.taxonomy 가 있을 때만)
    taxonomy_result:Optional[dict] = Field(default=None, description="{taxonomy, dc_id, path, path_text, prob, levels, second, stopped_at_level, unassigned, rationale, …}")
    # [bong][2026-12-16] MD-005 업무 기본등급 상속 (final_grade = max(업무 기본등급, 내용 판정), code · probs 는 내용 판정 그대로)
    grade_source:Optional[str] = Field(default=None, description="최종 등급의 출처 : content | business | business_inferred | manual")
    business_default:Optional[str] = Field(default=None, description="찾은 업무 기본등급 'C'·'S'·'O' (없으면 null)")
    business_key:Optional[dict] = Field(default=None, description="어느 키로 찾았는지 {kind: code|dc_id|folder|inferred, value, matched, name, inherited?, prob?}")
    business_inferred_candidate:Optional[dict] = Field(default=None, description="확률이 문턱 아래라 상속하지 않은 AI 추정 업무 {dc_id, prob, grade}")
    #==============================================================
    # [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류 (컨테이너 결과만, 그 밖에는 모두 null)
    #   => code 는 하위 최고 등급, probs 는 하위 확률의 noisy-OR 를 세 등급(합 1)으로 바꾼 값, confidence 는 결정 항목의 값
    #==============================================================
    children:Optional[list] = Field(default=None, description="하위 항목 결과 [{name, path_in_container, depth, kind, source_type, sha256, size, status(success|error|skipped|encrypted|expanded), code, label, confidence, probs, policy_item, estimated_item, primary_reason, review_status, review_reason, provisional_grade, dedup_of, skipped, error, note}]")
    partial:Optional[bool] = Field(default=None, description="true 면 깊이 · 개수 · 총량 · 압축비 상한이나 안전 검사로 일부 항목을 보지 못함 (→ container_partial 검토)")
    probs_combined:Optional[dict] = Field(default=None, description="하위 확률 noisy-OR {C: P(하나라도 C), S: P(하나라도 S 이상)}")
    container:Optional[dict] = Field(default=None, description="컨테이너 정보 {container_type, deciding_child, items_listed, classified_count, dedup_count, skipped_count, skipped_reasons, encrypted_count, error_count, partial, warnings, notes, review_children, max_depth_seen, total_bytes, encrypted_as}")


#------------------------------------------------------------------
# 오류 정보 구조체
#----------------------------------------------------------------------
class ErrorInfo(BaseModel):
    """오류 정보"""
    code:str = Field(description="오류 코드 (PATH_NOT_FOUND, DL_ERROR, MODEL_ERROR 등)")
    message:str = Field(description="오류 메시지")
    detail:str = Field(default="", description="상세 오류 설명")


#------------------------------------------------------------------
# 응답 스키마: POST /classify
#----------------------------------------------------------------------
class ClassifyResponse(BaseModel):
    """POST /classify 응답 본문"""
    request_id:str = Field(default_factory=lambda: str(uuid4()), description="요청 식별자 (UUID v4)")
    source_type:SourceType = Field(description="입력 유형")
    input_path:str = Field(description="원본 입력 경로 또는 URL")
    status:Status = Field(description="success / error")
    result:Optional[ClassifyResult] = Field(default=None, description="분류 결과 (오류 시 null)")
    error:Optional[ErrorInfo] = Field(default=None, description="오류 정보 (성공 시 null)")
    elapsed_ms:int = Field(default=0, description="전체 처리 시간 (밀리초)")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(), description="ISO 8601 처리 완료 시각")


#------------------------------------------------------------------
# 헬스체크 응답 스키마
#----------------------------------------------------------------------
class HealthResponse(BaseModel):
    """GET /health 응답"""
    status:str = Field(default="ok", description="서버 상태")
    version:str = Field(default="0.1.0", description="버전")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


#------------------------------------------------------------------
# 모델 목록 응답 스키마
#----------------------------------------------------------------------
class ModelInfo(BaseModel):
    """모델 정보"""
    role:str = Field(description="역할 (llm/vlm/stt/embedding)")
    name:str = Field(description="모델 이름")
    base_url:str = Field(default="", description="서버 주소")
    loaded:bool = Field(default=False, description="로드 여부")
    # [bong][2026-12-09] LLM 점검 결과 (어댑터가 붙었는지) — 'ok' | 'failed' | 'unchecked' | 'disabled', 그 외 역할은 ""
    check:str = Field(default="", description="점검 상태 (LLM 만: ok/failed/unchecked/disabled)")
    check_message:str = Field(default="", description="점검 결과 설명")


class ModelsResponse(BaseModel):
    """GET /models 응답"""
    models:list = Field(default_factory=list, description="모델 목록")
    # [bong][2026-12-16] MD-008 : DWG 변환기 상태 {backend, fallback, tool_path, available, gpl, error}
    cad_dwg_converter:Optional[dict] = Field(default=None, description="CAD DWG 변환기 상태")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: 일괄 처리 스키마 추가
#----------------------------------------------------------------------
class BatchClassifyRequest(BaseModel):
    """POST /classify/batch 요청 본문"""
    requests:list[ClassifyRequest] = Field(description="분류할 요청 목록 (각 요청은 source_type, path, options 포함)")
    parallel:int = Field(default=1, ge=1, le=10, description="병렬 처리 수 (1~10, 기본값 1=순차)")


class BatchItemResult(BaseModel):
    """배치 내 개별 항목 결과"""
    index:int = Field(description="요청 목록에서의 인덱스 (0부터 시작)")
    request:ClassifyRequest = Field(description="원본 요청")
    response:ClassifyResponse = Field(description="분류 응답")


class BatchClassifyResponse(BaseModel):
    """POST /classify/batch 응답 본문"""
    batch_id:str = Field(default_factory=lambda: str(uuid4()), description="배치 식별자 (UUID v4)")
    total:int = Field(description="전체 요청 수")
    success:int = Field(description="성공한 요청 수")
    failed:int = Field(description="실패한 요청 수")
    results:list[BatchItemResult] = Field(description="개별 항목 결과 목록")
    elapsed_ms:int = Field(default=0, description="전체 배치 처리 시간 (밀리초)")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(), description="ISO 8601 처리 완료 시각")

#----------------------------------------------------------------------
# [bong][2026-12-16] MD-001 : 비동기 분류(문서중앙화 연동) 스키마 추가
#----------------------------------------------------------------------
class AsyncClassifyRequest(BaseModel):
    """POST /classify/async 요청 본문"""
    doc_id:str = Field(min_length=1, max_length=200, description="문서중앙화의 문서 고유 ID (예: 'DOC-123'). 같은 doc_id + 같은 파일이면 기존 작업을 돌려줌")
    source_type:SourceType = Field(description="입력 유형 (document/image/video/cad)")
    path:str = Field(description="로컬 파일 경로 또는 HTTP/HTTPS URL")
    options:ClassifyOptions = Field(default_factory=ClassifyOptions, description="선택 옵션 (/classify 와 같음)")
    callback_url:Optional[str] = Field(default=None, description="분류가 끝나면 결과를 POST 할 주소 (ASYNC.CALLBACK_ALLOW_HOSTS 의 호스트만)")
    priority:int = Field(default=5, ge=0, le=9, description="우선순위 0~9 (숫자가 클수록 먼저 처리, 기본 5)")


class AsyncAcceptResponse(BaseModel):
    """POST /classify/async 접수 응답 (HTTP 202)"""
    job_id:str = Field(description="작업 ID ('j_' + 32자리 16진수)")
    status:str = Field(description="작업 상태 (queued/running/done/error) — 새 작업이면 queued")
    doc_id:str = Field(description="요청한 문서 ID")
    deduplicated:bool = Field(default=False, description="true 면 같은 문서·같은 파일의 기존 작업을 돌려준 것 (새 작업을 만들지 않음)")


class JobResponse(BaseModel):
    """GET /jobs/{job_id} 응답"""
    job_id:str = Field(description="작업 ID")
    doc_id:str = Field(description="문서 ID")
    source_type:str = Field(description="입력 유형")
    path:str = Field(description="입력 경로 또는 URL")
    status:str = Field(description="queued(대기) / running(처리 중) / done(분류 성공) / error(분류 실패)")
    priority:int = Field(default=5, description="우선순위 (클수록 먼저)")
    attempts:int = Field(default=0, description="분류 시도 횟수")
    request_id:Optional[str] = Field(default=None, description="결과 저장소(/results/{request_id})의 요청 ID")
    result:Optional[ClassifyResponse] = Field(default=None, description="분류 결과 (/classify 응답과 같은 형식, 끝나기 전에는 null)")
    error_message:str = Field(default="", description="작업 오류 메시지")
    callback_url:Optional[str] = Field(default=None, description="콜백 주소")
    callback_status:str = Field(default="none", description="none(콜백 없음) / pending(보낼 예정·보내는 중) / sent(성공) / failed(재시도 모두 실패)")
    callback_attempts:int = Field(default=0, description="콜백 전송 시도 횟수 (마지막 전송 묶음 기준)")
    callback_error:str = Field(default="", description="마지막 콜백 실패 이유")
    created_at:str = Field(description="접수 시각 (ISO 8601, UTC)")
    started_at:Optional[str] = Field(default=None, description="처리 시작 시각")
    finished_at:Optional[str] = Field(default=None, description="처리 끝난 시각")


class JobListResponse(BaseModel):
    """GET /jobs 응답"""
    total:int = Field(description="조건에 맞는 전체 작업 수")
    count:int = Field(description="이번 페이지에 담긴 작업 수")
    limit:int = Field(description="페이지 크기")
    offset:int = Field(description="건너뛴 작업 수")
    jobs:list[JobResponse] = Field(default_factory=list, description="작업 목록 (최근 접수 순)")
    stats:dict = Field(default_factory=dict, description="대기열 통계 (queue_length · running · by_status · avg_processing_ms · avg_wait_ms 등)")


#----------------------------------------------------------------------
# [bong][2026-12-16] MD-002 : 등급 라벨 스키마 추가
#   => 라벨 묶음 자체의 정확한 규칙(필수 필드 · 패턴)은 src/label/bundle.py 의 LABEL_JSON_SCHEMA 가 기준이다.
#      여기 모델은 API 문서(/docs) 표시용이고, 응답은 서명한 dict 를 그대로 돌려준다
#      (pydantic 이 숫자 형식을 바꾸면 서명이 어긋날 수 있어서).
#----------------------------------------------------------------------
class LabelBundle(BaseModel):
    """등급 라벨 묶음 moai.label/v1 (서명 포함)"""
    schema_name:str = Field(alias="schema", description="항상 'moai.label/v1'")
    request_id:str = Field(description="결과 저장소 요청 ID")
    doc_id:Optional[str] = Field(default=None, description="문서중앙화 문서 ID (동기 분류면 null)")
    content_sha256:Optional[str] = Field(default=None, description="원본 본문 sha256 16진수 64자 (URL 입력이면 null)")
    grade:str = Field(description="C / S / O")
    label:str = Field(description="critical / secure / open")
    policy_item:str = Field(description="조문 호수 범위 ('1~4' · '5~8' · 'O')")
    estimated_item:Optional[str] = Field(default=None, description="추정 세부 호수 (참고용)")
    probs:dict = Field(description="세 등급 확률 (소수 4자리)")
    policy_version:Optional[str] = Field(default=None, description="분류 기준 파일 해시 'sha256:…'")
    engine_version:Optional[str] = Field(default=None, description="판정 엔진 · 모델")
    decided_at:str = Field(description="판정 시각 ISO 8601")
    review_status:Optional[str] = Field(default=None, description="사람 검토 상태 (MD-003 이후)")
    key_id:str = Field(description="서명 키 id")
    signature:str = Field(description="HMAC-SHA256 16진수 (정렬 JSON 기준)")


class LabelByHashResponse(BaseModel):
    """GET /label/by-hash/{sha256} 응답"""
    content_sha256:str = Field(description="조회한 본문 해시")
    count:int = Field(description="라벨 수 (doc_id 마다 최신 1건)")
    labels:list = Field(default_factory=list, description="라벨 묶음 목록 (가장 최근 판정이 맨 앞)")


class LabelVerifyRequest(BaseModel):
    """POST /label/verify 요청 (bundle 또는 path 중 하나)"""
    bundle:Optional[dict] = Field(default=None, description="검사할 라벨 묶음")
    path:Optional[str] = Field(default=None, description="꼬리표(ADS → 사이드카) 또는 사본 속성을 읽어 검사할 파일 경로")


class LabelVerifyResult(BaseModel):
    """POST /label/verify 응답"""
    valid:bool = Field(description="true 면 서명이 맞고 (경로 검사면) 본문 해시도 맞음")
    reason:str = Field(description="ok · bad_schema · unknown_key · signature_mismatch · content_mismatch · no_tag")
    source:str = Field(default="bundle", description="라벨을 어디서 읽었나 : bundle · ads · sidecar · copy")
    content_check:str = Field(default="not_applicable", description="본문 해시 비교 : match · mismatch · skipped_copy · not_applicable")
    actual_content_sha256:Optional[str] = Field(default=None, description="파일의 실제 본문 해시 (경로 검사만)")
    stale:bool = Field(default=False, description="true 면 DB 의 최신 판정 등급이 이 라벨과 다름 (DB 가 기준)")
    db_grade:Optional[str] = Field(default=None, description="DB 의 최신 등급 (같은 본문 해시)")
    db_request_id:Optional[str] = Field(default=None, description="DB 최신 판정의 요청 ID")
    bundle:Optional[dict] = Field(default=None, description="검사한 라벨 묶음")


class LabelApplyRequest(BaseModel):
    """POST /label/apply 요청"""
    request_id:str = Field(description="분류 결과 요청 ID (/classify 응답 · /jobs 의 request_id)")
    copy_file:bool = Field(default=True, alias="copy", description="true 면 지원 형식(docx·xlsx·pptx·pdf)은 사본을 만듦. false 면 꼬리표만")
    output_dir:Optional[str] = Field(default=None, description="사본 출력 폴더 (없으면 LABEL.OUTPUT_DIR)")


class LabelApplyResult(BaseModel):
    """POST /label/apply 응답"""
    request_id:str = Field(description="요청 ID")
    source_path:str = Field(description="원본 경로 (읽기만 함)")
    mode:str = Field(description="copy(사본) · ads · sidecar · off(꼬리표 안 만듦)")
    output_path:str = Field(default="", description="만든 사본 · ADS('파일:moai.label') · 사이드카 경로")
    fallback_reason:str = Field(default="", description="원하던 방식을 못 쓰고 대신한 이유 (예: 'NTFS 가 아님', 'DRM 의심')")
    original_sha256_before:str = Field(description="작업 전 원본 본문 sha256")
    original_sha256_after:str = Field(description="작업 후 원본 본문 sha256")
    original_unchanged:bool = Field(description="true 면 원본 본문이 바뀌지 않음 (FR-005)")
    copy_sha256:str = Field(default="", description="사본 sha256 (사본을 만들었을 때만)")
    message:str = Field(default="", description="참고 메시지")
    bundle:dict = Field(description="기록한 라벨 묶음")


#######################################################################################################
# [bong][2026-12-16] MD-003 트리아지 · 검토 · 승인 API 스키마
#######################################################################################################

#------------------------------------------------------------------
# 요청 스키마: POST /results/{request_id}/review
#   => reviewer 가 비었으면 요청 헤더 'X-Reviewer' 를 씀 (둘 다 없으면 400)
#------------------------------------------------------------------
class ReviewRequest(BaseModel):
    """담당자 검토 (확정 · 등급 변경)"""
    action:str = Field(description="confirm(지금 등급 확정) | change(등급 변경)")
    new_grade:Optional[str] = Field(default=None, description="change 일 때 바꿀 등급 C · S · O")
    reason:str = Field(default="", description="사유 (하향 변경이면 필수)")
    reviewer:str = Field(default="", description="검토자 (비면 X-Reviewer 헤더)")


#------------------------------------------------------------------
# 요청 스키마: POST /results/{request_id}/approve
#------------------------------------------------------------------
class ApproveRequest(BaseModel):
    """하향 변경 승인 · 반려"""
    approve:bool = Field(description="true 승인 (하향 반영), false 반려 (지금 등급 유지)")
    approver:str = Field(default="", description="승인자 (비면 X-Reviewer 헤더, 하향을 요청한 사람은 안 됨)")
    reason:str = Field(default="", description="승인 · 반려 사유 (선택)")


#------------------------------------------------------------------
# 응답 스키마: review · approve 공통
#------------------------------------------------------------------
class ReviewResponse(BaseModel):
    """검토 · 승인 뒤 상태"""
    request_id:str
    review_status:str
    review_reason:Optional[str] = None
    judged_grade:str = Field(description="AI 판정 등급 (바뀌지 않음)")
    final_grade:str = Field(description="지금 최종 등급")
    pending_grade:Optional[str] = Field(default=None, description="승인을 기다리는 하향 등급")
    manual_override:bool
    reviewer:Optional[str] = None
    reviewed_at:Optional[str] = None
    history_id:int
    history:list = Field(default_factory=list, description="이 결과의 검토 이력 (오래된 것부터)")


#------------------------------------------------------------------
# [bong][2026-12-16] MD-006 재분류 요청 (POST /reclassify) — 조건은 모두 AND, 목록 안은 OR
#------------------------------------------------------------------
class ReclassifyRequest(BaseModel):
    """재분류 조건"""
    policy_version_not:Optional[str] = Field(default=None, description="이 정책 묶음 지문과 다른 결과 (지문 없는 옛 결과 포함)")
    component_changed:Optional[list] = Field(default=None, description="지문이 지금과 다른 구성 요소 ['business_grades', 'taxonomy:empower', …]")
    model_changed:Optional[list] = Field(default=None, description="지금과 다른 모델 ['llm', 'lora', 'vlm']")
    since:Optional[str] = Field(default=None, description="결과 시각 시작 'YYYY-MM-DD' 또는 ISO")
    until:Optional[str] = Field(default=None, description="결과 시각 끝 (날짜만이면 그날 끝까지)")
    grades:Optional[list] = Field(default=None, description="지금 최종 등급 ['C', 'S', 'O']")
    doc_ids:Optional[list] = Field(default=None, description="문서 ID 목록 (doc_id 없던 결과는 입력 경로)")
