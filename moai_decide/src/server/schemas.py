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
#   [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회 : GradeEntry · GradesResponse · GradesLookupRequest
#   [bong][2026-12-17] MD-014 짧은 텍스트 판정 : TextContext · TextClassifyRequest · KeywordSpan · TextClassifyResult ·
#                      TextClassifyResponse · TextApiStats
#   [bong][2026-12-17] MD-015 정보시스템 단위 등급 집계 : ClassifyOptions.system_id · repository, ClassifyResponse 태그,
#                      N2sfSystemSummary · N2sfSummaryResponse · N2sfAggregate · N2sfReportResponse
#   [bong][2026-12-17] MD-017 음성 단독 판정 : SourceType.AUDIO, ProcessingInfo.audio, ClassifyOptions.max_audio_sec 기본 None
#   [bong][2026-12-18] MD-021 사용자 정의 탐지기 : DetectorCreate · DetectorItem · DetectorTestRequest · DetectorTestResponse ·
#                      DetectorActionResponse
#----------------------------------------------------------------------

from datetime import datetime, timezone
from enum import Enum
from typing import List, Literal, Optional   # [bong][2026-12-18] MD-021 : List (탐지기 스키마)
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_serializer   # [bong][2026-12-22] MD-026 model_serializer


#------------------------------------------------------------------
# 열거형: 입력 유형
#----------------------------------------------------------------------
class SourceType(str, Enum):
    """입력 유형"""
    DOCUMENT = "document"   # 문서 (PDF, DOCX, TXT 등)
    IMAGE = "image"         # 이미지 (JPEG, PNG 등)
    VIDEO = "video"         # 동영상 (MP4, YouTube URL 등)
    CAD = "cad"             # [bong][2026-12-15] CAD 도면 · 모델 (DXF, DWG, STEP, IGES, STL) => 확장자가 CAD 면 document · image 로 보내도 CAD 로 처리
    AUDIO = "audio"         # [bong][2026-12-17] MD-017 음성 (mp3 · wav · m4a …) => 음성 파일 · 소리만 든 영상은 document · video 로 보내도 음성으로 처리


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
#------------------------------------------------------------------
# [bong][2026-12-17] MD-015 : 정보시스템 · 저장소 태그 형식 (plan 'API 계약')
#   => 영문 · 숫자 · 한글 · . _ : / - 만, 1~100자. 공백만 · 빈 값 · 제어문자 · 100자 초과는 422 로 거절
#   => 식별자 체계(기관 정보자원 관리번호 · 문서중앙화 볼륨 ID 등)는 검사하지 않고 받은 문자열 그대로 씀 (12-17 사용자 결정 2)
#   => 태그는 경로로 쓰지 않는다 (집계 · 표시에만). '/' 를 허용하는 것은 'nas1/hr' 같은 저장소 이름 때문
#------------------------------------------------------------------
TAG_PATTERN = r"^[0-9A-Za-z가-힣._:/-]{1,100}$"
TAG_MAX_LENGTH = 100


class ClassifyOptions(BaseModel):
    """분류 요청 시 선택 옵션"""
    max_pages:int = Field(default=20, description="문서 최대 처리 페이지 수")
    max_frames:int = Field(default=12, description="동영상 최대 장면 수")
    # [bong][2026-12-17] MD-017 : 기본값 1200 → None (종류별 기본 상한을 쓰게)
    #   => 예전에는 요청마다 1200 이 들어가 음성 단독(120분 상한)도 20분에서 잘렸다.
    #   => None 이면 동영상은 LIMITS.MAX_AUDIO_SEC(1200), 음성은 AUDIO.MAX_AUDIO_SEC(7200)
    max_audio_sec:Optional[int] = Field(default=None, description="음성 최대 전사 시간(초). 비우면 동영상 LIMITS.MAX_AUDIO_SEC · 음성 AUDIO.MAX_AUDIO_SEC")
    # [bong][2026-12-09] 아직 구현되지 않았음을 설명에 밝힘 (M1) => 예전 설명만 보면 켜면 동작하는 것처럼 보였다.
    use_embedding:bool = Field(default=False, description="(미구현 — 값을 줘도 무시됨) 임베딩 기반 유사 문서 검색 활성화 여부")
    # [bong][2026-12-16] MD-004 택소노미 : 이름을 주면 C/S/O 와 함께 그 분류체계의 dc_id 판정 (문서 · CAD)
    taxonomy:Optional[str] = Field(default=None, description="판정할 분류체계 이름 (settings TAXONOMY.SETS 의 키, 예 'empower')")
    rule_candidates:list = Field(default_factory=list, description="외부 규칙 엔진이 낸 dc_id 목록 (MODE=fallback 이면 있으면 VLM 생략)")
    # [bong][2026-12-16] MD-005 업무 기본등급 : 문서를 저장한 시스템이 알려 주는 업무 정보 (우선순위 code > dc_id > folder)
    business_code:Optional[str] = Field(default=None, description="업무 코드 (BRM 단위과제 코드 등) → business_grades.yaml BY_CODE")
    dc_id:Optional[str] = Field(default=None, description="문서중앙화 문서분류체계 분류 → BY_DC_ID (하위 분류는 상위 값을 물려받음)")
    folder_path:Optional[str] = Field(default=None, description="저장 폴더 경로 → BY_FOLDER (가장 긴 접두 규칙)")
    # [bong][2026-12-17] MD-015 : 결과를 어느 정보시스템 · 저장소의 것으로 셀지 (N2SF 시스템 등급 집계, 선택 항목)
    #   => 한 결과 행에 태그 하나 (같은 문서가 여러 시스템에 있으면 가장 최근 결과의 태그만 씀 — 12-17 사용자 결정 1)
    system_id:Optional[str] = Field(default=None, min_length=1, max_length=TAG_MAX_LENGTH, pattern=TAG_PATTERN,
                                    description="정보시스템 식별자 (예 'HR-01', 받은 그대로 저장 · 형식 검사만)")
    repository:Optional[str] = Field(default=None, min_length=1, max_length=TAG_MAX_LENGTH, pattern=TAG_PATTERN,
                                     description="저장소 · 볼륨 이름 (예 'nas1')")


