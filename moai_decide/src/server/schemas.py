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