#------------------------------------------------------------------
# 요청 스키마: POST /classify
#----------------------------------------------------------------------
class ClassifyRequest(BaseModel):
    """POST /classify 요청 본문"""
    source_type:SourceType = Field(description="입력 유형 (document/image/video/cad/audio)")  # [bong][2026-12-15] cad 추가 · [bong][2026-12-17] MD-017 audio 추가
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
    # [bong][2026-12-17] MD-016 기관 비공개 세부기준 매칭 (참고용, 등급 판정과 별개) — settings.yaml AGENCY_CRITERIA
    #   => 기능 끔 · O 판정 · 호 추정 실패면 모두 빈 값
    agency:str = Field(default="", description="매칭에 쓴 기관 키 (예: 'seoul'). 매칭 안 했으면 빈 값")
    criteria_id:str = Field(default="", description="기관 세부항목 ID (예: 'seoul:6-03'). 매칭 없음 · 안 함이면 빈 값")
    criteria_name:str = Field(default="", description="기관 세부항목 이름 (예: '징계 · 범죄 기록')")
    criteria_prob:Optional[float] = Field(default=None, description="세부항목 1위 확률 (0~1). 매칭 없음이면 None")
    criteria_status:str = Field(default="", description="matched · none(해당 없음 · 문턱 미만) · skipped(그 호에 세부항목 없음) · error · ''(안 함)")
    criteria_default_grade:str = Field(default="", description="세부항목에 기관이 정한 기본 등급 C/S/O (없으면 빈 값, 다르면 검토 사유 agency_criteria_mismatch)")
    # [bong][2026-12-18] MD-022 고객 이미지 유형 few-shot 예시 유사도 (사진 판정만, settings.yaml FEWSHOT) — 기능 끔 · 사진 아님이면 빈 dict
    fewshot:dict = Field(default_factory=dict, description="이미지 유형 예시 근거 {type, default_grade, sim, neg_sim, applied, raised, model, ms} — applied=true 면 VLM 규칙 끝에 힌트를 넣음, raised=true 면 FEWSHOT.RAISE_GRADE 로 최종 등급을 올림")
    # [bong][2026-12-28] MD-038 근거 가림 (EVIDENCE_REDACT 가 꺼져 있으면 두 칸 모두 없음)
    redacted:Optional[list] = Field(default=None, description="가린 값 목록 [{type(rrn|foreigner_rn|card|phone|account|email|person|custom_term|cut_value), count, where, hash(같은 값인지 견주는 12자), source?}]. 원래 값은 없음")
    redaction:Optional[dict] = Field(default=None, description="{applied, reason(grade|channel|error), policy(설정 지문)}. applied=false 면 가리지 않은 까닭이 reason")

    # [bong][2026-12-28] MD-038 : 꺼져 있으면 칸을 뺌 (FR-001 — 지금 응답과 같게)
    @model_serializer(mode="wrap")
    def _drop_empty_redaction(self, handler):
        dumped = handler(self)
        for key in ("redacted", "redaction"):
            if dumped.get(key) is None:
                dumped.pop(key, None)
        return dumped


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
    # [bong][2026-12-17] MD-017 : 음성 결과만 — 길이 · 들은 길이 · 언어 · 말하는 비율 · 구간 수 · 결정 구간 (FR-009). 전사 원문은 넣지 않음
    audio:Optional[dict] = Field(default=None, description="음성 정보 {format, codec, sample_rate, duration_sec, transcribed_sec, truncated, language, speech_ratio, segment_count, repeat_dropped, chunk_count, deciding_chunk{start, end, range, code, confidence}, chunks[{start, end, code, probs}], no_speech, routed_from, stt_sec}")
    # [bong][2026-12-17] 동영상 결과만 — 판정 방식(vlm_direct | scene_text) · 대사 구간 (대사 글은 넣지 않음)
    video:Optional[dict] = Field(default=None, description="동영상 판정 정보 {judge_mode, scene_count, has_transcript, transcript_chars, chunk_count, deciding_chunk{start, end, range, code, confidence}, chunks[{start, end, code, label, probs, confidence}]}")
    # [bong][2026-12-29] MD-041 : 문서에 적힌 등급 표시 (DOC_MARKING 이 꺼져 있거나 표시가 없으면 칸 자체가 없음)
    text_markings:Optional[dict] = Field(default=None, description="{marking_grade, review_grade, found:[{word, grade, item_no, where, block_index, review, snippet}], negated:[…], scanned{blocks, chars, mode}}")

    # 꺼져 있을 때 응답이 예전과 같도록 빈 칸은 뺀다
    @model_serializer(mode="wrap")
    def _drop_empty_markings(self, handler):
        dumped = handler(self)
        if dumped.get("text_markings") is None:
            dumped.pop("text_markings", None)
        return dumped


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
    # [bong][2026-12-21] MD-023 문서유형 판별 (DOC_TYPE.ENABLED 일 때만, 꺼지면 null — 등급 · 확률은 바꾸지 않음)
    doc_type:Optional[dict] = Field(default=None, description="{taxonomy, id, name, group_id, group, path_text, prob, second:[{id, name, prob}], status(ok|unassigned|skipped|error), source(vlm|cad_fixed), reliability(reference|production), grade_hint, hint_conflict, rationale, vlm_calls, elapsed_sec, error}")
    # [bong][2026-12-16] MD-005 업무 기본등급 상속 (final_grade = max(업무 기본등급, 내용 판정), code · probs 는 내용 판정 그대로)
    grade_source:Optional[str] = Field(default=None, description="최종 등급의 출처 : content | business | business_inferred | manual | detector([bong][2026-12-18] MD-021 탐지기 기본 등급 상향) | fewshot([bong][2026-12-18] MD-022 이미지 유형 예시 기본 등급 상향) | fingerprint([bong][2026-12-22] MD-027 원본 지문 일치 상향) | cluster([bong][2026-12-22] MD-013 군집 전파 상향) | secret([bong][2026-12-29] MD-044 비밀값 상향)")
    business_default:Optional[str] = Field(default=None, description="찾은 업무 기본등급 'C'·'S'·'O' (없으면 null)")
    business_key:Optional[dict] = Field(default=None, description="어느 키로 찾았는지 {kind: code|dc_id|folder|inferred, value, matched, name, inherited?, prob?}")
    business_inferred_candidate:Optional[dict] = Field(default=None, description="확률이 문턱 아래라 상속하지 않은 AI 추정 업무 {dc_id, prob, grade}")
    # [bong][2026-12-21] MD-024 보존기간 · 처리 권고 (RETENTION.ENABLED 일 때만, 꺼져 있으면 둘 다 null — 등급 · 확률과 무관)
    retention:Optional[dict] = Field(default=None, description="보존기간 · 처리 권고 {period, disposition(이관|폐기|재검토, 권고만), source: code|dc_id|folder, matched, name, inherited} — 업무 코드 · dc_id · 폴더가 주어졌을 때만 (AI 추정 업무는 안 씀)")
    retention_note:Optional[str] = Field(default=None, description="retention 이 null 인 이유 ('업무 정보가 없어 보존기간을 정하지 않음' · '보존 규칙 없음' …)")
    # [bong][2026-12-22] MD-026 긴 문서 구간 판정 (DOC_CHUNK.ENABLED 일 때 문서만 — 꺼져 있으면 null 이 아니라 칸 자체가 없음, FR-010)
    document:Optional[dict] = Field(default=None, description="구간 판정 {chunk_count(판정한 수), chunk_total(나눈 수), chunk_chars, deciding_chunk{index, start, end, page_from, page_to, code, label, confidence, excerpt?}, chunks[{index, start, end, page_from, page_to, code, probs}], stopped_early, truncated_chunks, truncated_pages, truncated} — 쪽은 1부터, 쪽을 모르는 글(txt · hwp · docx 등)이면 null. 구간 글은 넣지 않음")
    # [bong][2026-12-22] MD-027 등록한 기밀 원본과의 겹침 (FINGERPRINT.ENABLED 이고 문턱 이상일 때만, 아니면 null — code · probs 는 바꾸지 않음)
    fingerprint:Optional[dict] = Field(default=None, description="일치한 원본 지문 {id, name, grade, containment(새 문서 글 중 원본에 있는 비율), jaccard, others:[그 밖에 일치한 id], path_in_container(압축 · 메일 하위 항목이면)}")
    # [bong][2026-12-24] MD-034 이미 공표한 원문과의 겹침 · O 제안 (겹침이 없거나 꺼져 있으면 칸 자체가 없음 — 등급 · 확률은 바꾸지 않음)
    # [bong][2026-12-28] MD-039 파일에 이미 붙은 라벨 (EXISTING_LABEL 이 꺼져 있으면 칸 자체가 없음, 켜져 있고 라벨이 없으면 [])
    existing_labels:Optional[list] = Field(default=None, description="[{source(msip|moai|moai_tag), grade(C|S|O|null), relation(higher|lower|same|unmapped|untrusted — 최종 등급과 견줌), msip: label_id · name · method · set_at / moai: policy_version · decided_at · signature(valid|invalid|unknown_key)}]. 등급은 바꾸지 않음")
    # [bong][2026-12-29] MD-044 비밀값 탐지 (SECRET_DETECT 가 꺼져 있으면 칸이 없음, 켜져 있고 없으면 [])
    secrets:Optional[list] = Field(default=None, description="[{type, label_ko, count(고유 값 수), grade, first_offset(글 위치), page}]. 값 자체는 어디에도 남기지 않음")
    secrets_note:Optional[str] = Field(default=None, description="truncated(상한까지만 훑음) | error(탐지 오류, 분류 결과는 그대로)")
    # [bong][2026-12-29] MD-043 저장소 망 등급 점검 (꺼져 있거나 허용 등급을 적지 않은 저장소면 칸이 없음)
    zone_check:Optional[dict] = Field(default=None, description="{max_grade(허용 최고 등급), grade(점검 등급 — 검토 중이면 잠정 등급까지), violated, rule}. 등급은 바꾸지 않음")
    existing_labels_note:Optional[str] = Field(default=None, description="라벨을 읽지 못한 이유 (not_office|url_input|protected|too_large|bad_xml|read_error)")
    public_match:Optional[dict] = Field(default=None, description="겹친 공표 원문 {id, name, published_ref, published_on, containment(새 문서 글 중 공표 원문에 있는 비율), rest_chars(겹치지 않은 글자 수 어림 — 띄어쓰기 · 문장부호 뺌, 0 이어도 똑같다는 뜻은 아님), others:[그 밖에 겹친 id], suggested_grade('O' 또는 제안하지 않으면 null), note(제안하지 않은 까닭)}")
    # [bong][2026-12-24] MD-028 정책 프로파일의 등급 이름 (공공 기준이면 칸 자체가 없음)
    display:Optional[dict] = Field(default=None, description="{profile, name, label(판정 등급 이름, 예: 대외비), labels{C, S, O}, notice}. 사람이 바꾼 등급은 final_grade 를 labels 로 읽음")
    #==============================================================
    # [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류 (컨테이너 결과만, 그 밖에는 모두 null)
    #   => code 는 하위 최고 등급, probs 는 하위 확률의 noisy-OR 를 세 등급(합 1)으로 바꾼 값, confidence 는 결정 항목의 값
    #==============================================================
    children:Optional[list] = Field(default=None, description="하위 항목 결과 [{name, path_in_container, depth, kind, source_type, sha256, size, status(success|error|skipped|encrypted|expanded), code, label, confidence, probs, policy_item, estimated_item, primary_reason, review_status, review_reason, provisional_grade, dedup_of, skipped, error, note}]")
    partial:Optional[bool] = Field(default=None, description="true 면 깊이 · 개수 · 총량 · 압축비 상한이나 안전 검사로 일부 항목을 보지 못함 (→ container_partial 검토)")
    probs_combined:Optional[dict] = Field(default=None, description="하위 확률 noisy-OR {C: P(하나라도 C), S: P(하나라도 S 이상)}")
    container:Optional[dict] = Field(default=None, description="컨테이너 정보 {container_type, deciding_child, items_listed, classified_count, dedup_count, skipped_count, skipped_reasons, encrypted_count, error_count, partial, warnings, notes, review_children, max_depth_seen, total_bytes, encrypted_as}")

    #------------------------------------------------------------------
    # [bong][2026-12-22] MD-026 : document 가 없으면(기능 꺼짐 · 문서 아님) 응답에서 칸 자체를 뺀다 (FR-010 — 지금 응답과 같은 칸 구성)
    # => mode="wrap" = pydantic 이 만든 dict(handler 결과)를 받아 마지막에 손보는 방식. 다른 칸은 그대로 둔다.
    # => 반환 타입을 적지 않는 이유 : 적으면 /docs 의 응답 스키마가 '아무 dict' 로 바뀜
    #------------------------------------------------------------------
    @model_serializer(mode="wrap")
    def _drop_empty_document(self, handler):
        dumped = handler(self)
        if dumped.get("document") is None:
            dumped.pop("document", None)
        if dumped.get("public_match") is None:   # [bong][2026-12-24] MD-034 : 없으면 칸을 뺌 (SC-004 — 끄면 예전 응답과 같게)
            dumped.pop("public_match", None)
        if dumped.get("display") is None:   # [bong][2026-12-24] MD-028 : 공공 기준이면 칸을 뺌
            dumped.pop("display", None)
        for key in ("existing_labels", "existing_labels_note",    # [bong][2026-12-28] MD-039 : 꺼져 있으면 칸을 뺌 (FR-010)
                    "secrets", "secrets_note",                    # [bong][2026-12-29] MD-044
                    "zone_check"):                                # [bong][2026-12-29] MD-043
            if dumped.get(key) is None:
                dumped.pop(key, None)
        return dumped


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
    # [bong][2026-12-17] MD-015 : 요청 options 의 태그를 그대로 돌려줌 (태그 없이 보낸 요청은 null)
    system_id:Optional[str] = Field(default=None, description="정보시스템 식별자 (요청 options.system_id)")
    repository:Optional[str] = Field(default=None, description="저장소 이름 (요청 options.repository)")


#------------------------------------------------------------------
# 헬스체크 응답 스키마
#----------------------------------------------------------------------
class HealthResponse(BaseModel):
    """GET /health 응답"""
    status:str = Field(default="ok", description="서버 상태")
    version:str = Field(default="0.1.0", description="버전")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    warnings:Optional[list] = Field(default=None, description="고쳐야 할 설정 (예: 라벨 매핑 0건). 없으면 칸이 없음")   # [bong][2026-12-28] MD-039

    # [bong][2026-12-28] MD-039 : 알릴 것이 없으면 칸을 빼 예전 응답과 같게
    @model_serializer(mode="wrap")
    def _drop_empty_warnings(self, handler):
        dumped = handler(self)
        if not dumped.get("warnings"):
            dumped.pop("warnings", None)
        return dumped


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
    # [bong][2026-12-18] MD-019 텍스트 LLM 추론 백엔드 ('mlx' | 'vllm'), 그 외 역할은 ""
    backend:str = Field(default="", description="추론 백엔드 (LLM 만: mlx/vllm)")


class ModelsResponse(BaseModel):
    """GET /models 응답"""
    models:list = Field(default_factory=list, description="모델 목록")
    # [bong][2026-12-16] MD-008 : DWG 변환기 상태 {backend, fallback, tool_path, available, gpl, error}
    cad_dwg_converter:Optional[dict] = Field(default=None, description="CAD DWG 변환기 상태")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


#----------------------------------------------------------------------
# [bong][2026-12-21] MD-025 GET /models/card 응답 (JSON) — 만드는 곳은 src/server/model_card.py build_card()
#   => 필수 절 : models · policy_version · engine_version · evaluations · training_data · data_handling · generated_at
#----------------------------------------------------------------------
class ModelCardResponse(BaseModel):
    """GET /models/card 응답"""
    card_format:int = Field(description="카드 형식 판")
    title:str = Field(default="", description="카드 제목 (model_card.yaml CARD_TITLE)")
    notice:str = Field(default="", description="자동 생성 안내")
    generated_at:str = Field(description="생성 시각 (서버 지역 시간대 ISO)")
    server_name:str = Field(default="", description="서버 이름 (MODEL_CARD.SERVER_NAME, 비면 컴퓨터 이름)")
    engine_version:str = Field(description="판정 엔진 판 'moai_decide <판>'")
    policy_version:Optional[str] = Field(default=None, description="정책 묶음 지문 (GET /policy/version 과 같음)")
    policy_loaded_at:Optional[str] = Field(default=None, description="정책 지문 계산 시각")
    policy_components:list = Field(default_factory=list, description="정책 구성 요소 [{name, sha256, loaded_at}]")
    models_fingerprint:dict = Field(default_factory=dict, description="모델 지문 (GET /policy/version 의 models 와 같음)")
    models:list = Field(default_factory=list, description="모델 개요 [{role, name, fingerprint, backend, loaded, status, base_url, evaluation_note}]")
    intended_use:str = Field(default="", description="용도")
    training_data:list = Field(default_factory=list, description="학습 데이터 출처 [{model, source, customer_data, note, legal_review}]")
    training_data_legal_review:str = Field(default="", description="'법무 검토 전' | '법무 검토 완료'")
    evaluations:list = Field(default_factory=list, description="평가 수치 [{name, value, kind, kind_label, report_file, quote, verified, warnings}]")
    limitations:list = Field(default_factory=list, description="한계")
    data_handling:dict = Field(default_factory=dict, description="데이터 처리 고지 {statement, statement_auto, outbound, …}")
    history:list = Field(default_factory=list, description="갱신 이력 [{role, value, first_seen, last_seen, result_count, current}]")
    warnings:list = Field(default_factory=list, description="경고 (외부 주소 · 근거 없는 수치 · 낡은 보고서 등)")
    elapsed_ms:int = Field(default=0, description="카드 생성 시간(ms)")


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
    source_type:SourceType = Field(description="입력 유형 (document/image/video/cad/audio)")   # [bong][2026-12-17] MD-017 audio 추가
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
# [bong][2026-12-29] MD-042 구간별 등급 목록 · 부분공개 가림 사본 (본체는 src/server/section_view.py)
#------------------------------------------------------------------
class SectionsResponse(BaseModel):
    """GET /results/{request_id}/sections — 구간 글은 어디에도 넣지 않음"""
    request_id:str
    coverage:str = Field(description="full | partial(끝까지 판정하지 않음)")
    coverage_reason:Optional[str] = Field(default=None, description="stopped_early(C 가 나와 멈춤) | truncated(구간 · 쪽 상한)")
    document_code:Optional[str] = Field(default=None, description="문서 전체의 내용 판정 등급")
    final_grade:Optional[str] = Field(default=None, description="최종 등급 (사람이 정했거나 규칙으로 올린 등급 포함)")
    is_manual_grade:bool = Field(default=False, description="최종 등급을 사람이 정했는지 (구간 등급은 판정 값 그대로)")
    chunk_chars:Optional[int] = None
    sections:List[dict] = Field(description="[{index, start, end, page_from, page_to, code, probs, status(judged|weak|form_skipped|not_judged), raised, item}]")
    ranges:List[dict] = Field(description="이웃한 같은 등급 묶음 [{code(null=판정 안 함), start, end, page_from, page_to, section_count, chunk_indexes}]")
    summary:dict = Field(description="{C, S, O, weak, form_skipped, not_judged} 구간 수")
    baseline:Optional[dict] = Field(default=None, description="앞부분을 한 번에 본 판정 {code, start, end, probs, is_located(그만큼 민감한 구간을 찾았는지)}")
    can_copy:bool = Field(description="사본을 만들 수 있는지 (원본이 남아 있고 해시가 있음)")
    copy_blocked_reason:str = Field(default="", description="만들 수 없는 까닭")
    warnings:List[str] = Field(default_factory=list)


class RedactedCopyRequest(BaseModel):
    """POST /results/{request_id}/redacted-copy"""
    format:str = Field(default="txt", description="1단계는 txt 만")
    rejudge_all:bool = Field(default=False, description="true 면 끝까지 판정하지 않은 문서를 전부 다시 판정한 뒤 만듦 (새 결과로 저장)")
    estimate_items:bool = Field(default=False, description="true 면 가릴 구간마다 호수를 추정해 자리표시에 넣음 (ITEM_ESTIMATE 필요, 느림)")
    actor:str = Field(default="", description="만든 사람 (비면 X-Reviewer 헤더)")


class RedactedCopyResponse(BaseModel):
    request_id:str = Field(description="사본의 바탕이 된 결과 (다시 판정했으면 새 결과)")
    output_path:str
    redacted_sections:int = Field(description="가린 구간 수")
    placeholder_kind:str = Field(description="item(호수) | grade(등급)")
    rejudged_request_id:Optional[str] = None
    warnings:List[str] = Field(default_factory=list)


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
    # [bong][2026-12-30] MD-045 : 미리 본 시뮬레이션 (RECLASSIFY_SIMULATE.REQUIRE_FOR_RECLASSIFY 가 켜져 있으면 필수)
    simulation_id:Optional[str] = Field(default=None, description="이 재분류의 영향을 미리 본 시뮬레이션 ID")


#------------------------------------------------------------------
# [bong][2026-12-30] MD-045 등급 이동 미리보기 (POST /reclassify/simulate)
#------------------------------------------------------------------
class SimulateRequest(BaseModel):
    """후보 기준으로 표본을 다시 판정해 보는 요청 (저장 없음)"""
    model_config = ConfigDict(extra="forbid")   # 모델 주소 같은 모르는 칸은 조용히 무시하지 않고 거절
    candidate_policy:Optional[str] = Field(default=None, max_length=200, description="후보 폴더 안의 정책 파일 이름")
    candidate_model:Optional[str] = Field(default=None, max_length=100, description="CANDIDATE_MODELS 에 등록한 이름")
    criteria:Optional[ReclassifyRequest] = Field(default=None, description="대상 조건 (없으면 최신 성공 결과 전부)")
    sample_size:Optional[int] = Field(default=None, description="표본 수 (없으면 SAMPLE_SIZE)")
    seed:Optional[int] = Field(default=None, ge=0, lt=2 ** 63, description="같은 값이면 같은 표본")
    baseline:Literal["stored", "rerun"] = Field(default="stored", description="stored=저장된 판정과, rerun=지금 기준으로 다시 판정한 것과 견줌")
    requested_by:str = Field(default="", max_length=64, description="만든 사람")


#------------------------------------------------------------------
# [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회 (GET /grades · POST /grades/lookup)
#   => 등급 · policy_version · request_id 는 MD-001 콜백 본문(result.final_grade 또는 result.code · policy_version ·
#      result.request_id)과 같은 의미 · 같은 값 (FR-009)
#------------------------------------------------------------------
class GradeEntry(BaseModel):
    """문서 ID 하나의 지금 유효 등급과 외부 AI 전송 허용 여부"""
    doc_id:str = Field(description="요청한 문서 ID (문서중앙화 지식 ID)")
    status:str = Field(description="found(최신 결과 성공) | not_found(결과 없음) | error(최신 결과가 분류 실패)")
    grade:Optional[str] = Field(default=None, description="지금 유효 등급 C · S · O (사람 확정 우선, 검토 대기면 잠정 등급과 높은 쪽). found 가 아니면 null")
    grade_source:Optional[str] = Field(default=None, description="등급 출처 content | business | business_inferred | manual")
    manual_override:bool = Field(default=False, description="true 면 사람이 확정한 등급")
    review_status:Optional[str] = Field(default=None, description="auto_confirmed | needs_review | reviewed | pending_approval (트리아지 전 결과는 null)")
    confidence:Optional[float] = Field(default=None, description="저장된 AI 판정 최고 확률")
    policy_version:Optional[str] = Field(default=None, description="판정 때의 정책 묶음 지문 'sha256:…' (콜백 policy_version 과 같은 값)")
    classified_at:Optional[str] = Field(default=None, description="최신 결과 저장 시각 (ISO)")
    request_id:Optional[str] = Field(default=None, description="최신 결과의 요청 ID (상세는 GET /results/{request_id})")
    error_code:Optional[str] = Field(default=None, description="status=error 일 때 분류 실패 코드")
    last_success_grade:Optional[str] = Field(default=None, description="status=error 일 때 직전 성공 결과의 등급 (참고용 — 허용 판단에 쓰지 않음)")
    last_success_request_id:Optional[str] = Field(default=None, description="status=error 일 때 직전 성공 결과의 요청 ID")
    ai_allowed:bool = Field(description="true 면 외부 AI 로 보내도 됨 (모르면 false)")
    ai_reason:str = Field(description="grade_o | grade_not_o | review_pending | not_classified | classify_failed")


class GradesResponse(BaseModel):
    """등급 조회 응답 (요청 순서 그대로, 중복 ID 는 한 번만)"""
    count:int = Field(description="items 개수 (중복 · 빈 값을 뺀 문서 ID 수)")
    max_ids:int = Field(description="한 요청의 최대 문서 ID 수 (GRADES_API.MAX_IDS)")
    items:list[GradeEntry] = Field(default_factory=list)


class GradesLookupRequest(BaseModel):
    """POST /grades/lookup 요청 본문 (URL 길이 한계 때문에 많은 ID 는 본문으로)"""
    doc_ids:list[str] = Field(description="조회할 문서 ID 목록 ['DOC-1', 'DOC-2']")


#------------------------------------------------------------------
# [bong][2026-12-17] MD-014 짧은 텍스트 실시간 등급 판정 (POST /classify/text · GET /classify/text/stats)
#   => 파일 경로 없이 텍스트 본문을 받는다. ClassifyRequest 의 path 필수 계약을 깨지 않으려고 따로 둔다 (plan R1).
#   => 결과 저장 때 source_type 은 'text' 문자열 (SourceType 열거형에는 넣지 않음 — /classify 가 'text' 를 받게 되므로)
#------------------------------------------------------------------
class TextContext(str, Enum):
    """텍스트 출처 맥락 (지금은 로그 · 지표용, 판정에는 쓰지 않음)"""
    PROMPT = "prompt"   # 생성형 AI 프롬프트
    PASTE = "paste"     # 복사 · 붙여넣기 내용
    EMAIL = "email"     # 메일 본문
    OTHER = "other"     # 기타
    OFFICE = "office"   # [bong][2026-12-30] MD-046 Word 작업창 애드인


# [bong][2026-12-30] MD-046 Word 작업창 애드인 (/addin/*)
class AddinClassifyRequest(BaseModel):
    """작업창이 보내는 본문 앞부분"""
    text:str = Field(description="본문 앞 ADDIN.MAX_SEND_CHARS 자")
    sent_chars:int = Field(default=0, ge=0, description="보낸 글자 수 (작업창이 셈)")
    body_chars:int = Field(default=0, ge=0, description="본문 전체 글자 수 (작업창이 셈)")
    doc_name:str = Field(default="", max_length=1000, description="문서 이름. 해시로만 남김")


class AddinConfirmRequest(BaseModel):
    """작성자가 고른 등급"""
    recommendation_id:str = Field(max_length=64, description="POST /addin/classify 가 준 권고 번호")
    confirmed_grade:str = Field(max_length=8, description="C | S | O")
    reason:str = Field(default="", max_length=1000, description="사유 (권고보다 낮으면 필수, 200자 이하)")
    author:str = Field(default="", max_length=1000, description="작성자 이름 (64자 이하)")


# [bong][2026-12-30] MD-048 PC 자동 등록
class AddinEnrollRequest(BaseModel):
    """처음 열린 작업창 · 설치 프로그램이 보내는 등록 요청"""
    code:str = Field(min_length=1, max_length=200, description="배포 파일에 든 등록 코드")
    user_name:str = Field(default="", max_length=200, description="작성자가 전에 적은 이름 (없으면 빈 글)")
    pc_name:str = Field(default="", max_length=200, description="컴퓨터 이름 (설치 프로그램만 앎)")


class AddinRevokeRequest(BaseModel):
    """PC 막기"""
    close_code:bool = Field(default=False, description="true 면 그 PC 가 쓴 등록 코드도 끝냄")


class AddinWrittenRequest(BaseModel):
    """문서 속성에 썼는지"""
    written:bool


class AddinVerifyRequest(BaseModel):
    """문서에서 읽은 Moai* 속성"""
    properties:dict[str, str] = Field(max_length=100, description="{속성 이름: 값}")


# [bong][2026-12-23] MD-029 에이전트 등급 가드 (요청 agent 칸 · 응답 guard 칸)
class AgentContext(BaseModel):
    """어느 에이전트가 어떤 도구를 부르기 직전에 묻는지 (값 검사는 security.validate_agent_context)"""
    name:Optional[str] = Field(default=None, description="에이전트 이름 (영문 · 숫자 · _-.:/ 64자 이하, 없으면 unknown)")
    tool_name:Optional[str] = Field(default=None, description="부르려는 도구 이름 (규칙 같음)")
    direction:Optional[str] = Field(default=None, description="prompt | tool_input | tool_output | save | other")


class GuardDecision(BaseModel):
    """가드 판단 (1단계는 observe — 막지 않고 표시만)"""
    mode:str = Field(description="observe")
    would_block:bool = Field(description="true 면 막는 모드였을 때 막혔을 호출 (AGENT_GUARD.BLOCK_GRADES)")
    decision:str = Field(description="allow | deny_unverified (판정 못 했고 FAIL_MODE=closed)")
    status:str = Field(description="ok | busy | unavailable | error (ok 가 아니면 등급을 확인하지 못함)")


class TextClassifyRequest(BaseModel):
    """POST /classify/text 요청 본문"""
    text:str = Field(description="판정할 텍스트 (정규화 후 TEXT_API.MIN_CHARS 이상, 원문 TEXT_API.MAX_INPUT_CHARS 이하)")
    context:TextContext = Field(default=TextContext.OTHER, description="출처 맥락 prompt | paste | email | other")
    include_spans:bool = Field(default=True, description="true 면 근거 키워드의 원문 위치(spans)를 돌려줌 (TEXT_API.INCLUDE_SPANS 가 false 면 무시)")
    client_ref:Optional[str] = Field(default=None, max_length=128, description="호출 측 추적 ID (로그에 남김, 최대 128자)")
    agent:Optional[AgentContext] = Field(default=None, description="[MD-029] 있으면 응답에 guard 를 붙이고 원문 없이 가드 기록을 남김 (AGENT_GUARD.ENABLED)")


class KeywordSpan(BaseModel):
    """근거 키워드 하나의 원문 위치 (코드 포인트 인덱스, text[start:end] == keyword)"""
    keyword:str = Field(description="키워드 문자열")
    start:int = Field(description="원문 기준 시작 위치 (0부터)")
    end:int = Field(description="원문 기준 끝 위치 (이 위치 앞까지)")
    in_judged_part:bool = Field(description="false 면 판정 상한을 넘어 LLM 이 보지 않은 뒤쪽 부분")


class TextClassifyResult(BaseModel):
    """텍스트 판정 결과"""
    label:str = Field(description="critical / secure / open")
    code:str = Field(description="C / S / O")
    confidence:float = Field(description="판정 등급의 확률 (0~1)")
    probs:dict = Field(description="세 등급 확률 {critical, secure, open} (합 1)")
    primary_reason:str = Field(description="주 근거 한 줄 요약")
    detail:str = Field(default="", description="상세 근거 (잘렸으면 '앞 N자만 보고 판정함' 포함)")
    policy_item:str = Field(default="O", description="조문 호수 범위 (1~4 · 5~8 · O)")
    keywords:list = Field(default_factory=list, description="판정한 부분에서 찾은 근거 키워드 (중복 없음, 최대 10개)")
    spans:list[KeywordSpan] = Field(default_factory=list, description="키워드 위치 목록 (원문 전체 기준, 같은 키워드가 여러 번이면 모두)")
    truncated:bool = Field(default=False, description="true 면 판정 상한을 넘어 앞부분만 판정함")
    judged_chars:int = Field(default=0, description="LLM 에 실제로 넣은 글자 수 (정규화 글 기준)")
    text_length:int = Field(default=0, description="요청 원문 글자 수")
    review_status:Optional[str] = Field(default=None, description="트리아지 신호 auto_confirmed | needs_review (검토 목록에는 올리지 않음, 꺼져 있으면 null)")
    review_reason:Optional[str] = Field(default=None, description="검토가 필요한 이유 (underclass_risk_c 등)")
    # [bong][2026-12-24] MD-028 정책 프로파일의 등급 이름 (공공 기준이면 칸 자체가 없음)
    display:Optional[dict] = Field(default=None, description="{profile, name, label(판정 등급 이름, 예: 대외비), labels{C, S, O}, notice}. 사람이 바꾼 등급은 final_grade 를 labels 로 읽음")

    # [bong][2026-12-29] MD-044 비밀값 탐지 (SECRET_DETECT 가 꺼져 있으면 칸이 없음, 켜져 있고 없으면 [])
    secrets:Optional[list] = Field(default=None, description="[{type, label_ko, count(고유 값 수), grade, first_offset(글 위치), page}]. 값 자체는 어디에도 남기지 않음")
    secrets_note:Optional[str] = Field(default=None, description="truncated(상한까지만 훑음) | error(탐지 오류, 분류 결과는 그대로)")
    final_grade:Optional[str] = Field(default=None, description="비밀값을 반영한 최종 등급 (SECRET_DETECT 가 켜져 있을 때만 있는 칸. code 는 내용 판정 그대로)")
    grade_source:Optional[str] = Field(default=None, description="content | secret (SECRET_DETECT 가 켜져 있을 때만)")

    # [bong][2026-12-24] MD-028 : 공공 기준이면 display 칸을 뺌 (지금 응답과 같게)
    @model_serializer(mode="wrap")
    def _drop_empty_display(self, handler):
        dumped = handler(self)
        for key in ("secrets", "secrets_note", "final_grade", "grade_source"):   # [bong][2026-12-29] MD-044 : 꺼져 있으면 칸을 뺌
            if dumped.get(key) is None:
                dumped.pop(key, None)
        if dumped.get("display") is None:
            dumped.pop("display", None)
        return dumped


class TextClassifyResponse(BaseModel):
    """POST /classify/text 응답 본문 (오류도 같은 형식)"""
    request_id:str = Field(default_factory=lambda: str(uuid4()), description="요청 식별자 (UUID v4)")
    status:Status = Field(description="success / error")
    result:Optional[TextClassifyResult] = Field(default=None, description="판정 결과 (오류면 null)")
    error:Optional[ErrorInfo] = Field(default=None, description="오류 정보 TEXT_EMPTY · TEXT_INVALID · TEXT_TOO_LONG · BUSY · MODEL_ERROR · MODEL_TIMEOUT")
    cached:bool = Field(default=False, description="true 면 캐시 적중 (모델을 부르지 않음)")
    policy_version:Optional[str] = Field(default=None, description="판정에 쓴 정책 묶음 지문 'sha256:…'")
    model_ms:int = Field(default=0, description="LLM 판정 시간 (밀리초, 캐시 적중이면 0)")
    elapsed_ms:int = Field(default=0, description="서버 처리 시간 (밀리초)")
    timestamp:str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(), description="ISO 8601 처리 완료 시각")
    guard:Optional[GuardDecision] = Field(default=None, description="[MD-029] 가드 판단 (요청에 agent 칸이 없으면 이 칸 자체가 없음)")


# [bong][2026-12-23] MD-029 가드 기록 조회 (GET /agent-guard/events · /agent-guard/stats)
class AgentGuardEvent(BaseModel):
    """가드 기록 한 줄 (원문 없음)"""
    event_id:str
    created_at:str = Field(description="기록 시각 (UTC, ISO 8601)")
    agent:str
    tool_name:str
    direction:str
    mode:str
    code:Optional[str] = Field(default=None, description="C / S / O (판정 못 했으면 null)")
    confidence:Optional[float] = None
    would_block:bool
    secrets:Optional[list] = Field(default=None, description="[bong][2026-12-29] MD-044 찾은 비밀값 유형 · 건수 [{type, count}] (값 없음, 없으면 null)")
    decision:str
    status:str
    error_code:Optional[str] = Field(default=None, description="판정 못 한 이유 BUSY · MODEL_TIMEOUT 등")
    text_sha12:Optional[str] = Field(default=None, description="정규화 글 sha256 앞 12자")
    text_len:int = Field(description="원문 글자 수")
    cached:bool
    policy_version:Optional[str] = None
    request_id:Optional[str] = None
    client_ref:Optional[str] = None
    elapsed_ms:Optional[int] = None


class AgentGuardEventsResponse(BaseModel):
    """GET /agent-guard/events 응답 (최근 순)"""
    count:int
    items:list[AgentGuardEvent] = Field(default_factory=list)


class AgentGuardStatsResponse(BaseModel):
    """GET /agent-guard/stats 응답"""
    total:int
    by_agent_tool:dict = Field(description="{에이전트: {도구: 건수}}")
    by_code:dict = Field(description="{C, S, O} 건수")
    would_block:int = Field(description="막는 모드였으면 막혔을 건수")
    busy:int
    errors_by_code:dict = Field(description="판정 못 한 이유별 건수 (BUSY 포함)")


class TextApiStats(BaseModel):
    """GET /classify/text/stats 응답 (서버 시작 뒤 누적, 지연은 최근 METRICS_WINDOW 건)"""
    requests:int = Field(description="받은 요청 수 (입력 오류 · 거절 포함)")
    successes:int = Field(description="성공 응답 수")
    cache_hits:int = Field(description="캐시 적중 수")
    cache_hit_rate:float = Field(description="캐시 적중 / 성공")
    busy_rejects:int = Field(description="BUSY 거절 수")
    errors_by_code:dict = Field(default_factory=dict, description="오류 코드별 건수")
    p50_ms:Optional[float] = Field(default=None, description="성공 응답 지연 p50 (밀리초)")
    p95_ms:Optional[float] = Field(default=None, description="성공 응답 지연 p95")
    miss_p50_ms:Optional[float] = Field(default=None, description="캐시 미적중 p50")
    miss_p95_ms:Optional[float] = Field(default=None, description="캐시 미적중 p95")
    hit_p50_ms:Optional[float] = Field(default=None, description="캐시 적중 p50")
    hit_p95_ms:Optional[float] = Field(default=None, description="캐시 적중 p95")
    samples:int = Field(default=0, description="지연 표본 수")
    since:str = Field(description="지표를 모으기 시작한 시각")
    cache_entries:int = Field(default=0, description="지금 캐시 항목 수")
    max_concurrency:int = Field(description="동시 처리 한도 (TEXT_API.MAX_CONCURRENCY)")
    in_flight:int = Field(default=0, description="지금 LLM 판정 중인 요청 수")


#------------------------------------------------------------------
# [bong][2026-12-17] MD-015 정보시스템 단위 등급 집계 (GET /reports/n2sf, US2)
#   => 집계 단위 = 문서 단위 최신 결과 (doc_id, 없으면 입력 경로 — MD-006 과 같은 기준)
#   => 현재 등급 = final_grade → 없으면 code, 검토 · 승인 대기면 잠정 등급과 비교해 높은 쪽 (MD-007 effective_grade 와 같음)
#   => candidate_grade 는 '시스템 등급 후보' — 확정은 보안 담당자 (FR-005)
#------------------------------------------------------------------
class N2sfSystemSummary(BaseModel):
    """시스템 하나의 요약 (system_id 없이 부른 목록의 한 줄)"""
    system_id:str = Field(description="정보시스템 식별자 (태그 없는 결과는 '(미지정)')")
    total:int = Field(description="문서 수 (문서 단위 최신 결과, 실패 포함)")
    by_grade:dict = Field(description="현재 등급별 문서 수 {C, S, O} (실패 · 미확정 제외 정책이면 그것도 뺌)")
    candidate_grade:Optional[str] = Field(default=None, description="시스템 등급 후보 = 가장 높은 현재 등급 (문서 없으면 null)")
    pending:int = Field(description="미확정 (검토 대기 · 승인 대기) 문서 수")
    failed:int = Field(description="분류 실패 문서 수 (등급 분포에서 뺌)")


class N2sfSummaryResponse(BaseModel):
    """GET /reports/n2sf (system_id 없음) — 시스템별 요약 목록"""
    generated_at:str = Field(description="만든 시각 (ISO 8601)")
    period:dict = Field(description="기간 {since, until} (없으면 null)")
    pending_policy:str = Field(description="미확정 처리 방식 provisional | exclude")
    candidate_note:str = Field(description="후보 등급 안내 문구 (사람 확정 필요)")
    total:int = Field(description="모든 시스템의 문서 수 합")
    unassigned:int = Field(description="태그 없는 문서 수 ('(미지정)' 묶음)")
    systems:list[N2sfSystemSummary] = Field(description="시스템별 요약 (system_id 순, '(미지정)' 은 맨 끝)")


class N2sfAggregate(BaseModel):
    """시스템 하나의 등급 집계 (GET /reports/n2sf?system_id=…)"""
    total:int = Field(description="문서 수 (문서 단위 최신 결과, 실패 포함)")
    graded:int = Field(description="등급 분포에 든 문서 수")
    by_grade:dict = Field(description="현재 등급별 문서 수 {C, S, O}")
    ratio:dict = Field(description="등급별 비율 {C, S, O} (graded 기준, 소수 넷째 자리)")
    candidate_grade:Optional[str] = Field(default=None, description="시스템 등급 후보 (가장 높은 현재 등급, 없으면 null)")
    pending:int = Field(description="미확정 문서 수 (검토 대기 · 승인 대기)")
    pending_by_grade:dict = Field(description="미확정 문서의 현재(잠정) 등급별 수 {C, S, O}")
    failed:int = Field(description="분류 실패 문서 수")
    key_weak:int = Field(description="doc_id 없이 경로로 묶은 문서 수 ('키 약함')")
    by_review_status:dict = Field(description="검토 상태별 수 {auto_confirmed, needs_review, reviewed, pending_approval, untriaged}")
    repositories:dict = Field(description="저장소별 문서 수 (태그 없으면 '(미지정)')")


class N2sfReportResponse(BaseModel):
    """GET /reports/n2sf?system_id=… — 시스템 하나의 집계 · 제출용 리포트 (US2 집계 + [bong][2026-12-17] US3 표본 · 이력 · 취급 등급)"""
    system_id:str = Field(description="정보시스템 식별자")
    repository:Optional[str] = Field(default=None, description="저장소로 좁혔으면 그 이름")
    generated_at:str = Field(description="만든 시각 (ISO 8601)")
    period:dict = Field(description="기간 {since, until}")
    pending_policy:str = Field(description="미확정 처리 방식 provisional | exclude")
    candidate_note:str = Field(description="후보 등급 안내 문구 (사람 확정 필요, 미확정 건수)")
    summary:N2sfAggregate = Field(description="등급 집계")
    policy:dict = Field(description="적용된 정책 · 모델 {versions: {정책 묶음 지문: 문서 수}, models: {'llm=…': 문서 수}} (기록 없는 옛 결과는 '(없음)')")
    # [bong][2026-12-17] MD-015 US3 제출용 리포트 절
    org_name:str = Field(default="", description="기관 이름 (REPORT_N2SF.ORG_NAME)")
    handling_grade:str = Field(default="O", description="이 리포트의 취급 등급 — 경로 · 근거가 그대로 실린 문서 중 가장 높은 등급 (자동 표시, 최종은 보안 담당자)")
    handling_note:str = Field(default="", description="취급 등급 안내 문구")
    mask_c_samples:bool = Field(default=False, description="C 표본 · C 이력의 경로 · 근거를 가렸는지 (REPORT_N2SF.MASK_C_SAMPLES)")
    sample_limit:int = Field(default=0, description="등급별 근거 표본 최대 수")
    samples:dict = Field(default_factory=dict, description="등급별 근거 표본 {C: [...], S: [...]} — 그 등급 확률 높은 순, 같으면 최근 순. "
                                                           "항목 {doc_key, key_weak, request_id, input_path, repository, grade, judged_grade(AI 판정), probability, confidence, "
                                                           "review_status, primary_reason, keywords, estimated_item, policy_version, created_at, masked}")
    lowering:list = Field(default_factory=list, description="하향 · 변경 이력 (최근 순) [{doc_key, key_weak, input_path, from_grade, to_grade, cause, "
                                                            "cause_label, reason, actor, created_at, request_id, changed_components, changed_models, sources, masked}]")
    lowering_truncated:bool = Field(default=False, description="이력이 REPORT_N2SF.MAX_HISTORY 를 넘어 잘렸는지")
    # [bong][2026-12-29] MD-043 : 망 등급 위반 절 (ZONE_CHECK 가 꺼져 있거나 이 시스템에 허용 등급이 없으면 칸이 없음)
    zone_violations:Optional[dict] = Field(default=None, description="{count, by_grade, systems, files(최대 20건)}")

    @model_serializer(mode="wrap")
    def _drop_empty_zone(self, handler):
        dumped = handler(self)
        if dumped.get("zone_violations") is None:
            dumped.pop("zone_violations", None)
        return dumped


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : GET /reports/zone-violations 응답
#------------------------------------------------------------------
class ZoneViolationReportResponse(BaseModel):
    """저장소 망 등급 상한 위반 목록 (저장된 최신 결과를 지금 설정으로 점검)"""
    enabled:bool = Field(description="ZONE_CHECK.ENABLED")
    systems:list = Field(description="점검한 저장소 [{system_id, repository, max_grade, count, by_grade, failed_unchecked(판정 실패라 점검 못 한 수)}]")
    files:list = Field(description="위반 문서 [{request_id, doc_id, path, system_id, repository, max_grade, grade, review_status, judged_at, checked_by(save|report)}]")
    total:int = Field(description="위반 문서 전체 수")


#######################################################################################################
# [bong][2026-12-17] MD-015 US4 : 기존 결과에 태그 일괄 지정 (POST /reports/tags · 되돌리기 · 기록)
#######################################################################################################
class TagAssignRequest(BaseModel):
    """POST /reports/tags — 이미 저장된 결과에 정보시스템 · 저장소 태그를 일괄로 붙인다 (등급 · 검토 상태는 안 바꿈)"""
    path_prefix:Optional[str] = Field(default=None, min_length=1, max_length=1000,
                                      description="이 글자로 시작하는 입력 경로의 결과 (doc_ids 와 둘 중 하나). 예 '/mnt/nas1/hr/'")
    doc_ids:Optional[list[str]] = Field(default=None, min_length=1, max_length=10000,
                                        description="이 doc_id 들의 결과 (path_prefix 와 둘 중 하나, 최대 10000개)")
    system_id:str = Field(min_length=1, max_length=TAG_MAX_LENGTH, pattern=TAG_PATTERN, description="붙일 정보시스템 식별자")
    repository:Optional[str] = Field(default=None, min_length=1, max_length=TAG_MAX_LENGTH, pattern=TAG_PATTERN,
                                     description="붙일 저장소 이름 (없으면 저장소 칸은 그대로 둠)")
    overwrite:bool = Field(default=False, description="이미 다른 태그가 붙은 결과도 바꿀지 (기본은 건너뜀)")
    dry_run:bool = Field(default=True, description="true(기본)면 건수 · 표본만 보고 아무것도 안 바꿈")
    expected_updates:Optional[int] = Field(default=None, ge=0,
                                           description="실제 적용(dry_run=false) 때 필수 — 미리보기의 to_update. 지금 계산과 다르면 409")
    actor:str = Field(default="", description="실행자 (비면 X-Reviewer 헤더, 실제 적용 · 되돌리기 때 필수)")


class TagAssignResponse(BaseModel):
    """POST /reports/tags 응답"""
    batch_id:Optional[str] = Field(default=None, description="실제 적용했으면 배치 ID (되돌리기에 씀), 미리보기면 null")
    dry_run:bool = Field(description="미리보기였는지")
    system_id:str = Field(description="붙인(붙일) 시스템 태그")
    repository:Optional[str] = Field(default=None, description="붙인(붙일) 저장소 태그 (null 이면 저장소는 그대로)")
    overwrite:bool = Field(description="다른 태그도 덮었는지")
    matched:int = Field(description="조건에 맞는 결과 행 수 (옛 결과 행 포함)")
    to_update:int = Field(description="바꿀(바꾼) 행 수 — 실제 적용 때 expected_updates 로 넘길 값")
    unchanged:int = Field(description="이미 같은 태그라 그대로인 행 수")
    skipped_tagged:int = Field(description="다른 태그가 붙어 있어 건너뛴 행 수 (overwrite=false)")
    updated:int = Field(description="실제로 바꾼 행 수 (미리보기면 0)")
    documents:int = Field(description="바꿀 행이 속한 문서 수 (doc_id, 없으면 경로)")
    samples:list = Field(description="바꿀 행 표본 (최대 20) [{request_id, doc_id, input_path, old_system_id, old_repository}]")
    note:str = Field(default="", description="안내 문구")


class TagUndoResponse(BaseModel):
    """POST /reports/tags/{batch_id}/undo 응답"""
    batch_id:str = Field(description="되돌린 배치 ID")
    restored:int = Field(description="이전 태그로 되돌린 행 수")
    skipped_changed:int = Field(description="그 뒤 태그가 또 바뀌어 되돌리지 않은 행 수")
    undone_at:Optional[str] = Field(default=None, description="되돌린 시각")


class TagAssignmentListResponse(BaseModel):
    """GET /reports/tags — 태그 일괄 지정 기록 (최근 순)"""
    batches:list = Field(description="[{batch_id, criteria, system_id, repository, overwrite, actor, matched, updated, created_at, "
                                     "undone_at, undone_by, undone_count}]")


#######################################################################################################
# [bong][2026-12-18] MD-021 사용자 정의 문서유형 탐지기 셀프서비스 (1단계 — API)
#   흐름 : POST /detectors (초안) → POST /detectors/{id}/test (사전 시험) → POST /detectors/{id}/approve (승인)
#######################################################################################################

class DetectorCreate(BaseModel):
    """POST /detectors 요청 본문 — 탐지기 초안 만들기"""
    name:str = Field(description="탐지기(문서유형) 이름, 겹치면 409. 예 '무기체계 시험평가 보고서'")
    description:str = Field(default="", description="설명 (비면 기존 설명 자동 생성 + 키워드로 채움)")
    keywords:List[str] = Field(default_factory=list, description="키워드 목록 (설명 끝에 '(키워드: …)' 로 붙음). 예 ['시험평가', '운용시험']")
    sample_path:str = Field(description="예시(양성) 문서 경로 — SECURITY.ALLOWED_LOCAL_DIRS 안이어야 함")
    default_grade:Optional[str] = Field(default=None, description="탐지되면 쓸 기본 등급 C · S · O (null 이면 표시만). DETECTORS.APPLY_GRADE 가 켜져야 최종 등급에 반영(상향만)")


class DetectorItem(BaseModel):
    """탐지기 한 개 (GET /detectors · POST /detectors 응답)"""
    id:str = Field(description="탐지기 id (det_001 …) — custom 분류체계의 노드 ID 이자 taxonomy_result.dc_id")
    name:str = Field(description="이름 (custom 분류체계의 노드 TITLE)")
    status:str = Field(description="draft(초안) | active(승인 · 판정에 쓰임) | disabled(끔)")
    description:str = Field(default="", description="설명 (입력 설명 또는 자동 생성 설명 + 키워드)")
    description_final:str = Field(default="", description="보기 글에 실제로 쓰는 설명 (description 과 같음, spec 응답 이름)")
    description_source:str = Field(default="", description="custom(입력) | auto(자동 생성) — 등록(POST) 응답에만 채움, 목록 · 조회는 이력 create 의 note 에 남음")
    keywords:List[str] = Field(default_factory=list, description="키워드")
    sample_path:str = Field(default="", description="예시 문서 경로")
    sample_sha256:Optional[str] = Field(default=None, description="예시 문서 sha256 (등록 때)")
    default_grade:Optional[str] = Field(default=None, description="기본 등급 C · S · O (null 이면 표시만)")
    created_at:Optional[str] = None
    approved_at:Optional[str] = None
    updated_at:Optional[str] = None
    last_test:Optional[dict] = Field(default=None, description="마지막 사전 시험 결과 (DetectorTestResponse 와 같은 모양)")
    history:Optional[list] = Field(default=None, description="이력 [{action, at, actor, file_sha_before, file_sha_after, policy_version, note}] (GET /detectors/{id} 만)")


class DetectorTestRequest(BaseModel):
    """POST /detectors/{id}/test 요청 본문"""
    negative_paths:List[str] = Field(default_factory=list, description="이 탐지기에 걸리면 안 되는 문서 경로 (2건 이상 권장)")
    extra_positive_paths:List[str] = Field(default_factory=list, description="예시 문서 말고 더 시험할 양성 문서 경로")


class DetectorTestResponse(BaseModel):
    """POST /detectors/{id}/test 응답 — 운영 분류체계는 바꾸지 않은 채(임시 분류체계) 판정한 결과"""
    detector_id:str
    positive:Optional[dict] = Field(default=None, description="예시 문서 {path, prob, rank, chosen, elapsed_sec} (rank 1 = 1위)")
    positives:list = Field(default_factory=list, description="예시 + 추가 양성 문서 전부 [{path, prob, rank, chosen, elapsed_sec, error?}]")
    negatives:list = Field(default_factory=list, description="음성 문서 [{path, prob, rank, chosen, hit, elapsed_sec, error?}]")
    confused_with:list = Field(default_factory=list, description="예시 문서에서 이 탐지기 다음으로 높은 노드 top-3 [{id, title, prob, within_margin}]")
    warnings:List[str] = Field(default_factory=list, description="LOW_POSITIVE | NEGATIVE_HIT | CONFUSED | OVER_LIMIT")
    messages:List[str] = Field(default_factory=list, description="경고마다 한국어 안내 (예 '설명 · 키워드를 보강하세요')")
    choices:list = Field(default_factory=list, description="시험한 보기 노드 id (운영 탐지기 + 이 탐지기, '해당 없음' 제외)")
    policy_version:Optional[str] = Field(default=None, description="시험 때 정책 묶음 지문 (운영 분류체계는 바뀌지 않음)")
    vlm_calls:int = Field(default=0, description="이번 시험에서 부른 VLM 횟수")
    elapsed_sec:float = Field(default=0.0, description="시험 전체 시간 (초, SC-002 측정)")
    tested_at:Optional[str] = None


class DetectorActionResponse(BaseModel):
    """POST /detectors/{id}/approve · disable 응답"""
    id:str
    status:str = Field(description="바뀐 뒤 상태 active | disabled")
    policy_version:Optional[str] = Field(default=None, description="바뀐 뒤 정책 묶음 지문 (파일을 바꿨으면 이전과 다름)")
    previous_policy_version:Optional[str] = Field(default=None, description="바뀌기 전 정책 묶음 지문")
    taxonomy:Optional[str] = Field(default=None, description="반영된 분류체계 이름 (DETECTORS.TAXONOMY_NAME, 기본 custom)")
    active_count:int = Field(default=0, description="승인된(active) 탐지기 수")
    file_sha256:Optional[str] = Field(default=None, description="쓴 뒤 custom 분류체계 파일 지문 ('' 이면 파일 없음 — 탐지기 0개)")
    warnings:List[str] = Field(default_factory=list, description="승인 때 남아 있던 시험 경고 (force=true 로 승인했을 때)")


#######################################################################################################
# [bong][2026-12-22] MD-027 기밀 원본 지문 (src/server/fingerprint_store.py)
#   흐름 : POST /fingerprints (승인 대기) → POST /fingerprints/{id}/test (시험) → /approve (다른 사람이 승인) → 분류 때 견줌
#######################################################################################################

class FingerprintCreate(BaseModel):
    """POST /fingerprints 요청 본문 — path 와 request_id 중 하나만"""
    path:str = Field(default="", description="원본 파일 경로 — SECURITY.ALLOWED_LOCAL_DIRS 안이어야 함 (/classify 와 같은 검사)")
    request_id:str = Field(default="", description="이미 분류한 결과의 ID — 그때 경로의 파일을 다시 읽으며 sha256 이 같아야 함")
    name:str = Field(default="", description="보일 이름 (비면 파일 이름). 분류 응답에도 나오므로 기밀 내용은 적지 않기")
    grade:str = Field(default="", description="원본 등급 C 또는 S (공표 원문이면 비움)")   # [bong][2026-12-24] MD-034 : 공표 원문 때문에 기본값 ''
    reason:str = Field(description="등록 사유 (이력에 남음)")
    # [bong][2026-12-24] MD-034 공표 원문
    kind:str = Field(default="source", description="source(기밀 원본, 등급을 올림) | public(이미 공표한 원문, O 를 제안만 함)")
    published_ref:str = Field(default="", description="공표처 — 주소나 문서 번호 (kind=public 이면 필수)")
    published_on:str = Field(default="", description="공표일 'YYYY-MM-DD' (kind=public 이면 필수, 오늘보다 뒤면 거부)")
    registered_by:str = Field(default="", description="등록자 (비면 X-Reviewer 헤더)")


class FingerprintApprove(BaseModel):
    """POST /fingerprints/{id}/approve 요청 본문"""
    approver:str = Field(default="", description="승인자 (비면 X-Reviewer 헤더). 기본 설정에서는 등록자와 달라야 함")
    reason:str = Field(default="", description="승인 의견")


class FingerprintAction(BaseModel):
    """POST /fingerprints/{id}/disable · DELETE /fingerprints/{id} 요청 본문"""
    actor:str = Field(default="", description="하는 사람 (비면 X-Reviewer 헤더)")
    reason:str = Field(default="", description="사유 (이력에 남음)")


class FingerprintTest(BaseModel):
    """POST /fingerprints/{id}/test 요청 본문 — paths 와 sample 중 하나만"""
    paths:List[str] = Field(default_factory=list, description="견줄 파일 경로 (걸리면 안 되는 무관한 문서를 넣음, 200건까지)")
    sample:int = Field(default=0, description="지난 문서 분류 결과에서 최근 N건을 골라 견줌 (200건까지)")
    actor:str = Field(default="", description="시험한 사람 (비면 X-Reviewer 헤더, 그것도 없으면 api)")


class FingerprintItem(BaseModel):
    """지문 한 개 (해시 목록은 내보내지 않음)"""
    id:str = Field(description="지문 ID (기밀 원본 fp_… · 공표 원문 pub_…)")
    name:str
    grade:str = Field(description="C | S (공표 원문은 O)")
    kind:str = Field(default="source", description="source | public")   # [bong][2026-12-24] MD-034
    published_ref:Optional[str] = Field(default=None, description="공표처 (공표 원문만)")
    published_on:Optional[str] = Field(default=None, description="공표일 (공표 원문만)")
    reason:str = ""
    status:str = Field(description="pending_approval | active | disabled")
    shingle_count:int = Field(description="원본의 서로 다른 글 조각 수 (공통 문구 뺌) — 문서 길이에 견줘 너무 작으면 글이 덜 뽑힌 것")
    char_count:int = Field(description="정규화한 글자 수 (띄어쓰기 · 문장부호 뺌)")
    source_kind:str = Field(description="text | ocr (OCR 이면 글자 오차로 포함률이 낮게 나올 수 있음)")
    source_path:Optional[str] = None
    source_sha256:Optional[str] = None
    source_request_id:Optional[str] = None
    registered_by:str = ""
    approved_by:Optional[str] = None
    created_at:Optional[str] = None
    approved_at:Optional[str] = None
    updated_at:Optional[str] = None
    policy_version:Optional[str] = Field(default=None, description="승인 · 끄기 뒤 정책 묶음 지문 (그 두 응답에만)")


#------------------------------------------------------------------
# [bong][2026-12-22] MD-013 유사 문서 군집 요청 (응답 모양은 src/server/cluster.py ClusterService 주석)
#------------------------------------------------------------------
class ClusterBuildRequest(BaseModel):
    """POST /clusters/build — 조건은 모두 AND, 하나는 있어야 함"""
    batch_id:Optional[str] = Field(default=None, description="일괄 분류 배치 ID")
    system_id:Optional[str] = Field(default=None, description="정보시스템 태그 (options.system_id)")
    since:Optional[str] = Field(default=None, description="'YYYY-MM-DD' 또는 ISO 시각 (결과를 만든 시각)")
    until:Optional[str] = Field(default=None, description="'YYYY-MM-DD' (그날 끝까지) 또는 ISO 시각")
    threshold:Optional[float] = Field(default=None, description="대표와의 유사도 문턱 0~1 (없으면 CLUSTER.SIM_THRESHOLD)")


class ClusterConfirmRequest(BaseModel):
    """POST /clusters/{id}/confirm — 대표를 확인한 등급을 군집에 전파"""
    grade:str = Field(description="확정 등급 S · O (C 등 CLUSTER.BLOCK_GRADES 는 400)")
    representative_ids:List[str] = Field(description="담당자가 직접 확인한 구성원 요청 ID (MIN_REPRESENTATIVES 건 이상)")
    reviewer:str = Field(default="", description="검토자 (비면 X-Reviewer 헤더)")
    dry_run:bool = Field(default=False, description="true 면 바꾸지 않고 문서마다 무엇이 바뀌는지만 돌려줌")


class ClusterRevertRequest(BaseModel):
    """POST /clusters/{id}/revert — 전파 되돌리기"""
    reason:str = Field(default="", description="되돌리는 사유 (필수)")
    reviewer:str = Field(default="", description="되돌리는 사람 (비면 X-Reviewer 헤더)")


#------------------------------------------------------------------
# [bong][2026-12-28] MD-035 새 문서 범주 찾기 요청 (응답 모양은 src/server/category_discovery.py 주석)
#------------------------------------------------------------------
class DiscoveryRunRequest(BaseModel):
    """POST /discovery/runs — 조건은 모두 AND, taxonomy 말고 하나는 있어야 함"""
    taxonomy:str = Field(description="어느 분류체계에서 '해당 없음'이 된 문서인지. 예 'custom'")
    batch_id:Optional[str] = Field(default=None, description="일괄 분류 배치 ID")
    system_id:Optional[str] = Field(default=None, description="정보시스템 태그 (options.system_id)")
    since:Optional[str] = Field(default=None, description="'YYYY-MM-DD' 또는 ISO 시각 (결과를 만든 시각)")
    until:Optional[str] = Field(default=None, description="'YYYY-MM-DD' (그날 끝까지) 또는 ISO 시각")
    threshold:Optional[float] = Field(default=None, description="묶는 유사도 문턱 0~1 (없으면 DISCOVERY · CLUSTER.SIM_THRESHOLD)")
    backfill:bool = Field(default=False, description="true 면 임베딩이 없는 문서를 원본에서 다시 읽어 벡터를 만듦 (느림)")
    reviewer:str = Field(default="", description="실행한 사람 (비면 X-Reviewer 헤더)")


class ProposalRegisterRequest(BaseModel):
    """POST /discovery/proposals/{id}/register — 비운 칸은 초안 값"""
    name:Optional[str] = Field(default=None, description="탐지기 이름")
    description:Optional[str] = Field(default=None, description="설명")
    keywords:Optional[List[str]] = Field(default=None, description="키워드 (빈 목록이면 키워드 없음)")
    default_grade:Optional[str] = Field(default=None, description="기본 등급 C · S · O (비면 묶음의 최고 등급)")
    reviewer:str = Field(default="", description="등록한 사람 (비면 X-Reviewer 헤더)")


class ProposalFeedbackRequest(BaseModel):
    """POST /discovery/proposals/{id}/feedback"""
    verdict:str = Field(description="useful(쓸모 있음) | wrong_name(이름 틀림) | mixed(다른 문서가 섞임)")
    reviewer:str = Field(default="", description="표시한 사람 (비면 X-Reviewer 헤더)")
