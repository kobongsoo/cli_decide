#----------------------------------------------------------------------
# moai_decide FastAPI 서버 — POST /classify 엔드포인트
# - 설치 : pip install fastapi uvicorn pydantic PyYAML requests
# - 실행 : uvicorn src.server.app:app --host 0.0.0.0 --port 9100
# - POST 테스트 : http://localhost:9100/docs
# - 출처 : cli_decide/doc/design.md 8절 (API 서버 설계)
#----------------------------------------------------------------------
# 엔드포인트 목록: ([bong][2026-12-09] 실제 7개로 고침, L4 — 예전 주석은 3개만 적혀 있었음)
#   POST /classify              — 단일 파일/URL 분류 (문서 · 이미지 · 동영상)
#   POST /classify/batch        — 여러 건 일괄 분류 (최대 LIMITS.MAX_BATCH_SIZE 건)
#   GET  /health                — 서버 상태 확인 (API 키 없이 호출 가능)
#   GET  /models                — 모델 서버 상태 (실제로 응답하는지 확인)
#   GET  /results               — 저장된 결과 목록 (total = 전체 건수)
#   GET  /results/{request_id}  — 결과 하나 조회
#   GET  /statistics            — 등급별 · 유형별 통계
#   [bong][2026-12-16] MD-001 비동기 분류 (settings ASYNC.ENABLED=true 일 때만, 아니면 503)
#   POST /classify/async                — 접수만 하고 바로 202 (뒤에서 워커가 분류, 끝나면 콜백)
#   GET  /jobs                          — 작업 목록 (status · doc_id · callback_status · 기간 필터, 페이지) + 대기열 통계
#   GET  /jobs/{job_id}                 — 작업 하나 (상태 · 결과)
#   POST /jobs/{job_id}/callback/retry  — 콜백 다시 보내기
#   [bong][2026-12-16] MD-002 등급 라벨 (settings LABEL.ENABLED=true 일 때만, 아니면 503)
#   GET  /label/{request_id}            — 서명된 라벨 묶음 (moai.label/v1)
#   GET  /label/by-hash/{sha256}        — 본문 해시로 최신 라벨 다시 찾기 (없으면 404 '재분류 필요')
#   POST /label/verify                  — 라벨 묶음 또는 파일 경로(꼬리표 · 사본 속성) 검증
#   POST /label/apply                   — 사본에 등급 속성 기록 또는 보조 꼬리표(ADS · 사이드카) — 원본 본문은 안 바꿈
#   [bong][2026-12-16] MD-003 트리아지 · 검토 (TRIAGE.ENABLED 면 분류 결과에 review_status 가 붙음)
#   GET  /results?review_status=needs_review&review_reason=… — 검토 대기 목록 (위험한 사유부터)
#   POST /results/{request_id}/review   — 담당자 확정 · 등급 변경 (하향은 사유 필수, 승인 대기)
#   POST /results/{request_id}/approve  — 하향 변경 승인 · 반려 (요청자 본인은 불가)
#   GET  /results/{request_id}/history  — 검토 이력
#   [bong][2026-12-29] MD-042 구간별 등급 · 부분공개 사본 (SECTION_VIEW.ENABLED, 꺼져 있으면 503 — 본체 src/server/section_view.py)
#   GET  /results/{request_id}/sections      — 구간마다 쪽 · 글자 위치 · 등급 (글 없음)
#   POST /results/{request_id}/redacted-copy — C · S 구간을 자리표시로 바꾼 txt 사본 (원본은 안 바꿈)
#   GET  /triage/stats                  — 사유별 대기 수 · 표본 점검 오분류율
#   [bong][2026-12-16] MD-004 택소노미 (요청 options.taxonomy 가 있으면 result.taxonomy_result 에 dc_id 판정)
#   GET  /taxonomies                    — 읽어 둔 분류체계 목록 · 로드 오류
#   GET  /taxonomies/{name}             — 분류체계 노드 · 자동 생성 설명 · 단계별 보기
#   [bong][2026-12-16] MD-005 업무 기본등급 (요청 options.business_code · dc_id · folder_path → final_grade = max(업무, 내용))
#   GET  /policy/business-grades        — 업무 기본등급 매핑 · 경고 · 로드 오류
#   POST /policy/reload                 — 매핑 파일을 다시 읽음 (서버 재시작 없이)
#   [bong][2026-12-16] MD-006 정책 버전 · 재분류 · 등급 이력 (결과 processing 에 policy_version · policy_components · models)
#   GET  /policy/version                — 정책 묶음 지문 · 구성 요소별 지문 · 모델 · 엔진 판
#   [bong][2026-12-21] MD-024 보존기간 · 처리 권고 (RETENTION.ENABLED, 결과 retention · retention_note, 본체는 src/server/retention_service.py)
#   GET  /policy/retention              — 보존 규칙 수 · 경고 · 오류 · 지문 (POST /policy/reload 가 규칙 파일도 다시 읽음)
#   [bong][2026-12-17] MD-016 기관 비공개 세부기준 (AGENCY_CRITERIA.ENABLED) — POST /policy/reload 가 기관 파일도 다시 읽음
#   GET  /policy/agency-criteria        — 적재된 기관 · 호별 세부항목 수 · 지문 · 오류 (?items=true 면 세부항목 목록까지)
#   GET  /reclassify/preview            — 재분류 대상 수만 계산 (작업은 만들지 않음)
#   POST /reclassify                    — 조건으로 고른 결과를 비동기 작업으로 다시 분류 (ASYNC.ENABLED 필요)
#   GET  /reclassify/{batch_id}         — 재분류 배치 진행률
#   [bong][2026-12-30] MD-045 등급 이동 미리보기 (RECLASSIFY_SIMULATE.ENABLED, 본체 src/server/simulate_api.py — 결과 DB 에는 쓰지 않음)
#   POST /reclassify/simulate           — 후보 정책 · 모델로 표본을 다시 판정해 봄 (ASYNC.ENABLED 필요)
#   GET  /reclassify/simulate           — 최근 시뮬레이션 목록
#   GET  /reclassify/simulate/{id}      — 이동 행렬 · 하향 목록 (?format=md 면 md 리포트), POST …/cancel 은 취소
#   GET  /statistics/changes            — 기간별 등급 변경 리포트
#   [bong][2026-12-22] MD-013 유사 문서 군집 · 대표 확정 등급 전파 (CLUSTER, 본체는 src/server/cluster.py)
#   POST /clusters/build · GET /clusters · GET /clusters/{id} · POST /clusters/{id}/confirm · /revert
#   [bong][2026-12-18] MD-021 사용자 정의 문서유형 탐지기 셀프서비스 (DETECTORS.ENABLED, 꺼져 있으면 503, API 키 필요)
#   POST /detectors                     — 이름 · 설명 · 키워드 · 예시 문서 · 기본 등급으로 초안(draft) 등록
#   GET  /detectors                     — 탐지기 목록 (?status=draft|active|disabled)
#   GET  /detectors/{id}                — 탐지기 · 마지막 시험 · 이력
#   POST /detectors/{id}/test           — 운영 분류체계를 바꾸지 않고 양성 · 음성 문서로 사전 시험 (경고 코드)
#   POST /detectors/{id}/approve        — custom 분류체계 파일에 쓰고 택소노미 다시 읽기 → policy_version 변경 (?force=true)
#   POST /detectors/{id}/disable        — 파일에서 빼고 다시 읽기
#   [bong][2026-12-22] MD-027 원본 지문 (FINGERPRINT.ENABLED, 꺼져 있으면 503 — 본체 src/server/fingerprint_store.py)
#   POST /fingerprints · GET /fingerprints · DELETE /fingerprints/{id} — 기밀 원본 등록 · 목록 · 지우기
#   POST /fingerprints/{id}/approve · /disable · /test, GET /fingerprints/{id}/history — 승인 · 끄기 · 등록 전 시험 · 이력
#   [bong][2026-12-24] MD-034 공표 원문 (PUBLIC_REGISTRY.ENABLED) : 같은 /fingerprints* API 에 kind=public, 분류 응답 result.public_match
#     => POST /policy/reload 도 이제 택소노미(custom 포함)를 다시 읽는다 (실패하면 이전 분류체계 유지 · 409)
#   [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류 (CONTAINER.ENABLED)
#   POST /classify 에 zip · 7z · eml · msg 를 넣으면 안의 항목을 하나씩 분류해 최고 등급을 승계 (result.children)
#     => 항목이 CONTAINER.SYNC_MAX_ITEMS 보다 많고 ASYNC 가 켜져 있으면 202 + /classify/async 안내
#   [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회 (GRADES_API.ENABLED, 꺼져 있으면 503)
#   GET  /grades?doc_ids=D1,D2          — 문서마다 지금 유효 등급 · 정책 버전 · 검토 상태 · 외부 AI 전송 허용 여부
#   POST /grades/lookup                 — 같은 조회를 본문 {"doc_ids": [...]} 로 (ID 가 많을 때)
#   [bong][2026-12-17] MD-014 짧은 텍스트 실시간 판정 (TEXT_API.ENABLED, 꺼져 있으면 404)
#   [bong][2026-12-30] MD-046 Word 작업창 애드인 (ADDIN.ENABLED, 꺼져 있으면 404 — 본체 src/server/addin_api.py, 화면 addin/word/)
#   GET  /addin/word/taskpane.html · manifest.xml — 작업창 · 설치 파일,  POST /addin/classify — 등급 권고 (근거 가림)
#   POST /addin/confirm                 — 작성자 확정 → 문서에 쓸 서명된 속성 + 원문 없는 확정 기록 (GET /addin/confirmations · /stats)
#   POST /classify/text                 — 파일 없이 텍스트로 C/S/O · 확률 · 근거 키워드 위치 (LLM 8082 만, 캐시 · 동시 한도)
#   GET  /classify/text/stats           — 요청 수 · 캐시 적중률 · BUSY 거절 · 지연 p50 · p95
#   [bong][2026-12-23] MD-029 에이전트 등급 가드 (AGENT_GUARD.ENABLED, 꺼져 있으면 503. MCP 어댑터는 src/server/mcp_server.py)
#   GET  /agent-guard/events            — 에이전트가 물어본 판정 기록 (원문 없음)
#   GET  /agent-guard/stats             — 에이전트 · 도구별 건수, 등급 분포, 막혔을 건수, BUSY · 오류
#   [bong][2026-12-23] MD-031 공유폴더 변경분 증분 스캔 (REPO_SCAN.ENABLED · ASYNC.ENABLED)
#   POST /scans · GET /scans · GET /scans/{scan_id} — 등록한 폴더에서 새로 생기거나 바뀐 파일만 비동기 분류 큐에 넣음
#   [bong][2026-12-17] MD-015 정보시스템 단위 등급 집계 (요청 options.system_id · repository 태그, REPORT_N2SF.ENABLED)
#   GET  /reports/n2sf                  — 시스템별 요약 목록 (태그 없는 결과는 '(미지정)')
#   GET  /reports/n2sf?system_id=HR-01  — 그 시스템의 등급 분포 · 시스템 등급 후보 · 미확정 · 실패 · 키 약함 (JSON)
#   [bong][2026-12-17] MD-015 US3 : + 근거 표본 · 하향 이력 · 정책 · 모델 · 취급 등급, &format=html|csv 로 제출용 파일
#   [bong][2026-12-17] MD-015 US4 기존 결과 태그 일괄 지정 (등급 · 검토 상태는 안 바꿈)
#   POST /reports/tags                  — 경로 접두 · doc_id 목록으로 태그 붙이기 (dry_run 기본, 적용은 expected_updates 확인)
#   POST /reports/tags/{batch_id}/undo  — 한 번 되돌리기 (X-Reviewer 필수)
#   GET  /reports/tags                  — 일괄 지정 기록 (최근 순)
#   [bong][2026-12-17] MD-012 기록물 등록부 공개구분 점검 (AUDIT.ENABLED, 꺼져 있으면 503 — 코드는 src/server/audit_api.py)
#   POST /audit/batch                   — 등록부(registry_path · csv_text · rows)를 판정과 비교해 행별 불일치 유형 (등급은 안 바꿈)
#   GET  /audit/{audit_id}              — 점검 결과 다시 조회 · GET /audit/{audit_id}/report?format=csv|html — 리포트
#   [bong][2026-12-17] MD-017 음성 단독 판정 (AUDIO.ENABLED)
#   POST /classify 에 source_type=audio (또는 document · video 로 온 음성 파일 · 소리만 든 영상) → 받아쓰기 → 구간 판정
#     => 길이가 AUDIO.SYNC_MAX_SEC 보다 길고 ASYNC 가 켜져 있으면 202 + /classify/async 안내
#----------------------------------------------------------------------

import contextvars   # [bong][2026-12-29] MD-042 이 요청에서만 구간 판정 설정을 바꿀 때
import copy     # [bong][2026-12-24] MD-028 점검용 판정기 사본
import base64   # [bong][2026-12-18] MD-022 사진 base64 → 바이트 (예시 유형 비교)
import re    # [bong][2026-12-16] MD-002 본문 해시 형식 검사
import tempfile   # [bong][2026-12-16] MD-011 컨테이너 요청별 작업 폴더
import urllib.parse   # [bong][2026-12-16] MD-011 URL 경로의 확장자로 컨테이너인지 볼 때
import json  # [bong][2026-12-16] 비동기 작업의 options 를 다시 ClassifyOptions 로 만들 때
import os
import shutil  # [bong][2026-12-09] 동영상 작업 폴더 삭제용
import urllib.request  # [bong][2026-12-09] /models 에서 모델 서버가 실제로 응답하는지 확인용
from contextlib import asynccontextmanager  # [bong][2026-12-09] FastAPI lifespan (on_event 대체)
import time
import traceback
import threading  # [bong][2026-12-08] Phase 4: 병렬 처리용 threading 모듈 추가
from typing import Optional
from uuid import uuid4  # [bong][2026-12-09] 함수 안 import 를 파일 위로 옮김 (request_id · batch_id 생성용)

import yaml  # pip install PyYAML
from fastapi import FastAPI, HTTPException  # pip install fastapi
# [bong][2026-12-09] API 키 검사(전역 의존성)용
from fastapi import Depends, Request
from fastapi import Header   # [bong][2026-12-16] MD-003 검토자 X-Reviewer 헤더
from fastapi.responses import JSONResponse

from src.server.schemas import (
    ClassifyRequest,
    ClassifyResponse,
    ClassifyResult,
    Rationale,
    ProcessingInfo,
    ErrorInfo,
    Grade,
    HealthResponse,
    ModelsResponse,
    ModelInfo,
    SourceType,
    Status,
    # [bong][2026-12-08] Phase 4: 일괄 처리 스키마 추가
    BatchClassifyRequest,
    BatchClassifyResponse,
    BatchItemResult,
    # [bong][2026-12-16] MD-001 비동기 분류 스키마
    ClassifyOptions,
    AsyncClassifyRequest,
    AsyncAcceptResponse,
    JobResponse,
    JobListResponse,
    # [bong][2026-12-16] MD-002 등급 라벨 스키마
    LabelBundle,
    LabelByHashResponse,
    LabelVerifyRequest,
    LabelVerifyResult,
    LabelApplyRequest,
    LabelApplyResult,
    # [bong][2026-12-16] MD-003 트리아지 · 검토 스키마
    ReviewRequest,
    ApproveRequest,
    ReviewResponse,
)
from src.loader.doc_loader import load_document, is_url, is_youtube_url
from src.loader.image_loader import load_image, to_data_uri
from src.extractor.doc_parser import parse_document
from src.extractor.doc_parser import close_all_parsers  # [bong][2026-12-09] 서버 종료 때 파서 정리
from src.extractor.text_extractor import extract_text, has_sufficient_text
from src.extractor.doc_markings import extract_doc_markings, read_docx_margins, load_doc_marking_config, load_doc_marking_settings   # [bong][2026-12-29] MD-041
# [bong][2026-12-08] Phase 3: 동영상 추출·분류 모듈 추가
from src.extractor.video_extractor import extract_video
# [bong][2026-12-17] MD-017 음성 단독 판정 : 형식 판별 · 워커(스트림 확인 · 받아쓰기) · 구간 판정
from src.extractor.audio_extractor import (build_audio_worker_config, merge_audio_settings, audio_fingerprint_values,
                                           stt_available, probe_audio, extract_audio)
from src.classifier.audio_classifier import classify_audio, format_clock, format_range, REVIEW_HINT_NO_SPEECH
from src.loader.audio_detect import detect_audio_format, is_audio_url_path, unsupported_audio_message
# [bong][2026-12-15] CAD 분류 블록 (DXF · DWG · STEP · IGES · STL)
from src.cad.cad_extractor import is_cad_path, native_cad_hint   # [bong][2026-12-15] 상용 CAD 형식 안내
from src.cad.cad_classifier import classify_cad
from src.cad.dwg_backends import backend_status   # [bong][2026-12-16] MD-008 /models 의 DWG 변환기 상태
from src.policy.policy_loader import load_policy
from src.policy.policy_loader import DEFAULT_POLICY_PATH, active_profile, select_policy_path   # [bong][2026-12-24] MD-028 정책 프로파일
# [bong][2026-12-09] 근거 조문 범위(1~4 / 5~8 / O)를 만드는 공통 함수
from src.policy.policy_loader import build_policy_reason
# [bong][2026-12-09] 등급 설명 문장 공통 함수 (L3)
from src.policy.policy_loader import build_grade_detail
# [bong][2026-12-15] 세부 호수 추정 (참고용)
from src.classifier.item_estimator import ItemEstimator, apply_item_estimate
# [bong][2026-12-17] MD-016 기관 비공개 세부기준 (읽기 · 근거 필드 · 본 판정 요약 주입)
from src.classifier.item_estimator import criteria_rationale_fields
from src.policy.agency_criteria import load_agency_dir, DEFAULT_MAX_CHOICES as AGENCY_DEFAULT_MAX_CHOICES
from src.classifier.llm_classifier import set_cso_agency_summary
from src.classifier.llm_classifier import LlmClassifier
from src.classifier.vlm_classifier import VlmClassifier
from src.classifier.video_classifier import VideoClassifier
# [bong][2026-12-17] 동영상 VLM 직접 판정 (모자이크 + 대사 → VLM), VIDEO.JUDGE_MODE 로 고름
from src.classifier.video_direct import (classify_video_direct, merge_video_judge_settings,
                                         JUDGE_MODE_DIRECT, JUDGE_MODE_SCENE_TEXT, ERROR_NO_MOSAIC)
# [bong][2026-12-09] 8082 에 C/S/O LoRA 어댑터가 붙었는지 점검
from src.classifier.llm_selfcheck import LlmSelfCheck
# [bong][2026-12-18] MD-019 텍스트 LLM 추론 백엔드 프로파일 (mlx | vllm)
from src.classifier.backends import load_profile
# [bong][2026-12-08] Phase 4: 결과 저장소 모듈 추가
from src.server.result_store import get_result_store
from src.server.result_store import use_profile_db   # [bong][2026-12-24] MD-028 정책 프로파일이면 결과 DB 를 나눔
# [bong][2026-12-09] 보안 검사 (입력 경로 제한 · API 키)
from src.server.security import validate_source_path, is_api_key_valid
from src.policy.active_criteria import overlay_settings, SECTIONS as CRITERIA_SECTIONS   # [bong][2026-12-29] MD-047
from src.server.criteria_admin import CriteriaAdminService, register_criteria_admin_routes   # [bong][2026-12-29] MD-047
from src.server.web_ui import WebUiService, register_web_ui_routes, OPEN_PATHS as WEB_UI_OPEN_PATHS   # [bong][2026-12-24] MD-037
from src.server.actions.dispatcher import ActionService      # [bong][2026-12-31] MD-050 등급별 보호 조치
from src.server.actions_api import register_action_routes    # [bong][2026-12-31] MD-050
from src.server.pc_agent_api import AGENT_ENROLL_PATH, PcAgentService, register_pc_agent_routes   # [bong][2026-12-31] MD-040 직원 PC 에이전트
from src.server.pc_agent_report import register_pc_agent_report_routes                          # [bong][2026-12-31] MD-040
from src.server.addin_auth import ENROLL_PATH as ADDIN_ENROLL_PATH   # [bong][2026-12-30] MD-048
from src.server.addin_api import AddinService, register_addin_routes, ADDIN_OPEN_PATHS   # [bong][2026-12-30] MD-046 Word 작업창 애드인
# [bong][2026-12-16] MD-001 비동기 분류 : 작업 큐 · 콜백 · 콜백 주소 검사
from src.server.security import is_callback_url_allowed
from src.server.job_queue import JobStore, JobWorker, compute_source_hash
from src.server.callback import CallbackSender
# [bong][2026-12-16] MD-002 등급 라벨 : 묶음 · 사본 · 보조 꼬리표, 출력 폴더 검사
from src.server.security import is_output_dir_allowed
from src.label.bundle import build_label_bundle, verify_bundle, load_label_keys, file_sha256
from src.label.writer import write_copy, detect_protected, read_copy_properties
from src.label.reader import (read_existing_labels, compare_labels, merge_existing_label_settings,   # [bong][2026-12-28] MD-039
                              NOTE_READ_ERROR, NOTE_URL_INPUT)
# [bong][2026-12-16] MD-003 트리아지 · 검토
from src.label.bundle import effective_grade
from src.server.triage import (
    decide_review_status, merge_triage_settings, validate_review_action, validate_approve_action,
    REVIEW_STATUSES, REVIEW_REASONS_BY_RISK, REVIEW_REVIEWED, REASON_OVERRIDE_KEPT,
)
from src.server.result_store import REVIEW_UPDATE_OK, REVIEW_UPDATE_CONFLICT
# [bong][2026-12-16] MD-004 택소노미
from src.policy.taxonomy_describe import prepare_taxonomy
from src.classifier.taxonomy_classifier import TaxonomyClassifier
# [bong][2026-12-21] MD-023 문서유형 판별 (로직은 모두 doc_type 모듈, app 은 한 줄씩만 부름)
from src.classifier import doc_type as doc_type_module
# [bong][2026-12-22] MD-026 긴 문서 구간 판정 (로직은 모두 이 모듈에)
from src.classifier import text_chunk_judge
# [bong][2026-12-16] MD-005 업무 기본등급
from src.policy.business_grades import (load_business_grades, resolve_business, decide_final_grade,
                                        business_reason_text, SOURCE_INFERRED, SOURCE_MANUAL)
from src.label.tag import choose_tag_mode, write_tag, read_tag
# [bong][2026-12-21] MD-024 보존기간 · 처리 권고 (규칙 적재 · 응답 붙이기 · GET /policy/retention 은 이 모듈에)
from src.server.retention_service import RetentionService, register_retention_routes
# [bong][2026-12-22] MD-027 원본 지문 (저장 · 관리 API · 조회 · 등급 상향은 이 모듈에, app 은 이어 주기만)
from src.server.fingerprint_store import FingerprintService, register_fingerprint_routes, SOURCE_FINGERPRINT
# [bong][2026-12-16] MD-006 정책 버전 · 재분류 · 등급 이력
from src import ENGINE_VERSION
from src.policy.policy_version import (PolicyRegistry, lora_label, short_model_name, start_call_trace,
                                       finish_call_trace, models_from_calls)
from src.server.reclassify import (validate_criteria, select_targets, enqueue_targets, split_reclassify_mark)
# [bong][2026-12-30] MD-045 정책 · 모델 변경 영향 시뮬레이션
from src.server.reclassify import split_simulate_mark
from src.server.simulate_api import SimulationService, register_simulate_routes
from src.server.result_store import CAUSE_RECLASSIFY
from src.server.schemas import ReclassifyRequest
# [bong][2026-12-18] MD-021 사용자 정의 문서유형 탐지기
from src.server.schemas import DetectorCreate, DetectorItem, DetectorTestRequest, DetectorTestResponse, DetectorActionResponse
from src.server.detectors import (DetectorStore, DetectorError, merge_detector_settings, detected_detector,
                                  STATUS_DRAFT, STATUS_ACTIVE, STATUS_DISABLED, SOURCE_DETECTOR)
# [bong][2026-12-18] MD-022 고객 이미지 유형 few-shot 예시 (사진 판정 힌트) — 이 모듈은 torch 를 import 하지 않음 (끔이면 모델 미적재)
from src.classifier.image_fewshot import (prepare_fewshot, hint_line, rationale_fields, open_image_bytes,
                                          SOURCE_FEWSHOT, GRADE_RANK as FEWSHOT_GRADE_RANK)
# [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류
from src.loader.doc_loader import download_url
from src.loader.container_loader import (detect_container, merge_container_settings, count_top_level_items,
                                         ContainerExpander, CONTAINER_EXTENSIONS, CONTAINER_EML, CONTAINER_MSG)
from src.server.container_merge import (combine_noisy_or, combined_to_probs, pick_deciding_child,
                                        build_inherit_reason, build_container_detail)
from src.server.triage import merge_container_review, CODE_TO_LABEL, GRADE_RANK, REVIEW_NEEDS_REVIEW
from src.server.security import is_path_inside_dir
# [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회
#   => grades.effective_grade 는 위 label.bundle.effective_grade 와 이름이 겹쳐서 가져오지 않음 (build_grade_entry 안에서만 씀)
from src.server.grades import merge_grades_settings, normalize_doc_ids, build_grade_entry
from src.server.schemas import GradeEntry, GradesResponse, GradesLookupRequest
# [bong][2026-12-17] MD-014 짧은 텍스트 실시간 판정
from src.server.schemas import TextClassifyRequest, TextClassifyResponse, TextClassifyResult, KeywordSpan, TextApiStats
from src.server.security import validate_text_input
from src.server.text_api import (merge_text_api_settings, normalize_text, cache_key, text_sha256, judged_end_in_original,
                                 TextResultCache, TextGate, TextApiMetrics, SOURCE_TYPE_TEXT)
from src.classifier.llm_classifier import find_keyword_spans, ERROR_TIMEOUT
from src.classifier.llm_classifier import KEYWORD_LIST   # [bong][2026-12-28] MD-038 등급 판단 사전 낱말
# [bong][2026-12-23] MD-029 에이전트 등급 가드 (observe : 막지 않고 기록만)
from src.server.schemas import GuardDecision, AgentGuardEvent, AgentGuardEventsResponse, AgentGuardStatsResponse
from src.server.security import validate_agent_context, safe_client_ref
from src.classifier.secret_detector import (merge_secret_settings, build_secret_rules, find_secrets, summarize, merge_summaries,   # [bong][2026-12-29] MD-044
                                            highest_grade, describe, mask_values, fingerprint_values, SOURCE_SECRET, NOTE_TRUNCATED, NOTE_ERROR)
from src.server import section_view   # [bong][2026-12-29] MD-042
from src.server.schemas import SectionsResponse, RedactedCopyRequest, RedactedCopyResponse   # [bong][2026-12-29] MD-042
from src.server.security import validate_zone_settings   # [bong][2026-12-29] MD-043 망 등급 상한
from src.server.triage import apply_zone_review          # [bong][2026-12-29] MD-043
from src.server.schemas import ZoneViolationReportResponse
from src.server.zone_check import (merge_zone_settings, build_zone_rules, check_row, collect_violations, build_report_section,
                                   build_alert_payload, alert_key_of, dispatch_alert)
from src.server.security import validate_redact_settings   # [bong][2026-12-28] MD-038
from src.server.agent_guard import (AgentGuardStore, merge_agent_guard_settings, decide_guard, status_for_error,
                                    parse_period_time)
from src.classifier.llm_classifier import ERROR_BACKEND_CHECK   # [bong][2026-12-18] MD-019 백엔드 시작 점검 실패 5005
# [bong][2026-12-17] MD-015 정보시스템 단위 등급 집계
from src.server.schemas import N2sfSummaryResponse, N2sfReportResponse
# [bong][2026-12-23] MD-031 공유폴더 변경분 증분 스캔
from src.server.scan_api import register_scan_routes
from src.server.repo_scanner import SCAN_DOC_PREFIX, RepoScanService
from src.server.report_n2sf import merge_report_settings, is_valid_tag_query, build_system_summary, build_system_report
# [bong][2026-12-17] MD-015 US3 제출용 리포트 (표본 · 이력 · HTML · CSV)
from urllib.parse import quote as url_quote
from fastapi.responses import Response
from src.server.report_n2sf import (build_full_report, make_scope, render_html, render_csv, report_file_name,
                                    SAMPLE_LIMIT_MAX)
# [bong][2026-12-22] MD-013 유사 문서 군집 · 등급 전파 (본체는 src/server/cluster.py)
from src.server.cluster import ClusterService, register_cluster_routes
from src.server.category_discovery import DiscoveryService, register_discovery_routes   # [bong][2026-12-28] MD-035 새 문서 범주 찾기
from src.server.evidence_redact import merge_redact_settings, hash_secret, redact_result, redact_response_dict   # [bong][2026-12-28] MD-038
# [bong][2026-12-17] MD-015 US4 기존 결과 태그 일괄 지정
from src.server.schemas import TagAssignRequest, TagAssignResponse, TagUndoResponse, TagAssignmentListResponse
from src.server.result_store import (TAG_ERROR_EXPECTED_MISMATCH, TAG_ERROR_TOO_MANY, TAG_ERROR_NOT_FOUND,
                                     TAG_ERROR_ALREADY_UNDONE)

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 설정 파일 경로
SETTINGS_PATH = os.path.join(os.path.dirname(__file__), "../../config/settings.yaml")
MOAI_DECIDE_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), ".."))   # [bong][2026-12-29] MD-047

#------------------------------------------------------------------
# 모든 요청의 API 키를 확인한다. (FastAPI 전역 의존성)
# [bong][2026-12-09] 새로 추가 => 예전에는 인증 없이 누구나 분류·결과 조회를 할 수 있었다.
#   => settings.yaml 의 SECURITY.API_KEY 가 비어 있으면 검사하지 않는다 (기존 사용법 유지).
#   => 값이 있으면 헤더 'X-API-Key: <키>' 가 같아야 한다. /health 는 상태 확인용이라 제외.
# -in : request:Request = FastAPI 요청 객체
# -out: 없음 (키가 틀리면 HTTP 401)
#------------------------------------------------------------------
def _verify_api_key(request:Request):
    if request.url.path == "/health":
        return   # 상태 확인은 키 없이 허용
    # [bong][2026-12-24] MD-037 : 웹 화면 틀(HTML · JS · CSS · 종류 목록)은 키 없이 열림 — 화면에서 키를 넣어야 자료가 보임
    if request.url.path in WEB_UI_OPEN_PATHS or request.url.path in ADDIN_OPEN_PATHS:   # [bong][2026-12-30] MD-046
        return

    # [bong][2026-12-30] MD-048 : Word 작업창의 PC 출입증 · 윈도우 로그인. 정해진 작업창 경로에서만 받고, 등록 요청은 등록 코드로 스스로 검사함
    if request.url.path.startswith("/addin/") and _g_addin.auth.methods():
        if request.method == "POST" and request.url.path == ADDIN_ENROLL_PATH:
            return
        request.state.addin_identity = _g_addin.auth.identify(request)
        if request.state.addin_identity is not None:
            return

    # [bong][2026-12-31] MD-040 : 직원 PC 에이전트의 출입증. 정해진 /agent/ 주소에서만 받음 (관리자 리포트 /agent/report 는 접속 키)
    if request.url.path.startswith("/agent/") and _g_pc_agent.is_enabled():
        if request.method == "POST" and request.url.path == AGENT_ENROLL_PATH:
            return
        request.state.agent_identity = _g_pc_agent.auth.identify(request)
        if request.state.agent_identity is not None:
            return

    given_key = request.headers.get("X-API-Key", "")
    if not is_api_key_valid(given_key=given_key, settings=_load_settings()):
        raise HTTPException(status_code=401, detail="API 키가 없거나 틀립니다. 헤더 X-API-Key 를 확인하세요.")


#==============================================================
# [bong][2026-12-24] MD-028 정책 프로파일(영업비밀 등)에서 쓰지 않는 공공 전용 기능
#   => 설정에서 켜 두었어도 _load_settings 가 끈다 (공공 기준의 등급 · 조항이 섞이지 않게)
#==============================================================
PUBLIC_ONLY_SECTIONS = ["ITEM_ESTIMATE", "AGENCY_CRITERIA", "FEWSHOT", "TAXONOMY", "DETECTORS", "DOC_TYPE", "BUSINESS_GRADE",
                        "RETENTION", "REPORT_N2SF", "AUDIT", "MODEL_CARD"]
PUBLIC_ONLY_PATHS = {"/reports": "N2SF 리포트", "/audit": "등록부 점검", "/detectors": "사용자 정의 탐지기", "/taxonomies": "분류체계",
                     "/policy/agency-criteria": "기관 세부기준", "/policy/retention": "보존기간 규칙",
                     "/policy/business-grades": "업무 기본등급", "/models/card": "모델 카드"}
FEATURE_NAMES = {"container": "압축 · 메일", "cad": "CAD", "audio": "음성", "image": "이미지", "video": "동영상"}


# 설정에 적힌 정책 프로파일 이름 ('' 이면 공공 기준)
def _policy_profile() -> str:
    return str((_load_settings().get("POLICY") or {}).get("PROFILE") or "").strip()


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 정책 프로파일이면 공공 전용 API 를 409 로 막고 까닭을 알린다. (FR-008, 앱 전역 의존성)
#------------------------------------------------------------------
def _block_public_only_paths(request:Request):
    profile = _policy_profile()
    if not profile:
        return
    for prefix, feature_name in PUBLIC_ONLY_PATHS.items():
        if request.url.path == prefix or request.url.path.startswith(prefix + "/"):
            raise HTTPException(status_code=409, detail=f"{feature_name}은(는) 공공 기준 전용이라 정책 '{profile}' 에서는 쓸 수 없습니다.")


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 정책 프로파일이 받지 않는 입력이면 오류 응답을 만든다. (받는 입력 · 공공 기준이면 None)
# => 막지 않으면 이미지 · CAD 규칙(공공용)으로 판정하고 '제9조' 근거가 나간다
# -in : feature:str = 'container' | 'cad' | 'audio' | 'image' | 'video'
#------------------------------------------------------------------
def _profile_unsupported(request:ClassifyRequest, request_id:str, start_time:float, feature:str) -> Optional[ClassifyResponse]:
    profile = _policy_profile()
    if not profile:
        return None
    return _error_response(request=request, request_id=request_id, start_time=start_time, code="PROFILE_UNSUPPORTED",
                           message=f"정책 '{profile}' 은 {FEATURE_NAMES[feature]} 입력을 판정하지 않습니다. 문서와 짧은 글만 받습니다.")


#------------------------------------------------------------------
# 서버 시작 · 종료 처리 (FastAPI lifespan)
# [bong][2026-12-09] @app.on_event("startup") 대신 lifespan 사용 (L6)
#   => on_event 는 FastAPI 에서 폐기 예정. yield 앞 = 시작할 때, 뒤 = 끝날 때.
#   => startup_event() 는 아래에 정의돼 있지만 실행 시점에 찾으므로 문제없다.
# -in : fastapi_app:FastAPI = 앱 객체
#------------------------------------------------------------------
@asynccontextmanager
async def _lifespan(fastapi_app:FastAPI):
    startup_event()       # 설정 · 정책 · 분류기 준비
    start_async_jobs()    # [bong][2026-12-16] 비동기 분류 작업 큐 · 워커 시작 (ASYNC.ENABLED 일 때만)
    _g_pc_agent.start()   # [bong][2026-12-31] MD-040 직원 PC 에이전트 (PC_AGENT.ENABLED 일 때만, 남은 파일 정리)
    _g_web_ui.start()     # [bong][2026-12-24] MD-037 웹 화면 (WEB_UI.ENABLED 일 때만, 남은 임시 파일 정리)
    _g_criteria_admin.start()   # [bong][2026-12-29] MD-047 기준 관리 화면 (CRITERIA_ADMIN.ENABLED 일 때만, 도중에 꺼진 초안 정리)
    _g_addin.start()      # [bong][2026-12-30] MD-046 Word 애드인 (ADDIN.ENABLED 일 때만 로그 한 줄)
    _g_actions.start()    # [bong][2026-12-31] MD-050 등급별 보호 조치 (GRADE_ACTIONS.ENABLED 일 때만 규칙표를 읽음)
    _g_repo_scan.start()  # [bong][2026-12-23] MD-031 공유폴더 스캔 준비 (REPO_SCAN.ENABLED 일 때만, 작업 큐 다음)
    yield
    _g_repo_scan.stop()   # [bong][2026-12-23] MD-031 도는 스캔 멈춤 (작업 큐보다 먼저)
    stop_async_jobs()     # [bong][2026-12-16] 워커 종료 (처리 중 작업은 다음 시작 때 복구)
    close_all_parsers()   # 열어 둔 문서 파서(DocParser) 닫기
    print("*서버 종료: 문서 파서 정리 완료")


# FastAPI 앱 생성
# [bong][2026-12-09] dependencies : 모든 엔드포인트에 API 키 검사를 붙임
# [bong][2026-12-09] lifespan : 시작 · 종료 처리 (on_event 대체)
app = FastAPI(
    title="moai_decide",
    description="문서·이미지·동영상을 C/S/O로 분류하는 API 서버",
    version=ENGINE_VERSION,   # [bong][2026-12-16] MD-006 : src/__init__.py 의 판정 엔진 판과 같게
    dependencies=[Depends(_verify_api_key), Depends(_block_public_only_paths)],   # [bong][2026-12-24] MD-028 : 두 번째는 정책 프로파일일 때만 막음
    lifespan=_lifespan,
)

# 설정 전역 변수 (서버 시작 시 한 번 로드)
_g_settings:dict = {}
_g_policy = None
_g_classifier:Optional[LlmClassifier] = None
_g_vlm_classifier:Optional[VlmClassifier] = None
# [bong][2026-12-08] Phase 3: 동영상 분류기 전역 변수 추가
_g_video_classifier:Optional[VideoClassifier] = None
# [bong][2026-12-09] LLM 분류 서버 점검기 (startup_event 에서 만듦)
_g_llm_selfcheck:Optional[LlmSelfCheck] = None
# [bong][2026-12-18] MD-019 텍스트 LLM 추론 백엔드 ('mlx' | 'vllm') 와 그 프로파일 (startup_event 에서 settings 로 정함)
_g_llm_backend:str = "mlx"
_g_llm_profile = None
# [bong][2026-12-15] 세부 호수 추정기 (settings ITEM_ESTIMATE.ENABLED 일 때만 만듦)
_g_item_estimator:Optional[ItemEstimator] = None
# [bong][2026-12-29] MD-042 : 이 요청에서만 바꿔 쓸 DOC_CHUNK 값 (전 구간 다시 판정 때 조기 종료 · 상한을 끔)
_g_chunk_overrides:contextvars.ContextVar = contextvars.ContextVar("chunk_overrides", default=None)

# [bong][2026-12-30] MD-045 : 시뮬레이션 작업 하나 동안만 쓸 후보 판정기 {"simulation_id", "classifier", "is_new_model"} (아니면 None)
#   => 전역 _g_classifier 를 바꾸면 같은 때 들어온 실시간 요청이 후보 기준으로 판정되므로 이 요청(스레드)에서만 바꾼다
_g_simulation:contextvars.ContextVar = contextvars.ContextVar("simulation", default=None)

_g_secret_rules:Optional[dict] = None   # [bong][2026-12-29] MD-044 비밀값 탐지 규칙 (SECRET_DETECT 가 꺼져 있으면 None)

# [bong][2026-12-17] MD-016 기관 비공개 세부기준 (서버 시작 · POST /policy/reload 때 _load_agency_criteria 가 채움)
_g_agency_criteria = None            # 지금 쓰는 기관(AGENCY_CRITERIA.DEFAULT)의 AgencyCriteria, 꺼짐 · 실패면 None
_g_agency_loaded:dict = {}           # 적재된 기관 전부 {키: AgencyCriteria}
_g_agency_errors:dict = {}           # 적재 못 한 파일 {파일 이름: 오류}
_g_agency_warnings:list = []         # 경고 (보기 상한 초과 호 · 세부 호수 추정 꺼짐 등)
# [bong][2026-12-16] MD-004 택소노미 : 이름 → 단계별 분류기, 로드 오류 · 경고 (서버 시작 때 _load_taxonomies 가 채움)
_g_taxonomy_classifiers:dict = {}
_g_taxonomy_errors:dict = {}
_g_taxonomy_warnings:dict = {}
# [bong][2026-12-18] MD-021 : 탐지기 사전 시험용 VLM 요청 함수 (None 이면 실제 VLM 8085 — 시험에서 가짜 함수를 넣음)
_g_detector_post_func = None
# [bong][2026-12-18] MD-022 이미지 유형 few-shot 예시 (서버 시작 · POST /policy/reload 때 _load_fewshot 이 채움)
_g_fewshot_index = None              # FewshotIndex — 꺼짐 · 모델 없음 · 오류면 None (그때는 기존 사진 판정과 같음)
_g_fewshot_status:dict = {}          # 상태 {enabled, active, error, warnings, model, types, …} (시작 로그 · reload 응답)
# [bong][2026-12-16] MD-005 업무 기본등급 매핑 (서버 시작 · POST /policy/reload 때 _load_business_grades 가 채움)
_g_business_table = None
_g_business_error:str = ""
_g_business_warnings:list = []
# [bong][2026-12-16] MD-001 비동기 분류 : 작업 저장소 · 워커 · 콜백 전송기 (start_async_jobs 에서 만듦, 꺼져 있으면 None)
_g_job_store:Optional[JobStore] = None
_g_job_worker:Optional[JobWorker] = None
_g_callback_sender:Optional[CallbackSender] = None
# [bong][2026-12-16] MD-002 : 분류 기준 파일 해시 'sha256:…' (startup_event 에서 계산, 라벨의 policy_version)
_g_policy_version:Optional[str] = None   # [bong][2026-12-16] MD-006 : 이제 쓰지 않음 (정책 묶음 지문은 _g_policy_registry.version)
# [bong][2026-12-16] MD-006 : 판정 구성 요소 지문 등록부 · LoRA 어댑터 이름@지문 (시작 때 1회 계산)
_g_policy_registry = PolicyRegistry()
_g_lora_label:str = ""


#==============================================================
# [bong][2026-12-21] MD-024 보존기간 · 처리 권고 상태 (서버 시작 · POST /policy/reload 때 load · reload)
#   => 설정 · 지문 등록부 · 분류체계는 '부를 때' 이 모듈의 전역을 찾음 (시험에서 바꿔 끼워도 따라감)
#==============================================================
def _retention_taxonomy_of(name:str):
    classifier = _g_taxonomy_classifiers.get(name)   # MD-004 에서 읽어 둔 분류기
    if classifier is None:
        return None
    return classifier.taxonomy


_g_retention = RetentionService(
    settings_fn=lambda: _load_settings(),
    registry_fn=lambda: _g_policy_registry,
    taxonomy_fn=_retention_taxonomy_of,
    base_dir=os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), "..")),   # moai_decide
)
#==============================================================


#==============================================================
# [bong][2026-12-22] MD-027 원본 지문 상태 (서버 시작 · POST /policy/reload 때 load)
#==============================================================
# 지문 등록 · 시험에 쓸 전체 글 추출 (분류와 같은 추출기 — 다른 글이 나오지 않게)
# -out: full_text:str · stats:dict · error_message:str ('' 이면 성공)
def _extract_full_text_for_fingerprint(path:str):
    request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=path)
    _doc_text, stats, error_code, error_message = _extract_document_text(
        request=request, settings=_load_settings(), keep_full=True, full_max_pages=_g_fingerprint.max_pages())
    if error_code:
        return "", stats, f"{error_code}: {error_message}"
    return stats["full_text"], stats, ""


_g_fingerprint = FingerprintService(
    settings_fn=lambda: _load_settings(),
    registry_fn=lambda: _g_policy_registry,
    extract_fn=_extract_full_text_for_fingerprint,
    result_store_fn=lambda: get_result_store(),
    base_dir=os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), "..")),   # moai_decide
)
#==============================================================


#------------------------------------------------------------------
# settings.yaml을 로드한다.
# -out: dict = 설정 dict. 실패하면 빈 dict.
#----------------------------------------------------------------------
def _load_settings() -> dict:
    """settings.yaml을 로드한다."""
    global _g_settings

    # 이미 로드했으면 그대로 반환
    if _g_settings:
        return _g_settings

    # 설정 파일 경로 확인
    settings_path = os.path.abspath(SETTINGS_PATH)
    # [bong][2026-12-16] MD-004 : 환경변수 MOAI_DECIDE_SETTINGS 가 있으면 그 파일을 씀
    #   => 고객 분류체계 경로(TAXONOMY.SETS)처럼 저장소에 넣지 않을 설정을 저장소 밖 파일로 둘 수 있게
    settings_override = os.environ.get("MOAI_DECIDE_SETTINGS", "").strip()
    if settings_override:
        settings_path = os.path.abspath(settings_override)
    if not os.path.exists(settings_path):
        # 대안: 현재 작업 디렉터리에서 찾기
        settings_path = os.path.abspath("config/settings.yaml")

    if os.path.exists(settings_path):
        with open(settings_path, "r", encoding="utf-8") as f:
            _g_settings = yaml.safe_load(f) or {}
    else:
        # 설정 파일이 없으면 기본값만 사용
        print(f"[warn]_load_settings=>설정 파일 없음: {settings_path}")
        _g_settings = {}

    # [bong][2026-12-24] MD-028 : 정책 프로파일이면 공공 전용 기능을 끔
    if str((_g_settings.get("POLICY") or {}).get("PROFILE") or "").strip():
        for section in PUBLIC_ONLY_SECTIONS:
            _g_settings[section] = {**(_g_settings.get(section) or {}), "ENABLED": False}
    # [bong][2026-12-29] MD-047 : 기준 관리 화면에서 승인한 판이 있으면 세부기준 · 보존기간 절에 덮어씀
    #   => CRITERIA_ADMIN.ENABLED 가 false 면 설정을 바꾸지 않는다. 정책 프로파일(영업비밀 등)에서는 쓰지 않음
    else:
        for message in overlay_settings(settings=_g_settings, base_dir=MOAI_DECIDE_DIR):
            print(message)

    return _g_settings


#------------------------------------------------------------------
# 서버 시작 시 초기화: 설정, 정책, 분류기 로드
#----------------------------------------------------------------------
# [bong][2026-12-09] @app.on_event("startup") 제거 → 위 _lifespan() 이 호출함 (L6)
def startup_event():
    """서버 시작 시 초기화."""
    global _g_policy, _g_classifier, _g_vlm_classifier, _g_video_classifier, _g_llm_selfcheck, _g_item_estimator   # [bong][2026-12-15] 세부 호수 추정기
    global _g_policy_version   # [bong][2026-12-16] MD-002 라벨 정책 버전
    global _g_lora_label       # [bong][2026-12-16] MD-006 LoRA 어댑터 이름@지문
    global _g_llm_backend, _g_llm_profile   # [bong][2026-12-18] MD-019 추론 백엔드

    print("=" * 80)
    print("moai_decide 서버 시작")
    print("=" * 80)

    # 1) 설정 로드
    settings = _load_settings()
    print(f"*설정 파일: {len(settings)}개 키")

    # 2) 분류 기준(cso_policy) 로드
    # [bong][2026-12-24] MD-028 : POLICY.PROFILE 이 있으면 그 정책 파일 (모르는 이름이면 예외 → 서버가 시작하지 않음)
    policy_path, policy_profile = select_policy_path(settings.get("POLICY") or {})
    # 상대 경로를 서버 루트 기준으로 변환
    if not os.path.isabs(policy_path):
        # settings.yaml이 있는 디렉터리의 상위에서 찾기
        base_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
        policy_path = os.path.normpath(os.path.join(base_dir, "..", policy_path))

    policy, error = load_policy(policy_path)
    if error != 0:
        print(f"[error]startup=>정책 로드 실패 (code={error}): {policy_path}")
        if policy_profile:   # [bong][2026-12-24] MD-028 : 프로파일이 깨졌으면 시작하지 않음
            raise ValueError(f"정책 프로파일 '{policy_profile}' 을 읽지 못했습니다 (code={error}): {policy_path}")
    else:
        _g_policy = policy
        print(f"*정책 로드 완료: {policy_path}")
        # [bong][2026-12-16] MD-002 : 정책 파일 내용 해시 = 라벨의 policy_version (기준이 바뀌면 값이 달라짐)
        # [bong][2026-12-16] MD-006 : 이제 정책 묶음 지문(등록부)의 한 구성 요소로 등록 — policy_version 은 묶음 지문
        _g_policy_registry.register_file(name="cso_policy", path=policy_path)
        if policy_profile:   # [bong][2026-12-24] MD-028 : 파일의 이름과 설정의 이름이 같은지 확인하고 결과 DB 를 나눔
            if policy.profile != policy_profile:
                raise ValueError(f"정책 파일의 PROFILE('{policy.profile}') 이 설정의 '{policy_profile}' 과 다릅니다: {policy_path}")
            use_profile_db(policy_profile)
            print(f"*정책 프로파일: {policy.profile} ({policy.profile_name}) — 받는 입력 {policy.features}, 공공 전용 기능 꺼짐")

    # [bong][2026-12-16] MD-006 : 트리아지 문턱(기본값까지 합친 값) · LoRA 어댑터 지문
    _register_triage_component(settings=settings)
    _register_audio_component(settings=settings)   # [bong][2026-12-17] MD-017 음성 판정 설정 지문 · 시작 로그
    _register_video_component(settings=settings)   # [bong][2026-12-17] 동영상 판정 방식 지문 · 시작 로그
    text_chunk_judge.register_doc_chunk_component(registry=_g_policy_registry, settings=settings)   # [bong][2026-12-22] MD-026 (꺼짐이면 등록 안 함)
    _g_lora_label = lora_label(str((settings.get("MODELS") or {}).get("LLM_ADAPTER_PATH") or ""))
    if _g_lora_label:
        print(f"*LoRA 어댑터: {_g_lora_label}")

    # 3) LLM 분류기 초기화
    llm_base_url = settings.get("MODELS", {}).get("LLM_BASE_URL", "http://localhost:8082")
    llm_model = settings.get("MODELS", {}).get("LLM_MODEL", "")  # settings.yaml에서 지정한 모델 경로
    if _g_policy:
        try:
            # [bong][2026-12-09] settings 의 CLASSIFIER.BIAS · TOP_LOGPROBS 를 실제로 전달 (M1)
            #   => 예전에는 settings.yaml 에 값을 적어도 코드 기본값(10.0 · 11)만 쓰였다.
            classifier_settings = settings.get("CLASSIFIER", {})
            # [bong][2026-12-18] MD-019 : MODELS.LLM_BACKEND 로 백엔드 프로파일 (없으면 mlx = 예전 동작, 모르는 이름이면 예외)
            _g_llm_profile = load_profile(settings)
            _g_llm_backend = _g_llm_profile.name
            print(f"*LLM 추론 백엔드: {_g_llm_profile.describe()}")
            _g_classifier = LlmClassifier(
                policy=_g_policy,
                base_url=llm_base_url,
                model=llm_model if llm_model else None,  # None이면 loaded_model()이 자동 선택
                bias=float(classifier_settings.get("BIAS", 10.0)),              # 라벨 토큰(A/B/C) 보정 점수
                top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)),  # 후보 토큰 수
                profile=_g_llm_profile,                                         # [bong][2026-12-18] MD-019
            )
            print(f"*LLM 분류기 초기화 완료: {llm_base_url}, model={_g_classifier.model}, backend={_g_llm_backend}")

            #==============================================================
            # [bong][2026-12-09] 어댑터가 실제로 붙었는지 점검 (정답이 분명한 문장 3개)
            #   => 서버가 꺼져 있으면 '미확인'으로 두고, 첫 문서 요청 때 다시 점검한다.
            #==============================================================
            _g_llm_selfcheck = LlmSelfCheck(settings=settings)
            _g_llm_selfcheck.run(classifier=_selfcheck_classifier())   # [bong][2026-12-24] MD-028 : 프로파일이어도 점검은 공공 기준으로
        except Exception as e:
            print(f"[error]startup=>LLM 분류기 초기화 실패: {e}")
            print(f"  LLM 서버({llm_base_url})가 켜져 있는지 확인하세요.")

        # 4) VLM 분류기 초기화 (Phase 2)
        vlm_base_url = settings.get("MODELS", {}).get("VLM_BASE_URL", "http://localhost:8085")
        try:
            _g_vlm_classifier = VlmClassifier(
                policy=_g_policy,
                vlm_base_url=vlm_base_url,
                # [bong][2026-12-15] VLM 모델을 설정에서 지정 (비어 있으면 예전처럼 서버에 올라간 모델 자동 감지)
                vlm_model=settings.get("MODELS", {}).get("VLM_MODEL", ""),
                llm_base_url=llm_base_url,
                llm_model=llm_model,
            )
            print(f"*VLM 분류기 초기화 완료: {vlm_base_url}")
        except Exception as e:
            print(f"[warn]startup=>VLM 분류기 초기화 실패: {e}")
            print(f"  VLM 서버({vlm_base_url})가 켜져 있는지 확인하세요. (이미지 분류는 미지원)")

        #==============================================================
        # [bong][2026-12-15] 세부 호수 추정기 (VLM 8085 를 씀, 등급 판정과 별개의 참고용)
        #==============================================================
        item_settings = settings.get("ITEM_ESTIMATE", {})
        if item_settings.get("ENABLED", False):
            try:
                _g_item_estimator = ItemEstimator(
                    policy=_g_policy, vlm_base_url=vlm_base_url,
                    vlm_model=settings.get("MODELS", {}).get("VLM_MODEL", ""), settings=item_settings,
                )
                print(f"*세부 호수 추정기 준비 완료: {vlm_base_url}")
            except Exception as e:
                print(f"[warn]startup=>세부 호수 추정기 초기화 실패: {e}")
        else:
            _g_item_estimator = None
            print("*세부 호수 추정: 꺼짐 (ITEM_ESTIMATE.ENABLED=false)")

        # [bong][2026-12-08] Phase 3: 동영상 분류기 초기화
        #   VLM(장면 설명) + LLM(logits C/S/O) 을 함께 사용한다.
        try:
            _g_video_classifier = VideoClassifier(
                policy=_g_policy,
                vlm_base_url=vlm_base_url,
                llm_base_url=llm_base_url,
                llm_model=llm_model,
            )
            print(f"*동영상 분류기 초기화 완료: VLM={vlm_base_url}, LLM={llm_base_url}")
        except Exception as e:
            print(f"[warn]startup=>동영상 분류기 초기화 실패: {e}")
            print(f"  동영상 분류는 VLM/LLM 서버가 켜져 있어야 합니다.")
    else:
        print(f"[warn]startup=>정책이 없어 LLM 분류기를 초기화하지 않습니다.")

    #==============================================================
    # [bong][2026-12-09] 보안 설정 상태를 시작 로그에 알림
    #==============================================================
    security = settings.get("SECURITY", {})
    if not security.get("API_KEY", ""):
        print("[warn]startup=>SECURITY.API_KEY 가 비어 있어 인증 없이 열려 있습니다. 같은 망에서 누구나 호출할 수 있습니다.")
    if not security.get("ALLOWED_LOCAL_DIRS", []):
        print("[warn]startup=>SECURITY.ALLOWED_LOCAL_DIRS 가 비어 있어 서버 컴퓨터의 모든 로컬 파일을 분류 입력으로 받습니다.")
    else:
        print(f"*허용 로컬 폴더: {security.get('ALLOWED_LOCAL_DIRS')}")
    print(f"*내부망 URL 차단: {security.get('BLOCK_PRIVATE_URLS', True)}")

    # [bong][2026-12-16] MD-004 택소노미 미리 읽기 (분류 요청마다 파일을 읽지 않게)
    _load_taxonomies(settings=settings)

    # [bong][2026-12-16] MD-005 업무 기본등급 매핑 (택소노미 뒤 : dc_id 조상 상속에 분류체계 트리를 씀)
    _load_business_grades(settings=settings)

    # [bong][2026-12-21] MD-024 보존 규칙 (택소노미 뒤 : dc_id 조상 상속에 분류체계 트리를 씀, 깨진 파일이면 이 기능만 끔)
    _g_retention.load()

    # [bong][2026-12-17] MD-016 기관 비공개 세부기준 (세부 호수 추정기 뒤 : 추정기에 기준을 붙임)
    _load_agency_criteria(settings=settings)

    # [bong][2026-12-18] MD-022 이미지 유형 few-shot 예시 (꺼져 있으면 모델 · 예시를 읽지 않음)
    _load_fewshot(settings=settings)

    # [bong][2026-12-22] MD-027 원본 지문 (꺼져 있으면 DB 를 열지 않음, 깨졌으면 이 기능만 끔)
    # [bong][2026-12-24] MD-034 : 공표 원문 설정이 틀리면(모르는 MODE · 문턱 범위 밖) 서버를 시작하지 않음
    _g_fingerprint.check_public_settings()
    _g_fingerprint.load()

    # [bong][2026-12-16] MD-006 : 정책 묶음 지문 · 등록 안 된 정책 파일 경고
    print(f"*정책 묶음 지문: {_g_policy_registry.version[:19]}… (구성 요소 {len(_g_policy_registry.fingerprints())}개)")
    for missing_path in _unregistered_policy_files():
        print(f"[warn]정책 지문에 들어가지 않은 정책 파일 (꺼진 기능이면 무시): {missing_path}")

    # [bong][2026-12-17] MD-014 : 텍스트 판정 캐시 · 동시 한도 · 지표 준비 (설정값 로그)
    text_settings = merge_text_api_settings(settings)
    if text_settings.get("ENABLED"):
        _reset_text_api_state()
        _text_api_state(text_settings=text_settings)
        print(f"*텍스트 판정 API: 동시 {text_settings['MAX_CONCURRENCY']}건 · 대기 {text_settings['QUEUE_WAIT_MS']}ms · "
              f"캐시 {text_settings['CACHE_SIZE']}건 · 판정 상한 {text_settings['JUDGE_MAX_CHARS']}자 · 저장 {text_settings['SAVE_RESULTS']}")

    # [bong][2026-12-23] MD-029 : 가드 설정 검사 (mask · block 등 잘못된 값이면 예외로 서버가 시작하지 않음) · 기록 표 준비
    _reset_agent_guard_state()
    guard_settings, _ = _agent_guard_state()
    if guard_settings["ENABLED"]:
        print(f"*에이전트 가드: {guard_settings['MODE']}(기록만) · 기준 등급 {guard_settings['BLOCK_GRADES']} · "
              f"판정 못 할 때 {guard_settings['FAIL_MODE']} · 보관 {guard_settings['KEEP_DAYS']}일")

    # [bong][2026-12-29] MD-042 : 구간 목록 · 사본 설정 검사 (켜져 있는데 틀리면 시작하지 않음)
    section_view.merge_section_settings(settings)

    # [bong][2026-12-29] MD-044 : 비밀값 탐지 규칙 (틀리면 예외로 시작하지 않음)
    _load_secret_rules(settings=settings, raw_rules=getattr(_g_policy, "secret_rules", None))

    # [bong][2026-12-29] MD-043 : 망 등급 설정 검사 (허용 등급이 틀리면 예외로 시작하지 않음, 경보 주소만 틀리면 경보만 끔)
    zone_warning = validate_zone_settings(settings)
    if zone_warning:
        print(f"[warn]startup=>{zone_warning}")
    if merge_zone_settings(settings)["ENABLED"]:
        print(f"*망 등급 점검: 허용 등급 {len(build_zone_rules(settings))}곳 · 경보 {'보냄' if merge_zone_settings(settings)['ALERT_URL'] and not zone_warning else '안 보냄'}")

    # [bong][2026-12-28] MD-038 : 근거 가림 설정 검사 (틀려도 서버는 켜고, 가장 강하게 가리는 값으로)
    redact_ok, _redact_code, redact_message = validate_redact_settings(settings)
    if not redact_ok:
        print(f"[warn]startup=>{redact_message}")
    redact_settings, _redact_errors = merge_redact_settings(settings)
    if redact_settings["ENABLED"]:
        raw_channels = [name for name, mode in redact_settings["CHANNELS"].items() if mode == "raw"]
        print(f"*근거 가림: 등급 {redact_settings['GRADES']} · 유형 {len(redact_settings['TYPES'])}가지 · 원문을 내보내는 길 {raw_channels or '없음'}")
        if hash_secret(redact_settings)[1]:
            print("[warn]startup=>EVIDENCE_REDACT.HASH_SECRET 이 없어 임의 값을 씁니다. 서버를 다시 켜면 같은 값이라도 해시가 달라집니다.")

    print("=" * 80)
    print("서버 준비 완료")
    print("=" * 80)


#------------------------------------------------------------------
# 오류 응답(ClassifyResponse status=error)을 만든다.
# [bong][2026-12-09] 새로 추가 => 오류 응답 만드는 코드가 곳곳에 반복돼서 (L3)
#   => 이미지 · 동영상 처리의 예전 오류 응답(각 10줄짜리)도 모두 이 함수 호출로 바꿈.
# -in : request:ClassifyRequest = 원본 요청
# -in : request_id:str = 요청 id (uuid)
# -in : start_time:float = 요청 시작 시각 (time.time())
# -in : code:str = 'EXTRACTION_ERROR' (오류 코드)
# -in : message:str = 오류 메시지
# -option : detail:str = 상세 설명 (default="")
# -out: response:ClassifyResponse = 오류 응답
#------------------------------------------------------------------
def _error_response(request:ClassifyRequest, request_id:str, start_time:float,
                    code:str, message:str, detail:str="") -> ClassifyResponse:
    elapsed_ms = int((time.time() - start_time) * 1000)   # 지금까지 걸린 시간 (밀리초)
    return ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.ERROR,
        result=None,
        error=ErrorInfo(code=code, message=message, detail=detail),
        elapsed_ms=elapsed_ms,
    )


#------------------------------------------------------------------
# POST /classify — 단일 파일/URL 분류
# [bong][2026-12-09] 실제 처리는 _classify_and_save() 로 옮김
#   => 일괄 처리(/classify/batch)도 같은 함수를 써서 batch_id 저장·예외 처리를 한 곳에서 한다.
#----------------------------------------------------------------------
@app.post("/classify", response_model=ClassifyResponse)
def classify(request:ClassifyRequest):
    """문서/이미지/동영상을 C/S/O로 분류한다."""
    # [bong][2026-12-16] MD-011 : 항목이 많은 컨테이너는 동기로 오래 붙잡지 않고 비동기 경로를 안내 (202)
    redirect_response = _container_sync_redirect(request=request)
    if redirect_response is not None:
        return redirect_response
    # [bong][2026-12-17] MD-017 : 긴 녹음도 동기로 오래 붙잡지 않고 비동기 경로를 안내 (202)
    audio_redirect_response = _audio_sync_redirect(request=request)
    if audio_redirect_response is not None:
        return audio_redirect_response
    return _redact_response(_classify_and_save(request=request, batch_id=None), channel="response")   # [bong][2026-12-28] MD-038


#------------------------------------------------------------------
# [bong][2026-12-28] MD-038 근거 가림을 나가는 길에 붙이는 함수들 (본체는 src/server/evidence_redact.py)
#   => 저장(_classify_and_save)은 원래 근거 그대로 두고, 밖으로 내보내는 자리마다 채널 이름을 붙여 부른다.
#------------------------------------------------------------------
# 등급 판단 사전 낱말 (이 밖의 근거 낱말은 고객 낱말로 봄)
def _keyword_lexicon() -> list:
    profile_policy = active_profile(getattr(_g_classifier, "policy", None))
    if profile_policy is not None:
        return list(profile_policy.keywords or [])
    return list(KEYWORD_LIST)


# -in : response:ClassifyResponse, channel:str = 'response' | 'jobs'
# -out: 가린 새 ClassifyResponse (꺼져 있거나 결과가 없으면 입력 그대로)
def _redact_response(response:ClassifyResponse, channel:str) -> ClassifyResponse:
    settings = _load_settings()
    is_enabled = bool((settings.get("EVIDENCE_REDACT") or {}).get("ENABLED"))
    if not is_enabled or response.result is None:
        return response
    redacted = redact_response_dict(response=response.model_dump(mode="json"), channel=channel, settings=settings,
                                    lexicon=_keyword_lexicon())
    return ClassifyResponse(**redacted)


# -in : row:dict = 결과 DB 한 줄 (rationale · processing 이 dict 로 풀린 것), channel:str = 'results_api' | 'web_ui'
def _redact_row(row:Optional[dict], channel:str) -> Optional[dict]:
    return redact_result(body=row, channel=channel, settings=_load_settings(), lexicon=_keyword_lexicon())


# GET /results · /results/{id} 의 채널들 : 웹 화면이 부르면(X-Moai-Ui 머리글) 두 채널 중 하나라도 redact 면 가림
#   => 머리글은 가림을 더할 뿐 뺄 수는 없으므로 누가 붙여도 안전함
def _redact_stored_row(row:dict, ui_header) -> dict:
    redacted = _redact_row(row=row, channel="results_api")
    is_from_ui = isinstance(ui_header, str) and ui_header != ""    # 함수를 바로 부르면 Header 기본 객체가 들어옴
    if is_from_ui:
        redacted = _redact_row(row=redacted, channel="web_ui")
    return redacted


#------------------------------------------------------------------
# 분류 진입점 : 입력 검사 → 유형별 분류 → (성공·실패 모두) 결과 저장
# [bong][2026-12-09] 새로 추가
#   => 예전 문제 1) 성공한 결과만 저장해서 /statistics 의 failed 가 항상 0 이었다.
#   => 예전 문제 2) 일괄 처리의 batch_id 를 한 번도 저장하지 않았다.
#   => 예전 문제 3) 분류 중 예외가 나면 HTTP 500 이 나고, 일괄 처리에서는 배치 전체가 실패했다.
#   => 이 함수는 예외를 밖으로 던지지 않고 항상 ClassifyResponse 를 돌려준다.
# -in : request:ClassifyRequest = 분류 요청
# -option : batch_id:str = 일괄 처리 id (단일 요청이면 None)
# -option : doc_id:str = 문서중앙화 문서 ID (비동기 작업만, default=None)  [bong][2026-12-16] MD-001
# -option : job_id:str = 비동기 작업 ID (비동기 작업만, default=None)      [bong][2026-12-16] MD-001
# -option : content_sha256:str = 이미 계산한 본문 해시 (default=None → 로컬 파일이면 여기서 계산)  [bong][2026-12-16] MD-002
# -out: response:ClassifyResponse = 분류 결과 (오류여도 status=error 응답)
#------------------------------------------------------------------
# [bong][2026-12-16] MD-006 : history_cause · reclassify_batch_id 인자 추가 (재분류 배치 작업이 넘김 → 등급 이력의 원인)
def _classify_and_save(request:ClassifyRequest, batch_id:Optional[str]=None,
                       doc_id:Optional[str]=None, job_id:Optional[str]=None,
                       content_sha256:Optional[str]=None, history_cause:Optional[str]=None,
                       reclassify_batch_id:Optional[str]=None) -> ClassifyResponse:
    # [bong][2026-12-30] MD-045 : 저장 앞까지를 _classify_pipeline 으로 나눔 (시뮬레이션은 저장 없이 판정만)
    request_id = str(uuid4())
    response, response_dict, review, override_source, saved_content_sha256 = _classify_pipeline(
        request=request, request_id=request_id, doc_id=doc_id, content_sha256=content_sha256)

    # 결과 저장 (성공·실패 모두, 일괄 처리면 batch_id 도 함께)
    result_store = get_result_store()
    _keep_doc_type_for_actions(response_dict)   # [bong][2026-12-31] MD-050
    saved_id = result_store.save_result(response_dict, batch_id=batch_id, doc_id=doc_id, job_id=job_id,   # [bong][2026-12-16] doc_id · job_id 함께 저장
                             content_sha256=saved_content_sha256,
                             policy_version=_g_policy_registry.version or None,   # [bong][2026-12-16] MD-006 정책 묶음 지문
                             engine_version=_engine_version(), review=review,
                             options=request.options.model_dump(mode="json"),     # [bong][2026-12-16] MD-006 재분류 때 같은 옵션으로
                             history_cause=history_cause, reclassify_batch_id=reclassify_batch_id)

    # [bong][2026-12-16] 사람 확정을 이어받았으면 이력에 남김 (누가 언제 정한 등급인지 추적)
    if override_source is not None:
        result_store.add_review_history(
            request_id=request_id, action="override_kept", actor="system",
            from_grade=response_dict["result"]["code"], to_grade=review["final_grade"],
            from_status=None, to_status=review["review_status"],
            reason=f"같은 문서의 사람 확정 등급 유지 (request_id={override_source['request_id']})",
        )

    # [bong][2026-12-29] MD-043 : 망 등급 위반이면 경보 (뒤에서 보냄, 실패해도 응답 · 저장은 그대로)
    _send_zone_alert(response=response, doc_id=doc_id, content_sha256=saved_content_sha256)

    # [bong][2026-12-31] MD-050 : 등급별 보호 조치 (줄에 넣기만 함 — 규칙 찾기 · 전송은 뒤에서, 꺼져 있으면 아무것도 안 함)
    if saved_id != -1 and response_dict.get("status") == "success":
        _g_actions.on_result_saved(request_id=request_id, doc_key=doc_id or request.path)

    return response


#------------------------------------------------------------------
# [bong][2026-12-31] MD-050 : 문서유형을 결과 DB 에도 남긴다 (규칙표의 doc_type 조건용)
#   => 지금까지 문서유형은 응답에만 있었다. 보호 조치가 꺼져 있으면 저장 결과가 전과 같음
#------------------------------------------------------------------
def _keep_doc_type_for_actions(response_dict:dict):
    result = response_dict.get("result") or {}
    doc_type = result.get("doc_type") or {}
    if _g_actions.is_enabled() and doc_type.get("status") == "ok":
        short_type = {name: doc_type.get(name) for name in ("id", "name", "group")}
        result["processing"] = {**(result.get("processing") or {}), "doc_type": short_type}


#------------------------------------------------------------------
# [bong][2026-12-30] MD-045 : 판정만 하고 저장하지 않는다 (입력 검사 → 유형별 분류 → 상향 사슬 → 트리아지 → 정책 · 모델 기록)
# => 결과 · 이력 · 경보를 쓰는 것은 _classify_and_save 뿐이다. 여기에 쓰기를 더하면 시뮬레이션이 운영 기록을 바꾸게 되니 넣지 말 것
# -in : request:ClassifyRequest, request_id:str = 요청 ID (표본 검토 추첨에도 씀)
# -option : doc_id · content_sha256 = 같은 문서의 사람 확정을 찾는 열쇠
# -out: (response, response_dict, review, override_source, saved_content_sha256)
#------------------------------------------------------------------
def _classify_pipeline(request:ClassifyRequest, request_id:str, doc_id:Optional[str]=None, content_sha256:Optional[str]=None):
    # 요청 시간 기록
    start_time = time.time()
    response:Optional[ClassifyResponse] = None
    start_call_trace()   # [bong][2026-12-16] MD-006 : 이 요청에서 부른 모델 서버 기록 시작

    try:
        # 1) 입력 경로 검사 (허용 폴더 · 내부망 URL 차단, M8)
        settings = _load_settings()
        path_ok, path_message = validate_source_path(path=request.path, settings=settings)

        if not path_ok:
            response = _error_response(
                request=request, request_id=request_id, start_time=start_time,
                code="PATH_NOT_ALLOWED", message=path_message,
            )
        else:
            # 2) 유형별 분류
            response = _classify_dispatch(request=request, request_id=request_id, start_time=start_time)

    except Exception as e:
        # 3) 예상 못 한 예외 => HTTP 500 대신 오류 응답 (원인 추적용으로 전체 traceback 은 로그에 남김)
        print(f"[error]_classify_and_save=>{e}")
        traceback.print_exc()
        response = _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="INTERNAL_ERROR", message=f"분류 중 예상하지 못한 오류: {e}",
        )

    # [bong][2026-12-16] MD-004 : 택소노미를 요청했는데 문서 · CAD 가 아니라 판정하지 않았으면 그 사실을 남김
    _mark_taxonomy_skipped(request=request, response=response)

    # [bong][2026-12-16] MD-005 : 업무 기본등급 상속 → final_grade · grade_source (성공 결과만, 트리아지보다 먼저)
    business_used = _apply_business_grade(request=request, response=response)   # [bong][2026-12-16] MD-006 조회 여부

    # [bong][2026-12-21] MD-024 : 보존기간 · 처리 권고 (업무 코드 · dc_id · 폴더가 있을 때만, 등급 · 확률은 건드리지 않음)
    _g_retention.apply(request=request, response=response)

    # [bong][2026-12-18] MD-021 : custom 분류체계로 탐지된 탐지기 표시 (+ APPLY_GRADE 면 기본 등급으로 상향, 업무 상속 뒤 · 트리아지 앞)
    _apply_detector_grade(response=response)

    # [bong][2026-12-18] MD-022 : 이미지 유형 예시 기본 등급 상향 (FEWSHOT.RAISE_GRADE 일 때만, 탐지기 뒤 · 트리아지 앞)
    _apply_fewshot_grade(response=response)

    # [bong][2026-12-22] MD-027 : 원본 지문 일치 → 원본 등급으로 상향 (상향만, 다른 상향들 뒤 · 트리아지 앞, code · probs 불변)
    _g_fingerprint.apply_grade(response=response)

    # [bong][2026-12-29] MD-044 : 비밀값이 있으면 상향 (공표 원문 O 제안보다 먼저 — 비밀값이 든 문서를 O 로 제안하지 않게)
    _apply_secret_grade(response=response)

    # [bong][2026-12-24] MD-034 : 공표 원문과 겹친 S 문서에 '제안 등급 O' (등급 · 확률은 그대로, 모든 상향 뒤 · 트리아지 앞)
    _g_fingerprint.apply_public(response=response)

    # [bong][2026-12-21] MD-023 : 문서유형 등급 힌트 ↔ 최종 등급 비교 · 근거 문장 (등급은 바꾸지 않음, 상향들 뒤 · 트리아지 앞)
    doc_type_module.apply_hint_to_response(response=response)

    # [bong][2026-12-28] MD-039 : 파일에 이미 붙은 라벨 읽기 (등급 · 확률은 그대로, 최종 등급이 정해진 뒤 · 트리아지 앞, 꺼져 있으면 아무것도 안 함)
    _attach_existing_labels(request=request, response=response)

    # [bong][2026-12-17] MD-015 : 요청 옵션의 정보시스템 · 저장소 태그를 응답에도 (성공 · 실패 모두, 없으면 null)
    response.system_id = request.options.system_id
    response.repository = request.options.repository

    # 4) 저장할 dict
    response_dict = response.model_dump(mode="json")   # mode="json" : Enum 을 'success' 같은 문자열로 바꿔서 저장
    #==============================================================
    # [bong][2026-12-16] MD-002 : 분류에 성공한 로컬 파일은 본문 sha256 · 정책 버전 · 엔진 버전을 함께 저장
    #   => 라벨 묶음 · 해시 조회(GET /label/by-hash)의 기준값. URL 입력은 원본 파일이 없어 NULL.
    #==============================================================
    saved_content_sha256 = None
    is_success = response_dict.get("status") == "success"
    if is_success:
        saved_content_sha256 = _content_sha256_of(path=request.path, known_sha256=content_sha256)

    #==============================================================
    # [bong][2026-12-16] MD-003 : 저장 직전 트리아지 (성공 결과만) → 응답 · 저장에 review 필드
    #   => 같은 문서를 사람이 이미 정했으면 그 등급을 유지하고 새 판정은 참고로만 남김 (US3)
    #==============================================================
    review = None
    override_source = None
    if is_success:
        review, override_source = _triage_for_save(response=response, request_id=request_id,
                                                   doc_id=doc_id, content_sha256=saved_content_sha256)
        review = _apply_zone_check(response=response, response_dict=response_dict, review=review)   # [bong][2026-12-29] MD-043
        if review is not None:
            _apply_review_to_response(response=response, response_dict=response_dict, review=review)
        # [bong][2026-12-16] MD-005 : 사람 확정 등급을 이어받았으면 출처는 사람 (업무 상속보다 우선, plan 결정 6)
        if override_source is not None:
            response.result.grade_source = SOURCE_MANUAL
            response_dict["result"]["grade_source"] = SOURCE_MANUAL
            _g_fingerprint.withdraw_public(response=response, response_dict=response_dict)   # [bong][2026-12-24] MD-034
            # [bong][2026-12-28] MD-039 : 최종 등급이 사람 확정 등급으로 바뀌었으므로 그 등급과 다시 견줌 (검토 상태는 그대로, FR-008)
            if response.result.existing_labels:
                response.result.existing_labels, _label_grade = compare_labels(labels=response.result.existing_labels,
                                                                               final_code=review["final_grade"])
                response_dict["result"]["existing_labels"] = response.result.existing_labels

    # [bong][2026-12-16] MD-006 : 어떤 정책 · 모델로 판정했는지 응답 processing 에 채움 (적용된 구성 요소만)
    _stamp_policy_and_models(request=request, response=response, response_dict=response_dict,
                             review=review, business_used=business_used)

    # [bong][2026-12-22] MD-026 : 구간 요약을 processing 에 넣어 저장 (발췌 글은 빼고, 꺼져 있으면 아무것도 안 함)
    text_chunk_judge.store_document_info(response_dict=response_dict)
    # [bong][2026-12-24] MD-028 : 정책 이름 · 등급 이름을 저장 결과에도 (공공 기준이면 아무것도 안 함)
    result_dict = response_dict.get("result") or {}
    if result_dict.get("display") is not None:
        result_dict["processing"] = {**(result_dict.get("processing") or {}), "display": result_dict["display"]}
    # [bong][2026-12-24] MD-034 : 공표 원문 제안도 processing 에 넣어 저장 (겹침이 없으면 아무것도 안 함)
    _g_fingerprint.store_public_info(response_dict=response_dict)
    # [bong][2026-12-28] MD-039 : 기존 라벨도 processing 에 넣어 저장 (꺼져 있으면 칸이 없어 아무것도 안 함)
    label_info = {key: result_dict[key] for key in ("existing_labels", "existing_labels_note", "zone_check", "secrets", "secrets_note") if key in result_dict}   # [bong][2026-12-29] MD-043 zone_check
    if label_info:
        result_dict["processing"] = {**(result_dict.get("processing") or {}), **label_info}

    return response, response_dict, review, override_source, saved_content_sha256


#------------------------------------------------------------------
# [bong][2026-12-30] MD-045 : 이 요청에서 쓸 문서 판정기 (시뮬레이션 중이면 후보, 아니면 _g_classifier)
#------------------------------------------------------------------
def _active_classifier():
    simulation = _g_simulation.get()
    if simulation is not None:
        return simulation["classifier"]
    return _g_classifier


#------------------------------------------------------------------
# source_type 에 따라 문서 / 이미지 / 동영상 분류 함수로 보낸다.
# [bong][2026-12-09] 예전 classify() 앞부분을 떼어 낸 함수
# -in : request:ClassifyRequest = 분류 요청
# -in : request_id:str = 요청 id
# -in : start_time:float = 요청 시작 시각
# -out: response:ClassifyResponse = 분류 결과
#------------------------------------------------------------------
# [bong][2026-12-16] MD-011 : allow_container 인자 추가 — 컨테이너 하위 항목을 분류할 때는 False (이미 풀었으므로 다시 감지하지 않음)
def _classify_dispatch(request:ClassifyRequest, request_id:str, start_time:float,
                       allow_container:bool=True) -> ClassifyResponse:
    source_type = request.source_type

    #==============================================================
    # [bong][2026-12-16] MD-011 압축파일 · 이메일 : zip · 7z · eml · msg 면 풀어서 항목마다 다시 이 함수로 분류
    #   => zip 매직이어도 문서 표지가 있으면(docx · hwpx · FCStd …) 컨테이너가 아님 (지금 동작 그대로)
    #   => 확장자만 .zip 으로 바꾼 docx 는 문서로 분류하고 근거에 '확장자와 내용 형식 불일치' 를 적음
    #==============================================================
    if allow_container and source_type != SourceType.VIDEO:
        container_route = _detect_container_route(request=request)
        if container_route is not None:
            # [bong][2026-12-24] MD-028 : 정책 프로파일(PoC)은 압축 · 메일도 받지 않음 (안의 그림 · 도면을 빼고 '일반' 이라고 답할 수 있어서)
            blocked_response = _profile_unsupported(request, request_id, start_time, feature="container")
            if blocked_response is not None:
                return blocked_response
            return _classify_container(request=request, request_id=request_id, start_time=start_time,
                                       detection=container_route)

    #==============================================================
    # [bong][2026-12-15] CAD 파일 : source_type=cad 이거나, 문서 · 이미지로 보냈어도 확장자가 CAD 면 CAD 블록으로
    #   => 예전에는 .dwg 를 document 로 보내면 문서 파서가 읽지 못해 '글 추출 실패' 가 났다.
    #==============================================================
    is_cad_request = source_type == SourceType.CAD

    # [bong][2026-12-15] 읽지 못하는 상용 CAD 원본(SolidWorks · CATIA · Inventor …)은 무엇으로 내보낼지 알려 줌
    #   => 문서 · 이미지로 보냈어도 같은 안내 (예전에는 문서 파서로 가서 엉뚱한 '추출 실패' 가 났음)
    unsupported_cad_hint = native_cad_hint(request.path)
    # [bong][2026-12-24] MD-028 : 정책 프로파일이면 CAD 원본 안내보다 먼저 거부
    is_cad_input = is_cad_request or bool(unsupported_cad_hint) or is_cad_path(request.path)
    if is_cad_input:
        blocked_response = _profile_unsupported(request, request_id, start_time, feature="cad")
        if blocked_response is not None:
            return blocked_response
    is_native_cad_sent = source_type in (SourceType.CAD, SourceType.DOCUMENT, SourceType.IMAGE) and bool(unsupported_cad_hint)
    if is_native_cad_sent:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="UNSUPPORTED_FORMAT", message=unsupported_cad_hint,
        )

    is_cad_file_sent_as_other = source_type in (SourceType.DOCUMENT, SourceType.IMAGE) and is_cad_path(request.path)
    if is_cad_request or is_cad_file_sent_as_other:
        return _classify_cad(request, request_id, start_time)

    #==============================================================
    # [bong][2026-12-17] MD-017 음성 : source_type=audio 이거나, 문서 · 동영상으로 보냈어도 음성 파일 · 소리만 든 영상이면 음성 경로로
    #   => 예전에는 .mp3 를 document 로 보내면 '글 추출 실패', video 로 보내면 '장면 추출 실패(1001)' 로 끝났다.
    #   => 목록 밖 음성 형식(.vox 등)은 UNSUPPORTED_FORMAT + 지원 목록, 확장자만 음성이고 내용이 문서면 문서로 (근거에 불일치)
    #==============================================================
    audio_route = _detect_audio_route(request=request)

    # [bong][2026-12-24] MD-028 : 음성 · 이미지 · 동영상 (문서로 보냈어도 내용이 음성이면 막음)
    blocked_feature = ""
    if audio_route is not None and audio_route["route"] != "document_mismatch":
        blocked_feature = "audio"
    elif source_type in (SourceType.IMAGE, SourceType.VIDEO):
        blocked_feature = source_type.value
    if blocked_feature:
        blocked_response = _profile_unsupported(request, request_id, start_time, feature=blocked_feature)
        if blocked_response is not None:
            return blocked_response

    #==============================================================
    # [bong][2026-12-18] MD-019 1단계 : 리눅스(vllm) 백엔드에서 못 하는 경로는 분명한 오류로 (FR-007, T010)
    #   => 음성 · 동영상 = 맥 전용 mlx_whisper 받아쓰기, 이미지 · 동영상 = VLM(8085) — VLM_BASE_URL 이 비었으면 없음
    #   => mlx 백엔드는 이 검사를 건너뛴다 (예전 동작 그대로)
    #==============================================================
    needs_stt = source_type == SourceType.VIDEO or (audio_route is not None and audio_route["route"] == "audio")
    needs_vlm = source_type in (SourceType.IMAGE, SourceType.VIDEO)
    unsupported_message = _backend_unsupported_message(needs_stt=needs_stt, needs_vlm=needs_vlm)
    if unsupported_message:
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code="BACKEND_UNSUPPORTED", message=unsupported_message,
                               detail=f"MODELS.LLM_BACKEND={_g_llm_backend} — 1단계는 문서 · 텍스트 판정만 지원합니다.")

    if audio_route is not None:
        route_kind = audio_route["route"]
        #-------------------------------------------------------------------
        if route_kind == "unsupported":
            return _error_response(request=request, request_id=request_id, start_time=start_time,
                                   code="UNSUPPORTED_FORMAT", message=audio_route["message"])
        #-------------------------------------------------------------------
        elif route_kind == "document_mismatch":
            return _classify_audio_mismatched_document(request=request, request_id=request_id, start_time=start_time,
                                                       audio_route=audio_route)
        #-------------------------------------------------------------------
        elif route_kind == "audio":
            return _classify_audio(request=request, request_id=request_id, start_time=start_time, audio_route=audio_route)

    #-------------------------------------------------------------------
    if source_type == SourceType.IMAGE:
        # 이미지 : VLM 직접 판정
        return _classify_image(request, request_id, start_time)
    #-------------------------------------------------------------------
    elif source_type == SourceType.VIDEO:
        # 동영상 : 워커 추출 → VLM 장면 설명 → LLM logits 판정
        return _classify_video(request, request_id, start_time)
    #-------------------------------------------------------------------
    elif source_type == SourceType.DOCUMENT:
        # 문서 : 파싱 → 글 추출 → LLM logits 판정
        return _classify_document(request, request_id, start_time)
    #-------------------------------------------------------------------
    else:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="UNSUPPORTED_FORMAT", message=f"source_type={source_type.value}는 지원되지 않습니다.",
        )


#------------------------------------------------------------------
# [bong][2026-12-18] MD-019 지금 백엔드에서 이 경로를 쓸 수 없으면 그 이유를 돌려준다. (쓸 수 있으면 '')
# => mlx(맥) 백엔드는 늘 '' — 예전 동작 그대로
# -in : needs_stt:bool = 음성 받아쓰기(mlx_whisper)가 필요한 경로인지 (음성 · 동영상)
# -in : needs_vlm:bool = VLM(이미지 · 장면) 서버가 필요한 경로인지 (이미지 · 동영상)
# -out: message:str = '이 백엔드(vllm)에서는 …을 지원하지 않습니다 …' 또는 ''
#------------------------------------------------------------------
def _backend_unsupported_message(needs_stt:bool, needs_vlm:bool) -> str:
    profile = _g_llm_profile
    if profile is None or _g_llm_backend == "mlx":
        return ""

    # 1) 받아쓰기 : 프로파일 SUPPORTS_STT=false 면 없음
    missing_parts:list = []
    if needs_stt and not profile.supports_stt:
        missing_parts.append("음성 받아쓰기(mlx_whisper, 맥 전용)")

    # 2) VLM : settings MODELS.VLM_BASE_URL 이 비었으면 없음
    vlm_base_url = str((_load_settings().get("MODELS") or {}).get("VLM_BASE_URL") or "").strip()
    if needs_vlm and not vlm_base_url:
        missing_parts.append("VLM 서버(MODELS.VLM_BASE_URL 비어 있음)")

    if not missing_parts:
        return ""
    return f"이 백엔드({_g_llm_backend})에서는 지원하지 않는 요청입니다 — 필요한 것: {', '.join(missing_parts)}"


#==============================================================
# [bong][2026-12-15] CAD 분류 핸들러
#   추출(워커) → 글은 LLM · 그림은 VLM → 더 엄한 등급 → 응답
#   실제 처리는 src/cad/cad_classifier.py 의 classify_cad() 가 하고, 여기서는 응답만 만든다.
# -in : request:ClassifyRequest = 분류 요청
# -in : request_id:str = 요청 id
# -in : start_time:float = 요청 시작 시각
# -out: response:ClassifyResponse = 분류 결과
#==============================================================
def _classify_cad(request:ClassifyRequest, request_id:str, start_time:float) -> ClassifyResponse:
    settings = _load_settings()

    # 1) 판정 (추출 · LLM/VLM · 작업 폴더 정리까지)
    outcome, error_code, error_message = classify_cad(
        path=request.path,
        settings=settings,
        llm_classifier=_active_classifier(),   # [bong][2026-12-30] MD-045
        vlm_classifier=_g_vlm_classifier,
        llm_ready_check=_check_llm_ready,
        item_estimator=_g_item_estimator,   # [bong][2026-12-15] 세부 호수 추정 (그림이 판정 중에만 있어서 안에서 함)
        policy=_g_policy,                   # [bong][2026-12-16] MD-010 표시 사전(CAD_MARKING_*)을 워커에 넘김
    )
    if error_code:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code=error_code, message=error_message,
        )

    # 2) 응답 구성
    elapsed_ms = int((time.time() - start_time) * 1000)

    # [bong][2026-12-15] 세부 호수 추정 반영
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=outcome["primary_reason"], detail=outcome["detail"], estimate=outcome.get("item_estimate"),
    )
    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=outcome["policy_item"],
        keywords=outcome["keywords"],
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(outcome.get("item_estimate")),   # [bong][2026-12-17] MD-016 기관 세부항목
    )

    processing = ProcessingInfo(
        extracted_text_length=outcome["extracted_text_length"],
        pages_processed=0,
        # [bong][2026-12-15] 'vlm_combined'(그림 + 글 통합 판정)도 그림을 본 것으로 셈
        frames_analyzed=1 if ("vlm" in outcome["used"] or "vlm_combined" in outcome["used"]) else 0,   # 미리보기 그림 1장을 VLM 으로 봤으면 1
        audio_transcribed=False,
        embedding_matched_docs=0,
        cad=outcome.get("cad"),   # [bong][2026-12-16] MD-008 : DWG 백엔드 · 미리보기 정보
    )

    return ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=outcome["label"],
            code=outcome["code"],
            confidence=outcome["confidence"],
            probs=outcome["probs"],
            rationale=rationale,
            processing=processing,
            taxonomy_result=_run_taxonomy(request=request, text=outcome.get("material_text", "")),   # [bong][2026-12-16] MD-004
            doc_type=_run_doc_type(request=request, text="", file_kind="cad"),   # [bong][2026-12-21] MD-023 CAD → 도면 고정 (모델 호출 없음)
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )


#------------------------------------------------------------------
# [bong][2026-12-29] MD-041 : 문서에 적힌 등급 표시('대외비' · '비공개(5호)')를 찾는다. 등급 · 확률은 바꾸지 않음
#   => 정책 프로파일(영업비밀 등)은 등급 뜻이 달라('대외비' = S) 그 정책 파일에 사전이 있을 때만 찾음
# -in : doc:dict = 파싱 결과 또는 {'format':'direct_text','raw_text':…}, settings:dict
# -option : path:str = 원본 파일 경로 (docx 머리말 · 꼬리말을 직접 읽음)
# -out: text_markings:dict|None (꺼짐 · 표시 없음 · 오류면 None — 분류는 그대로 진행)
#------------------------------------------------------------------
def _find_text_markings(doc:dict, settings:dict, path:str = "") -> Optional[dict]:
    if not (settings.get("DOC_MARKING") or {}).get("ENABLED"):
        return None
    try:
        policy = getattr(_g_classifier, "policy", None) or _g_policy
        is_profile_without_words = active_profile(policy) is not None and policy.doc_marking_keywords is None
        if is_profile_without_words:
            return None
        doc = {**doc, "margins": read_docx_margins(path)}
        return extract_doc_markings(doc=doc, marking_settings=load_doc_marking_settings(settings),
                                    config=load_doc_marking_config(policy=policy))
    except Exception as e:
        print(f"[warn]_find_text_markings=>{type(e).__name__}")
        return None


#------------------------------------------------------------------
# 문서에서 분류할 글을 뽑는다. (로딩 → 텍스트 파일이면 바로 사용, 아니면 파싱)
# [bong][2026-12-09] 예전 classify() 의 문서 처리 부분을 떼어 내고 아래를 고침
#   - URL 로 받은 임시 파일을 다 쓰면 지움 (M9)
#   - 텍스트 파일(txt·md 등)도 MAX_DOC_CHARS 로 자름 (M4) => 예전에는 통째로 LLM 에 보내 문맥 한도를 넘김
#   - options.max_pages 를 실제로 적용 (M1)
#   - '글이 충분한가' 기준을 100자 → LIMITS.MIN_DOC_CHARS(기본 20자)로 낮춤 (M4)
#     => 예전에는 80자짜리 짧은 공문도 '스캔 이미지 문서'라며 거부했다
#   - 다운로드 크기 한도·임시 폴더를 settings 에서 읽음 (M1 · M9)
# -in : request:ClassifyRequest = 분류 요청
# -in : settings:dict = settings.yaml 전체
# -out: doc_text:str = 분류할 글 (실패하면 "")
# -out: stats:dict = 추출 통계 {'format', 'char_count', 'truncated', 'pages', ...}
# -out: error_code:str = "" 이면 성공, 그 외 'DL_ERROR' 등 오류 코드
# -out: error_message:str = 오류 메시지
# [bong][2026-12-22] MD-026 · MD-027 공통 : keep_full 추가 (기본은 예전과 같음)
# -option : keep_full = True 면 자르지 않은 전체 글도 stats 에 담음 (default=False)
#           => stats['full_text'] = 전체 글, stats['spans'] = 블록 위치 목록(전체 글 기준, 텍스트 파일이면 한 덩어리 · page None)
#           => doc_text(돌려주는 첫 값)는 keep_full 과 관계없이 지금처럼 앞 MAX_DOC_CHARS 글자
#           => full_text 는 원문이므로 응답 · DB · 로그에 남기지 말 것
# -option : full_max_pages = 전체 글을 읽을 쪽 상한 (0이면 제한 없음)
#------------------------------------------------------------------
def _extract_document_text(request:ClassifyRequest, settings:dict, keep_full:bool=False, full_max_pages:int=0):
    doc_text:str = ""
    stats:dict = {}

    # 설정값 읽기
    limits = settings.get("LIMITS", {})
    max_chars:int = limits.get("MAX_DOC_CHARS", 1500)                   # LLM 에 넣을 최대 글자 수
    min_chars:int = limits.get("MIN_DOC_CHARS", 20)                     # 이보다 짧으면 '글 없음'으로 봄
    max_download_mb:int = limits.get("MAX_DOWNLOAD_MB", 500)            # URL 다운로드 최대 크기 (MB)
    max_download_bytes:int = max_download_mb * 1024 * 1024              # MB → bytes
    tmp_dir:str = settings.get("DOWNLOAD", {}).get("TMP_DIR", "/tmp/moai_decide")   # 다운로드 임시 폴더

    # 요청 옵션의 max_pages (없거나 0 이하이면 settings 값)
    max_pages:int = request.options.max_pages
    if max_pages <= 0:
        max_pages = limits.get("MAX_PAGES", 20)

    # 1) 문서 로딩 (URL 이면 다운로드한 임시 파일 경로가 local_path)
    text_content, local_path, file_size, load_error = load_document(
        request.path, tmp_dir=tmp_dir, max_bytes=max_download_bytes,
    )
    if load_error != 0:
        error_code_map = {
            1001: ("DL_ERROR", "다운로드 실패"),
            1002: ("DL_ERROR", f"파일 용량 초과 (최대 {max_download_mb}MB)"),
            2001: ("PATH_NOT_FOUND", "파일을 찾을 수 없음"),
            2002: ("EXTRACTION_ERROR", "파일 읽기 실패"),
        }
        code, message = error_code_map.get(load_error, ("EXTRACTION_ERROR", "알 수 없는 로딩 오류"))
        return "", {}, code, message

    is_downloaded_temp = is_url(request.path)   # URL 로 받은 임시 파일인지 (다 쓰면 지워야 함)

    try:
        #==============================================================
        # 2-A) 텍스트 파일 (txt, md, csv, json, html 등) → 읽은 글을 그대로 사용
        #==============================================================
        if text_content and text_content.strip():
            full_text = text_content.strip()
            whole_text = full_text   # [bong][2026-12-22] 자르기 전 전체 글 (keep_full 용)
            is_truncated = False
            if max_chars > 0 and len(full_text) > max_chars:
                full_text = full_text[:max_chars]   # 앞에서부터 max_chars 글자만
                is_truncated = True

            doc_text = full_text
            stats = {"format": "direct_text", "char_count": len(doc_text), "truncated": is_truncated, "pages": 0}
            if keep_full:   # [bong][2026-12-22] 텍스트 파일은 쪽 · 블록이 없으므로 한 덩어리
                stats["full_text"] = whole_text
                stats["spans"] = [{"start": 0, "end": len(whole_text), "page": None, "type": "text"}]
            stats["secret_scan"] = _scan_secrets(text=whole_text)   # [bong][2026-12-29] MD-044 (판정은 앞부분만 봐도 전체를 훑음)
            stats["text_markings"] = _find_text_markings(doc={"format": "direct_text", "raw_text": whole_text}, settings=settings)   # [bong][2026-12-29] MD-041

        #==============================================================
        # 2-B) 이진 파일 (pdf, docx 등) → Struct-DocParse-OCR-rust 로 파싱
        #==============================================================
        elif local_path and os.path.exists(local_path):
            lib_dir = settings.get("DOCPARSER", {}).get("LIB_DIR", "")   # 문서 파서 라이브러리 폴더

            if lib_dir:
                doc, parse_error = parse_document(local_path, lib_dir=lib_dir)
            else:
                doc, parse_error = parse_document(local_path)   # settings 에 없으면 doc_parser 기본 경로

            if parse_error != 0:
                return "", {}, "EXTRACTION_ERROR", f"문서 파싱 실패 (code={parse_error})"

            # 앞 max_pages 쪽까지만, max_chars 글자까지만 추출
            doc_text, stats = extract_text(doc, max_chars=max_chars, max_pages=max_pages)
            if keep_full:   # [bong][2026-12-22] 같은 파싱 결과에서 전체 글을 한 번 더 모음 (다시 파싱하지 않음)
                whole_text, whole_stats = extract_text(doc, max_chars=0, max_pages=full_max_pages, keep_spans=True)
                stats["full_text"] = whole_text
                stats["spans"] = whole_stats["spans"]
            if _g_secret_rules is not None:   # [bong][2026-12-29] MD-044 : 쪽 · 글자 제한 없이 전체 글을 훑음 (키는 뒤쪽 붙임에 있기 쉬움)
                secret_text, secret_stats = extract_text(doc, max_chars=0, max_pages=0, keep_spans=True)
                stats["secret_scan"] = _scan_secrets(text=secret_text, spans=secret_stats["spans"])
            stats["text_markings"] = _find_text_markings(doc=doc, settings=settings, path=local_path)   # [bong][2026-12-29] MD-041 (판정 글에서 빠지는 머리말 · 꼬리말도 봄)

    finally:
        # 3) URL 로 받은 임시 파일은 다 썼으므로 지움 (디스크가 계속 차는 문제, M9)
        if is_downloaded_temp and local_path and os.path.exists(local_path):
            os.remove(local_path)
            print(f"*임시 파일 삭제: {local_path}")

    # 4) 글이 너무 짧으면 오류 (지원하지 않는 형식, 빈 문서, OCR 실패 등)
    if len(doc_text.strip()) < min_chars:
        message = f"문서에서 분류할 글을 충분히 추출하지 못했습니다 ({len(doc_text.strip())}자 < 최소 {min_chars}자)."
        return "", stats, "EXTRACTION_ERROR", message

    return doc_text, stats, "", ""


#------------------------------------------------------------------
# 문서를 C/S/O 로 분류한다. (글 추출 → LLM logits 판정 → 응답 구성)
# [bong][2026-12-09] 예전 classify() 의 문서 처리 부분을 떼어 낸 함수 (결과 저장은 _classify_and_save 가 함)
# -in : request:ClassifyRequest = 분류 요청
# -in : request_id:str = 요청 id
# -in : start_time:float = 요청 시작 시각
# -out: response:ClassifyResponse = 분류 결과
#------------------------------------------------------------------
#------------------------------------------------------------------
# [bong][2026-12-15] 세부 호수를 추정한다 (참고용). 꺼져 있거나 공개(O)면 None.
# -in : grade:str = 'secure', text:str = 자료 글, kind:str = '문서'
# -option : image_b64 · mime_type = 함께 볼 그림
# -out: estimate:dict 또는 None (ItemEstimator.estimate 결과)
#------------------------------------------------------------------
def _run_item_estimate(grade:str, text:str, kind:str, image_b64:Optional[str]=None, mime_type:str="image/png"):
    if _g_item_estimator is None or grade == "open":
        return None
    return _g_item_estimator.estimate(grade=grade, text=text, kind=kind, image_b64=image_b64, mime_type=mime_type)


#------------------------------------------------------------------
# [bong][2026-12-15] 동영상 세부 호수 추정에 줄 글을 만든다. (제목 + 전체 장면 설명 + 장면별 설명 + 대사)
# -in : video_title:str, mosaic_description:str, scene_details:list[{'description':…}], transcript:list[{'text':…}]
# -out: material:str
#------------------------------------------------------------------
def build_video_material(video_title:str, mosaic_description:str, scene_details:list, transcript:list) -> str:
    lines:list = []
    if video_title:
        lines.append(f"[제목] {video_title}")
    if mosaic_description:
        lines.append(f"[전체 장면] {mosaic_description}")
    for index, scene in enumerate(scene_details, 1):
        description = scene.get("description", "") if isinstance(scene, dict) else str(scene)
        if description:
            lines.append(f"[장면 {index}] {description}")
    speech_parts:list = []
    for segment in transcript:
        speech_parts.append(segment.get("text", ""))
    speech = " ".join(speech_parts).strip()
    if speech:
        lines.append(f"[대사] {speech}")
    return "\n".join(lines)


def _classify_document(request:ClassifyRequest, request_id:str, start_time:float) -> ClassifyResponse:
    settings = _load_settings()

    # 1) 글 추출
    # [bong][2026-12-22] MD-026 : 구간 판정이 켜져 있으면 전체 글도 함께 (쪽 상한은 judge_document 가 적용)
    # [bong][2026-12-22] MD-027 : 사용 중인 원본 지문이 있을 때도 전체 글을 받음 (판정에 쓰는 doc_text 는 그대로 앞부분)
    # => 둘 다 켜져 있으면 쪽 제한 없이 한 번만 뽑고, 각 기능이 자기 쪽 상한으로 잘라 쓴다.
    chunk_settings = text_chunk_judge.load_doc_chunk_settings(settings=settings)
    chunk_settings["KEEP_POSITIONS"] = section_view.merge_section_settings(settings)["ENABLED"]   # [bong][2026-12-29] MD-042
    chunk_settings.update(_g_chunk_overrides.get() or {})                                          # [bong][2026-12-29] MD-042
    is_fingerprint_on = _g_fingerprint.is_active()
    full_max_pages:int = 0 if chunk_settings["ENABLED"] else _g_fingerprint.max_pages()
    if _g_fingerprint.is_public_active():   # [bong][2026-12-24] MD-034 : 쪽 상한에 잘렸는지 알려고 전체를 받아 아래에서 자름
        full_max_pages = 0
    doc_text, extraction_stats, error_code, error_message = _extract_document_text(
        request=request, settings=settings,
        keep_full=chunk_settings["ENABLED"] or is_fingerprint_on, full_max_pages=full_max_pages)

    # [bong][2026-12-22] MD-027 : 지문과 견줄 글을 판정 '전'에 챙겨 둠
    # => 구간 판정(judge_document)이 extraction_stats 의 full_text · spans 를 꺼내 지우므로, 뒤에서 찾으면 없다.
    fingerprint_text:Optional[str] = None
    is_fingerprint_text_cut:bool = False   # [bong][2026-12-24] MD-034 : 뒤쪽을 못 견줬으면 O 를 제안하지 않음
    if is_fingerprint_on and extraction_stats.get("full_text"):
        fingerprint_text, _spans, is_fingerprint_text_cut = text_chunk_judge.limit_pages(
            text=extraction_stats["full_text"], spans=extraction_stats.get("spans", []), max_pages=_g_fingerprint.max_pages())
    if error_code:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code=error_code, message=error_message,
        )

    # 2) LLM 분류기 확인
    llm_classifier = _active_classifier()   # [bong][2026-12-30] MD-045
    if llm_classifier is None:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message="LLM 분류기가 초기화되지 않았습니다. 서버 로그를 확인하세요.",
            detail="LLM 서버(http://localhost:8082)가 켜져 있는지, cso_policy.yaml이 올바른지 확인하세요.",
        )

    # [bong][2026-12-09] LLM 점검 확인 — 어댑터가 안 붙은 서버로 판정하지 않도록 (BLOCK_ON_FAIL=true 일 때 막음)
    llm_allowed, llm_check_message = _check_llm_ready()
    if not llm_allowed:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message="LLM 분류 서버 점검 실패로 분류하지 않았습니다.",
            detail=llm_check_message,
        )

    # 3) 분류 실행 (근거 포함)
    judged_text = doc_text   # [bong][2026-12-22] MD-026 : 세부 호수 추정에 줄 글 (구간 판정이면 결정 구간)
    if chunk_settings["ENABLED"]:
        #==============================================================
        # [bong][2026-12-22] MD-026 긴 문서 구간 판정 (1,500자 이하면 통째 판정도 함께 해서 지금보다 등급이 낮아지지 않음)
        #==============================================================
        max_pages = text_chunk_judge.resolve_max_pages(requested_pages=request.options.max_pages,
                                                       default_pages=ClassifyOptions.model_fields["max_pages"].default,
                                                       chunk_settings=chunk_settings)
        classify_result, classify_error = text_chunk_judge.judge_document(
            extraction_stats=extraction_stats, llm_classifier=llm_classifier, chunk_settings=chunk_settings,
            max_doc_chars=int((settings.get("LIMITS") or {}).get("MAX_DOC_CHARS", 1500)), max_pages=max_pages)
        judged_text = classify_result.get("judged_text", doc_text)
    else:
        classify_result, classify_error = llm_classifier.classify_with_rationale(doc_text)
    if classify_error != 0:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message=f"LLM 분류 실패 (code={classify_error})",
            detail=_classifier_error_detail(classify_error=classify_error),   # [bong][2026-12-18] MD-019 : 백엔드 점검 실패면 이유
        )

    # 4) 응답 구성
    elapsed_ms = int((time.time() - start_time) * 1000)

    # rationale 구조체 생성
    rationale_data = classify_result.get("rationale", {})
    detail = rationale_data.get("detail", "")
    if extraction_stats.get("truncated"):
        # [bong][2026-12-09] 앞부분만 보고 판정했다는 사실을 근거에 밝힘 (뒤쪽 내용은 판정에 안 들어감)
        detail += f" | 문서가 길어 앞 {extraction_stats.get('char_count', 0)}자만 보고 판정함"

    # [bong][2026-12-15] 세부 호수 추정 (참고용) — 본문을 VLM 에 글로만 줌
    item_estimate = _run_item_estimate(grade=classify_result["grade"], text=judged_text, kind="문서")   # [bong][2026-12-22] MD-026 결정 구간 글
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=rationale_data.get("primary_reason", ""), detail=detail, estimate=item_estimate,
    )

    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=rationale_data.get("policy_item", "O"),
        keywords=rationale_data.get("keywords", []),
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(item_estimate),   # [bong][2026-12-17] MD-016 기관 세부항목
    )

    # processing 구조체 생성
    processing = ProcessingInfo(
        extracted_text_length=extraction_stats.get("char_count", len(doc_text)),
        pages_processed=extraction_stats.get("pages", 0),
        frames_analyzed=0,
        audio_transcribed=False,
        embedding_matched_docs=0,
        text_markings=extraction_stats.get("text_markings"),   # [bong][2026-12-29] MD-041
    )

    # [bong][2026-12-22] MD-013 : 판정에 쓴 글의 임베딩 저장 (CLUSTER.EMBED_ENABLED 일 때만, 실패해도 분류는 그대로)
    if _g_simulation.get() is None:   # [bong][2026-12-30] MD-045 : 시뮬레이션은 군집 벡터를 남기지 않음
        _g_cluster.store_embedding(request_id=request_id, text=doc_text)

    # [bong][2026-12-24] MD-034 : 기밀 원본(MD-027)과 공표 원문을 한 번에 견줌
    source_match, public_match = _g_fingerprint.match_all(request_id=request_id, full_text=fingerprint_text,
                                                          is_cut=is_fingerprint_text_cut)

    # 최종 응답
    # [bong][2026-12-29] MD-044 : 근거 · 발췌에 섞인 비밀값을 가리고 유형 · 건수만 붙임 (꺼져 있으면 그대로)
    return _attach_secrets(scan=extraction_stats.get("secret_scan"), response=ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=classify_result["grade"],
            code=classify_result["code"],
            confidence=classify_result["confidence"],
            probs=classify_result["probs"],
            rationale=rationale,
            processing=processing,
            taxonomy_result=_run_taxonomy(request=request, text=doc_text),   # [bong][2026-12-16] MD-004 (추출한 글 재사용)
            doc_type=_run_doc_type(request=request, text=doc_text, file_kind="document"),   # [bong][2026-12-21] MD-023 (같은 글 재사용)
            document=classify_result.get("document"),   # [bong][2026-12-22] MD-026 (꺼짐이면 None → 응답에 칸 없음)
            fingerprint=source_match,     # [bong][2026-12-22] MD-027
            display=_display_of(classify_result["code"]),   # [bong][2026-12-24] MD-028 (공공 기준이면 None → 칸 없음)
            public_match=public_match,    # [bong][2026-12-24] MD-034 (제안 등급은 상향이 끝난 뒤 apply_public 이 채움)
        ),
        error=None,
        elapsed_ms=int((time.time() - start_time) * 1000),   # [bong][2026-12-16] 택소노미 판정 시간까지 포함
    ))


#######################################################################################################
# [bong][2026-12-29] MD-044 인증정보 · 암호키 노출 탐지 (규칙은 src/classifier/secret_detector.py)
#   => 흐름 : 전체 글 훑기(_scan_secrets) → 근거 가림 · 요약(_attach_secrets) → 최종 등급 상향(_apply_secret_grade) → 트리아지 secret_detected
#######################################################################################################

#------------------------------------------------------------------
# 규칙을 읽어 준비하고 정책 지문에 넣는다. (꺼져 있으면 규칙 None, 지문 그대로)
# -in : raw_rules = cso_policy.yaml 의 SECRET_RULES (없으면 내장 기본값)
# -out: 없음 (틀리면 ValueError → 서버가 시작하지 않음 · 다시 읽기는 이전 규칙 유지)
#------------------------------------------------------------------
def _load_secret_rules(settings:dict, raw_rules):
    global _g_secret_rules
    detect_settings = merge_secret_settings(settings)
    if not detect_settings["ENABLED"]:
        _g_secret_rules = None
        _g_policy_registry.unregister("secret_rules")
        return
    rules = build_secret_rules(raw_rules=raw_rules, detect_settings=detect_settings)
    _g_secret_rules = rules
    _g_policy_registry.register_settings(name="secret_rules", values=fingerprint_values(rules, detect_settings),
                                         section="cso_policy.yaml SECRET_RULES · settings.yaml SECRET_DETECT")
    print(f"*비밀값 탐지: {len(rules)}가지 유형 · 등급 반영 {'켬' if detect_settings['APPLY_GRADE'] else '끔(표시만)'}")


#------------------------------------------------------------------
# 정책 파일에서 SECRET_RULES 만 다시 읽는다. (POST /policy/reload)
# -out: error:str = '' | 틀린 이유 (이때 이전 규칙을 그대로 씀)
#------------------------------------------------------------------
def _reload_secret_rules(settings:dict) -> str:
    try:
        if not merge_secret_settings(settings)["ENABLED"]:
            return ""
        policy_path, _profile = select_policy_path(settings.get("POLICY") or {})
        if not os.path.isabs(policy_path):
            policy_path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), "..", policy_path))
        policy, error = load_policy(policy_path)
        if error != 0:
            return f"정책 파일을 읽지 못했습니다 (code={error})"
        _load_secret_rules(settings=settings, raw_rules=policy.secret_rules)
        return ""
    except ValueError as e:
        return str(e)


#------------------------------------------------------------------
# 글에서 비밀값을 찾는다. (값이 든 findings 는 이 요청 안에서만 쓰고 저장하지 않음)
# -out: scan:dict|None = {'findings': […], 'summary': […], 'note': None|'truncated'|'error'} (꺼져 있으면 None)
#------------------------------------------------------------------
def _scan_secrets(text:str, spans:Optional[list] = None) -> Optional[dict]:
    if _g_secret_rules is None:
        return None
    try:
        detect_settings = merge_secret_settings(_load_settings())
        findings, is_cut = find_secrets(text=text, rules=_g_secret_rules, max_chars=int(detect_settings["MAX_SCAN_CHARS"]))
        return {"findings": findings, "summary": summarize(findings=findings, rules=_g_secret_rules, spans=spans),
                "note": NOTE_TRUNCATED if is_cut else None}
    except Exception as e:
        print(f"[error]_scan_secrets=>{type(e).__name__}")   # 예외 문구에 글이 섞일 수 있어 종류만
        return {"findings": [], "summary": [], "note": NOTE_ERROR}


#------------------------------------------------------------------
# 응답의 근거 · 발췌에서 비밀값을 가리고 요약을 붙인다. (EVIDENCE_REDACT 와 상관없이 늘 가림, FR-006)
#------------------------------------------------------------------
def _attach_secrets(response:ClassifyResponse, scan:Optional[dict]) -> ClassifyResponse:
    if scan is None or response.result is None:
        return response
    result = response.result
    result.secrets, result.secrets_note = scan["summary"], scan["note"]
    findings = scan["findings"]
    if findings:
        result.rationale = Rationale(**mask_values(result.rationale.model_dump(), findings))
        for name in ("taxonomy_result", "doc_type", "document"):
            setattr(result, name, mask_values(getattr(result, name), findings))
        result.processing.text_markings = mask_values(result.processing.text_markings, findings)
    return response


#------------------------------------------------------------------
# 비밀값이 있으면 최종 등급을 그 등급까지 올린다. (올리기만 함, 내용 판정 code · 확률은 그대로)
# -out: raised:bool = 올렸으면 True
#------------------------------------------------------------------
def _apply_secret_grade(response:Optional[ClassifyResponse]) -> bool:
    if response is None or response.result is None or not response.result.secrets:
        return False
    result = response.result
    try:
        secret_grade = highest_grade(result.secrets)
        current_grade = result.final_grade or result.code
        is_raised = merge_secret_settings(_load_settings())["APPLY_GRADE"] and GRADE_RANK[secret_grade] > GRADE_RANK[current_grade]
        note = describe(result.secrets)
        if is_raised:
            result.final_grade = secret_grade
            result.grade_source = SOURCE_SECRET
            note += f" — 비밀값 때문에 {current_grade}→{secret_grade} 로 상향"
        result.rationale.detail = f"{result.rationale.detail} | {note}".lstrip(" |")
        return is_raised
    except Exception as e:
        print(f"[error]_apply_secret_grade=>{type(e).__name__}")
        result.secrets_note = NOTE_ERROR
        return False


# [bong][2026-12-24] MD-028 : 판정에 쓴 정책의 등급 이름 (공공 기준 · 정책 없는 시험용 판정기면 None)
def _display_of(code:str) -> Optional[dict]:
    profile_policy = active_profile(getattr(_g_classifier, "policy", None))
    if profile_policy is None:
        return None
    return profile_policy.display_of(code)


#------------------------------------------------------------------
# GET /health — 서버 상태 확인
#----------------------------------------------------------------------
@app.get("/health", response_model=HealthResponse)
def health():
    """서버 상태를 확인한다."""
    _label_settings, label_warnings = merge_existing_label_settings(_load_settings())   # [bong][2026-12-28] MD-039
    return HealthResponse(
        status="ok",
        version=ENGINE_VERSION,   # [bong][2026-12-16] MD-006
        warnings=label_warnings or None,
    )


#------------------------------------------------------------------
# LLM 분류 서버를 써도 되는지 확인한다. (필요하면 다시 점검)
# [bong][2026-12-09] 새로 추가
# -out: allowed:bool = True 면 분류 진행
# -out: message:str = 점검 결과 설명 (막을 때 오류 상세로 씀)
#------------------------------------------------------------------
def _check_llm_ready():
    simulation = _g_simulation.get()   # [bong][2026-12-30] MD-045 : 후보 모델은 시뮬레이션을 만들 때 따로 점검했음
    if simulation is not None and simulation["is_new_model"]:
        return True, ""
    if _g_llm_selfcheck is None or _g_classifier is None:
        return True, ""   # 점검기가 없으면(분류기 초기화 전 등) 기존 흐름대로 — 분류기 없음 오류는 따로 처리
    return _g_llm_selfcheck.ensure_checked(classifier=_selfcheck_classifier())   # [bong][2026-12-24] MD-028


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 어댑터 점검에 쓸 판정기. 점검 문장의 정답은 공공 기준이라, 정책 프로파일이면 정책만 공공 기준으로 바꾼 사본을 쓴다.
# => LoRA 없는 8085 도 이 점검을 통과한다 (2026-12-24 확인: C 1.000 · S 1.000 · O 0.990). 따로 끌 필요 없음
#------------------------------------------------------------------
# [bong][2026-12-30] MD-045 : classifier 인자 — 후보 모델도 같은 문장으로 점검
def _selfcheck_classifier(classifier=None):
    classifier = classifier or _g_classifier
    if active_profile(getattr(classifier, "policy", None)) is None:
        return classifier   # 공공 기준 · 시험용 가짜 판정기는 그대로
    base_path = (_load_settings().get("POLICY") or {}).get("PATH", DEFAULT_POLICY_PATH)
    if not os.path.isabs(base_path):
        base_path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), "..", base_path))
    base_policy, error = load_policy(base_path)
    if error != 0:
        return classifier   # 공공 기준 파일이 없으면 점검이 실패로 끝나 판정을 막음 (안전한 쪽)
    checker = copy.copy(classifier)
    checker.policy = base_policy
    return checker


#------------------------------------------------------------------
# [bong][2026-12-18] MD-019 분류 에러코드에 붙일 상세 설명 (백엔드 시작 점검 실패 5005 이면 그 이유, 그 외 '')
# -in : classify_error:int = 5005
# -out: detail:str
#------------------------------------------------------------------
def _classifier_error_detail(classify_error:int) -> str:
    if classify_error != ERROR_BACKEND_CHECK or _g_classifier is None:
        return ""
    return str(getattr(_g_classifier, "backend_message", "") or "")


#------------------------------------------------------------------
# 모델 서버가 지금 응답하는지 확인한다. (GET {base_url}/v1/models)
# [bong][2026-12-09] 새로 추가 (L4)
# -in : base_url:str = 'http://localhost:8085'
# -option : timeout:float = 제한 시간(초) (default=2.0)
# -out: is_up:bool = True 면 응답함
#------------------------------------------------------------------
def _is_model_server_up(base_url:str, timeout:float=2.0) -> bool:
    if not base_url:
        return False
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/v1/models", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


#------------------------------------------------------------------
# GET /models — 로드된 모델 목록
#----------------------------------------------------------------------
@app.get("/models", response_model=ModelsResponse)
def models():
    """로드된 AI 모델 목록을 반환한다."""
    settings = _load_settings()
    model_list = []

    # LLM
    llm_url = settings.get("MODELS", {}).get("LLM_BASE_URL", "")
    # [bong][2026-12-09] 분류기 객체가 있어도 서버가 꺼져 있으면 쓸 수 없으므로 서버 응답도 확인 (L4)
    llm_up = _is_model_server_up(base_url=llm_url)
    # [bong][2026-12-09] 점검 결과도 함께 보여 줌 (서버가 떠 있어도 어댑터가 안 붙었을 수 있음)
    llm_check = ""
    llm_check_message = ""
    if _g_llm_selfcheck is not None:
        llm_check = _g_llm_selfcheck.status
        llm_check_message = _g_llm_selfcheck.message
    model_list.append(ModelInfo(
        role="llm",
        name="Qwen3.5-4B + C/S/O LoRA",
        base_url=llm_url,
        loaded=(_g_classifier is not None and llm_up),
        check=llm_check,
        check_message=llm_check_message,
        backend=_g_llm_backend,   # [bong][2026-12-18] MD-019 추론 백엔드
    ))

    # VLM
    # [bong][2026-12-09] 예전에는 항상 loaded=False 였다 (L4) => 분류기 준비 + 서버 응답으로 판단
    vlm_url = settings.get("MODELS", {}).get("VLM_BASE_URL", "")
    vlm_ready = _g_vlm_classifier is not None
    vlm_up = _is_model_server_up(base_url=vlm_url)
    model_list.append(ModelInfo(
        role="vlm",
        name="Qwen4.0",
        base_url=vlm_url,
        loaded=(vlm_ready and vlm_up),
    ))

    # STT
    # [bong][2026-12-09] 예전에는 항상 loaded=False 였다 (L4)
    #   => STT 는 동영상 워커가 실행될 때마다 올리므로, '워커 파이썬 + whisper 모델 폴더가 있는지'로 판단
    video_settings = settings.get("VIDEO", {})
    stt_model_path = video_settings.get("STT_MODEL_PATH", "")
    worker_python = video_settings.get("WORKER_PYTHON", "")
    stt_ready = bool(stt_model_path) and os.path.isdir(stt_model_path) and bool(worker_python) and os.path.exists(worker_python)
    model_list.append(ModelInfo(
        role="stt",
        name=os.path.basename(stt_model_path) if stt_model_path else "whisper-large-v3-turbo",
        base_url="",
        loaded=stt_ready,
    ))

    # [bong][2026-12-16] MD-008 : DWG 변환기 상태 (백엔드 이름 · 경로 · 있는지 · GPL 여부, FR-004)
    return ModelsResponse(models=model_list, cad_dwg_converter=backend_status(_load_settings()))


#==============================================================
# [bong][2026-12-08] Phase 2: 이미지 분류 핸들러
#   이미지 로딩 → VLM 분석 → 텍스트 추출 → LLM 분류 → 개인정보 상향
#==============================================================
def _classify_image(request:ClassifyRequest, request_id:str, start_time:float) -> ClassifyResponse:
    """이미지를 C/S/O로 분류한다.

    처리 흐름:
      1) 이미지 로딩 (로컬 파일 또는 URL 다운로드)
      2) VLM(Qwen4.0)으로 이미지 분석 (설명 + 텍스트 추출 + 개인정보 감지)
      3) 추출된 텍스트를 LLM으로 C/S/O 등급 판정
      4) 개인정보 감지 시 등급 상향 (open → secure)
      5) JSON 결과 반환
    """
    # VLM 분류기 확인
    if _g_vlm_classifier is None:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message="VLM 분류기가 초기화되지 않았습니다.",
            detail="VLM 서버(http://localhost:8085)가 켜져 있는지 확인하세요.",
        )

    # 1) 이미지 로딩
    # [bong][2026-12-09] 최대 크기를 settings(LIMITS.MAX_DOWNLOAD_MB) 에서 읽어 전달 (M1 · M9)
    max_image_mb = _load_settings().get("LIMITS", {}).get("MAX_DOWNLOAD_MB", 500)
    image_b64, mime_type, load_error = load_image(request.path, max_bytes=max_image_mb * 1024 * 1024)

    if load_error != 0:
        error_code_map = {
            1001: ("PATH_NOT_FOUND", "이미지 파일을 찾을 수 없음"),
            1002: ("EXTRACTION_ERROR", "이미지 파일 읽기 실패"),
            1003: ("DL_ERROR", f"이미지 파일 용량 초과 (최대 {max_image_mb}MB)"),   # [bong][2026-12-09] 추가
            2001: ("DL_ERROR", "이미지 다운로드 실패"),
            2002: ("PATH_NOT_FOUND", "잘못된 이미지 URL"),
            2003: ("DL_ERROR", f"이미지 다운로드 용량 초과 (최대 {max_image_mb}MB)"),   # [bong][2026-12-09] 추가
        }
        code, msg = error_code_map.get(load_error, ("EXTRACTION_ERROR", "이미지 로딩 실패"))
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code=code, message=msg,
        )

    # [bong][2026-12-18] MD-022 : 예시 유형과 비교 → 기준을 넘으면 IMAGE_RULES 끝에 힌트 한 줄 (꺼져 있으면 {} · 힌트 없음)
    fewshot = _match_fewshot(image_b64=image_b64)
    extra_image_rules = None
    if fewshot.get("applied"):
        extra_image_rules = [hint_line(match=fewshot)]

    # 2) VLM 분석 + LLM 분류
    try:
        if extra_image_rules:
            classification_result = _g_vlm_classifier.classify_image(image_b64, mime_type, extra_image_rules=extra_image_rules)
        else:
            classification_result = _g_vlm_classifier.classify_image(image_b64, mime_type)   # 예전 호출 그대로 (기능 끔 = 기존과 동일)
    except Exception as e:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message=f"이미지 분류 실패: {e}",
        )

    # 3) 결과 확인
    if classification_result.get("status") != "success":
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message=classification_result.get("error", "이미지 분류 실패"),
        )

    # 4) 응답 구성
    elapsed_ms = int((time.time() - start_time) * 1000)

    analysis = classification_result.get("image_analysis", {})
    cls = classification_result.get("classification", {})

    # rationale 생성 (이미지 분석 기반)
    description = analysis.get("description", "")
    extracted_text = analysis.get("text", "")
    pii_info = analysis.get("pii", "")
    grade = cls.get("grade", "open")
    probs = cls.get("probs", {})

    # llm_classifier.py의 _generate_rationale_detail()와 동일한 로직
    # [bong][2026-12-09] 등급 설명 + 확률 문장은 공통 함수 사용 (L3, 예전에는 세 곳에 복사돼 있었음)
    detail = build_grade_detail(grade=grade, probs=probs)

    # 이미지 분석 정보 추가
    primary_reason = f"이미지 분석: {description[:100]}" if description else "이미지 분류"
    # [bong][2026-12-09] 추출 글 발췌는 SECURITY.INCLUDE_EXCERPT 가 true 일 때만 담음 (M8)
    #   => 응답으로 이미지 속 글이 그대로 나가므로, 보안 등급을 다루는 운영 환경에서는 끌 수 있게 함
    include_excerpt = _load_settings().get("SECURITY", {}).get("INCLUDE_EXCERPT", True)
    if extracted_text and include_excerpt:
        detail += f" | 추출 텍스트: {extracted_text[:200]}"
    # [bong][2026-12-09] '없음' 문자열 포함 여부 대신, 분류기가 실제로 상향했는지(pii_adjusted)로 표시
    #   => 예전 조건은 '주민등록번호 있음, 계좌번호는 없음' 같은 응답을 표시하지 못했다.
    if cls.get("pii_adjusted"):
        detail += f" | 개인정보 감지로 등급 상향: {pii_info[:100]}"

    # [bong][2026-12-09] 조문 범위를 등급에서 만듦
    #   => 예전에는 cls.get("policy_item", "O") 였는데 VLM 분류기가 policy_item 을 채우지 않아서
    #      critical 사진도 항상 'O' 로 나갔다.
    policy_item, policy_reason = build_policy_reason(grade=grade)
    detail = f"{policy_reason} | {detail}"   # 등급 근거 문장을 detail 맨 앞에 붙임

    # [bong][2026-12-15] 세부 호수 추정 (참고용) — 사진 + VLM 이 만든 설명 · 사진 속 글
    image_material = f"[사진 설명] {description}\n[사진 속 글] {extracted_text}"
    item_estimate = _run_item_estimate(grade=grade, text=image_material, kind="이미지(사진)",
                                       image_b64=image_b64, mime_type=mime_type)
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=primary_reason, detail=detail, estimate=item_estimate,
    )

    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=policy_item,
        keywords=[],
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(item_estimate),   # [bong][2026-12-17] MD-016 기관 세부항목
        fewshot=rationale_fields(match=fewshot),       # [bong][2026-12-18] MD-022 예시 유형 근거 (끔이면 {})
    )
    # [bong][2026-12-18] MD-022 : 힌트를 넣었으면 근거 상세에도 한 줄 (유사도 · 음성 유사도)
    if fewshot.get("applied"):
        rationale.detail = f"{rationale.detail} | {_fewshot_detail_text(fewshot=fewshot)}"

    # processing 통계
    processing = ProcessingInfo(
        extracted_text_length=len(extracted_text),
        pages_processed=0,
        frames_analyzed=0,
        audio_transcribed=False,
        embedding_matched_docs=0,
    )

    # 최종 응답 구성
    response = ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=cls.get("label", "open"),
            code=cls.get("code", "O"),
            confidence=cls.get("confidence", 0.0),
            probs=cls.get("probs", {}),
            rationale=rationale,
            processing=processing,
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )

    # [bong][2026-12-09] 결과 저장은 _classify_and_save() 가 한 곳에서 함 (성공·실패 모두, batch_id 포함)

    return response

#------------------------------------------------------------------
# 동영상 작업 폴더(장면 이미지·모자이크·다운로드 파일)를 지운다.
# [bong][2026-12-09] 새로 추가 (M9)
#   => settings 의 VIDEO.KEEP_WORK_DIR 가 true 면 지우지 않는다 (디버깅용).
#   => 안전장치 : VIDEO.TMP_DIR 아래 폴더만 지운다 (다른 경로를 실수로 지우지 않도록).
# -in : extract_result:dict = extract_video() 결과 ('work_dir' 키 사용)
# -in : settings:dict = settings.yaml 전체
# -out: 없음
#------------------------------------------------------------------
def _remove_video_work_dir(extract_result:dict, settings:dict):
    if not extract_result:
        return

    video_settings = settings.get("VIDEO", {})
    if video_settings.get("KEEP_WORK_DIR", False):
        return   # 디버깅용으로 남겨 두는 설정

    work_dir = extract_result.get("work_dir", "")
    tmp_root = video_settings.get("TMP_DIR", "")
    if not work_dir or not tmp_root or not os.path.isdir(work_dir):
        return

    # 작업 폴더가 TMP_DIR 아래에 있을 때만 지움
    real_work_dir = os.path.realpath(work_dir)
    real_tmp_root = os.path.realpath(tmp_root)
    if not real_work_dir.startswith(real_tmp_root + os.sep):
        print(f"[warn]_remove_video_work_dir=>TMP_DIR 밖의 폴더라 지우지 않음: {work_dir}")
        return

    try:
        shutil.rmtree(real_work_dir)
        print(f"*동영상 작업 폴더 삭제: {real_work_dir}")
    except Exception as e:
        print(f"[error]_remove_video_work_dir=>{e}")


#==============================================================
# [bong][2026-12-08] Phase 3: 동영상 분류 핸들러
#   워커 subprocess 추출 → VLM 장면 설명 → 3단계 LLM logits 판정 → 개인정보 상향
#==============================================================
def _classify_video(request:ClassifyRequest, request_id:str, start_time:float) -> ClassifyResponse:
    """동영상을 C/S/O로 분류한다.

    처리 흐름:
      1) 동영상 추출 (워커 subprocess: yt-dlp 다운로드 + 장면 + 모자이크 + STT)
      2) 판정 — [bong][2026-12-17] VIDEO.JUDGE_MODE 로 고름
         - vlm_direct (기본) : 모자이크 그림 + 받아쓴 대사를 VLM(8085)이 RULES · IMAGE_RULES 와 함께 직접 판정
                               (대사가 길면 구간마다 판정 → 최고 등급 · noisy-OR) — _classify_video_direct()
         - scene_text (예전) : VLM 장면 설명글 → 8082 LLM 화면만 / 소리만 / 통합 → 가장 엄한 등급 + 개인정보 상향
      3) JSON 결과 반환
    """
    settings = _load_settings()
    judge_settings = merge_video_judge_settings(settings.get("VIDEO"))   # [bong][2026-12-17] 판정 방식
    judge_mode = judge_settings["JUDGE_MODE"]

    #==============================================================
    # [bong][2026-12-17] 판정 방식마다 필요한 분류기 확인 (오래 걸리는 추출 전에 먼저 막음)
    #==============================================================
    if judge_mode == JUDGE_MODE_DIRECT:
        # VLM 직접 판정은 8082 LLM 을 쓰지 않음 → VLM 분류기만 확인
        if _g_vlm_classifier is None:
            return _error_response(
                request=request, request_id=request_id, start_time=start_time,
                code="MODEL_ERROR",
                message="VLM 분류기가 초기화되지 않아 동영상을 판정할 수 없습니다.",
                detail="VLM 서버(8085)가 켜져 있는지 확인하세요. (VIDEO.JUDGE_MODE=vlm_direct)",
            )
    else:
        # 동영상 분류기 확인
        if _g_video_classifier is None:
            return _error_response(
                request=request, request_id=request_id, start_time=start_time,
                code="MODEL_ERROR",
                message="동영상 분류기가 초기화되지 않았습니다.",
                detail="VLM/LLM 서버가 켜져 있는지 확인하세요.",
            )

        # [bong][2026-12-09] 동영상의 화면만·소리만·통합 판정도 8082 LLM 을 쓰므로 같은 점검을 확인
        #   => 오래 걸리는 추출(워커)을 하기 전에 먼저 막는다.
        llm_allowed, llm_check_message = _check_llm_ready()
        if not llm_allowed:
            return _error_response(
                request=request, request_id=request_id, start_time=start_time,
                code="MODEL_ERROR", message="LLM 분류 서버 점검 실패로 분류하지 않았습니다.",
                detail=llm_check_message,
            )

    # 1) 동영상 추출 (워커 subprocess)
    #    options 에서 max_frames, max_audio_sec 를 읽어서 settings 에 반영
    extract_options = request.options
    # settings 사본에 options 값 반영 (max_frames, max_audio_sec)
    # => build_worker_config 가 LIMITS.MAX_FRAMES, LIMITS.MAX_AUDIO_SEC 를 읽으므로
    #    settings dict 에 직접 반영한다.
    settings_for_extract = dict(settings)  # 얕은 복사
    limits_copy = dict(settings.get("LIMITS", {}))
    if extract_options.max_frames:
        limits_copy["MAX_FRAMES"] = extract_options.max_frames
    if extract_options.max_audio_sec:
        limits_copy["MAX_AUDIO_SEC"] = extract_options.max_audio_sec
    settings_for_extract["LIMITS"] = limits_copy

    # [bong][2026-12-09] max_frames 를 VIDEO 섹션에도 반영 (M1)
    #   => build_worker_config() 는 VIDEO.MAX_FRAMES 를 먼저 읽는데 settings.yaml 에 그 값(12)이 있어서
    #      LIMITS 만 바꾸면 요청 옵션 max_frames 가 절대 적용되지 않았다. (max_frames=3 요청 → 워커에 12 전달)
    video_copy = dict(settings.get("VIDEO", {}))
    if extract_options.max_frames:
        video_copy["MAX_FRAMES"] = extract_options.max_frames
    settings_for_extract["VIDEO"] = video_copy

    # extract_video 호출 (워커 subprocess 실행)
    # skip_stt=0 (전체 파이프라인)
    extract_result, extract_error = extract_video(
        source=request.path,
        settings=settings_for_extract,
        skip_stt=0,
    )

    if extract_error != 0:
        # 에러 코드 매핑
        error_code_map = {
            3001: ("EXTRACTION_ERROR", "동영상 추출 실패"),
            3002: ("EXTRACTION_ERROR", "동영상 추출 타임아웃"),
            3003: ("EXTRACTION_ERROR", "추출 결과 없음"),
            3004: ("EXTRACTION_ERROR", "추출 결과 파싱 실패"),
        }
        code, msg = error_code_map.get(extract_error, ("EXTRACTION_ERROR", "동영상 추출 실패"))
        # 워커 에러 메시지 추가
        detail = extract_result.get("error", "") if extract_result else ""
        _remove_video_work_dir(extract_result=extract_result, settings=settings)   # [bong][2026-12-09] 작업 폴더 정리 (M9)
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code=code, message=msg, detail=detail,
        )

    #==============================================================
    # [bong][2026-12-17] 2-a) VLM 직접 판정 (기본) — 응답 구성까지 따로
    #==============================================================
    if judge_mode == JUDGE_MODE_DIRECT:
        return _classify_video_direct(request=request, request_id=request_id, start_time=start_time,
                                      settings=settings, judge_settings=judge_settings, extract_result=extract_result)

    # 2-b) VLM 장면 설명 + 3단계 LLM 판정 (scene_text)
    try:
        classification_result = _g_video_classifier.classify_video(
            extract_result=extract_result,
            max_chars=settings.get("LIMITS", {}).get("MAX_DOC_CHARS", 1500) * 4,
            # 동영상은 텍스트가 길 수 있으므로 문서(1500자)보다 크게 설정
        )
    except Exception as e:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message=f"동영상 분류 실패: {e}",
        )
    finally:
        # [bong][2026-12-09] 장면 이미지·다운로드 파일은 분류가 끝나면 필요 없으므로 지움 (M9)
        #   => 예전에는 지우지 않아 /tmp/moai_decide_video 가 계속 쌓였다.
        _remove_video_work_dir(extract_result=extract_result, settings=settings)

    # 3) 결과 확인
    if classification_result.get("status") != "success":
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR",
            message=classification_result.get("error", "동영상 분류 실패"),
        )

    # 4) 응답 구성
    elapsed_ms = int((time.time() - start_time) * 1000)

    # 최종 등급/코드/확률 (통합 판정 기준)
    final_grade = classification_result.get("final_grade", "open")
    final_code = classification_result.get("final_code", "O")
    final_confidence = classification_result.get("final_confidence", 0.0)
    final_probs = classification_result.get("final_probs", {})

    # rationale 생성 (장면 설명 + STT 기반)
    scene_details = classification_result.get("scene_descriptions", [])
    mosaic_description = classification_result.get("mosaic_description", "")
    transcript = extract_result.get("transcript", [])
    speech_features = extract_result.get("speech_features", {})
    video_info = extract_result.get("video", {})
    video_title = video_info.get("title", "")

    # primary_reason : 영상 제목 + 장면 수
    scene_count = len(scene_details)
    primary_reason = f"동영상 분석: {video_title}" if video_title else f"동영상 분석 (장면 {scene_count}개)"

    # detail : 확률 분포 + 3단계 판정 결과 + 개인정보 조정 여부
    # [bong][2026-12-09] 등급 설명 + 확률 문장은 공통 함수 사용 (L3)
    detail = build_grade_detail(grade=final_grade, probs=final_probs)

    # 3단계 판정 결과 추가
    visual_grade = classification_result.get("visual", {}).get("grade", "")
    audio_grade = classification_result.get("audio", {}).get("grade", "")
    # [bong][2026-12-09] 통합 등급은 integrated 에서 읽음 (최종 등급은 세 판정 중 가장 엄격한 것이라 통합과 다를 수 있음)
    integrated_grade = classification_result.get("integrated", {}).get("grade", "")
    final_source = classification_result.get("final_source", "integrated")
    detail += f" | 화면만: {visual_grade}, 소리만: {audio_grade}, 통합: {integrated_grade}"
    if final_source != "integrated":
        source_names = {"visual": "화면만", "audio": "소리만"}
        detail += f" | 최종 등급은 가장 엄격한 '{source_names.get(final_source, final_source)}' 판정을 따름"

    # 개인정보 조정 여부 추가
    if classification_result.get("pii_adjusted"):
        detail += f" | {classification_result.get('adjustment_reason', '')}"

    # STT 전사 하이라이트 (앞 200자)
    transcript_text = ""
    for segment in transcript[:3]:
        transcript_text += segment.get("text", "") + " "
    # [bong][2026-12-09] 대사 발췌는 SECURITY.INCLUDE_EXCERPT 가 true 일 때만 담음 (M8)
    include_excerpt = settings.get("SECURITY", {}).get("INCLUDE_EXCERPT", True)
    if transcript_text.strip() and include_excerpt:
        detail += f" | 대사: {transcript_text.strip()[:200]}"

    # [bong][2026-12-09] policy_item 에 등급 코드(C/S/O) 대신 조문 범위(1~4 / 5~8 / O)를 넣음
    #   => 스키마 설명이 '해당 조문 호수' 이므로 문서·이미지와 같은 형식으로 맞춘다.
    policy_item, policy_reason = build_policy_reason(grade=final_grade)
    detail = f"{policy_reason} | {detail}"   # 등급 근거 문장을 detail 맨 앞에 붙임

    # [bong][2026-12-15] 세부 호수 추정 (참고용) — 장면 설명 + 대사를 글로 줌 (장면 그림은 이미 지워짐)
    video_material = build_video_material(
        video_title=video_title, mosaic_description=mosaic_description,
        scene_details=scene_details, transcript=transcript,
    )
    item_estimate = _run_item_estimate(grade=final_grade, text=video_material, kind="동영상")
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=primary_reason, detail=detail, estimate=item_estimate,
    )

    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=policy_item,
        keywords=[],
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(item_estimate),   # [bong][2026-12-17] MD-016 기관 세부항목
    )

    # processing 통계
    frames_analyzed = len(scene_details)
    audio_transcribed = len(transcript) > 0
    extracted_text_length = sum(len(s.get("description", "")) for s in scene_details)
    extracted_text_length += len(transcript_text)

    processing = ProcessingInfo(
        extracted_text_length=extracted_text_length,
        pages_processed=0,
        frames_analyzed=frames_analyzed,
        audio_transcribed=audio_transcribed,
        embedding_matched_docs=0,
        video={"judge_mode": JUDGE_MODE_SCENE_TEXT},   # [bong][2026-12-17] 어느 판정 방식이었는지
    )

    # 최종 응답 구성
    response = ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=final_grade,
            code=final_code,
            confidence=final_confidence,
            probs=final_probs,
            rationale=rationale,
            processing=processing,
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )

    # [bong][2026-12-09] 결과 저장은 _classify_and_save() 가 한 곳에서 함 (성공·실패 모두, batch_id 포함)

    return response


#------------------------------------------------------------------
# [bong][2026-12-17] 동영상 VLM 직접 판정 → 응답 구성 (VIDEO.JUDGE_MODE=vlm_direct, 기본)
#   => 모자이크 그림 + 받아쓴 대사를 VLM 이 RULES · IMAGE_RULES 와 함께 보고 첫 토큰 A/B/C 확률로 판정
#   => 비교 실험(doc/동영상판정방식비교_평가보고서_20261217.md) : 29/30 · 1.5초 (예전 장면 설명글 방식 22/30 · 65초)
#   => 개인정보 상향(PII_KEYWORDS)은 따로 하지 않음 — RULES 의 개인정보 규칙이 프롬프트에 들어감
# -in : request, request_id, start_time = _classify_video 와 같음
# -in : settings:dict = settings.yaml 전체, judge_settings:dict = merge_video_judge_settings() 결과
# -in : extract_result:dict = 동영상 워커 결과 (성공한 것)
# -out: response:ClassifyResponse
#------------------------------------------------------------------
def _classify_video_direct(request:ClassifyRequest, request_id:str, start_time:float,
                           settings:dict, judge_settings:dict, extract_result:dict) -> ClassifyResponse:
    #==============================================================
    # 1) 판정 (작업 폴더는 판정이 끝나면 지움 — 모자이크는 outcome 에 base64 로 남음)
    #==============================================================
    try:
        outcome, direct_error = classify_video_direct(extract_result=extract_result, vlm_classifier=_g_vlm_classifier,
                                                      judge_settings=judge_settings)
    except Exception as e:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message=f"동영상 VLM 직접 판정 실패: {e}",
        )
    finally:
        _remove_video_work_dir(extract_result=extract_result, settings=settings)

    if direct_error == ERROR_NO_MOSAIC:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="EXTRACTION_ERROR", message="동영상에서 장면 모자이크를 만들지 못했습니다.",
        )
    if direct_error != 0:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message="동영상 VLM 직접 판정 실패 (VLM 응답에 A/B/C 확률 없음 또는 서버 오류)",
        )

    #==============================================================
    # 2) 근거 문장
    #==============================================================
    final_grade = outcome["label"]
    final_code = outcome["code"]
    final_probs = outcome["probs"]
    final_confidence = outcome["confidence"]

    transcript = extract_result.get("transcript", []) or []
    scenes = extract_result.get("scenes", []) or []
    video_title = (extract_result.get("video") or {}).get("title", "")
    deciding_chunk = outcome.get("deciding_chunk")

    # primary_reason : 영상 제목 + 장면 수
    if video_title:
        primary_reason = f"동영상 분석: {video_title}"
    else:
        primary_reason = f"동영상 분석 (장면 {len(scenes)}개)"

    # detail : 등급 설명 + 확률 + 판정 방식 (+ 결정 구간) (+ 대사 발췌)
    detail = build_grade_detail(grade=final_grade, probs=final_probs)
    if outcome["has_transcript"]:
        detail += " | 판정 방식: VLM 직접 (장면 모자이크 + 대사)"
    else:
        detail += " | 판정 방식: VLM 직접 (장면 모자이크만, 대사 없음)"
    if outcome["chunk_count"] > 1 and deciding_chunk:
        detail += f" | 대사 {outcome['chunk_count']}구간 중 {deciding_chunk['range']} 구간이 등급을 정함"

    # 대사 발췌는 SECURITY.INCLUDE_EXCERPT 가 true 일 때만 (결정 구간 앞 200자)
    include_excerpt = settings.get("SECURITY", {}).get("INCLUDE_EXCERPT", True)
    if include_excerpt and deciding_chunk and deciding_chunk.get("text"):
        detail += f" | 대사: {deciding_chunk['text'][:200]}"

    policy_item, policy_reason = build_policy_reason(grade=final_grade)
    detail = f"{policy_reason} | {detail}"   # 등급 근거 문장을 맨 앞에

    #==============================================================
    # 3) 세부 호수 추정 (참고용) — 모자이크 그림 + 제목 · 대사 (구간이 여럿이면 결정 구간 대사만)
    #==============================================================
    material_transcript = transcript
    if outcome["chunk_count"] > 1 and deciding_chunk:
        material_transcript = [{"text": deciding_chunk["text"]}]
    video_material = build_video_material(video_title=video_title, mosaic_description="", scene_details=[],
                                          transcript=material_transcript)
    item_estimate = _run_item_estimate(grade=final_grade, text=video_material, kind="동영상",
                                       image_b64=outcome["mosaic_b64"], mime_type=outcome["mime_type"])
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=primary_reason, detail=detail, estimate=item_estimate,
    )

    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=policy_item,
        keywords=[],
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(item_estimate),
    )

    #==============================================================
    # 4) 처리 통계 · 판정 정보 (대사 글은 넣지 않음)
    #==============================================================
    deciding_summary = None
    if deciding_chunk:
        deciding_summary = {
            "start": deciding_chunk["start"],
            "end": deciding_chunk["end"],
            "range": deciding_chunk["range"],
            "code": deciding_chunk["code"],
            "confidence": deciding_chunk["confidence"],
        }
    video_info = {
        "judge_mode": JUDGE_MODE_DIRECT,
        "scene_count": len(scenes),
        "has_transcript": outcome["has_transcript"],
        "transcript_chars": outcome["transcript_chars"],
        "chunk_count": outcome["chunk_count"],
        "deciding_chunk": deciding_summary,
        "chunks": outcome["chunks"],
    }

    processing = ProcessingInfo(
        extracted_text_length=outcome["transcript_chars"],
        pages_processed=0,
        frames_analyzed=len(scenes),
        audio_transcribed=len(transcript) > 0,
        embedding_matched_docs=0,
        video=video_info,
    )

    elapsed_ms = int((time.time() - start_time) * 1000)
    response = ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=final_grade,
            code=final_code,
            confidence=final_confidence,
            probs=final_probs,
            rationale=rationale,
            processing=processing,
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )
    return response


#######################################################################################################
# [bong][2026-12-17] MD-017 음성 파일 단독 판정
#   흐름 : 경로 고르기(_detect_audio_route) → LLM 점검 → 받아쓰기(워커) → 구간 판정(audio_classifier)
#          → 근거(결정 구간 시각 · 발췌는 INCLUDE_EXCERPT) → 세부 호수 추정(결정 구간 글) → 응답 processing.audio
#   => 전사 원문은 응답 · DB 에 넣지 않는다 (발췌 설정을 따르는 근거 발췌만 예외, FR-012). 워커 작업 폴더는 추출기가 지운다.
#   => 트리아지 사유 : 말소리 없음 → no_speech, STT 상한으로 잘림 → audio_truncated (_audio_review_flags)
#######################################################################################################

AUDIO_EXCERPT_CHARS = 200            # 근거 발췌 최대 글자 (동영상 대사 발췌와 같게)
AUDIO_MISMATCH_DOC_EXT = {"PDF": ".pdf", "RTF": ".rtf", "XML": ".xml", "HTML": ".html"}   # 확장자만 음성인 문서 → 문서 파서가 알아볼 확장자


#------------------------------------------------------------------
# AUDIO 설정 (빠진 키는 기본값) — 확장자는 소문자 '.mp3' 모양
# -option : settings:dict = settings.yaml 전체 (default=None → _load_settings())
# -out: audio_settings:dict
#------------------------------------------------------------------
def _audio_settings(settings:Optional[dict]=None) -> dict:
    if settings is None:
        settings = _load_settings()
    return merge_audio_settings(settings.get("AUDIO"))


#------------------------------------------------------------------
# [bong][2026-12-17] 동영상 판정 방식 설정을 정책 지문 구성 요소로 등록하고 시작 로그를 남긴다.
#   => JUDGE_MODE(vlm_direct | scene_text) · 구간 크기가 바뀌면 같은 동영상의 등급이 달라질 수 있다.
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def _register_video_component(settings:dict):
    judge_settings = merge_video_judge_settings(settings.get("VIDEO"))
    _g_policy_registry.register_settings(name="video_settings", values=judge_settings, section="settings.yaml VIDEO")
    print(f"*동영상 판정 방식: {judge_settings['JUDGE_MODE']} (대사 구간 {judge_settings['DIRECT_CHUNK_CHARS']}자)")


#------------------------------------------------------------------
# 음성 판정 설정을 정책 지문 구성 요소로 등록하고 시작 로그를 남긴다. (MD-006 · tasks T013)
#   => 구간 크기 · 겹침 · 합치기 문턱 · 말소리 문턱 · 반복 거르기가 바뀌면 같은 녹음의 등급이 달라질 수 있다.
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def _register_audio_component(settings:dict):
    audio_settings = _audio_settings(settings)
    if not audio_settings.get("ENABLED"):
        print("*음성 판정: 꺼짐 (AUDIO.ENABLED=false)")
        return
    _g_policy_registry.register_settings(name="audio_settings", values=audio_fingerprint_values(audio_settings),
                                         section="settings.yaml AUDIO")
    print(f"*음성 판정: 확장자 {len(audio_settings['EXTENSIONS'])}개 · 상한 {audio_settings['MAX_AUDIO_SEC']}초 · "
          f"동기 상한 {audio_settings['SYNC_MAX_SEC']}초")


#------------------------------------------------------------------
# 요청을 음성 경로로 보낼지 정한다. (FR-002 · FR-014)
#   1) source_type=audio  → 음성 (목록 밖 확장자면 거부, 내용이 문서면 문서로)
#   2) document · video  → 음성 파일(확장자 · 표지)이면 음성, MP4 · ASF · WebM 은 스트림 확인 뒤 영상이 없으면 음성
#   3) URL               → audio 는 음성, document 는 경로 확장자가 음성이면 음성, video 는 지금처럼 동영상
#   4) image · cad       → 손대지 않음
# -in : request:ClassifyRequest
# -out: route:dict 또는 None (None 이면 지금 경로 그대로)
#       => {"route": "audio" | "unsupported" | "document_mismatch", "routed_from": 'document'|'video'|None,
#           "detection": dict|None, "probe": dict|None, "message": str, "note": str}
#------------------------------------------------------------------
def _detect_audio_route(request:ClassifyRequest) -> Optional[dict]:
    source_type = request.source_type
    is_audio_request = source_type == SourceType.AUDIO
    can_reroute = source_type in (SourceType.DOCUMENT, SourceType.VIDEO)
    if not is_audio_request and not can_reroute:
        return None

    settings = _load_settings()
    audio_settings = _audio_settings(settings)
    extensions = audio_settings["EXTENSIONS"]

    # 기본 경로 dict (음성으로 보낼 때)
    route:dict = {"route": "audio", "routed_from": None, "detection": None, "probe": None, "message": "", "note": ""}
    if not is_audio_request:
        route["routed_from"] = source_type.value

    #-------------------------------------------------------------------
    # 0) 기능이 꺼져 있으면 : audio 요청만 거부, 나머지는 예전 경로
    #-------------------------------------------------------------------
    if not audio_settings.get("ENABLED"):
        if is_audio_request:
            return {"route": "unsupported", "message": "음성 판정이 꺼져 있습니다 (AUDIO.ENABLED=false).",
                    "routed_from": None, "detection": None, "probe": None, "note": ""}
        return None

    path = request.path

    #-------------------------------------------------------------------
    # 1) URL : 내려받기 전이라 경로 확장자로만 (유튜브 같은 영상 사이트는 동영상 경로 그대로)
    #-------------------------------------------------------------------
    if is_url(path):
        if is_audio_request:
            return route
        url_path = urllib.parse.urlparse(path).path
        is_audio_link = is_audio_url_path(url_path=url_path, extensions=extensions)
        if source_type == SourceType.DOCUMENT and is_audio_link and not is_youtube_url(path):
            return route
        return None

    #-------------------------------------------------------------------
    # 2) 파일이 없으면 : audio 는 음성 경로에서 '파일 없음' 오류, 나머지는 예전 경로
    #-------------------------------------------------------------------
    if not os.path.isfile(path):
        if is_audio_request:
            return route
        return None

    detection = detect_audio_format(path=path, extensions=extensions)
    route["detection"] = detection
    route["note"] = detection["mismatch_note"]

    # 3) 목록 밖 음성 형식 (.vox 등) → 거부 + 지원 목록
    if detection["unsupported"]:
        route["route"] = "unsupported"
        route["message"] = unsupported_audio_message(extension=detection["extension"], extensions=extensions)
        return route

    # 4) 확장자는 음성인데 내용이 문서 → 문서로 (audio · document 요청만)
    is_document_content = (not detection["is_audio"]) and bool(detection["mismatch_note"])
    if is_document_content:
        if source_type in (SourceType.AUDIO, SourceType.DOCUMENT):
            route["route"] = "document_mismatch"
            return route
        return None

    #-------------------------------------------------------------------
    # 5) 음성 표지 · 확장자
    #-------------------------------------------------------------------
    if detection["is_audio"]:
        if not detection["needs_stream_check"]:
            return route

        # MP4 · ASF · WebM : 영상 스트림이 있는지 워커로 확인 (서버에는 ffmpeg 가 없음)
        audio_cfg = build_audio_worker_config(settings)
        probe, probe_error_code, _probe_message = probe_audio(path=path, audio_cfg=audio_cfg)
        if probe_error_code:
            # 확인 실패 (워커 없음 · 못 읽음) → audio 요청은 음성 경로에서 오류를 알리고, 나머지는 예전 경로
            if is_audio_request:
                return route
            return None
        route["probe"] = probe
        has_video_stream = bool(probe.get("has_video"))
        has_audio_stream = bool(probe.get("has_audio"))
        if is_audio_request:
            return route                       # 음성이라고 보냈으면 영상 스트림이 있어도 소리만 판정
        if has_video_stream or not has_audio_stream:
            return None                        # 영상이 있으면 지금처럼 동영상 3단계 판정 (SC-007)
        return route                           # 소리만 든 .mp4 · .3gp · .webm · .m4a · .wma

    #-------------------------------------------------------------------
    # 6) 확장자 · 표지 모두 음성이 아님 : audio 요청이면 워커에 맡김 (ffmpeg 가 읽으면 판정, 못 읽으면 AUDIO_DECODE_FAILED)
    #-------------------------------------------------------------------
    if is_audio_request:
        return route
    return None


#------------------------------------------------------------------
# 동기 /classify 로 온 긴 녹음이면 202 와 비동기 경로 안내를 돌려준다. (US2 수용 4 — MD-011 SYNC_MAX_ITEMS 와 같은 방식)
#   => ASYNC 가 꺼져 있으면 안내하지 않고 동기로 처리한다. URL 은 길이를 모르므로 동기 처리.
# -in : request:ClassifyRequest
# -out: response:JSONResponse(202) 또는 None
#------------------------------------------------------------------
def _audio_sync_redirect(request:ClassifyRequest):
    settings = _load_settings()
    audio_settings = _audio_settings(settings)
    async_enabled = bool((settings.get("ASYNC") or {}).get("ENABLED"))
    if not audio_settings.get("ENABLED") or not async_enabled:
        return None
    if is_url(request.path):
        return None

    # 허용되지 않은 경로면 여기서 판단하지 않음 → 원래 흐름이 PATH_NOT_ALLOWED 오류를 냄
    path_ok, _ = validate_source_path(path=request.path, settings=settings)
    if not path_ok or not os.path.isfile(request.path):
        return None

    audio_route = _detect_audio_route(request=request)
    if audio_route is None or audio_route["route"] != "audio":
        return None

    # 길이 : 스트림 확인을 이미 했으면 그 값, 아니면 지금 확인
    probe = audio_route.get("probe")
    if not probe:
        probe, probe_error_code, _probe_message = probe_audio(path=request.path, audio_cfg=build_audio_worker_config(settings))
        if probe_error_code:
            return None   # 못 읽는 파일은 동기 경로가 오류를 알림
    duration_sec = float(probe.get("duration_sec", 0.0) or 0.0)
    sync_max_sec = int(audio_settings.get("SYNC_MAX_SEC", 600))
    if duration_sec <= sync_max_sec:
        return None

    content = {
        "status": "use_async",
        "message": f"녹음 길이가 {int(duration_sec)}초로 동기 처리 상한({sync_max_sec}초)을 넘습니다. "
                   f"POST /classify/async 로 보내 주세요 (doc_id · callback_url 지정).",
        "source_type": "audio",
        "duration_sec": duration_sec,
        "sync_max_sec": sync_max_sec,
        "async_endpoint": "/classify/async",
        "input_path": request.path,
    }
    return JSONResponse(status_code=202, content=content)


#------------------------------------------------------------------
# 음성 결과의 트리아지 신호를 읽는다. (음성이 아니면 둘 다 False)
# -in : response:ClassifyResponse
# -out: flags:dict = {"truncated": bool, "no_speech": bool}
#------------------------------------------------------------------
def _audio_review_flags(response:ClassifyResponse) -> dict:
    flags:dict = {"truncated": False, "no_speech": False}
    if response is None or response.result is None or response.result.processing is None:
        return flags
    audio_info = response.result.processing.audio or {}
    flags["truncated"] = bool(audio_info.get("truncated"))
    flags["no_speech"] = bool(audio_info.get("no_speech"))
    return flags


#------------------------------------------------------------------
# 확장자만 음성이고 내용이 문서인 파일을 문서로 판정한다. (spec Edge Cases '확장자와 내용 불일치')
#   => 문서 파서는 확장자로 형식을 고르므로, 알아볼 수 있는 문서(PDF · RTF · XML · HTML)는
#      임시 폴더에 올바른 확장자로 복사해 판정한다 (원본은 그대로, MD-011 과 같은 방식).
# -in : request · request_id · start_time = 원본 요청 정보
# -in : audio_route:dict = _detect_audio_route 결과 (note = 불일치 문장)
# -out: response:ClassifyResponse (input_path · source_type 은 원본 요청 값, 근거에 불일치 문장)
#------------------------------------------------------------------
def _classify_audio_mismatched_document(request:ClassifyRequest, request_id:str, start_time:float,
                                        audio_route:dict) -> ClassifyResponse:
    note = audio_route.get("note", "")
    detection = audio_route.get("detection") or {}
    document_name = detection.get("document_name", "")                 # 'PDF' 등 (audio_detect 가 표지로 알아낸 이름)
    document_ext = AUDIO_MISMATCH_DOC_EXT.get(document_name, "")

    temp_dir = ""
    document_path = request.path
    try:
        if document_ext:
            temp_root = _audio_settings().get("TMP_DIR") or tempfile.gettempdir()
            os.makedirs(temp_root, exist_ok=True)
            temp_dir = tempfile.mkdtemp(prefix=f"mismatch_{request_id[:8]}_", dir=temp_root)
            document_path = os.path.join(temp_dir, "mismatch" + document_ext)
            shutil.copyfile(request.path, document_path)

        document_request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=document_path, options=request.options)
        response = _classify_document(request=document_request, request_id=request_id, start_time=start_time)
    finally:
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)

    # 응답은 원본 요청 기준으로 되돌리고 불일치 문장을 붙임
    response.input_path = request.path
    response.source_type = request.source_type
    if response.result is not None:
        detail = response.result.rationale.detail or ""
        response.result.rationale.detail = (detail + " | " + note).strip(" |")
    elif response.error is not None:
        response.error.detail = ((response.error.detail or "") + " | " + note).strip(" |")
    return response


#------------------------------------------------------------------
# 음성 판정 근거 문장을 만든다. (primary_reason · detail)
# -in : outcome:dict = classify_audio() 결과
# -in : extract_result:dict = 워커 결과
# -in : audio_route:dict = _detect_audio_route 결과
# -in : include_excerpt:bool = SECURITY.INCLUDE_EXCERPT
# -out: primary_reason:str, detail:str, policy_item:str
#------------------------------------------------------------------
def _build_audio_rationale(outcome:dict, extract_result:dict, audio_route:dict, include_excerpt:bool):
    grade = outcome["label"]
    policy_item, policy_reason = build_policy_reason(grade=grade)
    duration_sec = float(extract_result.get("duration_sec", 0.0) or 0.0)
    transcribed_sec = float(extract_result.get("transcribed_sec", 0.0) or 0.0)
    speech_features = extract_result.get("speech_features") or {}
    language = extract_result.get("language") or "미상"
    deciding_chunk = outcome.get("deciding_chunk")

    #-------------------------------------------------------------------
    # 1) 주 근거 한 줄
    #-------------------------------------------------------------------
    if outcome.get("review_hint") == REVIEW_HINT_NO_SPEECH:
        primary_reason = f"말소리 없음 · 판정할 대사 없음 ({outcome.get('no_speech_reason', '')}) — 사람 검토 필요"
    elif deciding_chunk is not None:
        primary_reason = f"{format_range(deciding_chunk['start'], deciding_chunk['end'])} 구간 대사 — {policy_reason}"
    else:
        primary_reason = f"음성 대사 판정 — {policy_reason}"

    #-------------------------------------------------------------------
    # 2) 상세 : 등급 근거 · 확률 · 음성 정보 · 합치기 · 잘림 · 경로 바꿈 · 불일치 · 발췌
    #-------------------------------------------------------------------
    detail_parts:list = [policy_reason, build_grade_detail(grade=grade, probs=outcome["probs"])]
    detail_parts.append(f"음성 길이 {format_clock(duration_sec)} · 들은 길이 {format_clock(transcribed_sec)} · "
                        f"언어 {language} · 말하는 비율 {speech_features.get('speech_ratio', 0.0)} · "
                        f"판정 구간 {outcome.get('chunk_count', 0)}개")
    if outcome.get("chunk_count", 0) > 1:
        detail_parts.append("최종 등급은 구간 중 가장 높은 등급, 확률은 구간 확률의 noisy-OR")
    if extract_result.get("truncated"):
        heard_minutes = int(transcribed_sec // 60)
        detail_parts.append(f"녹음이 길어 앞 {heard_minutes}분만 들었음 — 그 뒤 대사는 판정에 들어가지 않음 (사람 검토)")
    if extract_result.get("repeat_dropped"):
        detail_parts.append(f"반복 문구 {extract_result['repeat_dropped']}개를 환각으로 보고 뺌")
    routed_from = audio_route.get("routed_from")
    if routed_from:
        detail_parts.append(f"source_type={routed_from} 로 왔지만 음성 파일이라 음성으로 판정함")
    if audio_route.get("note"):
        detail_parts.append(audio_route["note"])
    if include_excerpt and deciding_chunk is not None and deciding_chunk.get("text"):
        detail_parts.append(f"대사: {deciding_chunk['text'][:AUDIO_EXCERPT_CHARS]}")

    detail = " | ".join(detail_parts)
    return primary_reason, detail, policy_item


#------------------------------------------------------------------
# 음성 결과 processing.audio 를 만든다. (FR-009 — 전사 원문은 넣지 않음)
# -in : outcome:dict, extract_result:dict, audio_route:dict
# -out: audio_info:dict
#------------------------------------------------------------------
def _build_audio_info(outcome:dict, extract_result:dict, audio_route:dict) -> dict:
    speech_features = extract_result.get("speech_features") or {}
    deciding_chunk = outcome.get("deciding_chunk")
    deciding_summary = None
    if deciding_chunk is not None:
        deciding_summary = {
            "start": deciding_chunk["start"],
            "end": deciding_chunk["end"],
            "range": format_range(deciding_chunk["start"], deciding_chunk["end"]),
            "code": deciding_chunk["code"],
            "confidence": deciding_chunk["confidence"],
        }
    timing = extract_result.get("timing") or {}

    audio_info = {
        "format": extract_result.get("format", ""),
        "codec": extract_result.get("codec", ""),
        "sample_rate": extract_result.get("sample_rate", 0),
        "duration_sec": extract_result.get("duration_sec", 0.0),
        "transcribed_sec": extract_result.get("transcribed_sec", 0.0),
        "truncated": bool(extract_result.get("truncated")),
        "max_audio_sec": extract_result.get("max_audio_sec"),
        "language": extract_result.get("language", ""),
        "speech_ratio": speech_features.get("speech_ratio", 0.0),
        "segment_count": len(extract_result.get("transcript") or []),
        "repeat_dropped": extract_result.get("repeat_dropped", 0),
        "chunk_count": outcome.get("chunk_count", 0),
        "deciding_chunk": deciding_summary,
        "chunks": outcome.get("chunks", []),
        "probs_combined": outcome.get("combined"),
        "no_speech": outcome.get("review_hint") == REVIEW_HINT_NO_SPEECH,
        "routed_from": audio_route.get("routed_from"),
        "stt_sec": timing.get("stt_sec", 0.0),
    }
    return audio_info


#------------------------------------------------------------------
# 음성을 C/S/O 로 분류한다. (FR-001 · FR-003 · FR-004 · FR-005 · FR-006 · FR-007 · FR-009 · FR-010)
# -in : request:ClassifyRequest = 분류 요청 (source_type 은 원래 값 그대로 응답에 씀)
# -in : request_id:str, start_time:float
# -in : audio_route:dict = _detect_audio_route 결과
# -out: response:ClassifyResponse
#------------------------------------------------------------------
def _classify_audio(request:ClassifyRequest, request_id:str, start_time:float, audio_route:dict) -> ClassifyResponse:
    settings = _load_settings()
    audio_settings = _audio_settings(settings)

    # 1) LLM 분류기 · 점검 (문서 경로와 똑같이 — 오래 걸리는 받아쓰기 전에 먼저 막음, US1 수용 5)
    if _g_classifier is None:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message="LLM 분류기가 초기화되지 않았습니다. 서버 로그를 확인하세요.",
            detail="LLM 서버(http://localhost:8082)가 켜져 있는지, cso_policy.yaml이 올바른지 확인하세요.",
        )
    llm_allowed, llm_check_message = _check_llm_ready()
    if not llm_allowed:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message="LLM 분류 서버 점검 실패로 분류하지 않았습니다.",
            detail=llm_check_message,
        )

    # 2) 받아쓰기 환경 (리눅스 설치형은 mlx-whisper 가 없음 → 분명히 거부, tasks T014)
    audio_cfg = build_audio_worker_config(settings)
    stt_ok, stt_message = stt_available(audio_cfg)
    if not stt_ok:
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code="MODEL_ERROR", message="음성 받아쓰기 모델 없음", detail=stt_message)

    # 3) 받아쓰기 (요청 옵션 max_audio_sec 가 있으면 그 값, 없으면 AUDIO.MAX_AUDIO_SEC)
    max_audio_sec = request.options.max_audio_sec
    if not max_audio_sec or max_audio_sec <= 0:
        max_audio_sec = int(audio_settings.get("MAX_AUDIO_SEC", 7200))
    extract_result, extract_error_code, extract_message = extract_audio(source=request.path, audio_cfg=audio_cfg,
                                                                        max_audio_sec=int(max_audio_sec))
    if extract_error_code:
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code=extract_error_code, message=extract_message,
                               detail=audio_route.get("note", ""))

    # 4) 구간 판정 (문서와 같은 LLM · 같은 입력 상한)
    max_chars = int((settings.get("LIMITS") or {}).get("MAX_DOC_CHARS", 1500))
    outcome, classify_error = classify_audio(extract_result=extract_result, llm_classifier=_active_classifier(),
                                             audio_settings=audio_settings, max_chars=max_chars)
    if classify_error != 0:
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code="MODEL_ERROR", message=f"LLM 분류 실패 (code={classify_error})")

    # 5) 근거 (결정 구간 시각 · 발췌는 INCLUDE_EXCERPT 일 때만)
    include_excerpt = bool((settings.get("SECURITY") or {}).get("INCLUDE_EXCERPT", True))
    primary_reason, detail, policy_item = _build_audio_rationale(outcome=outcome, extract_result=extract_result,
                                                                 audio_route=audio_route, include_excerpt=include_excerpt)

    # 6) 세부 호수 추정 (참고용) — 결정 구간의 글로 (FR-010)
    deciding_chunk = outcome.get("deciding_chunk") or {}
    item_estimate = _run_item_estimate(grade=outcome["label"], text=deciding_chunk.get("text", ""), kind="음성")
    primary_reason, detail, estimated_item, estimated_items = apply_item_estimate(
        primary_reason=primary_reason, detail=detail, estimate=item_estimate,
    )
    rationale = Rationale(
        primary_reason=primary_reason,
        detail=detail,
        policy_item=policy_item,
        keywords=outcome.get("keywords", []),
        estimated_item=estimated_item,
        estimated_items=estimated_items,
        **criteria_rationale_fields(item_estimate),   # MD-016 기관 세부항목
    )

    # 7) 처리 정보 (전사 글자 수 · 음성 정보)
    transcript = extract_result.get("transcript") or []
    transcript_length = 0
    for segment in transcript:
        transcript_length = transcript_length + len(str(segment.get("text", "")))
    processing = ProcessingInfo(
        extracted_text_length=transcript_length,
        pages_processed=0,
        frames_analyzed=0,
        audio_transcribed=len(transcript) > 0,
        embedding_matched_docs=0,
        audio=_build_audio_info(outcome=outcome, extract_result=extract_result, audio_route=audio_route),
    )

    # 8) 응답 (잘렸으면 partial=true — 트리아지 audio_truncated)
    is_truncated = bool(extract_result.get("truncated"))
    partial_value = None
    if is_truncated:
        partial_value = True
    return ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=outcome["label"],
            code=outcome["code"],
            confidence=outcome["confidence"],
            probs=outcome["probs"],
            rationale=rationale,
            processing=processing,
            partial=partial_value,
        ),
        error=None,
        elapsed_ms=int((time.time() - start_time) * 1000),
    )


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: POST /classify/batch — 일괄 분류
#----------------------------------------------------------------------
@app.post("/classify/batch", response_model=BatchClassifyResponse)
def classify_batch(request:BatchClassifyRequest):
    """
    복수 파일/URL을 일괄 분류한다.

    -in : request:BatchClassifyRequest = {
           "requests": [ClassifyRequest, ...],  # 분류할 요청 목록
           "parallel": int  # 병렬 처리 수 (1~10, 기본값 1=순차)
         }
    -out: BatchClassifyResponse = {
           "batch_id": "uuid",
           "total": 10,
           "success": 9,
           "failed": 1,
           "results": [BatchItemResult, ...],
           "elapsed_ms": 15234,
           "timestamp": "2026-12-08T10:30:00Z"
         }
    """
    # 요청 시간 기록
    start_time = time.time()

    # batch_id 생성
    batch_id = str(uuid4())

    # [bong][2026-12-09] 한 번에 받을 요청 수 제한 (M7)
    #   => 예전에는 상한이 없어서 수만 건을 한 요청에 넣으면 서버가 오래 붙잡혔다.
    max_batch_size:int = _load_settings().get("LIMITS", {}).get("MAX_BATCH_SIZE", 100)
    if len(request.requests) > max_batch_size:
        raise HTTPException(
            status_code=400,
            detail=f"한 번에 최대 {max_batch_size}건까지 보낼 수 있습니다 (받은 요청 {len(request.requests)}건).",
        )

    # 병렬 처리 수 확인
    parallel_count = request.parallel if request.parallel > 0 else 1

    # 전체 요청 수
    total_requests = len(request.requests)

    print("=" * 80)
    print(f"일괄 분류 시작: batch_id={batch_id}, total={total_requests}, parallel={parallel_count}")
    print("=" * 80)

    #==============================================================
    # [bong][2026-12-08] Phase 4: 병렬 또는 순차 처리
    #   parallel=1이면 순차 처리, 그 이상이면 ThreadPoolExecutor로 병렬 처리
    #==============================================================
    results:list[BatchItemResult] = []
    success_count:int = 0
    failed_count:int = 0

    if parallel_count == 1:
        # 순차 처리
        for idx, classify_request in enumerate(request.requests):
            print(f"\n[진행] {idx+1}/{total_requests} 처리 중...")

            # [bong][2026-12-09] _classify_and_save() 로 호출 => batch_id 가 함께 저장되고, 예외가 나도 오류 응답으로 돌아옴
            #   => 예전에는 classify() 를 불러 batch_id 가 저장되지 않았고, 예외 한 건이 배치 전체를 500 으로 만들었다.
            item_response = _redact_response(_classify_and_save(request=classify_request, batch_id=batch_id), channel="response")   # [bong][2026-12-28] MD-038

            # 결과 저장
            item_result = BatchItemResult(
                index=idx,
                request=classify_request,
                response=item_response,
            )
            results.append(item_result)

            # 성공/실패 카운트
            if item_response.status == Status.SUCCESS:
                success_count += 1
            else:
                failed_count += 1

    else:
        # 병렬 처리 (ThreadPoolExecutor 사용)
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def process_single_request(idx:int, classify_request:ClassifyRequest) -> BatchItemResult:
            """단일 요청을 처리하고 BatchItemResult를 반환한다."""
            print(f"\n[병렬] {idx+1}/{total_requests} 처리 중... (thread={threading.current_thread().name})")

            # [bong][2026-12-09] batch_id 를 함께 저장하도록 _classify_and_save() 로 호출
            item_response = _redact_response(_classify_and_save(request=classify_request, batch_id=batch_id), channel="response")   # [bong][2026-12-28] MD-038

            # 결과 저장
            item_result = BatchItemResult(
                index=idx,
                request=classify_request,
                response=item_response,
            )

            # 성공/실패 카운트 (로깅용)
            if item_response.status == Status.SUCCESS:
                print(f"[병렬] {idx+1}/{total_requests} 성공: {item_response.result.label if item_response.result else 'N/A'}")
            else:
                print(f"[병렬] {idx+1}/{total_requests} 실패: {item_response.error.message if item_response.error else 'N/A'}")

            return item_result

        # ThreadPoolExecutor로 병렬 처리
        with ThreadPoolExecutor(max_workers=parallel_count) as executor:
            # 모든 요청을 future로 제출
            future_to_idx = {
                executor.submit(process_single_request, idx, req): idx
                for idx, req in enumerate(request.requests)
            }

            # 완료된 future부터 결과 수집
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    item_result = future.result()
                    results.append(item_result)

                    # 성공/실패 카운트
                    if item_result.response.status == Status.SUCCESS:
                        success_count += 1
                    else:
                        failed_count += 1

                except Exception as e:
                    # [bong][2026-12-09] 예외 난 항목도 결과 목록에 오류로 넣음 (M7)
                    #   => 예전에는 failed 만 늘고 results 에서 빠져서 total 과 results 개수가 달랐다.
                    print(f"[error]일괄 분류=>예상치 못한 오류 (idx={idx}): {e}")
                    failed_request = request.requests[idx]
                    failed_response = _error_response(
                        request=failed_request, request_id=str(uuid4()), start_time=start_time,
                        code="INTERNAL_ERROR", message=f"일괄 처리 중 예상하지 못한 오류: {e}",
                    )
                    results.append(BatchItemResult(index=idx, request=failed_request, response=failed_response))
                    failed_count += 1

        # 인덱스 순으로 정렬
        results.sort(key=lambda x: x.index)

    # 처리 시간 계산
    elapsed_ms = int((time.time() - start_time) * 1000)

    print("=" * 80)
    print(f"일괄 분류 완료: batch_id={batch_id}, success={success_count}, failed={failed_count}, elapsed={elapsed_ms}ms")
    print("=" * 80)

    # 최종 응답
    return BatchClassifyResponse(
        batch_id=batch_id,
        total=total_requests,
        success=success_count,
        failed=failed_count,
        results=results,
        elapsed_ms=elapsed_ms,
    )


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: GET /results — 저장된 결과 조회
#----------------------------------------------------------------------
# [bong][2026-12-16] MD-003 : review_status · review_reason 필터 (검토 대기 목록, FR-006)
#   => 거르면 위험한 사유(underclass_risk_c)부터, 같은 사유 안에서는 오래된 것부터 나온다.
@app.get("/results")
def get_results(limit:int = 100, offset:int = 0, review_status:str = "", review_reason:str = "",
                x_moai_ui:Optional[str] = Header(default=None)):   # [bong][2026-12-28] MD-038 웹 화면이 부른 것인지
    """
    저장된 분류 결과 목록을 조회한다.

    -option : limit:int = 조회할 최대 개수 (기본값: 100)
    -option : offset:int = 건너뛸 레코드 수 (기본값: 0)
    -out: dict = {
           "total": 100,
           "results": [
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
                   "probs": {...},
                   "rationale": {...},
                   "processing": {...},
                   "elapsed_ms": 1523,
                   "created_at": "2026-12-08T10:30:00Z"
               },
               ...
           ]
         }
    """
    # [bong][2026-12-16] 필터 값 검사 (모르는 값이면 400 — 오타로 빈 목록을 '대기 없음'으로 오해하지 않게)
    if review_status and review_status not in REVIEW_STATUSES:
        raise HTTPException(status_code=400, detail=f"review_status 는 {REVIEW_STATUSES} 중 하나여야 합니다: {review_status}")
    if review_reason and review_reason not in REVIEW_REASONS_BY_RISK:
        raise HTTPException(status_code=400, detail=f"review_reason 는 {REVIEW_REASONS_BY_RISK} 중 하나여야 합니다: {review_reason}")

    result_store = get_result_store()
    results = result_store.list_results(limit=limit, offset=offset,
                                        review_status=review_status, review_reason=review_reason)

    # [bong][2026-12-09] total 을 '이번 페이지 건수'가 아니라 'DB 전체 건수'로 고침 (M6)
    #   => 예전에는 3건 저장 후 limit=1 로 조회하면 total=1 이 나와 페이지를 나눌 수 없었다.
    # [bong][2026-12-16] 필터가 있으면 그 조건에 맞는 건수
    total_count = result_store.count_results(review_status=review_status, review_reason=review_reason)

    return {
        "total": total_count,        # DB 에 저장된 전체 결과 수
        "count": len(results),       # 이번 페이지에 담긴 결과 수
        "limit": limit,
        "offset": offset,
        "results": [_redact_stored_row(row=row, ui_header=x_moai_ui) for row in results],   # [bong][2026-12-28] MD-038
    }


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: GET /results/{request_id} — 특정 결과 조회
#----------------------------------------------------------------------
@app.get("/results/{request_id}")
def get_result_by_id(request_id:str, x_moai_ui:Optional[str] = Header(default=None)):   # [bong][2026-12-28] MD-038 x_moai_ui
    """
    요청 ID로 특정 분류 결과를 조회한다.

    -in : request_id:str = 조회할 요청의 ID (UUID)
    -out: dict = 결과 dict. 없으면 404 오류.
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
             "probs": {...},
             "rationale": {...},
             "processing": {...},
             "elapsed_ms": 1523,
             "created_at": "2026-12-08T10:30:00Z"
         }
    """
    result_store = get_result_store()
    result = result_store.get_result(request_id)

    if result is None:
        raise HTTPException(status_code=404, detail=f"요청 ID {request_id}에 해당하는 결과를 찾을 수 없습니다.")

    # [bong][2026-12-22] MD-013 : 군집 전파로 반영된 결과면 어느 군집에서 왔는지 (없으면 칸을 만들지 않음)
    cluster_info = _g_cluster.propagation_of(request_id=request_id)
    if cluster_info is not None:
        result["cluster"] = cluster_info

    return _redact_stored_row(row=result, ui_header=x_moai_ui)   # [bong][2026-12-28] MD-038


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: GET /statistics — 통계 조회
#----------------------------------------------------------------------
@app.get("/statistics")
def get_statistics():
    """
    분류 결과를 통계를 조회한다.

    -out: dict = {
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
    result_store = get_result_store()
    statistics = result_store.get_statistics()

    return statistics


#######################################################################################################
# [bong][2026-12-16] MD-001 비동기 분류 API (문서중앙화 연동)
#   => 접수(POST /classify/async, 바로 202)와 처리(워커 스레드)를 나눈다.
#   => 워커는 동기 /classify 와 같은 _classify_and_save() 를 불러 결과 형식 · 저장 방식이 똑같다.
#   => 자세한 규격 : specs/MD-001-async-classify-api, specs/MD-001-async-classify-api/비동기분류API_사용설명서_20261216.md
#######################################################################################################

# 목록 조회의 status 값 (US3 의 'failed' 는 error 와 같은 뜻으로 받음)
JOB_STATUS_VALUES = ["queued", "running", "done", "error"]
JOB_STATUS_ALIASES = {"failed": "error"}
CALLBACK_STATUS_VALUES = ["none", "pending", "sent", "failed"]


#------------------------------------------------------------------
# 지금 설정을 돌려준다. (워커 · 콜백 전송기가 부를 때마다 최신 값을 읽도록 함수로 넘김)
# => _load_settings 를 이름으로 찾아 부르므로, 시험에서 app._load_settings 를 바꿔도 그대로 반영된다.
# -out: settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def _current_settings() -> dict:
    return _load_settings()


#------------------------------------------------------------------
# 비동기 분류 작업 큐 · 워커 · 콜백 전송기를 준비하고 시작한다. (서버 시작 때 _lifespan 이 부름)
# => ASYNC.ENABLED 가 false 면 아무것도 하지 않음 (엔드포인트는 503)
# => 순서 : 작업 테이블 준비 → running 작업 복구 → 워커 시작 → 못 보낸 콜백 다시 보내기
#------------------------------------------------------------------
def start_async_jobs():
    global _g_job_store, _g_job_worker, _g_callback_sender

    settings = _load_settings()
    async_settings = settings.get("ASYNC", {}) or {}
    if not async_settings.get("ENABLED", False):
        print("*비동기 분류: 꺼짐 (ASYNC.ENABLED=false)")
        return

    # 1) 작업 저장소 (결과 DB 와 같은 파일)
    result_db_path = get_result_store().db_path
    _g_job_store = JobStore(db_path=result_db_path)

    # 2) 지난번 서버가 처리 도중 꺼졌으면 running 작업을 queued 로 되돌림 (SC-002)
    _g_job_store.recover_running()

    # 3) 콜백 전송기 · 워커 (작업이 끝나면 콜백 전송기를 부름)
    # [bong][2026-12-16] MD-002 : 콜백 본문에 라벨 묶음 포함 (LABEL.ENABLED 일 때)
    _g_callback_sender = CallbackSender(job_store=_g_job_store, settings_getter=_current_settings,
                                        label_builder=_label_for_callback, lexicon_getter=_keyword_lexicon)   # [bong][2026-12-28] MD-038 lexicon_getter
    _g_job_worker = JobWorker(
        job_store=_g_job_store,
        classify_func=_run_async_job,
        settings_getter=_current_settings,
        on_finished=_on_async_job_finished,   # [bong][2026-12-31] MD-040 : 콜백 전송 + PC 가 올린 파일 지우기
    )
    _g_job_worker.start()

    # 4) 처리는 끝났는데 콜백을 못 보낸 채 꺼진 작업 → 다시 보냄
    pending_job_ids = _g_job_store.list_pending_callbacks()
    for pending_job_id in pending_job_ids:
        _g_callback_sender.dispatch(pending_job_id)
    if pending_job_ids:
        print(f"*비동기 분류: 못 보낸 콜백 {len(pending_job_ids)}건 다시 보냄")

    # 5) 설정 경고
    if not async_settings.get("CALLBACK_SECRET", ""):
        print("[warn]startup=>ASYNC.CALLBACK_SECRET 이 비어 있어 callback_url 이 있는 요청은 400 으로 거절합니다.")
    if not async_settings.get("CALLBACK_ALLOW_HOSTS", []):
        print("[warn]startup=>ASYNC.CALLBACK_ALLOW_HOSTS 가 비어 있어 콜백을 보낼 수 없습니다 (폴링 GET /jobs/{id} 만 가능).")
    print(f"*비동기 분류: 켜짐 (대기 작업 {_g_job_store.count_queued()}건)")


#------------------------------------------------------------------
# [bong][2026-12-31] MD-040 : 비동기 작업 하나가 끝났을 때 (성공 · 실패 모두, 다시 시도할 때는 불리지 않음)
#------------------------------------------------------------------
def _on_async_job_finished(job_id:str):
    try:
        _g_pc_agent.on_job_finished(job_id)
    finally:
        _g_callback_sender.dispatch(job_id)


#------------------------------------------------------------------
# 워커를 멈춘다. (서버 종료 때 _lifespan 이 부름)
# => 처리 중 작업이 5초 안에 안 끝나면 그대로 두고 종료 → running 으로 남아 다음 시작 때 복구
#------------------------------------------------------------------
def stop_async_jobs():
    global _g_job_worker
    if _g_job_worker is not None:
        _g_job_worker.stop(timeout_sec=5)
        _g_job_worker = None


#------------------------------------------------------------------
# 비동기 작업 하나를 분류한다. (워커가 부르는 분류 함수)
# => 저장된 작업(dict)을 ClassifyRequest 로 되돌려 동기 /classify 와 같은 _classify_and_save() 를 부름 (FR-003)
# -in : job:dict = JobStore 의 작업 {'job_id', 'doc_id', 'source_type', 'path', 'options', ...}
# -out: response:ClassifyResponse = 분류 결과 (오류여도 status=error 응답)
#------------------------------------------------------------------
def _run_async_job(job:dict) -> ClassifyResponse:
    # [bong][2026-12-16] MD-006 : 재분류 작업이면 options 안의 재분류 표시를 떼어 냄 (분류 옵션에는 넘기지 않음)
    plain_options, reclassify_mark = split_reclassify_mark(job.get("options"))
    # [bong][2026-12-30] MD-045 : 시뮬레이션 작업이면 판정만 하고 항목에 씀 (결과 저장 없음)
    plain_options, simulate_mark = split_simulate_mark(plain_options)
    if simulate_mark:
        return _g_simulate.run_job(job=job, options=plain_options, mark=simulate_mark)
    options = ClassifyOptions(**plain_options)
    classify_request = ClassifyRequest(source_type=job["source_type"], path=job["path"], options=options)
    # [bong][2026-12-16] MD-002 : 접수 때 계산한 해시('sha256:…')를 넘겨 다시 계산하지 않음
    known_sha256 = None
    file_hash = job.get("file_hash") or ""
    # [bong][2026-12-23] MD-031 : 공유폴더 스캔 작업은 며칠씩 기다릴 수 있어 그 사이 파일이 바뀔 수 있음
    #   => 접수 때 해시를 쓰면 '새 내용의 등급' 이 '옛 내용의 해시' 에 붙어, 같은 해시의 사본이 틀린 등급을 재사용함
    #   => 넘기지 않으면 _content_sha256_of 가 판정한 파일로 다시 계산
    is_scan_job = str(job["doc_id"]).startswith(SCAN_DOC_PREFIX)
    if file_hash.startswith("sha256:") and not is_scan_job:
        known_sha256 = file_hash[len("sha256:"):]
    # [bong][2026-12-16] MD-006 : 재분류면 원인 'reclassify' · 배치 ID, 키 약한(doc_id 없던) 결과는 doc_id 를 남기지 않음
    doc_id = job["doc_id"]
    history_cause = None
    reclassify_batch_id = None
    if reclassify_mark:
        history_cause = CAUSE_RECLASSIFY
        reclassify_batch_id = reclassify_mark.get("batch_id")
        if reclassify_mark.get("key_weak"):
            doc_id = None
    response = _classify_and_save(request=classify_request, batch_id=None, doc_id=doc_id, job_id=job["job_id"],
                                  content_sha256=known_sha256, history_cause=history_cause,
                                  reclassify_batch_id=reclassify_batch_id)
    # [bong][2026-12-22] MD-026 : 비동기 작업은 응답을 통째로 DB(classify_jobs.result_json)에 저장하므로 발췌 글을 뺌
    if response.result is not None:
        response.result.document = text_chunk_judge.without_excerpt(response.result.document)
    return response


#------------------------------------------------------------------
# 작업 저장소를 돌려준다. 비동기 분류가 꺼져 있으면 503.
# -out: job_store:JobStore
#------------------------------------------------------------------
def _require_job_store() -> JobStore:
    if _g_job_store is None:
        raise HTTPException(status_code=503,
                            detail="비동기 분류가 꺼져 있습니다. settings.yaml 의 ASYNC.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요.")
    return _g_job_store


#------------------------------------------------------------------
# 작업 dict 를 JobResponse 로 바꾼다.
# -in : job:dict = JobStore 의 작업
# -out: job_response:JobResponse
#------------------------------------------------------------------
def _job_to_response(job:dict) -> JobResponse:
    result_response = None
    if job.get("result"):
        result_response = ClassifyResponse(**job["result"])   # 저장해 둔 결과를 /classify 응답 형식으로 되돌림
        result_response = _redact_response(result_response, channel="jobs")   # [bong][2026-12-28] MD-038

    return JobResponse(
        job_id=job["job_id"],
        doc_id=job["doc_id"],
        source_type=job["source_type"],
        path=job["path"],
        status=job["status"],
        priority=job.get("priority", 5),
        attempts=job.get("attempts", 0),
        request_id=job.get("request_id"),
        result=result_response,
        error_message=job.get("error_message") or "",
        callback_url=job.get("callback_url"),
        callback_status=job.get("callback_status") or "none",
        callback_attempts=job.get("callback_attempts", 0),
        callback_error=job.get("callback_error") or "",
        created_at=job["created_at"],
        started_at=job.get("started_at"),
        finished_at=job.get("finished_at"),
    )


#----------------------------------------------------------------------
# POST /classify/async — 분류 접수 (바로 202, 뒤에서 처리)
# -in : request:AsyncClassifyRequest = {
#         "doc_id":"DOC-123", "source_type":"document", "path":"/data/a.hwpx",
#         "options":{}, "callback_url":"https://dms.local/moai/callback", "priority":5 }
# -out: 202 AsyncAcceptResponse = {"job_id":"j_…", "status":"queued", "doc_id":"DOC-123", "deduplicated":false}
#       400 = 경로 · 콜백 주소 · 파일 문제, 429 = 대기열 가득, 503 = 비동기 분류 꺼짐
#----------------------------------------------------------------------
@app.post("/classify/async", response_model=AsyncAcceptResponse, status_code=202)
def classify_async(request:AsyncClassifyRequest):
    """분류 요청을 접수만 하고 바로 job_id 를 돌려준다. 결과는 GET /jobs/{job_id} 또는 콜백으로 받는다."""
    # 1) 비동기 분류가 켜져 있는지
    job_store = _require_job_store()
    settings = _load_settings()
    async_settings = settings.get("ASYNC", {}) or {}

    # 2) 입력 경로 검사 (동기 /classify 와 같은 validate_source_path — 허용 폴더 · 내부망 URL 차단)
    path_ok, path_message = validate_source_path(path=request.path, settings=settings)
    if not path_ok:
        raise HTTPException(status_code=400, detail=f"PATH_NOT_ALLOWED: {path_message}")

    # 3) 콜백 주소 검사 (허용 호스트 목록 · 서명 비밀값)
    if request.callback_url:
        if not async_settings.get("CALLBACK_SECRET", ""):
            raise HTTPException(status_code=400,
                                detail="CALLBACK_NOT_ALLOWED: 서버에 ASYNC.CALLBACK_SECRET 이 없어 콜백을 받을 수 없습니다.")
        callback_ok, callback_message = is_callback_url_allowed(callback_url=request.callback_url, settings=settings)
        if not callback_ok:
            raise HTTPException(status_code=400, detail=f"CALLBACK_NOT_ALLOWED: {callback_message}")

    # 4) 파일 해시 (멱등 키) — 로컬 파일이 없으면 여기서 바로 400
    head_timeout_sec = float(async_settings.get("URL_HEAD_TIMEOUT_SEC", 3))
    file_hash, hash_message = compute_source_hash(path=request.path, head_timeout_sec=head_timeout_sec)
    if not file_hash:
        raise HTTPException(status_code=400, detail=f"PATH_NOT_FOUND: {hash_message}")

    # 5) 작업 저장 (같은 doc_id + 같은 파일이면 기존 작업)
    job, deduplicated, error = job_store.enqueue(
        doc_id=request.doc_id,
        source_type=request.source_type.value,
        path=request.path,
        file_hash=file_hash,
        options=request.options.model_dump(mode="json"),
        callback_url=request.callback_url,
        priority=request.priority,
        max_queue=int(async_settings.get("MAX_QUEUE", 1000)),
        policy_hash=_g_policy_registry.version,   # [bong][2026-12-16] MD-006 : 정책이 바뀌면 같은 문서 · 같은 파일도 새 작업
    )
    if error == 1001:
        raise HTTPException(status_code=429, detail="대기 중인 작업이 너무 많습니다 (ASYNC.MAX_QUEUE). 잠시 뒤 다시 보내세요.")
    if error != 0:
        raise HTTPException(status_code=500, detail="작업을 저장하지 못했습니다. 서버 로그를 확인하세요.")

    # 6) 새 작업이면 워커를 깨움 (기다리지 않고 바로 처리 시작)
    if not deduplicated and _g_job_worker is not None:
        _g_job_worker.wake()

    return AsyncAcceptResponse(job_id=job["job_id"], status=job["status"], doc_id=job["doc_id"], deduplicated=deduplicated)


#----------------------------------------------------------------------
# GET /jobs — 작업 목록 + 대기열 통계 (US3)
# -option : status = queued / running / done / error (failed 도 error 로 받음)
# -option : doc_id · callback_status(none/pending/sent/failed)
# -option : created_from · created_to = 접수 시각 범위 (ISO, 예: 2026-12-16 · 2026-12-16T09:00)
# -option : limit(1~500, 기본 100) · offset
# -out: JobListResponse = {"total", "count", "limit", "offset", "jobs":[...], "stats":{...}}
#----------------------------------------------------------------------
@app.get("/jobs", response_model=JobListResponse)
def list_jobs(status:str = "", doc_id:str = "", callback_status:str = "",
              created_from:str = "", created_to:str = "", limit:int = 100, offset:int = 0):
    """비동기 작업 목록과 대기 길이 · 평균 처리 시간을 조회한다."""
    job_store = _require_job_store()

    # 1) status 값 확인 ('failed' → 'error')
    normalized_status = JOB_STATUS_ALIASES.get(status, status)
    if normalized_status and normalized_status not in JOB_STATUS_VALUES:
        raise HTTPException(status_code=400, detail=f"status 는 {', '.join(JOB_STATUS_VALUES)} 중 하나여야 합니다: {status}")
    if callback_status and callback_status not in CALLBACK_STATUS_VALUES:
        raise HTTPException(status_code=400, detail=f"callback_status 는 {', '.join(CALLBACK_STATUS_VALUES)} 중 하나여야 합니다: {callback_status}")

    # 2) 목록 · 통계 조회
    jobs, total = job_store.list_jobs(status=normalized_status, doc_id=doc_id, callback_status=callback_status,
                                      created_from=created_from, created_to=created_to, limit=limit, offset=offset)
    stats = job_store.get_stats()

    # 3) 응답 만들기
    job_responses:list = []
    for job in jobs:
        job_responses.append(_job_to_response(job))

    return JobListResponse(total=total, count=len(job_responses), limit=limit, offset=offset,
                           jobs=job_responses, stats=stats)


#----------------------------------------------------------------------
# GET /jobs/{job_id} — 작업 하나 조회 (상태 · 결과 · 콜백 상태)
# -in : job_id:str = 'j_...'
# -out: JobResponse (없으면 404)
#----------------------------------------------------------------------
@app.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id:str):
    """비동기 작업 하나의 상태와 결과를 조회한다."""
    job_store = _require_job_store()
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"작업 ID {job_id} 를 찾을 수 없습니다.")
    return _job_to_response(job)


#----------------------------------------------------------------------
# POST /jobs/{job_id}/callback/retry — 콜백 다시 보내기 (US2)
# => 처리가 끝난(done/error) 작업만, 지금 보내는 중이 아닐 때만. 뒤에서 보내고 바로 202.
# -in : job_id:str = 'j_...'
# -out: 202 JobResponse (callback_status=pending), 404 = 작업 없음, 409 = 아직 처리 중 · 콜백 주소 없음 · 보내는 중
#----------------------------------------------------------------------
@app.post("/jobs/{job_id}/callback/retry", response_model=JobResponse, status_code=202)
def retry_job_callback(job_id:str):
    """끝난 작업의 결과 콜백을 다시 보낸다."""
    job_store = _require_job_store()

    # 1) 작업 확인
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"작업 ID {job_id} 를 찾을 수 없습니다.")

    is_finished = job["status"] in ["done", "error"]
    has_callback_url = bool(job.get("callback_url"))
    if not has_callback_url:
        raise HTTPException(status_code=409, detail="콜백 주소(callback_url)가 없는 작업입니다.")
    if not is_finished:
        raise HTTPException(status_code=409, detail=f"아직 처리가 끝나지 않은 작업입니다 (status={job['status']}).")
    if _g_callback_sender is None or _g_callback_sender.is_in_flight(job_id):
        raise HTTPException(status_code=409, detail="지금 콜백을 보내는 중입니다. 잠시 뒤 GET /jobs/{job_id} 로 확인하세요.")

    #==============================================================
    # [bong][2026-12-21] 응답을 전송 시작 '전'에 만든다 (시간 경쟁 고침)
    # => 예전에는 dispatch 뒤에 작업을 다시 읽어서, 뒤의 전송 스레드가 그 사이에 끝나면
    #    응답이 'pending' 이 아니라 'sent' 로 나갔다 (test_callback_500_three_times_then_retry 가 가끔 실패).
    # => 이 API 의 응답 뜻은 "다시 보내기를 접수했다(pending)" 이므로, pending 으로 바꾼 직후의 상태를 돌려준다.
    #    실제 전송 결과는 GET /jobs/{job_id} 로 확인한다.
    #==============================================================
    # 2) pending 으로 표시
    job_store.update_callback(job_id=job_id, callback_status="pending")

    # 3) 접수 시점(pending) 상태로 응답을 먼저 만들어 둠
    accepted_response = _job_to_response(job_store.get_job(job_id))

    # 4) 뒤에서 전송 시작 (응답 내용에는 더 이상 영향 없음)
    _g_callback_sender.dispatch(job_id)

    return accepted_response
    #==============================================================


#######################################################################################################
# [bong][2026-12-16] MD-002 등급 라벨 (라벨 묶음 · 해시 조회 · 검증 · 사본/꼬리표 기록)
#   => 등급의 기준값은 DB(결과 저장소의 request_id · 본문 sha256)다. 파일에 붙이는 것은 모두 '힌트'.
#   => 원본 본문은 절대 고치지 않는다. 자세한 규격 : specs/MD-002-label-writeback, specs/MD-002-label-writeback/등급라벨_사용설명서_20261216.md
#######################################################################################################

SHA256_HEX_PATTERN = "^[0-9a-f]{64}$"   # 본문 해시 형식 (16진수 64자)


#------------------------------------------------------------------
# 분류 입력의 본문 sha256 을 구한다. (로컬 파일만, URL 이면 None)
# -in : path:str = '/Volumes/데이터/a.hwp'
# -option : known_sha256:str = 이미 계산한 값 (있으면 그대로 씀, default=None)
# -out: sha256_hex:Optional[str] = 16진수 64자 또는 None
#------------------------------------------------------------------
def _content_sha256_of(path:str, known_sha256:Optional[str]=None) -> Optional[str]:
    if known_sha256:
        return known_sha256
    if is_url(path):
        return None   # 다운로드한 임시 파일은 이미 지워져 원본 해시를 알 수 없음
    if not os.path.isfile(path):
        return None
    sha256_hex = file_sha256(path)
    if not sha256_hex:
        return None
    return sha256_hex


#------------------------------------------------------------------
# 판정 엔진 이름 (라벨의 engine_version)
# -out: engine_version:str = 'moai_decide 0.1.0 / llm=Qwen3.5-4B-MLX-4bit / vlm=qwen4-35b-a3b-reap25-ssd'
#------------------------------------------------------------------
def _engine_version() -> str:
    models = _load_settings().get("MODELS", {}) or {}
    llm_name = os.path.basename(str(models.get("LLM_MODEL", "") or "").rstrip("/"))
    vlm_name = os.path.basename(str(models.get("VLM_MODEL", "") or "").rstrip("/"))
    if not llm_name:
        llm_name = "auto"
    if not vlm_name:
        vlm_name = "auto"
    return f"moai_decide {ENGINE_VERSION} / llm={llm_name} / vlm={vlm_name}"   # [bong][2026-12-16] MD-006 : 판 상수 사용


#------------------------------------------------------------------
# 라벨 기능 설정 · 서명 키를 돌려준다. 꺼져 있거나 키가 없으면 503.
# -out: label_settings:dict = settings['LABEL']
# -out: keys:dict = {키id: 비밀값} (예전 키 포함)
# -out: active_key_id:str = 새 라벨을 서명할 키 id
#------------------------------------------------------------------
def _require_label():
    label_settings = _load_settings().get("LABEL", {}) or {}
    if not label_settings.get("ENABLED", False):
        raise HTTPException(status_code=503,
                            detail="등급 라벨이 꺼져 있습니다. settings.yaml 의 LABEL.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요.")

    keys = load_label_keys(label_settings)
    active_key_id = str(label_settings.get("ACTIVE_KEY_ID", "") or "")
    if active_key_id not in keys:
        raise HTTPException(status_code=503,
                            detail=f"서명 키가 없습니다. LABEL.KEYS 에 ACTIVE_KEY_ID('{active_key_id}') 의 비밀값을 넣으세요 (env: 환경변수도 확인).")
    return label_settings, keys, active_key_id


#------------------------------------------------------------------
# 결과 저장소에서 '분류에 성공한' 결과를 찾는다. 없으면 404, 실패한 분류면 409.
# -in : request_id:str = 요청 ID
# -out: result:dict = ResultStore.get_result() 결과
#------------------------------------------------------------------
def _get_success_result(request_id:str) -> dict:
    result = get_result_store().get_result(request_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"요청 ID {request_id} 에 해당하는 결과를 찾을 수 없습니다.")
    if result.get("status") != "success":
        raise HTTPException(status_code=409,
                            detail=f"분류에 실패한 결과라 라벨이 없습니다 (error_code={result.get('error_code')}).")
    return result


#------------------------------------------------------------------
# 분류 결과로 서명된 라벨 묶음을 만든다.
# -in : result:dict = 성공한 분류 결과
# -in : keys:dict · active_key_id:str = _require_label() 결과
# -out: bundle:dict
#------------------------------------------------------------------
def _make_label(result:dict, keys:dict, active_key_id:str) -> dict:
    return build_label_bundle(result=result, key_id=active_key_id, secret=keys[active_key_id])


#------------------------------------------------------------------
# 콜백 본문에 넣을 라벨을 만든다. (CallbackSender 가 부름, MD-002 FR-003)
# => 라벨이 꺼져 있거나 만들 수 없으면 None (콜백은 라벨 없이 그대로 보냄)
# -in : request_id:str = 요청 ID
# -out: bundle:Optional[dict]
#------------------------------------------------------------------
def _label_for_callback(request_id:str) -> Optional[dict]:
    try:
        label_settings, keys, active_key_id = _require_label()
        result = _get_success_result(request_id)
        return _make_label(result=result, keys=keys, active_key_id=active_key_id)
    except HTTPException:
        return None   # 라벨 꺼짐 · 키 없음 · 결과 없음 → 라벨 없이


#------------------------------------------------------------------
# 같은 본문 해시의 DB 최신 판정과 라벨을 비교한다. (DB 가 기준)
# -in : bundle:dict = 서명이 맞는 라벨 묶음
# -out: stale:bool = True 면 DB 최신 등급이 라벨과 다름
# -out: db_grade:Optional[str] · db_request_id:Optional[str] = DB 최신 판정 (없으면 None)
#------------------------------------------------------------------
def _compare_with_db(bundle:dict):
    content_sha256 = bundle.get("content_sha256")
    if not content_sha256:
        return False, None, None

    db_results = get_result_store().find_by_hash(content_sha256)
    if not db_results:
        return False, None, None

    # 같은 doc_id 의 최신 판정을 우선, 없으면 전체 최신
    chosen_result = db_results[0]
    for db_result in db_results:
        if db_result.get("doc_id") == bundle.get("doc_id"):
            chosen_result = db_result
            break

    db_grade = effective_grade(chosen_result)   # [bong][2026-12-16] MD-003 사람이 정한 등급 우선
    stale = db_grade != bundle.get("grade")
    return stale, db_grade, chosen_result.get("request_id")


#----------------------------------------------------------------------
# GET /label/by-hash/{sha256} — 본문 해시로 최신 라벨 다시 찾기 (US4, FR-007)
# => 꼬리표가 사라진 파일도 본문이 그대로면 등급을 복원한다. 'sha256:' 앞머리는 붙여도 되고 대소문자 무시.
# -in : sha256:str = 'a3f5…' (16진수 64자)
# -out: LabelByHashResponse = {content_sha256, count, labels:[라벨 묶음, …]} (최근 판정이 맨 앞, doc_id 마다 1건)
#       400 = 해시 형식 틀림, 404 = 없음 ('재분류 필요')
#----------------------------------------------------------------------
@app.get("/label/by-hash/{sha256}", response_model=LabelByHashResponse)
def get_label_by_hash(sha256:str):
    """본문 sha256 으로 저장된 최신 등급 라벨을 찾는다."""
    label_settings, keys, active_key_id = _require_label()

    # 1) 해시 형식 정리 · 확인
    content_sha256 = sha256.strip().lower()
    if content_sha256.startswith("sha256:"):
        content_sha256 = content_sha256[len("sha256:"):]
    if re.match(SHA256_HEX_PATTERN, content_sha256) is None:
        raise HTTPException(status_code=400, detail=f"sha256 은 16진수 64자여야 합니다: {sha256}")

    # 2) 조회
    results = get_result_store().find_by_hash(content_sha256)
    if not results:
        raise HTTPException(status_code=404,
                            detail="재분류 필요 : 이 본문 해시로 분류한 결과가 없습니다 (내용이 한 바이트라도 바뀌면 해시가 달라집니다).")

    # 3) 라벨 묶음 목록
    labels:list = []
    for result in results:
        labels.append(_make_label(result=result, keys=keys, active_key_id=active_key_id))

    return JSONResponse(content={"content_sha256": content_sha256, "count": len(labels), "labels": labels})


#----------------------------------------------------------------------
# GET /label/{request_id} — 서명된 라벨 묶음 (US1, FR-001 · FR-002)
# -in : request_id:str = 분류 결과 요청 ID
# -out: LabelBundle (moai.label/v1), 404 = 결과 없음, 409 = 분류 실패한 결과, 503 = 라벨 꺼짐 · 키 없음
#----------------------------------------------------------------------
@app.get("/label/{request_id}", response_model=LabelBundle)
def get_label(request_id:str):
    """분류 결과의 등급 라벨 묶음(서명 포함)을 돌려준다."""
    label_settings, keys, active_key_id = _require_label()
    result = _get_success_result(request_id)
    bundle = _make_label(result=result, keys=keys, active_key_id=active_key_id)
    # JSONResponse 로 그대로 : pydantic 이 숫자 형식을 바꾸면 서명 대상 바이트가 달라질 수 있어서
    return JSONResponse(content=bundle)


#----------------------------------------------------------------------
# POST /label/verify — 라벨 묶음 또는 파일 경로 검증 (US1 · US3, FR-002)
# -in : LabelVerifyRequest = {"bundle": {...}} 또는 {"path": "/a/보고서.hwp"} (둘 중 하나)
# -out: LabelVerifyResult = {valid, reason, source, content_check, actual_content_sha256, stale, db_grade, db_request_id, bundle}
#   reason : ok · bad_schema · unknown_key · signature_mismatch · content_mismatch(다른 파일의 꼬리표) · no_tag(꼬리표 없음)
#   stale  : 서명은 맞지만 DB 최신 등급이 다름 → DB 값을 따를 것
#----------------------------------------------------------------------
@app.post("/label/verify", response_model=LabelVerifyResult)
def verify_label(request:LabelVerifyRequest):
    """라벨 묶음의 서명, (경로면) 본문 해시, DB 최신 판정과의 일치를 검사한다."""
    label_settings, keys, active_key_id = _require_label()

    has_bundle = request.bundle is not None
    has_path = bool(request.path)
    if has_bundle == has_path:
        raise HTTPException(status_code=400, detail="bundle 과 path 중 하나만 보내세요.")

    #==============================================================
    # 1) 묶음을 직접 받은 경우 : 서명 → DB 비교
    #==============================================================
    if has_bundle:
        valid, reason = verify_bundle(bundle=request.bundle, keys=keys)
        verify_result = LabelVerifyResult(valid=valid, reason=reason, source="bundle", bundle=request.bundle)
        if valid:
            verify_result.stale, verify_result.db_grade, verify_result.db_request_id = _compare_with_db(request.bundle)
        return verify_result

    #==============================================================
    # 2) 파일 경로 : 꼬리표(ADS → 사이드카) 또는 사본 속성 읽기 → 서명 → 본문 해시 → DB 비교
    #==============================================================
    settings = _load_settings()
    path_ok, path_message = validate_source_path(path=request.path, settings=settings)
    if not path_ok or is_url(request.path):
        raise HTTPException(status_code=400, detail=f"PATH_NOT_ALLOWED: {path_message or 'URL 은 검사할 수 없습니다'}")
    if not os.path.isfile(request.path):
        raise HTTPException(status_code=404, detail=f"파일을 찾을 수 없습니다: {request.path}")

    stream_name = label_settings.get("ADS_STREAM_NAME", "moai.label")
    sidecar_suffix = label_settings.get("SIDECAR_SUFFIX", ".moai-label.json")
    actual_sha256 = file_sha256(request.path)

    # 2-1) 꼬리표 읽기, 없으면 사본 속성(MoaiLabelJson)
    bundle, source = read_tag(path=request.path, stream_name=stream_name, sidecar_suffix=sidecar_suffix)
    if bundle is None:
        copy_properties = read_copy_properties(request.path)
        if copy_properties.get("MoaiLabelJson"):
            try:
                bundle = json.loads(copy_properties["MoaiLabelJson"])
                source = "copy"
            except Exception:
                bundle = None

    if bundle is None:
        # 꼬리표가 없으면 해시로 찾아볼 수 있게 DB 값만 알려 줌
        no_tag_result = LabelVerifyResult(valid=False, reason="no_tag", source="", actual_content_sha256=actual_sha256)
        db_results = get_result_store().find_by_hash(actual_sha256) if actual_sha256 else []
        if db_results:
            no_tag_result.db_grade = effective_grade(db_results[0])   # [bong][2026-12-16] MD-003 사람이 정한 등급 우선
            no_tag_result.db_request_id = db_results[0].get("request_id")
        return no_tag_result

    # 2-2) 서명
    valid, reason = verify_bundle(bundle=bundle, keys=keys)
    verify_result = LabelVerifyResult(valid=valid, reason=reason, source=source,
                                      actual_content_sha256=actual_sha256, bundle=bundle)
    if not valid:
        return verify_result

    # 2-3) 본문 해시 (사본은 원래 내용이 달라 비교하지 않음 — 라벨의 해시는 '원본' 해시)
    if source == "copy":
        verify_result.content_check = "skipped_copy"
    elif not bundle.get("content_sha256"):
        verify_result.content_check = "not_applicable"
    elif bundle["content_sha256"] == actual_sha256:
        verify_result.content_check = "match"
    else:
        verify_result.content_check = "mismatch"
        verify_result.valid = False
        verify_result.reason = "content_mismatch"   # 다른 파일의 꼬리표를 붙였거나, 꼬리표를 붙인 뒤 내용이 바뀜
        return verify_result

    # 2-4) DB 비교
    verify_result.stale, verify_result.db_grade, verify_result.db_request_id = _compare_with_db(bundle)
    return verify_result


#----------------------------------------------------------------------
# POST /label/apply — 사본에 등급 속성 기록 또는 보조 꼬리표 (US2 · US3, FR-004 ~ FR-006)
# => 원본 본문은 절대 고치지 않는다. 작업 전후 원본 sha256 을 비교해 결과에 남긴다.
# -in : LabelApplyRequest = {"request_id": "…", "copy": true, "output_dir": "/Volumes/데이터/라벨사본"(선택)}
# -out: LabelApplyResult = {mode: copy|ads|sidecar|off, output_path, fallback_reason, original_unchanged, …}
#       404 = 결과 · 원본 없음, 409 = 분류 실패 · URL 입력 · 원본이 분류 뒤 바뀜, 400 = 경로 · 출력 폴더 불허
#----------------------------------------------------------------------
@app.post("/label/apply", response_model=LabelApplyResult)
def apply_label(request:LabelApplyRequest):
    """분류 결과의 등급을 사본 속성 또는 보조 꼬리표로 기록한다."""
    label_settings, keys, active_key_id = _require_label()
    settings = _load_settings()

    # 1) 결과 · 원본 확인
    result = _get_success_result(request.request_id)
    source_path = result.get("input_path", "")
    if is_url(source_path):
        raise HTTPException(status_code=409, detail="URL 로 분류한 결과라 기록할 원본 파일이 없습니다.")
    path_ok, path_message = validate_source_path(path=source_path, settings=settings)
    if not path_ok:
        raise HTTPException(status_code=400, detail=f"PATH_NOT_ALLOWED: {path_message}")
    if not os.path.isfile(source_path):
        raise HTTPException(status_code=404, detail=f"원본 파일을 찾을 수 없습니다: {source_path}")

    # 2) 원본이 분류한 뒤 바뀌지 않았는지 (바뀌었으면 이 라벨은 지금 파일의 등급이 아님)
    sha256_before = file_sha256(source_path)
    classified_sha256 = result.get("content_sha256")
    if classified_sha256 and classified_sha256 != sha256_before:
        raise HTTPException(status_code=409, detail="재분류 필요 : 원본 파일 내용이 분류한 뒤 바뀌었습니다.")

    bundle = _make_label(result=result, keys=keys, active_key_id=active_key_id)
    extension = os.path.splitext(source_path)[1].lower()
    apply_formats = []
    for format_extension in label_settings.get("APPLY_FORMATS", []) or []:
        apply_formats.append(str(format_extension).lower())   # 설정 확장자를 소문자로 맞춤

    mode:str = ""; output_path:str = ""; fallback_reason:str = ""; copy_sha256:str = ""; message:str = ""

    #==============================================================
    # 3) 사본 : 지원 형식이고 copy=true 이고 보호(DRM · 암호화)되지 않았을 때
    #==============================================================
    wants_copy = request.copy_file and extension in apply_formats
    if wants_copy:
        is_protected, protected_reason = detect_protected(source_path)
        if is_protected:
            fallback_reason = f"사본 대신 꼬리표 : {protected_reason}"
        else:
            # 출력 폴더 확인
            output_dir = request.output_dir or label_settings.get("OUTPUT_DIR", "data/label_out")
            dir_ok, dir_message = is_output_dir_allowed(output_dir=output_dir, settings=settings)
            if not dir_ok:
                raise HTTPException(status_code=400, detail=f"OUTPUT_DIR_NOT_ALLOWED: {dir_message}")

            # 사본 이름 : 보고서.docx → 보고서.S.25b8eec0.docx (등급 · 요청 ID 앞 8자리)
            stem = os.path.splitext(os.path.basename(source_path))[0]
            output_path = os.path.join(output_dir, f"{stem}.{bundle['grade']}.{request.request_id[:8]}{extension}")
            copy_ok, copy_message = write_copy(source_path=source_path, output_path=output_path, bundle=bundle)
            if copy_ok:
                mode = "copy"
                copy_sha256 = file_sha256(output_path)
            else:
                output_path = ""
                fallback_reason = f"사본 대신 꼬리표 : {copy_message}"

    #==============================================================
    # 4) 보조 꼬리표 : 사본을 만들지 않았으면 (지원 안 하는 형식 · copy=false · 보호 · 사본 실패)
    #==============================================================
    if mode != "copy":
        chosen_mode, choose_reason = choose_tag_mode(tag_mode=label_settings.get("TAG_MODE", "auto"), path=source_path)
        reasons:list = []
        for reason_text in [fallback_reason, choose_reason]:
            if reason_text:
                reasons.append(reason_text)
        tag_result = write_tag(
            path=source_path, bundle=bundle, mode=chosen_mode,
            stream_name=label_settings.get("ADS_STREAM_NAME", "moai.label"),
            sidecar_suffix=label_settings.get("SIDECAR_SUFFIX", ".moai-label.json"),
            fallback_reason=" / ".join(reasons),
        )
        if tag_result["mode"] == "failed":
            raise HTTPException(status_code=500, detail=f"꼬리표를 쓰지 못했습니다: {tag_result['message']}")
        mode = tag_result["mode"]
        output_path = tag_result["output_path"]
        fallback_reason = tag_result["fallback_reason"]
        message = tag_result["message"]

    # 5) 원본 본문이 그대로인지 (FR-005)
    sha256_after = file_sha256(source_path)
    original_unchanged = sha256_before == sha256_after
    if not original_unchanged:
        print(f"[error]apply_label=>원본 해시가 바뀜! {source_path} ({sha256_before} → {sha256_after})")

    return LabelApplyResult(
        request_id=request.request_id,
        source_path=source_path,
        mode=mode,
        output_path=output_path,
        fallback_reason=fallback_reason,
        original_sha256_before=sha256_before,
        original_sha256_after=sha256_after,
        original_unchanged=original_unchanged,
        copy_sha256=copy_sha256,
        message=message,
        bundle=bundle,
    )


#######################################################################################################
# [bong][2026-12-16] MD-003 확률 기반 트리아지와 검토 · 승인 API
#   => 저장 직전에 review_status 를 계산하고(_classify_and_save), 담당자 검토 · 승인 · 대기 목록 · 통계 API 를 연다.
#   => 판정 등급(code)은 절대 바꾸지 않는다. 사람이 정한 등급은 final_grade 에 따로 둔다.
#######################################################################################################

#------------------------------------------------------------------
# [bong][2026-12-28] MD-039 파일에 이미 붙은 라벨을 읽어 result.existing_labels 에 넣는다.
#   => EXISTING_LABEL.ENABLED 가 false 면 아무것도 하지 않음 (응답에 칸이 없음)
#   => 실패해도 분류 결과는 그대로 나감 (existing_labels_note 에 이유)
#   => /classify · 일괄 · 비동기 · 공유폴더 스캔이 모두 _classify_and_save 를 지나므로 여기 한 곳이면 됨
#   => 압축 · 메일 안에 든 파일의 라벨은 아직 읽지 않음 (2단계)
# -in : request:ClassifyRequest, response:ClassifyResponse (고침)
#------------------------------------------------------------------
def _attach_existing_labels(request:ClassifyRequest, response:ClassifyResponse):
    settings = _load_settings()
    if not (settings.get("EXISTING_LABEL") or {}).get("ENABLED") or response.result is None:
        return
    result = response.result
    try:
        label_settings, _warnings = merge_existing_label_settings(settings)
        if is_url(request.path):
            result.existing_labels, result.existing_labels_note = [], NOTE_URL_INPUT
            return
        bundle_settings = settings.get("LABEL") or {}
        tag_settings = {"stream_name": str(bundle_settings.get("ADS_STREAM_NAME") or "moai.label"),
                        "sidecar_suffix": str(bundle_settings.get("SIDECAR_SUFFIX") or ".moai-label.json")}
        labels, note = read_existing_labels(path=request.path, label_settings=label_settings,
                                            label_keys=load_label_keys(bundle_settings), tag_settings=tag_settings)
        result.existing_labels, _label_grade = compare_labels(labels=labels, final_code=result.final_grade or result.code)
        result.existing_labels_note = note
    except Exception as e:
        print(f"[warn]_attach_existing_labels=>{type(e).__name__}")
        result.existing_labels, result.existing_labels_note = [], NOTE_READ_ERROR


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : 저장소에 둘 수 있는 등급인지 점검하고 결과에 zone_check 를 붙인다. (등급 · 확률은 그대로)
# -in : review:dict|None = 트리아지 결과 (TRIAGE 가 꺼져 있으면 None → 표시만)
# -out: review:dict|None = 위반이면 검토 사유를 합친 값
#------------------------------------------------------------------
def _apply_zone_check(response:ClassifyResponse, response_dict:dict, review:Optional[dict]) -> Optional[dict]:
    try:
        settings = _load_settings()
        if not merge_zone_settings(settings)["ENABLED"]:
            return review
        row = {"code": response.result.code, "final_grade": response.result.final_grade, **(review or {})}
        zone = check_row(row=row, system_id=response.system_id, repository=response.repository, rules=build_zone_rules(settings))
        if zone is None:
            return review
        response.result.zone_check = zone
        response_dict["result"]["zone_check"] = zone
        if review is None:
            return None
        return apply_zone_review(review=review, zone=zone, triage_settings=merge_triage_settings(settings.get("TRIAGE")))
    except Exception as e:
        print(f"[error]_apply_zone_check=>{type(e).__name__}: {e}")   # 점검이 실패해도 분류 결과는 저장
        return review


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : 저장이 끝난 위반 결과의 경보를 뒤에서 보낸다. (같은 위반은 한 번만)
# -out: thread|None = 보내는 중인 스레드 (시험에서 기다리려고)
#------------------------------------------------------------------
def _send_zone_alert(response:ClassifyResponse, doc_id:Optional[str], content_sha256:Optional[str]):
    zone = response.result.zone_check if response.result is not None else None
    if zone is None or not zone["violated"]:
        return None
    try:
        settings = _load_settings()
        payload = build_alert_payload(request_id=response.request_id, doc_id=doc_id, path=response.input_path,
                                      system_id=response.system_id, repository=response.repository, zone=zone,
                                      review_status=response.result.review_status, policy_version=_g_policy_registry.version or None,
                                      mask_path=bool(merge_zone_settings(settings)["MASK_PATH"]))
        alert_key = alert_key_of(doc_key=doc_id or response.input_path, content_sha256=content_sha256,
                                 system_id=response.system_id, repository=response.repository, zone=zone)
        return dispatch_alert(store=get_result_store(), settings=settings, payload=payload, alert_key=alert_key)
    except Exception as e:
        print(f"[error]_send_zone_alert=>{type(e).__name__}: {e}")
        return None


#------------------------------------------------------------------
# 저장할 결과의 검토 상태를 정한다.
# -in : response:ClassifyResponse = 성공한 분류 응답
# -in : request_id:str = 요청 ID (표본 선택에 씀)
# -in : doc_id:str|None · content_sha256:str|None = 같은 문서의 사람 확정을 찾는 열쇠
# -out: review:dict|None = save_result(review=…) 에 넘길 값 (TRIAGE 꺼짐 · 오류면 None)
# -out: override_source:dict|None = 이어받은 사람 확정 결과 (없으면 None)
#------------------------------------------------------------------
def _triage_for_save(response:ClassifyResponse, request_id:str, doc_id:Optional[str],
                     content_sha256:Optional[str]):
    try:
        triage_settings = merge_triage_settings(_load_settings().get("TRIAGE"))
        if not triage_settings.get("ENABLED"):
            return None, None

        judged_code = response.result.code
        judged_probs = response.result.probs

        # [bong][2026-12-16] MD-005 : 업무 기본등급을 반영한 최종 등급 (없으면 판정 등급)
        final_code = response.result.final_grade or judged_code
        inferred_raise = response.result.grade_source == SOURCE_INFERRED

        # 1) 같은 문서를 사람이 이미 정했으면 그 등급 유지 (FR-007, US3)
        override_source = get_result_store().find_manual_override(doc_id=doc_id, content_sha256=content_sha256)
        if override_source is not None:
            review = {
                "review_status": REVIEW_REVIEWED,
                "review_reason": REASON_OVERRIDE_KEPT,
                "provisional_grade": None,
                "final_grade": override_source["final_grade"],
                "manual_override": True,
                "reviewer": override_source.get("reviewer"),
                "reviewed_at": override_source.get("reviewed_at"),
            }
            return review, override_source

        # 2) 규칙대로 트리아지 (US1 · US4)
        decided = decide_review_status(code=judged_code, probs=judged_probs, request_id=request_id,
                                       triage_settings=triage_settings,
                                       final_code=final_code, inferred_raise=inferred_raise,   # [bong][2026-12-16] MD-005
                                       low_resolution=_is_low_resolution_preview(response),   # [bong][2026-12-16] MD-008
                                       marking_grade=_marking_review_grade(response),          # [bong][2026-12-16] MD-010
                                       criteria_grade=_criteria_review_grade(response),        # [bong][2026-12-17] MD-016
                                       audio_truncated=_audio_review_flags(response)["truncated"],   # [bong][2026-12-17] MD-017
                                       no_speech=_audio_review_flags(response)["no_speech"],         # [bong][2026-12-17] MD-017
                                       detector_raise=response.result.grade_source == SOURCE_DETECTOR,   # [bong][2026-12-18] MD-021
                                       fewshot_raise=response.result.grade_source == SOURCE_FEWSHOT,     # [bong][2026-12-18] MD-022
                                       doc_chunks_truncated=text_chunk_judge.is_document_truncated(response.result),   # [bong][2026-12-22] MD-026
                                       fingerprint_raise=response.result.grade_source == SOURCE_FINGERPRINT,   # [bong][2026-12-22] MD-027
                                       public_suggested=bool((response.result.public_match or {}).get("suggested_grade")),   # [bong][2026-12-24] MD-034
                                       label_grade=compare_labels(labels=response.result.existing_labels or [], final_code=final_code)[1],   # [bong][2026-12-28] MD-039
                                       text_marking_grade=_text_marking_review_grade(response),   # [bong][2026-12-29] MD-041
                                       secret_grade=highest_grade(response.result.secrets))       # [bong][2026-12-29] MD-044
        review = dict(decided)
        # [bong][2026-12-21] MD-023 : 문서유형 힌트 충돌 → 검토 사유 doc_type_hint_conflict (DOC_TYPE.HINT_TO_REVIEW, 기본 끔 · 약한 사유만 덮음)
        review = doc_type_module.review_with_hint_conflict(
            review=review, doc_type=response.result.doc_type, final_code=final_code,
            doc_type_settings=doc_type_module.merge_doc_type_settings(_load_settings().get("DOC_TYPE")))
        #==============================================================
        # [bong][2026-12-16] MD-011 : 컨테이너면 하위 항목 검토 · partial · 암호를 함께 봄 (FR-005b, SC-004)
        #==============================================================
        container_info = response.result.container
        if container_info:
            merged_review = merge_container_review(review=review, final_code=final_code,
                                                   child_reviews=container_info.get("review_children") or [],
                                                   partial=bool(response.result.partial),
                                                   encrypted=bool(container_info.get("encrypted_review")))
            review["review_status"] = merged_review["review_status"]
            review["review_reason"] = merged_review["review_reason"]
            review["provisional_grade"] = merged_review["provisional_grade"]
        review["final_grade"] = final_code         # 처음 최종 등급 = 판정 등급 ([bong][2026-12-16] MD-005 : 업무 상속 반영)
        review["manual_override"] = False
        review["reviewer"] = None
        review["reviewed_at"] = None
        return review, None

    except Exception as e:
        # 트리아지가 실패해도 분류 결과 저장은 해야 함 → 검토 필드만 비움
        print(f"[error]_triage_for_save=>{e}")
        traceback.print_exc()
        return None, None


#------------------------------------------------------------------
# 검토 필드를 응답 객체 · 저장용 dict 양쪽에 넣는다.
#------------------------------------------------------------------
def _apply_review_to_response(response:ClassifyResponse, response_dict:dict, review:dict):
    response_fields = ["review_status", "review_reason", "provisional_grade", "final_grade", "manual_override"]
    for field_name in response_fields:
        setattr(response.result, field_name, review.get(field_name))
        response_dict["result"][field_name] = review.get(field_name)


#------------------------------------------------------------------
# 검토자 이름 : 본문 값이 있으면 그것, 없으면 X-Reviewer 헤더 (둘 다 없으면 400)
#   => 1단계는 헤더로 받고 인증 연동은 MD-001 연동 계약에 따름 (spec Edge Cases)
#------------------------------------------------------------------
def _resolve_actor(body_value:str, header_value:Optional[str], field_name:str) -> str:
    actor = (body_value or "").strip()
    if not actor:
        actor = (header_value or "").strip()
    if not actor:
        raise HTTPException(status_code=400, detail=f"{field_name} 가 필요합니다 (본문 {field_name} 또는 X-Reviewer 헤더).")
    return actor


#------------------------------------------------------------------
# 검토할 결과를 꺼낸다. 없으면 404, 분류 실패면 409.
#------------------------------------------------------------------
def _get_reviewable_result(request_id:str) -> dict:
    result = get_result_store().get_result(request_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"요청 ID {request_id}에 해당하는 결과를 찾을 수 없습니다.")
    if result.get("status") != "success":
        raise HTTPException(status_code=409, detail=f"분류에 실패한 결과는 검토할 수 없습니다 (error_code={result.get('error_code')}).")
    return result


#------------------------------------------------------------------
# 'BAD_REQUEST: …' · 'CONFLICT: …' 오류 글을 HTTP 400 · 409 로 바꿔 던진다.
#------------------------------------------------------------------
def _raise_rule_error(error_text:str):
    if error_text.startswith("CONFLICT:"):
        raise HTTPException(status_code=409, detail=error_text[len("CONFLICT:"):].strip())
    raise HTTPException(status_code=400, detail=error_text.replace("BAD_REQUEST:", "", 1).strip())


#------------------------------------------------------------------
# 검토 계획을 DB 에 반영하고 응답을 만든다. (review · approve 공통)
#------------------------------------------------------------------
def _commit_review(result:dict, plan:dict, actor:str, reason:str, set_reviewer:bool) -> ReviewResponse:
    result_store = get_result_store()
    request_id = result["request_id"]
    history_id, error = result_store.update_review(
        request_id=request_id, expected_status=result.get("review_status"), plan=plan, actor=actor,
        from_grade=effective_grade(result), reason=reason, set_reviewer=set_reviewer,
    )
    if error == REVIEW_UPDATE_CONFLICT:
        raise HTTPException(status_code=409, detail="다른 검토가 먼저 반영됐습니다. 결과를 다시 읽고 시도하세요.")
    if error != REVIEW_UPDATE_OK:
        raise HTTPException(status_code=500, detail="검토 결과를 저장하지 못했습니다.")

    updated = result_store.get_result(request_id)
    # [bong][2026-12-31] MD-050 : 확정된 등급으로 보호 조치 (승인 대기 중이면 규칙의 on_review 를 따름)
    _g_actions.on_review_confirmed(request_id=request_id, doc_key=updated.get("doc_id") or updated.get("input_path") or "")
    return ReviewResponse(
        request_id=request_id,
        review_status=updated["review_status"],
        review_reason=updated.get("review_reason"),
        judged_grade=updated["code"],
        final_grade=effective_grade(updated),
        pending_grade=updated.get("pending_grade"),
        manual_override=bool(updated.get("manual_override")),
        reviewer=updated.get("reviewer"),
        reviewed_at=updated.get("reviewed_at"),
        history_id=history_id,
        history=result_store.list_review_history(request_id),
    )


#----------------------------------------------------------------------
# POST /results/{request_id}/review — 담당자 확인 · 등급 변경 (US2, FR-003 · FR-004)
# => confirm : 지금 등급 확정 / change : 상향은 바로 반영, 하향은 사유 필수 + (설정이면) 승인 대기
# -in : request_id:str, ReviewRequest {action, new_grade, reason, reviewer}, 헤더 X-Reviewer
# -out: ReviewResponse (400 사유 없음 · 잘못된 값, 404 없음, 409 분류 실패 · 승인 대기 중 · 동시 변경)
#----------------------------------------------------------------------
@app.post("/results/{request_id}/review", response_model=ReviewResponse)
def review_result(request_id:str, request:ReviewRequest, x_reviewer:Optional[str] = Header(default=None)):
    reviewer = _resolve_actor(body_value=request.reviewer, header_value=x_reviewer, field_name="reviewer")
    result = _get_reviewable_result(request_id)

    triage_settings = merge_triage_settings(_load_settings().get("TRIAGE"))
    new_grade = None
    if request.new_grade:
        new_grade = request.new_grade.strip().upper()   # 's' 도 받음

    plan, error_text = validate_review_action(
        current_status=result.get("review_status"), current_grade=effective_grade(result),
        action=request.action.strip().lower(), new_grade=new_grade, reason=request.reason,
        downgrade_needs_approval=bool(triage_settings.get("DOWNGRADE_NEEDS_APPROVAL")),
    )
    if error_text:
        _raise_rule_error(error_text)

    return _commit_review(result=result, plan=plan, actor=reviewer, reason=request.reason, set_reviewer=True)


#----------------------------------------------------------------------
# POST /results/{request_id}/approve — 하향 변경 승인 · 반려 (US2 시나리오 3)
# -in : request_id:str, ApproveRequest {approve, approver, reason}, 헤더 X-Reviewer
# -out: ReviewResponse (400 요청자 본인 승인, 404 없음, 409 승인 대기 아님)
#----------------------------------------------------------------------
@app.post("/results/{request_id}/approve", response_model=ReviewResponse)
def approve_result(request_id:str, request:ApproveRequest, x_reviewer:Optional[str] = Header(default=None)):
    approver = _resolve_actor(body_value=request.approver, header_value=x_reviewer, field_name="approver")
    result = _get_reviewable_result(request_id)

    plan, error_text = validate_approve_action(
        current_status=result.get("review_status"), current_grade=effective_grade(result),
        pending_grade=result.get("pending_grade"), approve=request.approve,
        approver=approver, requester=result.get("reviewer") or "",
    )
    if error_text:
        _raise_rule_error(error_text)

    # 승인 · 반려한 사람이 최종 확정자가 됨
    return _commit_review(result=result, plan=plan, actor=approver, reason=request.reason, set_reviewer=True)


#----------------------------------------------------------------------
# GET /results/{request_id}/history — 검토 이력 (FR-005)
#----------------------------------------------------------------------
@app.get("/results/{request_id}/history")
def get_review_history(request_id:str):
    result_store = get_result_store()
    if result_store.get_result(request_id) is None:
        raise HTTPException(status_code=404, detail=f"요청 ID {request_id}에 해당하는 결과를 찾을 수 없습니다.")
    history = result_store.list_review_history(request_id)
    return {"request_id": request_id, "count": len(history), "history": history}


#######################################################################################################
# [bong][2026-12-29] MD-042 구간별 등급 목록 · 부분공개 가림 사본 (본체는 src/server/section_view.py)
#######################################################################################################

# 켜져 있는지 보고 설정 · 결과를 꺼낸다 (꺼짐 503, 없음 404)
def _open_sections(request_id:str):
    settings = _load_settings()
    view_settings = section_view.merge_section_settings(settings)
    if not view_settings["ENABLED"]:
        raise HTTPException(status_code=503, detail="구간별 등급 보기가 꺼져 있습니다 (SECTION_VIEW.ENABLED=false).")
    row = get_result_store().get_result(request_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"요청 ID {request_id}에 해당하는 결과를 찾을 수 없습니다.")
    return settings, view_settings, row


#------------------------------------------------------------------
# 사본을 만들 원본이 있는지. (내용은 아직 보지 않음)
# -out: reason:str = '' 이면 있음
#------------------------------------------------------------------
def _copy_blocked_reason(row:dict, settings:dict) -> str:
    path = row.get("input_path") or ""
    if is_url(path) or not row.get("content_sha256"):
        return "주소로 받은 파일이라 원본을 다시 확인할 수 없어 사본을 만들 수 없습니다."
    path_ok, path_message = validate_source_path(path=path, settings=settings)
    if not path_ok:
        return path_message
    if not os.path.isfile(path):
        return "원본이 남아 있지 않아 사본을 만들 수 없습니다."
    return ""


#------------------------------------------------------------------
# 원본에서 전체 글을 다시 뽑는다. 판정 뒤에 바뀌었으면 거절
# -out: text:str (화면 · 로그 · DB 에 남기지 말 것)
#------------------------------------------------------------------
def _read_judged_text(row:dict, view:dict, settings:dict) -> str:
    blocked_reason = _copy_blocked_reason(row=row, settings=settings)
    if blocked_reason:
        raise section_view.SectionError(409, "NO_SOURCE", blocked_reason)
    changed = section_view.SectionError(409, "SOURCE_CHANGED", "파일이 판정 뒤 바뀌었습니다. 다시 분류하세요.")
    path = row["input_path"]
    if file_sha256(path) != row["content_sha256"]:
        raise changed
    request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=path)
    _doc_text, stats, error_code, _error_message = _extract_document_text(request=request, settings=settings, keep_full=True, full_max_pages=0)
    if error_code:
        raise section_view.SectionError(409, "SOURCE_CHANGED", f"원본에서 글을 다시 뽑지 못했습니다 ({error_code}).")
    if file_sha256(path) != row["content_sha256"]:   # 읽는 사이에 바뀐 경우
        raise changed
    section_view.check_text(text=stats["full_text"], row=row, view=view)
    return stats["full_text"]


#------------------------------------------------------------------
# C · S 구간마다 참고 호수를 붙인다. (등급은 그대로)
# -out: warnings:list
#------------------------------------------------------------------
def _add_section_items(view:dict, text:str) -> list:
    if _g_item_estimator is None:
        return ["호수 추정이 꺼져 있어 (ITEM_ESTIMATE.ENABLED) 등급만 표시합니다."]
    grade_names = {"C": "critical", "S": "secure"}
    failed_count = 0
    for section in view["sections"]:
        if section["code"] not in grade_names:
            continue
        estimate = _g_item_estimator.estimate(grade=grade_names[section["code"]], text=text[section["start"]:section["end"]], kind="문서")
        if estimate["status"] == "success":
            section["item"] = {"top": str(estimate["top_item"]), "summary": estimate["summary"]}
        else:
            failed_count += 1
    return [f"구간 {failed_count}개는 호수를 추정하지 못했습니다."] if failed_count else []


# SectionError → HTTP 오류
def _raise_section_error(error:section_view.SectionError):
    raise HTTPException(status_code=error.status, detail=str(error))


#----------------------------------------------------------------------
# GET /results/{request_id}/sections — 구간별 등급 (US1)
# -option : estimate_items:bool = True 면 C · S 구간마다 참고 호수 (원본을 다시 읽고 VLM 을 부름)
# -out: SectionsResponse (404 없음 · 409 구간 결과 없음 · 503 꺼짐)
#----------------------------------------------------------------------
@app.get("/results/{request_id}/sections", response_model=SectionsResponse)
def get_result_sections(request_id:str, estimate_items:bool = False):
    settings, _view_settings, row = _open_sections(request_id)
    try:
        view = section_view.build_sections(row=row, raise_min_p=text_chunk_judge.load_doc_chunk_settings(settings)["RAISE_MIN_P"])
        warnings:list = []
        if view["is_manual_grade"]:
            warnings.append(f"문서 등급은 검토로 {view['final_grade']} 로 확정됐습니다. 구간 등급은 AI 판정 그대로입니다.")
        if estimate_items:
            warnings += _add_section_items(view=view, text=_read_judged_text(row=row, view=view, settings=settings))
    except section_view.SectionError as e:
        _raise_section_error(e)
    blocked_reason = _copy_blocked_reason(row=row, settings=settings)
    return SectionsResponse(request_id=request_id, can_copy=not blocked_reason, copy_blocked_reason=blocked_reason, warnings=warnings, **view)


#------------------------------------------------------------------
# 조기 종료 · 구간 상한 · 쪽 상한 없이 끝까지 다시 판정해 새 결과로 저장한다.
# -out: row:dict = 새 결과
#------------------------------------------------------------------
def _rejudge_all_sections(row:dict, settings:dict) -> dict:
    if not text_chunk_judge.load_doc_chunk_settings(settings)["ENABLED"]:
        raise section_view.SectionError(409, "PARTIAL_COVERAGE", "구간 판정(DOC_CHUNK.ENABLED)이 꺼져 있어 다시 판정할 수 없습니다.")
    options = row.get("options") or {}
    if isinstance(options, str):
        options = json.loads(options)
    request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=row["input_path"], options=ClassifyOptions(**options))
    token = _g_chunk_overrides.set({"EARLY_STOP_ON_C": False, "MAX_CHUNKS": 0, "MAX_PAGES": 0})
    try:
        response = _classify_and_save(request=request, doc_id=row.get("doc_id"))
    finally:
        _g_chunk_overrides.reset(token)
    if response.status != Status.SUCCESS:
        raise section_view.SectionError(502, "REJUDGE_FAILED", f"다시 판정하지 못했습니다 ({response.error.code}).")
    new_row = get_result_store().get_result(response.request_id)
    if new_row is None:
        raise section_view.SectionError(502, "REJUDGE_FAILED", "다시 판정한 결과를 저장하지 못했습니다.")
    return new_row


#----------------------------------------------------------------------
# POST /results/{request_id}/redacted-copy — 부분공개 가림 사본 (US2)
# -out: RedactedCopyResponse
#       400 : 형식 · 출력 폴더 · 만든 사람 / 409 : 원본이 바뀜 · 없음 · 끝까지 판정 안 함 · 가릴 구간을 못 찾음 / 503 : 꺼짐
#----------------------------------------------------------------------
@app.post("/results/{request_id}/redacted-copy", response_model=RedactedCopyResponse)
def make_redacted_copy(request_id:str, request:RedactedCopyRequest, x_reviewer:Optional[str] = Header(default=None)):
    settings, view_settings, row = _open_sections(request_id)
    if request.format != "txt":
        raise HTTPException(status_code=400, detail="FORMAT_NOT_SUPPORTED: 지금은 txt 사본만 만들 수 있습니다.")
    actor = _resolve_actor(body_value=request.actor, header_value=x_reviewer, field_name="actor")
    output_dir = str(view_settings["OUTPUT_DIR"])
    dir_ok, dir_message = is_output_dir_allowed(output_dir=output_dir, settings=settings)
    if not dir_ok:
        raise HTTPException(status_code=400, detail=f"OUTPUT_DIR_NOT_ALLOWED: {dir_message}")

    raise_min_p = text_chunk_judge.load_doc_chunk_settings(settings)["RAISE_MIN_P"]
    rejudged_request_id = None
    try:
        # 1) 끝까지 판정했는지 (아니면 거절하거나 다시 판정)
        view = section_view.build_sections(row=row, raise_min_p=raise_min_p)
        text = _read_judged_text(row=row, view=view, settings=settings)
        if view["coverage"] != "full":
            if not request.rejudge_all or not view_settings["ALLOW_REJUDGE"]:
                raise section_view.SectionError(409, "PARTIAL_COVERAGE", "끝까지 판정하지 않은 문서입니다. rejudge_all=true 로 전부 다시 판정한 뒤 만드세요.")
            row = _rejudge_all_sections(row=row, settings=settings)
            rejudged_request_id = row["request_id"]
            view = section_view.build_sections(row=row, raise_min_p=raise_min_p)
            text = _read_judged_text(row=row, view=view, settings=settings)
            if view["coverage"] != "full":
                raise section_view.SectionError(409, "PARTIAL_COVERAGE", "다시 판정했지만 끝까지 보지 못했습니다.")

        # 2) 가릴 자리 (비밀값 탐지가 켜져 있으면 공개 구간의 비밀값도)
        warnings:list = []
        if request.estimate_items:
            warnings += _add_section_items(view=view, text=text)
        secret_scan = _scan_secrets(text=text) or {"findings": [], "note": None}
        if secret_scan["note"]:
            warnings.append("비밀값을 끝까지 찾아보지 못했습니다. 사본을 직접 확인하세요.")
        spans, redacted_count, span_warnings = section_view.redaction_spans(text=text, view=view, view_settings=view_settings,
                                                                             secrets=secret_scan["findings"])
        warnings += span_warnings
        if not spans and view["final_grade"] != "O":
            raise section_view.SectionError(409, "NOTHING_TO_REDACT", f"문서는 {view['final_grade']} 등급인데 가릴 구간을 찾지 못했습니다. 그대로 내보내면 안 되므로 사본을 만들지 않았습니다.")

        # 3) 쓰기 · 이력
        body = section_view.redact_text(text=text, spans=spans, view_settings=view_settings)
        output_path = section_view.write_copy_file(output_dir=output_dir, source_path=row["input_path"], body=body,
                                                   policy_version=row.get("policy_version"))
    except section_view.SectionError as e:
        _raise_section_error(e)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"사본을 쓰지 못했습니다: {type(e).__name__}")
    note = json.dumps({"format": "txt", "redacted": redacted_count, "file": os.path.basename(output_path)}, ensure_ascii=False)
    history_id = get_result_store().add_review_history(request_id=row["request_id"], action=section_view.ACTION_REDACTED_COPY, actor=actor, reason=note)
    if history_id < 0:
        warnings.append("사본은 만들었지만 이력을 남기지 못했습니다.")
    has_items = any(span["items"] for span in spans)
    return RedactedCopyResponse(request_id=row["request_id"], output_path=output_path, redacted_sections=redacted_count,
                                placeholder_kind="item" if has_items else "grade", rejudged_request_id=rejudged_request_id, warnings=warnings)


#----------------------------------------------------------------------
# GET /triage/stats — 사유별 검토 대기 수 · 표본 점검 오분류율 (US4, FR-002b)
#----------------------------------------------------------------------
@app.get("/triage/stats")
def get_triage_stats():
    stats = get_result_store().get_triage_stats()
    triage_settings = merge_triage_settings(_load_settings().get("TRIAGE"))
    stats["settings"] = {
        "ENABLED": triage_settings.get("ENABLED"),
        "AUTO_CONFIRM_THRESHOLD": triage_settings.get("AUTO_CONFIRM_THRESHOLD"),
        "MIN_MARGIN": triage_settings.get("MIN_MARGIN"),
        "C_RISK_THRESHOLD": triage_settings.get("C_RISK_THRESHOLD"),
        "S_RISK_THRESHOLD": triage_settings.get("S_RISK_THRESHOLD"),
        "SAMPLE_RATE": triage_settings.get("SAMPLE_RATE"),
    }
    return stats


#######################################################################################################
# [bong][2026-12-16] MD-004 택소노미(고객 분류체계) 자동 분류 PoC
#   => options.taxonomy 이름이 있으면 C/S/O 판정에 쓴 글을 다시 써서 그 분류체계의 dc_id 를 단계별로 판정한다.
#   => 분류체계는 서버 시작 때 TAXONOMY.SETS 에서 미리 읽는다 (로드 실패는 /taxonomies 에 이유와 함께 보임).
#######################################################################################################

#------------------------------------------------------------------
# TAXONOMY.SETS 의 분류체계를 모두 읽어 분류기를 만든다.
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def _load_taxonomies(settings:dict):
    global _g_taxonomy_classifiers, _g_taxonomy_errors, _g_taxonomy_warnings
    _g_taxonomy_classifiers = {}
    _g_taxonomy_errors = {}
    _g_taxonomy_warnings = {}

    taxonomy_settings = settings.get("TAXONOMY") or {}
    _g_policy_registry.unregister_prefix("taxonomy:")   # [bong][2026-12-16] MD-006 : 다시 읽을 때 옛 이름이 남지 않게
    _g_policy_registry.unregister("synonyms")
    if not taxonomy_settings.get("ENABLED", False):
        print("*택소노미: 꺼짐 (TAXONOMY.ENABLED=false)")
        _load_doc_type_pack(settings=settings)   # [bong][2026-12-21] MD-023 : 문서유형 팩은 TAXONOMY.ENABLED 와 별개
        return

    # [bong][2026-12-16] MD-006 : 유의어 사전 폴더 지문 (설명 자동 생성에 씀, 폴더가 없으면 등록 안 됨)
    _g_policy_registry.register_dir(name="synonyms", folder=str(taxonomy_settings.get("SYNONYMS_DIR") or ""))

    vlm_base_url = settings.get("MODELS", {}).get("VLM_BASE_URL", "http://localhost:8085")
    vlm_model = settings.get("MODELS", {}).get("VLM_MODEL", "")
    # [bong][2026-12-18] MD-021 : SETS + 사용자 정의 탐지기 파일(있으면 'custom' 으로 자동 등록)
    for name, path in _effective_taxonomy_sets(settings=settings).items():
        taxonomy, warnings, error = prepare_taxonomy(
            path=str(path), name=str(name),
            synonyms_dir=str(taxonomy_settings.get("SYNONYMS_DIR") or ""),
            industries=list(taxonomy_settings.get("INDUSTRY") or []),
            max_choices=int(taxonomy_settings.get("MAX_CHOICES", 10)),
            max_aliases=int(taxonomy_settings.get("MAX_ALIASES", 6)),
        )
        _g_taxonomy_warnings[name] = warnings
        if taxonomy is None:
            _g_taxonomy_errors[name] = error
            print(f"[error]택소노미 '{name}' 로드 실패 => {error}")
            continue
        _g_taxonomy_classifiers[name] = TaxonomyClassifier(
            taxonomy=taxonomy, vlm_base_url=vlm_base_url, vlm_model=vlm_model, settings=taxonomy_settings,
        )
        # [bong][2026-12-16] MD-006 : 분류체계 JSON + 노드 설명 YAML(분류체계 옆 <이름>.descriptions.yaml) 지문
        descriptions_path = os.path.join(os.path.dirname(str(path)), f"{name}.descriptions.yaml")
        _g_policy_registry.register_files(name=f"taxonomy:{name}", paths=[str(path), descriptions_path])
        summary = taxonomy.summary()
        print(f"*택소노미 '{name}' 로드 : 노드 {summary['node_count']}개 (사용 {summary['active_count']}), "
              f"한 단계 보기 최대 {summary['max_choices_per_level']}개")
        for warning in warnings:
            print(f"[warn]택소노미 '{name}' => {warning}")
    _load_doc_type_pack(settings=settings)   # [bong][2026-12-21] MD-023 : 문서유형 팩 (DOC_TYPE.ENABLED 일 때만)


#------------------------------------------------------------------
# [bong][2026-12-21] MD-023 : 문서유형 팩을 택소노미 분류기 사전에 넣는다 (GET /taxonomies · 다시 읽기 되돌리기 · 정책 지문 공유)
#------------------------------------------------------------------
def _load_doc_type_pack(settings:dict) -> str:
    base_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), ".."))   # moai_decide 폴더
    return doc_type_module.load_pack_into(settings=settings, classifiers=_g_taxonomy_classifiers,
                                          errors=_g_taxonomy_errors, warnings=_g_taxonomy_warnings,
                                          registry=_g_policy_registry, base_dir=base_dir,
                                          classifier_factory=TaxonomyClassifier)


#------------------------------------------------------------------
# [bong][2026-12-21] MD-023 : 분류 요청 하나의 문서유형 (꺼짐이면 None, 실패해도 예외 없음)
# -in : request:ClassifyRequest · text:str = C/S/O 판정에 쓴 글 · file_kind:str = 'document' | 'cad'
#------------------------------------------------------------------
def _run_doc_type(request:ClassifyRequest, text:str, file_kind:str) -> Optional[dict]:
    file_name = os.path.basename(request.path.split("?")[0])
    return doc_type_module.run_for_request(settings=_load_settings(), classifiers=_g_taxonomy_classifiers,
                                           errors=_g_taxonomy_errors, text=text, file_kind=file_kind,
                                           file_name=file_name)


#------------------------------------------------------------------
# [bong][2026-12-18] MD-021 : 실제로 읽을 분류체계 목록 = TAXONOMY.SETS + 사용자 정의 탐지기 파일
#   => DETECTORS.ENABLED 이고 탐지기 파일(DETECTORS.FILE)이 있으면 DETECTORS.TAXONOMY_NAME('custom') 으로 더한다.
#   => SETS 에 같은 이름이 이미 있으면 SETS 를 따른다 (운영자가 직접 정한 경로가 우선).
#   => settings dict 자체는 바꾸지 않는다 (복사본에 더함).
# -in : settings:dict = settings.yaml 전체
# -out: sets:dict = {이름: 경로}
#------------------------------------------------------------------
def _effective_taxonomy_sets(settings:dict) -> dict:
    taxonomy_settings = settings.get("TAXONOMY") or {}
    sets:dict = dict(taxonomy_settings.get("SETS") or {})

    detector_settings = merge_detector_settings(settings.get("DETECTORS"))
    if not detector_settings.get("ENABLED"):
        return sets
    custom_name = str(detector_settings.get("TAXONOMY_NAME") or "custom")
    custom_path = _detector_file_path(settings=settings)
    if custom_name in sets:
        return sets   # 운영자가 SETS 에 직접 적은 경로 우선
    if os.path.isfile(custom_path):
        sets[custom_name] = custom_path
    return sets


#------------------------------------------------------------------
# [bong][2026-12-18] MD-021 : 탐지기 파일 절대 경로 (상대 경로면 moai_decide 기준 — 업무 매핑과 같은 방식)
#------------------------------------------------------------------
def _detector_file_path(settings:dict) -> str:
    detector_settings = merge_detector_settings(settings.get("DETECTORS"))
    file_path = str(detector_settings.get("FILE") or "config/taxonomies/custom.yaml")
    if not os.path.isabs(file_path):
        base_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
        file_path = os.path.normpath(os.path.join(base_dir, "..", file_path))
    return file_path


#------------------------------------------------------------------
# [bong][2026-12-18] MD-021 : 택소노미를 다시 읽는다. 전에 잘 읽히던 분류체계가 이번에 실패하면 이전 상태로 되돌린다.
#   => POST /policy/reload · 탐지기 승인 · 끄기가 부른다 (예전 /policy/reload 는 택소노미를 다시 읽지 않았다)
#   => 되돌리는 것 : 분류기 · 오류 · 경고 전역 변수 + 정책 등록부의 'taxonomy:*' · 'synonyms' 지문
#   => 새로 생긴 분류체계의 실패(예전에도 없던 것)는 되돌리지 않고 오류 목록에만 남김 (그 전에도 쓸 수 없었으므로)
# -in : settings:dict = settings.yaml 전체
# -out: error:str = '' 이면 성공, 아니면 실패한 이유 (이전 상태 유지됨)
#------------------------------------------------------------------
def _reload_taxonomies(settings:dict) -> str:
    global _g_taxonomy_classifiers, _g_taxonomy_errors, _g_taxonomy_warnings
    registry_prefixes = ["taxonomy:", "synonyms"]

    # 1) 지금 상태 복사
    previous_classifiers = dict(_g_taxonomy_classifiers)
    previous_errors = dict(_g_taxonomy_errors)
    previous_warnings = dict(_g_taxonomy_warnings)
    previous_components = _g_policy_registry.save_prefixes(registry_prefixes)

    # 2) 다시 읽기
    try:
        _load_taxonomies(settings=settings)
    except Exception as e:
        print(f"[error]_reload_taxonomies=>{e}")
        _g_taxonomy_errors = {"(reload)": f"택소노미 다시 읽기 중 예외: {e}"}

    # 3) 예전에 읽히던 분류체계가 이번에 실패했는지
    #   => 목록에서 '빠진' 것은 실패가 아님 (예 : 마지막 탐지기를 꺼서 custom 파일을 지움, TAXONOMY.ENABLED=false)
    expected_names:list = []
    if (settings.get("TAXONOMY") or {}).get("ENABLED", False):
        expected_names = list(_effective_taxonomy_sets(settings=settings).keys())
    # [bong][2026-12-21] MD-023 : 켜진 문서유형 팩도 '있어야 할' 분류체계 (고객 확장 파일이 깨지면 이전 팩 유지 · 409)
    doc_type_settings = doc_type_module.merge_doc_type_settings(settings.get("DOC_TYPE"))
    doc_type_name = ""
    if doc_type_settings.get("ENABLED"):
        doc_type_name = str(doc_type_settings.get("TAXONOMY") or "")
        expected_names.append(doc_type_name)
    newly_failed:dict = {}
    for name in previous_classifiers:
        still_expected = name in expected_names
        not_loaded = name in _g_taxonomy_errors or name not in _g_taxonomy_classifiers
        if still_expected and not_loaded:
            newly_failed[name] = _g_taxonomy_errors.get(name, "다시 읽은 목록에 없음")
    if "(reload)" in _g_taxonomy_errors:
        newly_failed["(reload)"] = _g_taxonomy_errors["(reload)"]

    # 탐지기 파일(custom)이 이번에 처음 생겼는데 실패한 경우도 실패로 봄 (승인한 내용이 반영되지 않았으므로)
    custom_name = str(merge_detector_settings(settings.get("DETECTORS")).get("TAXONOMY_NAME") or "custom")
    if custom_name in _g_taxonomy_errors and custom_name not in newly_failed:
        newly_failed[custom_name] = _g_taxonomy_errors[custom_name]
    # [bong][2026-12-21] MD-023 : 문서유형 팩을 처음 켰는데 실패한 경우도 실패로 봄 (탐지기 파일과 같은 이유)
    if doc_type_name and doc_type_name in _g_taxonomy_errors and doc_type_name not in newly_failed:
        newly_failed[doc_type_name] = _g_taxonomy_errors[doc_type_name]

    if not newly_failed:
        return ""

    # 4) 실패 → 이전 상태로 되돌림
    _g_taxonomy_classifiers = previous_classifiers
    _g_taxonomy_errors = previous_errors
    _g_taxonomy_warnings = previous_warnings
    _g_policy_registry.restore_prefixes(registry_prefixes, previous_components)
    failed_text = "; ".join(f"{name}: {reason}" for name, reason in newly_failed.items())
    print(f"[error]_reload_taxonomies=>실패해서 이전 분류체계 유지 : {failed_text}")
    return failed_text


#------------------------------------------------------------------
# 요청의 택소노미 판정을 한다. (문서 · CAD 공통)
# -in : request:ClassifyRequest = options.taxonomy · rule_candidates 를 봄
# -in : text:str = C/S/O 판정에 쓴 글 (추출 1회 재사용, US4)
# -out: taxonomy_result:dict|None = options.taxonomy 가 없으면 None
#------------------------------------------------------------------
def _run_taxonomy(request:ClassifyRequest, text:str) -> Optional[dict]:
    taxonomy_name = _taxonomy_name_for(request=request)   # [bong][2026-12-16] MD-005 : 업무 추정에 필요하면 그 분류체계로
    if not taxonomy_name:
        return None

    taxonomy_settings = _load_settings().get("TAXONOMY") or {}
    if not taxonomy_settings.get("ENABLED", False):
        return {"status": "skipped", "taxonomy": taxonomy_name, "error": "TAXONOMY.ENABLED 가 false 라 판정하지 않았습니다."}

    classifier = _g_taxonomy_classifiers.get(taxonomy_name)
    if classifier is None:
        reason = _g_taxonomy_errors.get(taxonomy_name) or f"알 수 없는 분류체계입니다 (TAXONOMY.SETS 에 없음): {taxonomy_name}"
        return {"status": "error", "taxonomy": taxonomy_name, "error": reason}

    # 규칙 엔진 후보 (FR-009) : 문자열만, 공백 정리
    rule_candidates:list = []
    for candidate in request.options.rule_candidates or []:
        candidate_text = str(candidate).strip()
        if candidate_text:
            rule_candidates.append(candidate_text)
    unknown_candidates:list = []
    for candidate in rule_candidates:
        if candidate not in classifier.taxonomy.nodes:
            unknown_candidates.append(candidate)   # 분류체계에 없는 dc_id (오타 · 다른 판 체계)

    # MODE=fallback 이고 규칙 후보가 있으면 VLM 을 건너뜀 (규칙이 못 정한 문서만 VLM 으로)
    is_fallback_mode = str(taxonomy_settings.get("MODE", "always")).lower() == "fallback"
    if is_fallback_mode and rule_candidates:
        first_candidate = rule_candidates[0]
        path:list = []
        path_text = ""
        if first_candidate in classifier.taxonomy.nodes:
            path = classifier.taxonomy.path_ids(first_candidate)
            path_text = classifier.taxonomy.path_text(first_candidate)
        return {"status": "success", "source": "rule", "taxonomy": taxonomy_name, "dc_id": first_candidate,
                "path": path, "path_text": path_text, "prob": None, "levels": [], "second": None,
                "stopped_at_level": None, "unassigned": False, "rule_candidates": rule_candidates,
                "rule_candidates_unknown": unknown_candidates,
                "rationale": "규칙 엔진 후보를 그대로 씀 (MODE=fallback, VLM 판정 생략)", "vlm_calls": 0, "elapsed_sec": 0.0}

    file_name = os.path.basename(request.path.split("?")[0])
    taxonomy_result = classifier.classify(text=text, file_name=file_name)
    taxonomy_result["source"] = "vlm"
    if rule_candidates:
        taxonomy_result["rule_candidates"] = rule_candidates
        taxonomy_result["rule_candidates_unknown"] = unknown_candidates
    return taxonomy_result


#------------------------------------------------------------------
# 이미지 · 동영상처럼 PoC 가 지원하지 않는 입력에 택소노미를 요청했으면 'skipped' 를 남긴다.
#------------------------------------------------------------------
def _mark_taxonomy_skipped(request:ClassifyRequest, response:ClassifyResponse):
    if response is None or response.result is None:
        return
    taxonomy_name = (request.options.taxonomy or "").strip()   # 요청이 직접 달라고 한 경우만 '건너뜀' 을 남김
    if taxonomy_name and response.result.taxonomy_result is None:
        response.result.taxonomy_result = {
            "status": "skipped", "taxonomy": taxonomy_name,
            "error": f"택소노미 PoC 는 문서 · CAD 만 판정합니다 (source_type={request.source_type.value}).",
        }


#----------------------------------------------------------------------
# GET /taxonomies — 읽어 둔 분류체계 목록
#----------------------------------------------------------------------
@app.get("/taxonomies")
def list_taxonomies():
    loaded:list = []
    for name, classifier in _g_taxonomy_classifiers.items():
        summary = classifier.taxonomy.summary()
        summary["warnings"] = _g_taxonomy_warnings.get(name, [])
        loaded.append(summary)
    return {"count": len(loaded), "taxonomies": loaded, "errors": _g_taxonomy_errors}


#----------------------------------------------------------------------
# GET /taxonomies/{name} — 노드 · 자동 생성 설명 · 단계별 보기 (US2 시나리오 1)
#----------------------------------------------------------------------
@app.get("/taxonomies/{name}")
def get_taxonomy(name:str):
    classifier = _g_taxonomy_classifiers.get(name)
    if classifier is None:
        if name in _g_taxonomy_errors:
            raise HTTPException(status_code=409, detail=f"분류체계 '{name}' 로드 실패: {_g_taxonomy_errors[name]}")
        raise HTTPException(status_code=404, detail=f"분류체계 '{name}' 가 없습니다 (TAXONOMY.SETS 확인).")

    taxonomy = classifier.taxonomy
    nodes:list = []
    for dc_id in taxonomy.nodes:
        node_dict = taxonomy.nodes[dc_id].to_dict()
        node_dict["path_text"] = taxonomy.path_text(dc_id)
        node_dict["choices"] = taxonomy.choices_under(dc_id)   # 이 노드를 고른 뒤 다음 단계 보기
        nodes.append(node_dict)

    summary = taxonomy.summary()
    summary["warnings"] = _g_taxonomy_warnings.get(name, [])
    summary["top_choices"] = taxonomy.choices_under(None)
    summary["description_counts"] = getattr(taxonomy, "description_counts", {})
    summary["nodes"] = nodes
    return summary


#######################################################################################################
# [bong][2026-12-16] MD-005 업무 기본등급 상속과 내용 기반 상향
#   => 최종 등급 = max(업무 기본등급, 내용 판정). 내용 판정(label · code · probs)은 그대로 두고
#      final_grade · grade_source · business_default · business_key 를 따로 준다.
#   => 저장 직전 한 곳(_classify_and_save)에서 모든 입력 유형(문서 · 이미지 · 동영상 · CAD)에 적용한다 (plan 결정 1).
#######################################################################################################

#------------------------------------------------------------------
# BUSINESS_GRADE 설정 (빠진 키는 기본값)
#------------------------------------------------------------------
def _business_settings() -> dict:
    business_settings = {"ENABLED": False, "PATH": "config/business_grades.yaml", "TAXONOMY": "",
                         "INFER": False, "INFER_MIN_PROB": 0.8}
    for key, value in (_load_settings().get("BUSINESS_GRADE") or {}).items():
        if value is not None:
            business_settings[key] = value
    return business_settings


#------------------------------------------------------------------
# 매핑 파일을 읽는다. (서버 시작 · POST /policy/reload)
#   => 잘못된 등급(C/S/O 외)이면 오류를 남기고 업무 상속을 끈다 (분류는 내용 판정만으로 계속)
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def _load_business_grades(settings:dict):
    global _g_business_table, _g_business_error, _g_business_warnings
    _g_business_table = None
    _g_business_error = ""
    _g_business_warnings = []

    business_settings = _business_settings()
    if not business_settings.get("ENABLED"):
        _g_policy_registry.unregister("business_grades")   # [bong][2026-12-16] MD-006
        print("*업무 기본등급: 꺼짐 (BUSINESS_GRADE.ENABLED=false)")
        return

    # 1) 매핑 경로 (상대 경로면 moai_decide 기준 — cso_policy 와 같은 방식)
    mapping_path = str(business_settings.get("PATH") or "")
    if not os.path.isabs(mapping_path):
        base_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
        mapping_path = os.path.normpath(os.path.join(base_dir, "..", mapping_path))

    # 2) dc_id 조상 상속에 쓸 분류체계 (MD-004 에서 이미 읽어 둔 것)
    taxonomy = None
    taxonomy_name = str(business_settings.get("TAXONOMY") or "").strip()
    if taxonomy_name:
        classifier = _g_taxonomy_classifiers.get(taxonomy_name)
        if classifier is not None:
            taxonomy = classifier.taxonomy
        else:
            _g_business_warnings.append(f"BUSINESS_GRADE.TAXONOMY '{taxonomy_name}' 가 TAXONOMY.SETS 에 없거나 로드 실패 — 하위 분류 상속 · AI 추정을 못 합니다.")

    table, warnings, error = load_business_grades(path=mapping_path, taxonomy=taxonomy)
    _g_business_warnings.extend(warnings)
    if table is None:
        _g_business_error = error
        print(f"[error]업무 기본등급 매핑 로드 실패 => {error}")
        return

    _g_business_table = table
    # [bong][2026-12-16] MD-006 : 읽기에 성공한 매핑 파일만 지문 등록 (실패면 이전 지문 그대로 — 이전 매핑을 계속 쓰므로)
    _g_policy_registry.register_file(name="business_grades", path=mapping_path)
    print(f"*업무 기본등급 매핑: 코드 {len(table.by_code)} · dc_id {len(table.by_dc_id)} · 폴더 {len(table.by_folder)} ({mapping_path})")
    for warning in _g_business_warnings:
        print(f"[warn]업무 기본등급 => {warning}")


#------------------------------------------------------------------
# 시스템이 준 업무 정보가 하나라도 있는지 (business_code · dc_id · folder_path)
#------------------------------------------------------------------
def _has_system_business_info(request:ClassifyRequest) -> bool:
    options = request.options
    for value in [options.business_code, options.dc_id, options.folder_path]:
        if value and str(value).strip():
            return True
    return False


#------------------------------------------------------------------
# 이번 요청에 쓸 택소노미 이름
#   => 요청이 options.taxonomy 를 주면 그것 (MD-004)
#   => 안 줬어도 업무를 AI 로 추정해야 하면(BUSINESS_GRADE.INFER, 업무 정보 없음) BUSINESS_GRADE.TAXONOMY (MD-005 US3)
# -out: name:str ('' 이면 택소노미 판정 안 함)
#------------------------------------------------------------------
def _taxonomy_name_for(request:ClassifyRequest) -> str:
    requested_name = (request.options.taxonomy or "").strip()
    if requested_name:
        return requested_name

    business_settings = _business_settings()
    needs_inference = (business_settings.get("ENABLED") and business_settings.get("INFER")
                       and _g_business_table is not None and not _has_system_business_info(request))
    if needs_inference:
        return str(business_settings.get("TAXONOMY") or "").strip()
    return ""


#------------------------------------------------------------------
# 분류 결과에 업무 기본등급을 적용한다. (성공 결과만)
#   => result.final_grade · grade_source · business_default · business_key · business_inferred_candidate 를 채우고
#      근거(rationale)에 기본등급 출처 · 상향 사유를 적는다 (FR-004).
# -in : request:ClassifyRequest · response:ClassifyResponse
#------------------------------------------------------------------
# [bong][2026-12-16] MD-006 : 매핑 조회가 실제로 일어났는지 돌려줌 (결과의 policy_components 에 business_grades 를 넣을지)
# -out: used:bool = 시스템 업무 정보(코드 · dc_id · 폴더)로 찾았거나 AI 추정 업무를 썼으면 True
def _apply_business_grade(request:ClassifyRequest, response:Optional[ClassifyResponse]) -> bool:
    try:
        if response is None or response.result is None or response.status != Status.SUCCESS:
            return False
        business_settings = _business_settings()
        if not business_settings.get("ENABLED"):
            return False

        start_time = time.perf_counter()
        options = request.options
        content_grade = response.result.code

        # 1) 업무 찾기 (code > dc_id > folder > AI 추정)
        decision = resolve_business(
            table=_g_business_table,
            business_code=options.business_code or "", dc_id=options.dc_id or "", folder_path=options.folder_path or "",
            taxonomy_result=response.result.taxonomy_result,
            infer=bool(business_settings.get("INFER")),
            infer_min_prob=float(business_settings.get("INFER_MIN_PROB", 0.8)),
        )

        # 2) 최종 등급 = max(업무, 내용)
        final_grade, grade_source = decide_final_grade(content_grade=content_grade, decision=decision)
        result = response.result
        result.final_grade = final_grade
        result.grade_source = grade_source
        result.business_default = decision["business_default"]
        result.business_key = decision["business_key"]
        result.business_inferred_candidate = decision["business_inferred_candidate"]

        # 3) 근거 : 업무가 등급에 관여했으면 주 근거로, 아니면 상세에 덧붙임
        rationale = result.rationale
        if rationale is not None:
            content_reason = rationale.primary_reason
            reason_text = business_reason_text(content_grade=content_grade, final_grade=final_grade,
                                               decision=decision, content_reason=content_reason)
            if decision["business_default"]:
                rationale.primary_reason = reason_text
                rationale.detail = f"내용 판정 근거: {content_reason} | {rationale.detail}".rstrip(" |")
            else:
                rationale.detail = f"{rationale.detail} | {reason_text}".lstrip(" |")

        elapsed_ms = (time.perf_counter() - start_time) * 1000
        if elapsed_ms > 5:
            print(f"[warn]_apply_business_grade=>매핑 적용 {elapsed_ms:.1f}ms (목표 5ms 미만)")

        # [bong][2026-12-16] MD-006 : 매핑을 조회했는지
        #   => 업무 정보(코드 · dc_id · 폴더)가 왔거나, AI 추정을 켜고 택소노미가 dc_id 를 내서 그 dc_id 로 매핑을 찾아봤으면 조회함
        #      (찾지 못했어도 조회는 한 것 — 매핑에 그 dc_id 가 생기면 결과가 달라지므로 재분류 대상이 돼야 함)
        taxonomy_result = response.result.taxonomy_result or {}
        inferred_lookup = bool(business_settings.get("INFER")) and taxonomy_result.get("status") == "success" \
            and bool(taxonomy_result.get("dc_id")) and not taxonomy_result.get("unassigned")
        lookup_done = bool(decision.get("has_system_info")) or inferred_lookup
        return lookup_done and _g_business_table is not None

    except Exception as e:
        # 업무 상속이 실패해도 내용 판정 결과는 저장해야 함
        print(f"[error]_apply_business_grade=>{e}")
        traceback.print_exc()
        return False


#----------------------------------------------------------------------
# GET /policy/business-grades — 현재 매핑 (US2)
#----------------------------------------------------------------------
@app.get("/policy/business-grades")
def get_business_grades():
    business_settings = _business_settings()
    response = {
        "enabled": bool(business_settings.get("ENABLED")),
        "infer": bool(business_settings.get("INFER")),
        "infer_min_prob": float(business_settings.get("INFER_MIN_PROB", 0.8)),
        "taxonomy": business_settings.get("TAXONOMY") or None,
        "error": _g_business_error or None,
        "warnings": _g_business_warnings,
        "mapping": None,
    }
    if _g_business_table is not None:
        response["mapping"] = _g_business_table.to_dict()
    return response


#----------------------------------------------------------------------
# POST /policy/reload — 매핑 파일을 다시 읽음 (US2)
#   => 매핑 파일(business_grades.yaml)만 다시 읽는다. settings.yaml 자체를 바꿨으면 서버 재시작.
#   => 새 매핑에 오류가 있으면 이전 매핑을 그대로 두고 409
#----------------------------------------------------------------------
@app.post("/policy/reload")
def reload_business_grades():
    global _g_business_table, _g_business_error, _g_business_warnings
    previous = (_g_business_table, _g_business_error, list(_g_business_warnings))

    # [bong][2026-12-18] MD-021 : 택소노미(사용자 정의 탐지기 custom 포함)도 다시 읽음 (오류면 이전 분류체계 유지 → 아래에서 409)
    #   => 업무 매핑이 분류체계 트리를 쓰므로(BUSINESS_GRADE.TAXONOMY) 업무 매핑보다 먼저 읽는다
    taxonomy_reload_error = _reload_taxonomies(settings=_load_settings())

    # [bong][2026-12-17] MD-016 : 기관 세부기준도 다시 읽음 (오류면 이전 기준 유지 → 아래에서 409)
    agency_reload_error = _reload_agency_criteria(settings=_load_settings())

    # [bong][2026-12-18] MD-022 : 이미지 유형 예시 폴더도 다시 읽음 (모델은 다시 읽지 않음, 바뀐 사진만 임베딩 · 오류면 이전 색인 유지)
    _reload_fewshot(settings=_load_settings())

    # [bong][2026-12-21] MD-024 : 보존 규칙도 다시 읽음 (택소노미 뒤, 오류면 이전 규칙 유지 → 아래에서 409)
    retention_reload_error = _g_retention.reload()

    # [bong][2026-12-29] MD-044 : 비밀값 유형 · 등급 · 예외도 다시 읽음 (오류면 이전 규칙 유지 → 아래에서 409)
    secret_reload_error = _reload_secret_rules(settings=_load_settings())

    # [bong][2026-12-22] MD-027 : 원본 지문 DB · 공통 문구도 다시 읽음 (오류면 이 기능만 꺼지고 /fingerprints 가 503 으로 이유를 알림)
    _g_fingerprint.load()

    _load_business_grades(settings=_load_settings())
    if _g_business_error:
        failed_error = _g_business_error
        _g_business_table, _g_business_error, _g_business_warnings = previous   # 이전 매핑 유지
        raise HTTPException(status_code=409, detail=f"매핑 다시 읽기 실패 (이전 매핑 유지): {failed_error}")
    # [bong][2026-12-17] MD-014 : 정책을 다시 읽었으면 텍스트 판정 캐시를 비움
    #   => 캐시 키에 정책 묶음 지문이 들어 있어 지문이 바뀌면 어차피 미적중이지만, 운영자가 '다시 읽기'를 눌렀으면 새로 판정하는 것이 자연스럽다
    if _g_text_cache is not None:
        _g_text_cache.clear()
    # [bong][2026-12-17] MD-016 : 기관 세부기준 오류면 409 (업무 매핑은 새로 읽었고, 기관 기준은 이전 것을 그대로 씀)
    if agency_reload_error:
        raise HTTPException(status_code=409, detail=f"기관 세부기준 다시 읽기 실패 (이전 기준 유지): {agency_reload_error}")
    # [bong][2026-12-18] MD-021 : 택소노미 오류면 409 (업무 매핑 · 기관 기준은 새로 읽었고, 분류체계는 이전 것을 그대로 씀)
    if taxonomy_reload_error:
        raise HTTPException(status_code=409, detail=f"택소노미 다시 읽기 실패 (이전 분류체계 유지): {taxonomy_reload_error}")
    # [bong][2026-12-21] MD-024 : 보존 규칙 오류면 409 (다른 정책은 새로 읽었고, 보존 규칙은 이전 것을 그대로 씀)
    if retention_reload_error:
        raise HTTPException(status_code=409, detail=f"보존 규칙 다시 읽기 실패 (이전 규칙 유지): {retention_reload_error}")
    # [bong][2026-12-29] MD-044 : 비밀값 규칙 오류면 409 (다른 정책은 새로 읽었고, 비밀값 규칙은 이전 것을 그대로 씀)
    if secret_reload_error:
        raise HTTPException(status_code=409, detail=f"비밀값 규칙 다시 읽기 실패 (이전 규칙 유지): {secret_reload_error}")
    # [bong][2026-12-31] MD-050 : 보호 조치 규칙표도 다시 읽음 (틀리면 쓰던 표를 그대로 두고 409)
    actions_reload_error = _g_actions.reload()
    if actions_reload_error:
        raise HTTPException(status_code=409, detail=f"보호 조치 규칙표 다시 읽기 실패 (이전 규칙표 유지): {actions_reload_error}")
    # [bong][2026-12-16] MD-006 : 다시 읽은 뒤의 정책 묶음 지문 · 업무 매핑 지문
    return {"reloaded": True, **get_business_grades(),
            "taxonomies": sorted(_g_taxonomy_classifiers.keys()),   # [bong][2026-12-18] MD-021 : 다시 읽은 분류체계 이름
            "fewshot": _fewshot_status_brief(),                     # [bong][2026-12-18] MD-022 : 예시 유형 색인 상태
            "policy_version": _g_policy_registry.version,
            "business_grades_fingerprint": _g_policy_registry.fingerprints().get("business_grades"),
            "retention_rules_fingerprint": _g_policy_registry.fingerprints().get("retention_rules")}   # [bong][2026-12-21] MD-024


#######################################################################################################
# [bong][2026-12-18] MD-021 사용자 정의 문서유형 탐지기 셀프서비스 (1단계 — API 만)
#   흐름 : POST /detectors (초안) → POST /detectors/{id}/test (사전 시험) → POST /detectors/{id}/approve (승인)
#          → config/taxonomies/custom.yaml 에 노드 → 택소노미 다시 읽기 → options.taxonomy="custom" 판정에 쓰임
#   => 처리 본체는 src/server/detectors.py (DetectorStore). 여기서는 설정 · 글 추출 · 분류기 · 다시 읽기를 이어 준다.
#   => API 키 검사는 앱 전역 의존성(_verify_api_key)이 이미 모든 경로에 적용한다 (FR-007).
#######################################################################################################

#------------------------------------------------------------------
# 탐지기 기능이 켜져 있는지 확인 (꺼져 있으면 503)
#------------------------------------------------------------------
def _require_detectors_enabled() -> dict:
    detector_settings = merge_detector_settings(_load_settings().get("DETECTORS"))
    if not detector_settings.get("ENABLED"):
        raise HTTPException(status_code=503, detail="사용자 정의 탐지기가 꺼져 있습니다 (DETECTORS.ENABLED=false).")
    return detector_settings


#------------------------------------------------------------------
# 탐지기 시험 · 등록에 쓸 문서 글 추출 (기존 문서 분류와 같은 추출기 재사용 — 다른 결과가 나오지 않게)
# -in : path:str = 문서 경로 (허용 폴더 검사는 DetectorStore 가 먼저 함)
# -out: text:str · error_message:str ('' 이면 성공)
#------------------------------------------------------------------
def _extract_text_for_detector(path:str):
    request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=path)
    doc_text, _stats, error_code, error_message = _extract_document_text(request=request, settings=_load_settings())
    if error_code:
        return "", f"{error_code}: {error_message}"
    return doc_text, ""


#------------------------------------------------------------------
# 시험용 택소노미 판정기 (임시 분류체계마다 새로 만듦 — 운영 판정기는 건드리지 않음)
#------------------------------------------------------------------
def _detector_classifier_factory(taxonomy):
    settings = _load_settings()
    model_settings = settings.get("MODELS") or {}
    return TaxonomyClassifier(taxonomy=taxonomy,
                              vlm_base_url=str(model_settings.get("VLM_BASE_URL") or "http://localhost:8085"),
                              vlm_model=str(model_settings.get("VLM_MODEL") or ""),
                              settings=settings.get("TAXONOMY") or {}, post_func=_g_detector_post_func)


#------------------------------------------------------------------
# 지금 운영 중인 custom 분류체계 (없으면 None)
#------------------------------------------------------------------
def _operational_custom_taxonomy():
    detector_settings = merge_detector_settings(_load_settings().get("DETECTORS"))
    classifier = _g_taxonomy_classifiers.get(str(detector_settings.get("TAXONOMY_NAME") or "custom"))
    if classifier is None:
        return None
    return classifier.taxonomy


#------------------------------------------------------------------
# 탐지기 승인 · 끄기 뒤 다시 읽기 : 택소노미 + (업무 매핑이 이 분류체계를 쓰면) 업무 매핑
# -out: error:str ('' 이면 성공)
#------------------------------------------------------------------
def _reload_after_detector_change() -> str:
    settings = _load_settings()
    error = _reload_taxonomies(settings=settings)
    if error:
        return error
    custom_name = str(merge_detector_settings(settings.get("DETECTORS")).get("TAXONOMY_NAME") or "custom")
    business_taxonomy = str(_business_settings().get("TAXONOMY") or "").strip()
    if _business_settings().get("ENABLED") and business_taxonomy == custom_name:
        _load_business_grades(settings=settings)   # 분류체계 트리가 바뀌었으므로 dc_id 상속표도 다시
    # 텍스트 판정 캐시는 정책 지문이 키에 들어 있어 따로 비우지 않아도 됨 (MD-014)
    return ""


#------------------------------------------------------------------
# DetectorStore 를 만든다. (요청마다 — 설정 · DB 경로가 시험에서 바뀌어도 그대로 따르게)
#------------------------------------------------------------------
def _detector_store() -> DetectorStore:
    settings = _load_settings()
    return DetectorStore(
        result_store=get_result_store(), settings=settings, file_path=_detector_file_path(settings=settings),
        extract_text_func=_extract_text_for_detector,
        classifier_factory=_detector_classifier_factory,
        operational_taxonomy_func=_operational_custom_taxonomy,
        reload_func=_reload_after_detector_change,
        policy_version_func=lambda: _g_policy_registry.version,
    )


#------------------------------------------------------------------
# 탐지기 dict → 응답 (description_final 은 spec 응답 이름)
#------------------------------------------------------------------
def _detector_item(detector:dict, include_history:bool=False) -> DetectorItem:
    item = DetectorItem(
        id=detector["id"], name=detector["name"], status=detector["status"],
        description=detector.get("description") or "", description_final=detector.get("description") or "",
        description_source=detector.get("description_source") or "",
        keywords=list(detector.get("keywords") or []), sample_path=detector.get("sample_path") or "",
        sample_sha256=detector.get("sample_sha256"), default_grade=detector.get("default_grade"),
        created_at=detector.get("created_at"), approved_at=detector.get("approved_at"),
        updated_at=detector.get("updated_at"), last_test=detector.get("last_test"),
    )
    if include_history:
        item.history = get_result_store().list_detector_history(detector_id=detector["id"])
    return item


#----------------------------------------------------------------------
# POST /detectors — 탐지기 초안 등록 (US1 시나리오 1 · 4)
#----------------------------------------------------------------------
@app.post("/detectors", response_model=DetectorItem)
def create_detector(body:DetectorCreate):
    _require_detectors_enabled()
    try:
        detector = _detector_store().register(name=body.name, sample_path=body.sample_path, description=body.description,
                                              keywords=body.keywords, default_grade=body.default_grade)
    except DetectorError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return _detector_item(detector)


#----------------------------------------------------------------------
# GET /detectors — 탐지기 목록 (?status=draft|active|disabled)
#----------------------------------------------------------------------
@app.get("/detectors")
def list_detectors(status:str = ""):
    detector_settings = _require_detectors_enabled()
    if status and status not in [STATUS_DRAFT, STATUS_ACTIVE, STATUS_DISABLED]:
        raise HTTPException(status_code=400, detail=f"status 는 draft · active · disabled 중 하나입니다: {status}")
    detectors = get_result_store().list_detectors(status=status)
    items:list = []
    for detector in detectors:
        items.append(_detector_item(detector).model_dump(mode="json"))
    max_choices = int((_load_settings().get("TAXONOMY") or {}).get("MAX_CHOICES", 10))
    active_count = len(get_result_store().list_detectors(status=STATUS_ACTIVE))
    return {"count": len(items), "detectors": items, "active_count": active_count,
            "max_detectors": max_choices - 1,   # 한 단계 보기 한도 - '해당 없음'
            "taxonomy": detector_settings.get("TAXONOMY_NAME"), "apply_grade": bool(detector_settings.get("APPLY_GRADE"))}


#----------------------------------------------------------------------
# GET /detectors/{detector_id} — 탐지기 · 마지막 시험 · 이력
#----------------------------------------------------------------------
@app.get("/detectors/{detector_id}", response_model=DetectorItem)
def get_detector(detector_id:str):
    _require_detectors_enabled()
    try:
        detector = _detector_store().get(detector_id)
    except DetectorError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return _detector_item(detector, include_history=True)


#----------------------------------------------------------------------
# POST /detectors/{detector_id}/test — 사전 시험 (US1 시나리오 2 · 3, 운영 분류체계 무변경)
#----------------------------------------------------------------------
@app.post("/detectors/{detector_id}/test", response_model=DetectorTestResponse)
def detector_test(detector_id:str, body:Optional[DetectorTestRequest] = None):   # 이름이 test_ 로 시작하면 pytest 가 시험으로 잘못 모을 수 있어 detector_test
    _require_detectors_enabled()
    if body is None:
        body = DetectorTestRequest()
    try:
        report = _detector_store().run_test(detector_id=detector_id, negative_paths=body.negative_paths,
                                            extra_positive_paths=body.extra_positive_paths)
    except DetectorError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return DetectorTestResponse(**{key: value for key, value in report.items() if key != "thresholds"})


#----------------------------------------------------------------------
# POST /detectors/{detector_id}/approve?force=false — 승인 → 파일 · 다시 읽기 · policy_version (US2 시나리오 1 ~ 3)
#----------------------------------------------------------------------
@app.post("/detectors/{detector_id}/approve", response_model=DetectorActionResponse)
def approve_detector(detector_id:str, force:bool = False):
    _require_detectors_enabled()
    try:
        result = _detector_store().approve(detector_id=detector_id, force=force)
    except DetectorError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return DetectorActionResponse(**result)


#----------------------------------------------------------------------
# POST /detectors/{detector_id}/disable — 끄기 → 파일에서 빼고 다시 읽기 (US2 시나리오 4)
#----------------------------------------------------------------------
@app.post("/detectors/{detector_id}/disable", response_model=DetectorActionResponse)
def disable_detector(detector_id:str):
    _require_detectors_enabled()
    try:
        result = _detector_store().disable(detector_id=detector_id)
    except DetectorError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    return DetectorActionResponse(**result)


#------------------------------------------------------------------
# 판정 결과에 탐지기를 표시하고, 설정으로 켰으면 기본 등급으로 최종 등급을 올린다. (US3, FR-008)
#   => taxonomy_result.detector = {id, name, default_grade, prob, applied, raised}
#   => APPLY_GRADE=false(기본) : 표시만. 근거 상세에 '탐지기 … 탐지' 를 덧붙임
#   => APPLY_GRADE=true : 기본 등급 > 지금 최종 등급(업무 상속 뒤, 없으면 내용 판정)일 때만 올림 (하향 없음)
#      → final_grade · grade_source='detector', 트리아지가 review_reason 'detector_raise' 로 검토에 보냄
# -in : response:ClassifyResponse
# -out: raised:bool = 최종 등급을 올렸으면 True
#------------------------------------------------------------------
def _apply_detector_grade(response:Optional[ClassifyResponse]) -> bool:
    try:
        if response is None or response.result is None or response.status != Status.SUCCESS:
            return False
        detector_settings = merge_detector_settings(_load_settings().get("DETECTORS"))
        if not detector_settings.get("ENABLED"):
            return False

        # 1) custom 분류체계 판정에서 탐지기를 골랐는지
        custom_name = str(detector_settings.get("TAXONOMY_NAME") or "custom")
        result = response.result
        detected = detected_detector(taxonomy_result=result.taxonomy_result, taxonomy=_operational_custom_taxonomy(),
                                     taxonomy_name=custom_name)
        if detected is None:
            return False

        # 2) 상향할지 : 켜져 있고 기본 등급이 지금 최종 등급보다 높을 때만
        content_grade = result.code
        current_grade = result.final_grade or content_grade
        apply_grade = bool(detector_settings.get("APPLY_GRADE"))
        default_grade = detected.get("default_grade")
        is_higher = default_grade in GRADE_RANK and GRADE_RANK[default_grade] > GRADE_RANK[current_grade]
        raised = apply_grade and is_higher
        detected["applied"] = apply_grade
        detected["raised"] = raised
        result.taxonomy_result["detector"] = detected

        # 3) 상향 반영 · 근거
        detector_text = f"탐지기 {detected['id']}({detected['name']}) 탐지"
        if detected.get("prob") is not None:
            detector_text += f" {float(detected['prob']) * 100:.0f}%"
        if raised:
            result.final_grade = default_grade
            result.grade_source = SOURCE_DETECTOR
            detector_text += f" — 기본 등급 {default_grade} 로 상향 ({current_grade}→{default_grade})"
        elif default_grade:
            detector_text += f" — 기본 등급 {default_grade} (등급 반영 {'켬, 이미 같거나 높음' if apply_grade else '꺼짐 : 표시만'})"
        if result.rationale is not None:
            result.rationale.detail = f"{result.rationale.detail} | {detector_text}".lstrip(" |")
        return raised

    except Exception as e:
        # 탐지기 표시가 실패해도 내용 판정 결과는 저장해야 함
        print(f"[error]_apply_detector_grade=>{e}")
        traceback.print_exc()
        return False


#######################################################################################################
# [bong][2026-12-18] MD-022 고객 이미지 유형 few-shot 예시 (1단계 — 사진 판정만)
#   흐름 : settings FEWSHOT → 시작 · POST /policy/reload 때 예시 폴더 읽기 · 임베딩 캐시(src/classifier/image_fewshot.py)
#          → 사진 분류(_classify_image) 때 유형별 유사도 → 기준 통과면 IMAGE_RULES 끝에 힌트 한 줄 → rationale.fewshot
#          → RAISE_GRADE 면 유형 기본 등급으로 최종 등급 상향(상향만) + 트리아지 review_reason 'fewshot_raise'
#   => 기능 끔(기본) · 모델 없음 · sha256 불일치면 _g_fewshot_index = None → 사진 판정은 기존과 완전히 같다 (FR-008)
#######################################################################################################

#------------------------------------------------------------------
# moai_decide 폴더 (FEWSHOT 의 상대 경로 기준 — 업무 매핑 · 기관 기준과 같은 방식)
#------------------------------------------------------------------
def _fewshot_base_dir() -> str:
    config_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
    return os.path.normpath(os.path.join(config_dir, ".."))


#------------------------------------------------------------------
# 예시 유형 색인을 준비해 전역 · 정책 지문에 반영한다. (서버 시작 · 다시 읽기)
# -in : settings:dict = settings.yaml 전체
# -option : embedder_factory = 임베더를 만드는 함수 (default=None → 설정대로 새로 만듦, 다시 읽기는 이전 모델 재사용)
# -out: error:str = 켰는데 준비하지 못한 이유 ('' 이면 성공 또는 꺼짐)
#------------------------------------------------------------------
def _load_fewshot(settings:dict, embedder_factory=None) -> str:
    global _g_fewshot_index, _g_fewshot_status
    section = settings.get("FEWSHOT") or {}

    # 1) 준비 (꺼져 있으면 prepare_fewshot 가 아무것도 읽지 않고 돌아옴)
    index, status = prepare_fewshot(section=section, base_dir=_fewshot_base_dir(), embedder_factory=embedder_factory)
    _g_fewshot_index = index
    _g_fewshot_status = status

    # 2) 정책 묶음 지문 : 켜져서 쓰는 중일 때만 구성 요소 'image_examples' (꺼진 기능이 지문을 바꾸지 않게)
    if index is not None:
        _g_policy_registry.register_settings(name="image_examples", values=index.component_values(),
                                             section=f"FEWSHOT {index.folder}")
    else:
        _g_policy_registry.unregister("image_examples")

    # 3) 로그
    if not status.get("enabled"):
        print("*이미지 유형 예시(few-shot): 꺼짐 (FEWSHOT.ENABLED=false)")
        return ""
    if status.get("error"):
        print(f"[error]이미지 유형 예시 => {status['error']} → 기능 자동 끔 (사진 판정은 기존대로)")
        return str(status["error"])
    type_names:list = []
    for type_info in status.get("types") or []:
        type_names.append(f"{type_info['name']}(양성 {type_info['positive']} · 음성 {type_info['negative']})")
    print(f"*이미지 유형 예시 적재: 모델 {status.get('model')} · 장치 {status.get('device')} · 유형 {len(type_names)}개 "
          f"{type_names} · 캐시 {status.get('cache')} · 문턱 {status.get('sim_threshold')} · 음성 차이 {status.get('neg_margin')} "
          f"· RAISE_GRADE={status.get('raise_grade')}")
    for warning in status.get("warnings") or []:
        print(f"[warn]이미지 유형 예시 => [{warning['code']}] {warning['type']} {warning['file']} {warning['message']}".rstrip())
    return ""


#------------------------------------------------------------------
# 다시 읽기 (POST /policy/reload) — 모델은 다시 읽지 않고 예시 폴더만 다시 읽음 (바뀐 사진만 임베딩)
#   => 새로 읽다 실패하면 이전 색인 · 지문을 그대로 둔다 (다른 정책 다시 읽기는 막지 않음, 응답 fewshot.error 로 알림)
# -out: error:str ('' 이면 성공 또는 꺼짐)
#------------------------------------------------------------------
def _reload_fewshot(settings:dict) -> str:
    global _g_fewshot_index, _g_fewshot_status
    previous_index = _g_fewshot_index
    previous_status = _g_fewshot_status

    # 1) 이전 모델 재사용 (settings.yaml 은 재시작해야 바뀌므로 모델 설정은 같음)
    embedder_factory = None
    if previous_index is not None:
        previous_embedder = previous_index.embedder

        def reuse_previous_embedder(_settings, _base_dir):
            return previous_embedder, ""

        embedder_factory = reuse_previous_embedder

    # 2) 새로 읽기
    error = _load_fewshot(settings=settings, embedder_factory=embedder_factory)
    if not error or previous_index is None:
        return error

    # 3) 실패 → 이전 색인으로 되돌림
    _g_fewshot_index = previous_index
    _g_fewshot_status = dict(previous_status)
    _g_fewshot_status["reload_error"] = error
    _g_policy_registry.register_settings(name="image_examples", values=previous_index.component_values(),
                                         section=f"FEWSHOT {previous_index.folder}")
    print(f"[error]이미지 유형 예시 다시 읽기 실패 → 이전 예시 유지: {error}")
    return error


#------------------------------------------------------------------
# reload 응답에 넣을 짧은 상태
#------------------------------------------------------------------
def _fewshot_status_brief() -> dict:
    status = _g_fewshot_status or {}
    brief = {"enabled": bool(status.get("enabled")), "active": _g_fewshot_index is not None,
             "error": status.get("reload_error") or status.get("error") or "",
             "model": status.get("model"), "types": len(status.get("types") or []),
             "warnings": len(status.get("warnings") or []),
             "fingerprint": _g_policy_registry.fingerprints().get("image_examples")}
    return brief


#------------------------------------------------------------------
# 사진 한 장을 예시 유형과 비교한다 (_classify_image 가 VLM 판정 전에 부름)
# -in : image_b64:str = 분류할 사진 base64
# -out: fewshot:dict = FewshotIndex.match() 결과 (+ms) — 꺼짐이면 {}, 실패면 {applied: False, error}
#       => 실패해도 판정은 기존대로 계속 (힌트만 없음)
#------------------------------------------------------------------
def _match_fewshot(image_b64:str) -> dict:
    index = _g_fewshot_index
    if index is None or not image_b64:
        return {}
    try:
        image_bytes = base64.b64decode(image_b64)
        image = open_image_bytes(image_bytes)
        return index.match_image(image=image)
    except Exception as e:
        print(f"[error]_match_fewshot=>{e}")
        return {"applied": False, "error": f"예시 유형 비교 실패: {e}"}


#------------------------------------------------------------------
# 근거 상세에 붙일 글 : "예시 유형 '시험유형'(기본 S) 유사 0.99 · 음성 0.05 — 판정 힌트로 사용"
#------------------------------------------------------------------
def _fewshot_detail_text(fewshot:dict) -> str:
    grade_text = ""
    if fewshot.get("default_grade"):
        grade_text = f"(기본 {fewshot['default_grade']})"
    negative_text = "음성 예시 없음"
    if fewshot.get("neg_sim") is not None:
        negative_text = f"음성 {float(fewshot['neg_sim']):.2f}"
    return f"예시 유형 '{fewshot.get('type')}'{grade_text} 유사 {float(fewshot.get('sim', 0.0)):.2f} · {negative_text} — 판정 힌트로 사용"


#------------------------------------------------------------------
# RAISE_GRADE 면 예시 유형 기본 등급으로 최종 등급을 올린다 (FR-005, 상향만 — 내용 우선)
#   => 힌트를 실제로 넣은(applied) 사진만. 기본 등급 > 지금 최종 등급(업무 · 탐지기 뒤, 없으면 내용 판정)일 때만
#   => 올리면 final_grade · grade_source='fewshot' · rationale.fewshot.raised=true → 트리아지 'fewshot_raise'
# -in : response:ClassifyResponse
# -out: raised:bool
#------------------------------------------------------------------
def _apply_fewshot_grade(response:Optional[ClassifyResponse]) -> bool:
    try:
        if response is None or response.result is None or response.status != Status.SUCCESS:
            return False
        rationale = response.result.rationale
        if rationale is None or not rationale.fewshot or not rationale.fewshot.get("applied"):
            return False

        # 1) 설정 : 지금 쓰는 색인의 설정 (정책 지문에 들어간 값과 같게), 색인이 없으면 settings.yaml
        raise_grade = False
        if _g_fewshot_index is not None:
            raise_grade = bool(_g_fewshot_index.settings.get("RAISE_GRADE"))
        else:
            raise_grade = bool((_load_settings().get("FEWSHOT") or {}).get("RAISE_GRADE"))

        # 2) 올릴지 : 켜져 있고 기본 등급이 지금 최종 등급보다 높을 때만
        result = response.result
        current_grade = result.final_grade or result.code
        default_grade = str(rationale.fewshot.get("default_grade") or "")
        is_higher = default_grade in FEWSHOT_GRADE_RANK and FEWSHOT_GRADE_RANK[default_grade] > FEWSHOT_GRADE_RANK.get(current_grade, 0)
        if not (raise_grade and is_higher):
            return False

        # 3) 반영 · 근거
        result.final_grade = default_grade
        result.grade_source = SOURCE_FEWSHOT
        rationale.fewshot["raised"] = True
        rationale.detail = f"{rationale.detail} | 예시 유형 기본 등급 {default_grade} 로 상향 ({current_grade}→{default_grade})".lstrip(" |")
        return True

    except Exception as e:
        # 상향이 실패해도 내용 판정 결과는 저장해야 함
        print(f"[error]_apply_fewshot_grade=>{e}")
        traceback.print_exc()
        return False


#######################################################################################################
# [bong][2026-12-17] MD-016 기관 비공개 세부기준 오버레이
#   흐름 : settings AGENCY_CRITERIA → DIR 의 *.yaml 읽기 · 검사(src/policy/agency_criteria.py)
#          → 기관마다 정책 지문 구성 요소 'agency_criteria:<키>' 등록 → DEFAULT 기관을 세부 호수 추정기에 붙임
#          → 분류 때 호 추정 뒤 세부항목 매칭(ItemEstimator.estimate_criteria) → Rationale criteria_* · 근거 문장
#   => 등급 · 확률은 바꾸지 않는다 (사용자 결정 2026-12-17). 요청별 기관 선택은 없다 (DEFAULT 하나).
#######################################################################################################

#------------------------------------------------------------------
# 기관 세부기준 폴더 경로 (상대 경로면 moai_decide 기준 — 업무 매핑과 같은 방식)
#------------------------------------------------------------------
def _agency_criteria_dir(section:dict) -> str:
    folder = str(section.get("DIR") or "config/agency_criteria")
    if not os.path.isabs(folder):
        base_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
        folder = os.path.normpath(os.path.join(base_dir, "..", folder))
    return folder


#------------------------------------------------------------------
# 기관 세부기준을 읽어 전역 · 정책 지문 · 세부 호수 추정기 · 본 판정 요약에 반영한다. (서버 시작 · 다시 읽기)
#   => 깨진 파일은 그 기관만 빼고 나머지는 적재 (spec Edge Cases). DEFAULT 기관이 없으면 매칭을 끔.
# -in : settings:dict = settings.yaml 전체
# -out: error:str = DEFAULT 기관을 쓸 수 없거나 깨진 파일이 있으면 오류 설명 (정상이면 '')
#------------------------------------------------------------------
def _load_agency_criteria(settings:dict) -> str:
    global _g_agency_criteria, _g_agency_loaded, _g_agency_errors, _g_agency_warnings
    section = settings.get("AGENCY_CRITERIA") or {}

    # 1) 꺼져 있으면 모두 떼고 지문에서도 뺌 (꺼진 기능이 정책 묶음 지문을 바꾸지 않게)
    if not section.get("ENABLED", False):
        _g_policy_registry.unregister_prefix("agency_criteria:")
        _g_agency_criteria = None
        _g_agency_loaded = {}
        _g_agency_errors = {}
        _g_agency_warnings = []
        if _g_item_estimator is not None:
            _g_item_estimator.set_agency_criteria(None)
        set_cso_agency_summary(None)
        print("*기관 세부기준: 꺼짐 (AGENCY_CRITERIA.ENABLED=false)")
        return ""

    # 2) 폴더 읽기
    folder = _agency_criteria_dir(section)
    max_choices = int(section.get("MAX_CHOICES", AGENCY_DEFAULT_MAX_CHOICES))
    agencies, errors = load_agency_dir(folder=folder, max_choices=max_choices)
    warnings:list = []
    for criteria in agencies.values():
        for warning in criteria.warnings:
            warnings.append(f"{criteria.key}: {warning}")

    # 3) 쓸 기관 (설정 DEFAULT — 적재 목록 키와만 대조, 경로로 쓰지 않음)
    default_key = str(section.get("DEFAULT") or "").strip()
    chosen = agencies.get(default_key)
    error_parts:list = []
    for file_name, file_error in errors.items():
        error_parts.append(file_error)   # load_agency_file 오류 글에 이미 파일 이름이 들어 있음
    if chosen is None:
        error_parts.append(f"DEFAULT 기관 '{default_key}' 를 적재하지 못함 ({folder})")
    if _g_item_estimator is None:
        warnings.append("세부 호수 추정이 꺼져 있어(ITEM_ESTIMATE.ENABLED=false) 기관 세부항목 매칭을 하지 않습니다.")

    # 4) 전역 · 지문 반영 (적재된 기관 파일마다 구성 요소)
    _g_policy_registry.unregister_prefix("agency_criteria:")
    for key, criteria in agencies.items():
        _g_policy_registry.register_file(name=f"agency_criteria:{key}", path=criteria.path)
    _g_agency_loaded = agencies
    _g_agency_errors = errors
    _g_agency_warnings = warnings
    _g_agency_criteria = chosen

    # 5) 세부 호수 추정기에 붙이고, US2 본 판정 요약(INJECT_CSO 켬일 때만)
    if _g_item_estimator is not None:
        _g_item_estimator.set_agency_criteria(chosen, settings=section)
    _apply_cso_agency_summary(section=section, chosen=chosen)

    # 6) 로그
    if chosen is not None:
        print(f"*기관 세부기준 적재: {chosen.key} ({chosen.name}, {chosen.source_version}) 세부항목 {sum(chosen.item_counts().values())}개 "
              f"· INJECT_ITEM={bool(section.get('INJECT_ITEM', False))} · INJECT_CSO={bool(section.get('INJECT_CSO', False))}")
    for error_text in error_parts:
        print(f"[error]기관 세부기준 => {error_text}")
    for warning in warnings:
        print(f"[warn]기관 세부기준 => {warning}")
    return " | ".join(error_parts)


#------------------------------------------------------------------
# US2 : 본 판정 보기에 붙일 기관 요약 (INJECT_CSO 켬 + 기관 있음일 때만, 아니면 떼어 냄)
#------------------------------------------------------------------
def _apply_cso_agency_summary(section:dict, chosen):
    if chosen is None or not section.get("INJECT_CSO", False):
        set_cso_agency_summary(None)
        return
    max_chars = int(section.get("CSO_MAX_CHARS", 800))
    summary_by_grade:dict = {}
    for grade_name in ["critical", "secure"]:
        summary, warning = chosen.cso_summary(grade=grade_name, max_chars=max_chars)
        if summary:
            summary_by_grade[grade_name] = summary
        if warning:
            print(f"[warn]기관 세부기준 본 판정 요약 => {warning}")
    set_cso_agency_summary(summary_by_grade)


#------------------------------------------------------------------
# 다시 읽기 (POST /policy/reload) — 새 파일에 오류가 하나라도 있으면 이전 기준을 그대로 둔다 (FR-009)
# -out: error:str = 오류 설명 (정상이면 '')
#------------------------------------------------------------------
def _reload_agency_criteria(settings:dict) -> str:
    global _g_agency_criteria, _g_agency_loaded, _g_agency_errors, _g_agency_warnings
    # 1) 이전 상태 기억 (기준 · 지문 · 추정기 설정 · 본 판정 요약)
    previous_state = (_g_agency_criteria, dict(_g_agency_loaded), dict(_g_agency_errors), list(_g_agency_warnings))
    previous_components:dict = {}
    for component in _g_policy_registry.snapshot()["components"]:
        if str(component.get("name", "")).startswith("agency_criteria:"):
            previous_components[component["name"]] = component.get("source")
    previous_estimator_settings = None
    if _g_item_estimator is not None:
        previous_estimator_settings = {"MIN_PROB": _g_item_estimator.criteria_min_prob,
                                       "INJECT_ITEM": _g_item_estimator.inject_item}
    from src.classifier import llm_classifier as llm_classifier_module   # 지금 본 판정 요약 (되돌리기용)
    previous_summary = llm_classifier_module._g_cso_agency_summary

    # 2) 새로 읽기
    # [bong][2026-12-29] MD-047 : 읽다가 뜻밖의 예외가 나도 아래 3) 으로 가서 이전 기준을 되돌리게 함 (전에는 도중 상태로 남을 수 있었음)
    try:
        error = _load_agency_criteria(settings=settings)
    except Exception as e:
        error = f"기준을 읽다가 문제가 생겼습니다 ({type(e).__name__})"
    if not error:
        return ""

    # 3) 오류 → 이전 상태로 되돌림 (지문은 이전 파일 경로로 다시 등록 — 파일이 바뀌었으면 지문은 새 바이트 기준이 되므로
    #    이전 '지문 값' 을 그대로 넣는다)
    _g_agency_criteria, _g_agency_loaded, _g_agency_errors, _g_agency_warnings = previous_state
    _g_policy_registry.unregister_prefix("agency_criteria:")
    for key, criteria in _g_agency_loaded.items():
        _g_policy_registry._register(name=f"agency_criteria:{key}", kind="file", source=criteria.path, sha256=criteria.fingerprint)
    if _g_item_estimator is not None:
        _g_item_estimator.set_agency_criteria(_g_agency_criteria, settings=previous_estimator_settings)
    set_cso_agency_summary(previous_summary)
    print(f"[warn]기관 세부기준 다시 읽기 실패 → 이전 기준 유지: {error}")
    return error


#------------------------------------------------------------------
# 트리아지 규칙 4c 용 : 매칭된 세부항목의 기관 기본 등급 (없으면 None)
#------------------------------------------------------------------
def _criteria_review_grade(response:ClassifyResponse) -> Optional[str]:
    if response.result is None or response.result.rationale is None:
        return None
    rationale = response.result.rationale
    if rationale.criteria_status != "matched":
        return None
    if rationale.criteria_default_grade in ("C", "S", "O"):
        return rationale.criteria_default_grade
    return None


#----------------------------------------------------------------------
# GET /policy/agency-criteria — 적재된 기관 · 세부항목 수 · 지문 · 오류 (FR-009)
#   => ?items=true 면 지금 쓰는 기관의 세부항목 목록까지
#----------------------------------------------------------------------
@app.get("/policy/agency-criteria")
def get_agency_criteria(items:bool = False):
    section = _load_settings().get("AGENCY_CRITERIA") or {}
    agencies_list:list = []
    for key in sorted(_g_agency_loaded):
        criteria = _g_agency_loaded[key]
        is_default = _g_agency_criteria is not None and criteria.key == _g_agency_criteria.key
        agency_dict = criteria.to_dict(with_items=bool(items) and is_default)
        agency_dict["in_use"] = is_default
        agencies_list.append(agency_dict)
    return {
        "enabled": bool(section.get("ENABLED", False)),
        "default": str(section.get("DEFAULT") or ""),
        "in_use": _g_agency_criteria.key if _g_agency_criteria is not None else None,
        "item_estimate_enabled": _g_item_estimator is not None,
        "inject_item": bool(section.get("INJECT_ITEM", False)),
        "inject_cso": bool(section.get("INJECT_CSO", False)),
        "min_prob": float(section.get("MIN_PROB", 0.4)),
        "agencies": agencies_list,
        "errors": dict(_g_agency_errors),
        "warnings": list(_g_agency_warnings),
    }


#######################################################################################################
# [bong][2026-12-16] MD-006 정책 버전 · 재분류 · 등급 이력
#######################################################################################################

#------------------------------------------------------------------
# 트리아지 문턱을 구성 요소로 등록 (기본값까지 합친 값의 정렬 JSON 지문, plan 결정 5)
#   => 코드 기본값이 바뀌어도 지문이 바뀐다. settings.yaml 전체가 아니라 TRIAGE 절만.
#------------------------------------------------------------------
def _register_triage_component(settings:dict):
    triage_settings = merge_triage_settings(settings.get("TRIAGE"))
    # [bong][2026-12-22] MD-027 : 새 설정이 기본값(true)이면 지문에서 뺌
    #   => 지문 기능을 끈 채 서버만 올려도 모든 결과의 policy_version 이 바뀌어 재분류 대상이 되는 것을 막음 (SC-005)
    if triage_settings.get("REVIEW_FINGERPRINT_RAISE") is True:
        triage_settings.pop("REVIEW_FINGERPRINT_RAISE")
    # [bong][2026-12-24] MD-034 : 같은 이유로 기본값(true)이면 뺌 (MD-034 SC-004)
    if triage_settings.get("REVIEW_PUBLIC_MATCH") is True:
        triage_settings.pop("REVIEW_PUBLIC_MATCH")
    # [bong][2026-12-28] MD-039 : 같은 이유로 기본값(true)이면 뺌
    if triage_settings.get("REVIEW_LABEL_MISMATCH") is True:
        triage_settings.pop("REVIEW_LABEL_MISMATCH")
    # [bong][2026-12-29] MD-041 · 043 · 044 : 같은 이유로 기본값(true)이면 뺌
    for key in ("REVIEW_MARKING_MISMATCH", "REVIEW_ZONE_VIOLATION", "REVIEW_SECRET_DETECTED"):
        if triage_settings.get(key) is True:
            triage_settings.pop(key)
    _g_policy_registry.register_settings(name="triage", values=triage_settings, section="settings.yaml TRIAGE")


#------------------------------------------------------------------
# 지금 설정된 모델 (GET /policy/version · 재분류 model_changed 비교용)
#   => 결과에는 실제로 부른 모델 이름(서버가 알려 준 이름)이 들어가므로, 비교도 같은 짧은 이름으로
# -out: models:dict = {'llm': 'Qwen3.5-4B-MLX-4bit', 'lora': 'qwen35-4b-mc-lora@3f9a21c0b4de', 'vlm': 'qwen4-35b-a3b-reap25-ssd'}
#------------------------------------------------------------------
def _current_models() -> dict:
    model_settings = _load_settings().get("MODELS") or {}
    models:dict = {}
    llm_name = short_model_name(model_settings.get("LLM_MODEL"))
    vlm_name = short_model_name(model_settings.get("VLM_MODEL"))
    # 설정이 비어 있으면(자동 감지) 분류기가 알아낸 이름을 씀
    if not llm_name and _g_classifier is not None:
        llm_name = short_model_name(getattr(_g_classifier, "model", ""))
    if not vlm_name and _g_vlm_classifier is not None:
        vlm_name = short_model_name(getattr(_g_vlm_classifier, "model", ""))
    if llm_name:
        models["llm"] = llm_name
        # [bong][2026-12-18] MD-019 : 기본(mlx)이 아닐 때만 남김 — 결과 기록 규칙과 같게 (없으면 mlx 로 읽음)
        if _g_llm_backend != "mlx":
            models["llm_backend"] = _g_llm_backend
    if _g_lora_label:
        models["lora"] = _g_lora_label
    if vlm_name:
        models["vlm"] = vlm_name
    return models


#------------------------------------------------------------------
# [bong][2026-12-18] MD-019 결과 processing.models.llm_backend 에 남길 값
# => 기본 백엔드(mlx)면 '' (남기지 않음) — 예전 결과 · 맥 결과의 models 가 그대로이고, 값이 없으면 mlx 로 읽는다.
# => vllm 등 다른 백엔드면 그 이름 (재분류 model_changed=llm_backend 로 골라낼 수 있게)
# -out: backend:str = '' | 'vllm'
#------------------------------------------------------------------
def _recorded_llm_backend() -> str:
    if _g_llm_backend == "mlx":
        return ""
    return _g_llm_backend


#------------------------------------------------------------------
# 결과에 실제로 적용된 구성 요소 이름 (FR-001a, plan 결정 4)
#   cso_policy : 성공 결과면 항상
#   triage : 트리아지 결과(review)가 붙었을 때
#   business_grades : 업무 매핑을 조회했을 때
#   taxonomy:<이름> · synonyms : 택소노미 판정을 했을 때 (synonyms 는 설명 자동 생성용 사전이 있을 때)
#   taxonomy:<BUSINESS_GRADE.TAXONOMY> : 업무 매핑이 dc_id 조상 상속 · AI 추정에 분류체계를 썼을 때
#------------------------------------------------------------------
def _used_component_names(response:ClassifyResponse, review, business_used:bool) -> list:
    used_names:list = ["cso_policy"]
    if review is not None:
        used_names.append("triage")
    if business_used:
        used_names.append("business_grades")

    result = response.result
    taxonomy_result = result.taxonomy_result or {}
    taxonomy_judged = bool(taxonomy_result) and taxonomy_result.get("status") != "skipped"
    if taxonomy_judged and taxonomy_result.get("taxonomy"):
        used_names.append(f"taxonomy:{taxonomy_result['taxonomy']}")
        used_names.append("synonyms")

    business_key = result.business_key or {}
    business_taxonomy = str(_business_settings().get("TAXONOMY") or "").strip()
    used_taxonomy_for_business = business_used and business_key.get("kind") in ("dc_id", "inferred") and bool(business_taxonomy)
    if used_taxonomy_for_business:
        used_names.append(f"taxonomy:{business_taxonomy}")
    # [bong][2026-12-21] MD-024 : 보존 규칙을 찾아봤으면 retention_rules (+ dc_id 상속에 쓴 분류체계)
    for retention_name in _g_retention.component_names(response=response):
        if retention_name not in used_names:
            used_names.append(retention_name)
    # [bong][2026-12-17] MD-016 : 기관 세부항목 매칭을 실제로 했으면(matched · none) 그 기관 파일 지문
    rationale = result.rationale
    criteria_judged = rationale is not None and rationale.agency and rationale.criteria_status in ("matched", "none")
    if criteria_judged:
        used_names.append(f"agency_criteria:{rationale.agency}")
    # [bong][2026-12-17] MD-017 : 음성 판정 결과면 구간 크기 · 말소리 문턱 등 음성 설정 지문
    is_audio_result = result.processing is not None and bool(result.processing.audio)
    if is_audio_result:
        used_names.append("audio_settings")
    # [bong][2026-12-17] 동영상 결과면 판정 방식 지문
    is_video_result = result.processing is not None and bool(result.processing.video)
    if is_video_result:
        used_names.append("video_settings")
    # [bong][2026-12-18] MD-022 : 사진 판정에 예시 유형 비교를 했으면 (적용 여부와 상관없이) 예시 폴더 · 모델 지문
    used_fewshot = rationale is not None and bool(rationale.fewshot) and "sim" in rationale.fewshot
    if used_fewshot:
        used_names.append("image_examples")
    # [bong][2026-12-21] MD-023 : 문서유형을 실제로 판정했으면(ok · unassigned) 팩 · 판정 설정 지문
    doc_type_value = result.doc_type or {}
    if doc_type_value.get("status") in ("ok", "unassigned") and doc_type_value.get("taxonomy"):
        used_names.append(f"taxonomy:{doc_type_value['taxonomy']}")
        used_names.append("doc_type_settings")
    # [bong][2026-12-22] MD-026 : 구간 판정이 켜진 채 판정한 문서면 (압축이면 하위 문서 중 하나라도) 구간 설정 지문
    if text_chunk_judge.used_doc_chunk_settings(result):
        used_names.append(text_chunk_judge.COMPONENT_NAME)
    # [bong][2026-12-22] MD-027 : 원본 지문과 견줬으면 (일치하지 않았어도) 지문 목록 · 공통 문구 지문
    used_names.extend(_g_fingerprint.component_names(request_id=response.request_id))
    return used_names


#------------------------------------------------------------------
# 응답 processing 에 정책 · 모델 기록을 채운다. (성공 결과만 — 실패 결과는 DB policy_version 컬럼만)
# -in : response · response_dict = 같은 응답의 객체 · dict (둘 다 고침, 저장은 dict 로 함)
#------------------------------------------------------------------
def _stamp_policy_and_models(request:ClassifyRequest, response:ClassifyResponse, response_dict:dict,
                             review, business_used:bool):
    calls = finish_call_trace()   # 이 요청에서 부른 모델 서버 (성공 · 실패 모두 기록을 끝냄)
    try:
        if response is None or response.result is None or response.status != Status.SUCCESS:
            return
        if response.result.processing is None:
            response.result.processing = ProcessingInfo()

        # 1) 구성 요소 · 묶음 지문
        used_names = _used_component_names(response=response, review=review, business_used=business_used)
        if response.result.secrets is not None:   # [bong][2026-12-29] MD-044 : 비밀값을 훑은 결과면 그 규칙 지문도
            used_names = list(used_names) + ["secret_rules"]
        snapshot = _g_policy_registry.snapshot()

        # 2) 실제로 부른 모델 (LLM 을 불렀으면 그 서버의 LoRA 어댑터도)
        model_settings = _load_settings().get("MODELS") or {}
        models = models_from_calls(calls=calls, llm_base_url=str(model_settings.get("LLM_BASE_URL") or ""),
                                   vlm_base_url=str(model_settings.get("VLM_BASE_URL") or ""), lora=_g_lora_label,
                                   llm_backend=_recorded_llm_backend())   # [bong][2026-12-18] MD-019 (FR-004)

        processing = response.result.processing
        processing.policy_version = snapshot["policy_version"] or None
        processing.policy_components = _g_policy_registry.components_for(used_names)
        processing.policy_loaded_at = snapshot["policy_loaded_at"] or None
        processing.models = models
        processing.engine_version = f"moai_decide {ENGINE_VERSION}"

        # 3) 저장할 dict 에도 같은 값
        response_dict["result"]["processing"] = processing.model_dump(mode="json")
    except Exception as e:
        # 기록이 실패해도 분류 결과는 저장해야 함
        print(f"[error]_stamp_policy_and_models=>{e}")
        traceback.print_exc()


#------------------------------------------------------------------
# 정책 폴더의 *.yaml 중 등록부에 없는 파일 (새 판정 기준 파일을 빼먹었는지 경고, plan 위험과 대책)
#------------------------------------------------------------------
def _unregistered_policy_files() -> list:
    config_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
    registered_paths:list = []
    for component in _g_policy_registry.snapshot()["components"]:
        source = component.get("source")
        if isinstance(source, list):
            registered_paths.extend(os.path.abspath(path) for path in source)   # 여러 파일 구성 요소
        elif isinstance(source, str):
            registered_paths.append(os.path.abspath(source))
    missing:list = []
    if not os.path.isdir(config_dir):
        return missing
    for file_name in sorted(os.listdir(config_dir)):
        is_yaml = file_name.endswith(".yaml") or file_name.endswith(".yml")
        if not is_yaml or file_name.startswith("settings"):
            continue
        # [bong][2026-12-21] MD-025 : 모델 카드 원본(model_card.yaml)은 판정 기준이 아니라 경고에서 뺌
        # [bong][2026-12-31] MD-050 : 보호 조치 규칙표도 등급을 바꾸지 않으므로 뺌
        if file_name in MODEL_CARD_NOT_POLICY_FILES or file_name.startswith("grade_actions"):
            continue
        full_path = os.path.abspath(os.path.join(config_dir, file_name))
        if full_path not in registered_paths:
            missing.append(full_path)
    return missing


#----------------------------------------------------------------------
# GET /policy/version — 지금 정책 묶음 지문 · 구성 요소 · 모델 (US1 수용 5, FR-002a)
#----------------------------------------------------------------------
@app.get("/policy/version")
def get_policy_version():
    snapshot = _g_policy_registry.snapshot()
    return {
        "policy_version": snapshot["policy_version"] or None,
        "policy_loaded_at": snapshot["policy_loaded_at"] or None,
        "components": snapshot["components"],          # [{name, kind, source, sha256, loaded_at}]
        "models": _current_models(),
        "engine_version": f"moai_decide {ENGINE_VERSION}",
        "unregistered_policy_files": _unregistered_policy_files(),   # 비어 있어야 정상 (있으면 지문에 안 들어간 판정 기준 파일)
    }


#==============================================================
# [bong][2026-12-21] MD-025 모델 카드 (GET /models/card) — 로직은 src/server/model_card.py
#   => 지문 · 정책 · 엔진 판은 GET /models · GET /policy/version 과 같은 함수에서 가져옴 (FR-002, SC-001)
#==============================================================
from src.server.model_card import register_model_card_routes, MODEL_CARD_NOT_POLICY_FILES   # noqa: E402


#------------------------------------------------------------------
# 모델 카드에 넣을 서버 상태 (부를 때마다 지금 값 — 시험에서 바꾼 전역 · 설정도 그대로 따라감)
# -out: state:dict = {models, current_models, policy, engine_version, adapter_path}
#------------------------------------------------------------------
def _model_card_state() -> dict:
    models_response = models()   # GET /models 와 같은 값 (모델 서버 응답 확인은 기존 시간 상한 사용)
    model_infos:list = []
    for model_info in models_response.models:
        model_infos.append(model_info.model_dump())
    model_settings = _load_settings().get("MODELS") or {}
    return {
        "models": model_infos,
        "current_models": _current_models(),
        "policy": _g_policy_registry.snapshot(),
        "engine_version": f"moai_decide {ENGINE_VERSION}",
        "adapter_path": str(model_settings.get("LLM_ADAPTER_PATH") or ""),
    }


def _model_card_settings() -> dict:
    return _load_settings()


register_model_card_routes(fastapi_app=app, settings_fn=_model_card_settings, state_fn=_model_card_state,
                           result_store_fn=get_result_store,
                           root_dir=os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(SETTINGS_PATH)), "..")))
#==============================================================


#------------------------------------------------------------------
# 재분류 조건으로 대상 고르기 (preview · POST 공통)
# -out: (criteria:dict, selection:dict) — 조건이 잘못되면 HTTP 400
#------------------------------------------------------------------
def _select_reclassify_targets(criteria:dict):
    message = validate_criteria(criteria)
    if message:
        raise HTTPException(status_code=400, detail=message)
    reclassify_settings = _load_settings().get("RECLASSIFY") or {}
    rows = get_result_store().list_latest_results(include_errors=bool(reclassify_settings.get("INCLUDE_ERRORS", False)))
    # [bong][2026-12-17] MD-014 : 텍스트 판정 결과(TEXT_API.SAVE_RESULTS)는 원문이 없어 다시 분류할 수 없으므로 뺌
    file_rows:list = []
    for row in rows:
        if row.get("source_type") != SOURCE_TYPE_TEXT:
            file_rows.append(row)
    rows = file_rows
    selection = select_targets(rows=rows, criteria=criteria, current_components=_g_policy_registry.fingerprints(),
                               current_models=_current_models())
    return criteria, selection


#------------------------------------------------------------------
# 쉼표로 이은 쿼리 값 → 목록 ('a,b' → ['a', 'b'], 빈 값 → None)
#------------------------------------------------------------------
def _split_query_list(text:Optional[str]):
    if not text:
        return None
    items:list = []
    for part in text.split(","):
        if part.strip():
            items.append(part.strip())
    return items or None


#----------------------------------------------------------------------
# GET /reclassify/preview — 대상 수만 계산 (작업은 만들지 않음, Edge Case : 의미 없는 변경으로 대량 재분류 막기)
# -in : 쿼리 policy_version_not · component_changed(쉼표) · model_changed(쉼표) · since · until · grades(쉼표) · doc_ids(쉼표)
#----------------------------------------------------------------------
@app.get("/reclassify/preview")
def preview_reclassify(policy_version_not:Optional[str] = None, component_changed:Optional[str] = None,
                       model_changed:Optional[str] = None, since:Optional[str] = None, until:Optional[str] = None,
                       grades:Optional[str] = None, doc_ids:Optional[str] = None, sample:int = 20):
    criteria_values = {"policy_version_not": policy_version_not, "component_changed": _split_query_list(component_changed),
                       "model_changed": _split_query_list(model_changed), "since": since, "until": until,
                       "grades": _split_query_list(grades), "doc_ids": _split_query_list(doc_ids)}
    criteria:dict = {}
    for key, value in criteria_values.items():
        if value:
            criteria[key] = value
    criteria, selection = _select_reclassify_targets(criteria=criteria)

    sample_rows:list = []
    for target in selection["targets"][:max(0, sample)]:
        sample_rows.append({"request_id": target["request_id"], "doc_key": target["doc_key"], "key_weak": target["key_weak"],
                            "grade": target["grade"], "policy_version": target["policy_version"],
                            "created_at": target["created_at"]})
    max_batch = int((_load_settings().get("RECLASSIFY") or {}).get("MAX_BATCH", 5000))
    return {"criteria": criteria, "current_policy_version": _g_policy_registry.version or None,
            **selection["summary"], "max_batch": max_batch, "over_limit": selection["summary"]["total"] > max_batch,
            "sample": sample_rows}


#----------------------------------------------------------------------
# POST /reclassify — 조건으로 고른 결과를 비동기 작업으로 다시 분류 (US2, FR-003)
# -out: {batch_id, total, queued, missing, summary} (400 조건 오류 · 상한 초과, 503 비동기 꺼짐)
#----------------------------------------------------------------------
@app.post("/reclassify")
def create_reclassify(request:ReclassifyRequest):
    job_store = _require_job_store()
    criteria = request.model_dump(exclude_none=True)
    # [bong][2026-12-30] MD-045 : 시뮬레이션 승인 확인 (REQUIRE_FOR_RECLASSIFY 가 꺼져 있으면 아무것도 안 함)
    simulation_id = criteria.pop("simulation_id", None)
    _g_simulate.check_approval(simulation_id)
    criteria, selection = _select_reclassify_targets(criteria=criteria)

    reclassify_settings = _load_settings().get("RECLASSIFY") or {}
    max_batch = int(reclassify_settings.get("MAX_BATCH", 5000))
    total = selection["summary"]["total"]
    if total > max_batch:
        raise HTTPException(status_code=400, detail=f"대상 {total}건이 RECLASSIFY.MAX_BATCH({max_batch})보다 많습니다. 조건을 좁히세요.")
    if total == 0:
        return {"batch_id": None, "total": 0, "queued": 0, "missing": 0, "summary": selection["summary"]}

    async_settings = _load_settings().get("ASYNC") or {}
    head_timeout_sec = float(async_settings.get("URL_HEAD_TIMEOUT_SEC", 3))

    # 파일 해시 함수 (URL 은 HEAD 확인 시간 제한을 넘김)
    def hash_source(path:str):
        return compute_source_hash(path=path, head_timeout_sec=head_timeout_sec)

    batch_id, items = enqueue_targets(
        targets=selection["targets"], job_store=job_store, hash_func=hash_source,
        priority=int(reclassify_settings.get("PRIORITY", 1)),
        max_queue=int(async_settings.get("MAX_QUEUE", 1000)) + max_batch,   # 재분류는 실시간 상한과 별도로 배치 크기만큼 더 허용
    )
    if simulation_id:   # [bong][2026-12-30] MD-045 : 어떤 시뮬레이션을 보고 시작했는지 배치 기록에 남김
        criteria = {**criteria, "simulation_id": simulation_id}
    get_result_store().create_reclassify_batch(batch_id=batch_id, criteria=criteria,
                                               policy_version=_g_policy_registry.version or None, items=items)
    if _g_job_worker is not None:
        _g_job_worker.wake()

    queued_count = 0
    for item in items:
        if item.get("job_id"):
            queued_count += 1
    print(f"*재분류 배치 {batch_id}: 대상 {total} · 작업 {queued_count} · 원본 없음 {total - queued_count}")
    return {"batch_id": batch_id, "total": total, "queued": queued_count, "missing": total - queued_count,
            "summary": selection["summary"]}


#######################################################################################################
# [bong][2026-12-30] MD-045 정책 · 모델 변경 영향 시뮬레이션 (본체는 src/server/simulate_api.py, 여기서는 이어 주기만)
#######################################################################################################

#------------------------------------------------------------------
# 후보 판정기 : 정책만 바꾸면 지금 판정기의 사본, 모델도 바꾸면 그 서버로 새로 만듦 (모델마다 토큰 번호가 다를 수 있어서)
# -in : policy = CsoPolicy, model_entry:dict|None = CANDIDATE_MODELS 의 한 항목
# -out: classifier (지금 판정기가 없으면 None)
#------------------------------------------------------------------
def _simulation_classifier(policy, model_entry:Optional[dict]):
    if _g_classifier is None:
        return None
    if model_entry is None:
        classifier = copy.copy(_g_classifier)
        classifier.policy = policy
        return classifier
    settings = _load_settings()
    profile = load_profile({**settings, "MODELS": {**(settings.get("MODELS") or {}), **model_entry}})
    classifier_settings = settings.get("CLASSIFIER") or {}
    return LlmClassifier(policy=policy, base_url=model_entry["LLM_BASE_URL"], model=model_entry.get("LLM_MODEL") or None,
                         bias=float(classifier_settings.get("BIAS", 10.0)), top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)),
                         profile=profile)


# 후보 모델 서버에 어댑터가 제대로 붙었는지 (운영 모델과 같은 점검 문장)  -out: (통과 여부, 설명)
def _check_simulation_model(classifier):
    checker = LlmSelfCheck(settings=_load_settings())
    if not checker.enabled:
        return True, ""
    status, message = checker.run(classifier=_selfcheck_classifier(classifier))
    return status == "ok", message


# 후보 모델 이름 (_current_models 와 같은 규칙이라야 '후보를 반영했는지' 를 견줄 수 있음)
def _simulation_model_names(classifier, model_entry:dict) -> dict:
    names = {"llm": short_model_name(classifier.model), "lora": lora_label(str(model_entry.get("LLM_ADAPTER_PATH") or ""))}
    if classifier.backend != "mlx":
        names["llm_backend"] = classifier.backend
    return {name: value for name, value in names.items() if value}


#------------------------------------------------------------------
# 저장 없이 판정 (시뮬레이션 표시를 이 작업에서만 켬)
# -out: response_dict:dict = 저장하지 않은 분류 응답
#------------------------------------------------------------------
def _judge_for_simulation(request:ClassifyRequest, request_id:str, doc_id:Optional[str], content_sha256:str, simulation:dict) -> dict:
    token = _g_simulation.set(simulation)
    try:
        return _classify_pipeline(request=request, request_id=request_id, doc_id=doc_id, content_sha256=content_sha256)[1]
    finally:
        _g_simulation.reset(token)


def _wake_job_worker():
    if _g_job_worker is not None:
        _g_job_worker.wake()


_g_simulate = SimulationService(
    settings_fn=lambda: _load_settings(), base_dir=MOAI_DECIDE_DIR, result_store_fn=lambda: get_result_store(),
    job_store_fn=lambda: _g_job_store, wake_fn=_wake_job_worker, fingerprints_fn=lambda: _g_policy_registry.fingerprints(),
    models_fn=lambda: _current_models(), policy_fn=lambda: getattr(_g_classifier, "policy", None) or _g_policy,
    classifier_fn=lambda policy, model_entry: _simulation_classifier(policy, model_entry), check_model_fn=_check_simulation_model,
    model_names_fn=_simulation_model_names, judge_fn=_judge_for_simulation)
register_simulate_routes(fastapi_app=app, service=_g_simulate)   # 아래 /reclassify/{batch_id} 보다 먼저


#----------------------------------------------------------------------
# GET /reclassify/{batch_id} — 진행률 (queued · running · done · error · missing) · 등급이 바뀐 수
#----------------------------------------------------------------------
@app.get("/reclassify/{batch_id}")
def get_reclassify(batch_id:str, items:int = 200):
    batch = get_result_store().get_reclassify_batch(batch_id=batch_id, item_limit=max(0, items))
    if batch is None:
        raise HTTPException(status_code=404, detail=f"재분류 배치 {batch_id} 가 없습니다.")
    return batch


#----------------------------------------------------------------------
# GET /statistics/changes — 기간별 등급 변경 리포트 (US3, FR-005)
# -in : 쿼리 since · until ('YYYY-MM-DD' 또는 ISO), cause (policy_change · model_change · reclassify · review · content_change · other)
#----------------------------------------------------------------------
@app.get("/statistics/changes")
def get_change_statistics(since:Optional[str] = None, until:Optional[str] = None, cause:Optional[str] = None,
                          limit:int = 100):
    report = get_result_store().get_change_report(since=since or "", until=until or "", cause=cause or "",
                                                  limit=max(0, limit))
    return {"since": since, "until": until, "cause": cause, **report}


#------------------------------------------------------------------
# [bong][2026-12-16] MD-008 : DWG 내장 미리보기로 판정했고 짧은 변이 CAD.PREVIEW_MIN_PX 미만인지 (트리아지 low_resolution_preview)
# -in : response:ClassifyResponse
# -out: is_low:bool
#------------------------------------------------------------------
def _is_low_resolution_preview(response:ClassifyResponse) -> bool:
    processing = response.result.processing if response.result is not None else None
    cad_info = (processing.cad if processing is not None else None) or {}
    if cad_info.get("dwg_source") != "embedded_preview":
        return False
    preview_px = cad_info.get("preview_px") or [0, 0]
    min_px = int((_load_settings().get("CAD") or {}).get("PREVIEW_MIN_PX", 300))
    return min(preview_px) < min_px


#------------------------------------------------------------------
# [bong][2026-12-16] MD-010 : CAD 표시 신호가 가리키는 등급 (검토 연동 review=true 키워드만) — 트리아지 marking_not_supported
# -in : response:ClassifyResponse
# -out: grade:str|None = 'C' | 'S' | None (CAD 가 아니거나 표시가 없으면 None)
#------------------------------------------------------------------
def _marking_review_grade(response:ClassifyResponse) -> Optional[str]:
    processing = response.result.processing if response.result is not None else None
    cad_info = (processing.cad if processing is not None else None) or {}
    markings = cad_info.get("markings") or {}
    review_grade = markings.get("review_grade")
    if review_grade in ("C", "S"):
        return review_grade
    return None


#------------------------------------------------------------------
# [bong][2026-12-29] MD-041 : 문서에 적힌 등급 표시가 가리키는 등급 (review=true 낱말만) — 트리아지 marking_mismatch_over | under
# -out: grade:str|None = 'C' | 'S' | 'O' | None (꺼짐 · 표시 없음)
#------------------------------------------------------------------
def _text_marking_review_grade(response:ClassifyResponse) -> Optional[str]:
    processing = response.result.processing if response.result is not None else None
    if processing is None or processing.text_markings is None:
        return None
    return processing.text_markings.get("review_grade")


#######################################################################################################
# [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류
#   흐름 : 감지(_detect_container_route) → 요청별 작업 폴더에 안전하게 풀기(ContainerExpander)
#          → 항목마다 _classify_dispatch 재귀 호출(같은 sha256 은 한 번만) → 최고 등급 승계 · noisy-OR 확률
#          → 저장 직전 트리아지에서 하위 검토 · partial · 암호를 검토로 올림 (_triage_for_save)
#   => 하위 항목은 결과 저장소에 따로 저장하지 않는다 (겉 파일 결과 하나만 저장 → 라벨도 겉 파일에만, FR-009).
#######################################################################################################

ENCRYPTED_AS_VALUES = ["needs_review", "S", "error"]   # 암호 항목 처리 정책 값
CONTAINER_LABELS = {"zip": "압축파일", "7z": "압축파일", "eml": "메일", "msg": "메일"}   # 근거 문장에 쓸 이름
AUDIO_BUDGET_SKIP = "audio_budget"   # [bong][2026-12-17] MD-017 : 음성 받아쓰기 총 길이 예산을 다 써서 미검사한 항목 (partial)


#------------------------------------------------------------------
# 요청이 컨테이너(또는 확장자만 바뀐 zip 형식 문서)인지 본다.
# -in : request:ClassifyRequest
# -out: detection:dict 또는 None (None 이면 지금 동작 그대로)
#       => {"container_type", "document_ext", "mismatch", "note", "is_url"}
#------------------------------------------------------------------
def _detect_container_route(request:ClassifyRequest) -> Optional[dict]:
    container_settings = merge_container_settings(_load_settings().get("CONTAINER"))
    if not container_settings.get("ENABLED"):
        return None

    path = request.path

    # 1) URL : 경로의 확장자가 컨테이너 확장자일 때만 (내려받은 뒤 다시 감지)
    if is_url(path):
        url_path = urllib.parse.urlparse(path).path
        url_extension = os.path.splitext(url_path)[1].lower()
        if url_extension in CONTAINER_EXTENSIONS:
            return {"container_type": CONTAINER_EXTENSIONS[url_extension], "document_ext": "", "mismatch": False,
                    "note": "", "is_url": True}
        return None

    # 2) 로컬 파일 : 확장자 + 매직 + zip 문서 표지
    if not os.path.isfile(path):
        return None
    detection = detect_container(path=path, container_settings=container_settings)
    detection["is_url"] = False
    if detection["container_type"] or detection["mismatch"]:
        return detection
    return None


#------------------------------------------------------------------
# 동기 /classify 로 온 컨테이너의 항목이 SYNC_MAX_ITEMS 보다 많으면 202 와 비동기 경로 안내를 돌려준다.
#   => ASYNC 가 꺼져 있으면 안내하지 않고 MAX_ITEMS 까지 동기로 처리한다 (spec Edge Cases).
# -in : request:ClassifyRequest
# -out: response:JSONResponse(202) 또는 None (None 이면 그대로 동기 처리)
#------------------------------------------------------------------
def _container_sync_redirect(request:ClassifyRequest):
    settings = _load_settings()
    container_settings = merge_container_settings(settings.get("CONTAINER"))
    async_enabled = bool((settings.get("ASYNC") or {}).get("ENABLED"))
    if not container_settings.get("ENABLED") or not async_enabled:
        return None
    if request.source_type == SourceType.VIDEO or is_url(request.path):
        return None   # URL 은 내려받기 전에 항목 수를 모름 → 동기 처리 (MAX_ITEMS 상한은 그대로)

    # 허용되지 않은 경로면 여기서 판단하지 않음 → 원래 흐름이 PATH_NOT_ALLOWED 오류를 냄
    path_ok, _ = validate_source_path(path=request.path, settings=settings)
    if not path_ok or not os.path.isfile(request.path):
        return None

    detection = detect_container(path=request.path, container_settings=container_settings)
    container_type = detection["container_type"]
    if not container_type:
        return None

    item_count = count_top_level_items(path=request.path, container_type=container_type)
    sync_max_items = int(container_settings.get("SYNC_MAX_ITEMS", 10))
    if item_count <= sync_max_items:
        return None

    content = {
        "status": "use_async",
        "message": f"컨테이너 항목이 {item_count}건으로 동기 처리 상한({sync_max_items}건)을 넘습니다. "
                   f"POST /classify/async 로 보내 주세요 (doc_id · callback_url 지정).",
        "container_type": container_type,
        "items": item_count,
        "sync_max_items": sync_max_items,
        "async_endpoint": "/classify/async",
        "input_path": request.path,
    }
    return JSONResponse(status_code=202, content=content)


#------------------------------------------------------------------
# 컨테이너를 분류한다. (작업 폴더 만들기 → URL 이면 내려받기 → 풀기 → 하위 분류 → 합치기 → 작업 폴더 지우기)
# -in : request:ClassifyRequest = 원본 요청
# -in : request_id:str = 요청 id
# -in : start_time:float = 요청 시작 시각
# -in : detection:dict = _detect_container_route 결과
# -out: response:ClassifyResponse
#------------------------------------------------------------------
def _classify_container(request:ClassifyRequest, request_id:str, start_time:float, detection:dict) -> ClassifyResponse:
    settings = _load_settings()
    container_settings = merge_container_settings(settings.get("CONTAINER"))

    # 1) 요청별 작업 폴더 (FR-002) — 이 폴더 밖에는 아무것도 쓰지 않음
    tmp_dir = str(container_settings.get("TMP_DIR") or "/tmp/moai_decide/container")
    os.makedirs(tmp_dir, exist_ok=True)
    work_dir = os.path.realpath(tempfile.mkdtemp(prefix=f"{request_id[:8]}_", dir=tmp_dir))
    keep_work_dir = bool(container_settings.get("KEEP_WORK_DIR"))

    try:
        # 2) URL 이면 작업 폴더 안 '_src' 하위 폴더에 내려받고 다시 감지
        source_path = request.path
        if detection.get("is_url"):
            download_dir = os.path.join(work_dir, "_src")
            max_download_bytes = int((settings.get("LIMITS") or {}).get("MAX_DOWNLOAD_MB", 500)) * 1024 * 1024
            local_path, _file_size, download_error = download_url(request.path, tmp_dir=download_dir,
                                                                  max_bytes=max_download_bytes)
            if download_error != 0:
                return _error_response(request=request, request_id=request_id, start_time=start_time,
                                       code="DL_ERROR", message=f"컨테이너 다운로드 실패 (code={download_error})")
            source_path = local_path
            url_type = detection["container_type"]
            detection = detect_container(path=source_path, container_settings=container_settings)
            if not detection["container_type"] and not detection["mismatch"]:
                detection["container_type"] = url_type   # URL 확장자를 믿고 열어 봄 (못 열면 오류)

        # 3) 확장자만 바뀐 zip 형식 문서 → 문서 확장자로 복사해 문서로 분류 (수용 시나리오 6)
        if detection["mismatch"]:
            return _classify_mismatched_document(request=request, request_id=request_id, start_time=start_time,
                                                 source_path=source_path, detection=detection, work_dir=work_dir)

        # 4) 풀기 (바깥 컨테이너를 못 열면 오류 응답)
        container_type = detection["container_type"]
        expander = ContainerExpander(container_settings=container_settings, work_dir=work_dir)
        try:
            expander.expand(path=source_path, container_type=container_type)
        except Exception as e:
            print(f"[error]_classify_container=>{e}")
            return _error_response(request=request, request_id=request_id, start_time=start_time,
                                   code="EXTRACTION_ERROR", message=f"컨테이너({container_type})를 열 수 없습니다: {e}")

        # 5) 하위 항목 분류 (같은 내용은 한 번만)
        children, child_stats = _classify_container_children(request=request, request_id=request_id,
                                                             expander=expander, work_dir=work_dir)

        # 6) 합치기 → 응답
        return _build_container_response(request=request, request_id=request_id, start_time=start_time,
                                         container_type=container_type, expander=expander,
                                         children=children, child_stats=child_stats,
                                         container_settings=container_settings)
    finally:
        # 7) 작업 폴더 지우기 (FR-007, KEEP_WORK_DIR 예외)
        if keep_work_dir:
            print(f"*컨테이너 작업 폴더 남김(KEEP_WORK_DIR): {work_dir}")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)


#------------------------------------------------------------------
# 확장자와 내용이 다른 zip 형식 문서(.zip 인 docx 등)를 문서로 분류한다. (수용 시나리오 6)
#   => 문서 파서는 확장자로 형식을 고르므로 작업 폴더에 올바른 확장자로 복사해서 분류한다 (원본은 그대로).
# -in : request · request_id · start_time = 원본 요청 정보
# -in : source_path:str = 실제 파일 (로컬 원본 또는 내려받은 파일)
# -in : detection:dict = {"document_ext":'.docx', "note":'확장자와 내용 형식 불일치…'}
# -in : work_dir:str = 요청별 작업 폴더
# -out: response:ClassifyResponse (input_path · source_type 은 원본 요청 값)
#------------------------------------------------------------------
def _classify_mismatched_document(request:ClassifyRequest, request_id:str, start_time:float,
                                  source_path:str, detection:dict, work_dir:str) -> ClassifyResponse:
    fixed_path = os.path.join(work_dir, "mismatch" + detection["document_ext"])
    shutil.copyfile(source_path, fixed_path)

    document_request = ClassifyRequest(source_type=SourceType.DOCUMENT, path=fixed_path, options=request.options)
    response = _classify_dispatch(request=document_request, request_id=request_id, start_time=start_time,
                                  allow_container=False)

    # 응답은 원본 요청 기준으로 되돌림
    response.input_path = request.path
    response.source_type = request.source_type
    if response.result is not None:
        detail = response.result.rationale.detail or ""
        response.result.rationale.detail = (detail + " | " + detection["note"]).strip(" |")
    elif response.error is not None:
        response.error.detail = (response.error.detail + " | " + detection["note"]).strip(" |")
    return response


#------------------------------------------------------------------
# 하위 항목 결과 dict 의 기본 모양을 만든다. (ContainerChild)
# -in : entry:dict = ContainerExpander 항목
# -out: child:dict
#------------------------------------------------------------------
def _new_container_child(entry:dict) -> dict:
    return {
        "name": entry["name"],
        "path_in_container": entry["path_in_container"],
        "depth": entry["depth"],
        "kind": entry["kind"],
        "source_type": entry["source_type"],
        "sha256": entry["sha256"] or None,
        "size": entry["size"],
        "status": "",
        "code": None, "label": None, "confidence": None, "probs": None,
        "policy_item": None, "estimated_item": None, "primary_reason": None, "keywords": None,
        "review_status": None, "review_reason": None, "provisional_grade": None,
        "dedup_of": None,
        "skipped": entry["skipped"],
        "error": entry["error"],
        "note": entry["note"] or None,
    }


#------------------------------------------------------------------
# 하위 항목을 하나씩 분류한다. (FR-004 재귀 호출, FR-005c 같은 sha256 은 한 번만)
# -in : request:ClassifyRequest = 원본 요청 (옵션을 물려줌, 택소노미 · 업무 정보는 빼고)
# -in : request_id:str = 원본 요청 id (하위 id = '{request_id}#{번호}')
# -in : expander:ContainerExpander = 풀어 둔 항목들
# -in : work_dir:str = 작업 폴더 (하위 경로가 이 안인지 확인)
# -out: children:list = 하위 결과 목록 (항목 순서 그대로)
# -out: child_stats:dict = {"classified_count", "dedup_count", "error_count", "skipped_count",
#                            "extracted_text_length", "pages_processed", "frames_analyzed", "review_children"}
#------------------------------------------------------------------
def _classify_container_children(request:ClassifyRequest, request_id:str, expander:ContainerExpander, work_dir:str):
    children:list = []
    child_stats:dict = {"classified_count": 0, "dedup_count": 0, "error_count": 0, "skipped_count": 0,
                        "extracted_text_length": 0, "pages_processed": 0, "frames_analyzed": 0,
                        "review_children": [],
                        "audio_budget_skipped": 0, "audio_transcribed": False, "audio_sec_used": 0.0}   # [bong][2026-12-17] MD-017

    #==============================================================
    # [bong][2026-12-17] MD-017 : 요청 하나의 음성 받아쓰기 총 길이 예산 (CONTAINER.MAX_AUDIO_SEC_TOTAL, 0 이하면 제한 없음)
    #   => zip 안에 1시간 녹음이 10개면 동기 요청 하나가 수십 분을 붙잡는다. 예산을 다 쓰면 그 뒤 음성 항목은 미검사(partial).
    #==============================================================
    container_settings = merge_container_settings(_load_settings().get("CONTAINER"))
    audio_budget_sec = float(container_settings.get("MAX_AUDIO_SEC_TOTAL", 0) or 0)
    audio_item_max_sec = int(_audio_settings().get("MAX_AUDIO_SEC", 7200))

    # 하위 트리아지 설정 : 표본 점검은 끔 (우연히 뽑힌 하위 항목 때문에 컨테이너를 검토로 보내지 않게)
    triage_settings = merge_triage_settings(_load_settings().get("TRIAGE"))
    child_triage_settings = dict(triage_settings)
    child_triage_settings["SAMPLE_RATE"] = 0.0
    child_triage_settings["SAMPLE_RATES"] = {}
    is_triage_on = bool(triage_settings.get("ENABLED"))

    # 하위 요청 옵션 : 택소노미 · 업무 정보는 겉 파일에만 적용 (하위마다 판정하면 느리고 겉 결과와 안 맞음)
    child_options = request.options.model_copy(update={
        "taxonomy": None, "rule_candidates": [], "business_code": None, "dc_id": None, "folder_path": None,
    })

    results_by_sha:dict = {}   # sha256 → 처음 분류한 하위 결과 (중복 재사용)

    for index, entry in enumerate(expander.entries):
        child = _new_container_child(entry=entry)

        #-------------------------------------------------------------------
        # 1) 분류하지 않는 항목 : 다시 푼 중첩 컨테이너 · 건너뜀 · 암호 · 풀기 오류
        #-------------------------------------------------------------------
        if entry["kind"] == "container" and not entry["skipped"]:
            child["status"] = "error" if entry["error"] else "expanded"
            if entry["error"]:
                child_stats["error_count"] += 1
            children.append(child)
            continue
        if entry["skipped"]:
            child["status"] = "encrypted" if entry["encrypted"] else "skipped"
            if not entry["encrypted"]:
                child_stats["skipped_count"] += 1
            children.append(child)
            continue
        if entry["error"]:
            child["status"] = "error"
            child_stats["error_count"] += 1
            children.append(child)
            continue

        #-------------------------------------------------------------------
        # 2) 같은 내용을 이미 분류했으면 결과 재사용 (메일 회신 체인의 반복 첨부 · zip 안 중복 파일)
        #-------------------------------------------------------------------
        first_child = results_by_sha.get(entry["sha256"])
        if first_child is not None:
            reused_keys = ["status", "code", "label", "confidence", "probs", "policy_item", "estimated_item",
                           "primary_reason", "keywords", "review_status", "review_reason", "provisional_grade", "error"]
            for key in reused_keys:
                child[key] = first_child[key]
            if "doc_type" in first_child:   # [bong][2026-12-21] MD-023 : 같은 내용이면 문서유형도 재사용
                child["doc_type"] = first_child["doc_type"]
            if "text_markings" in first_child:   # [bong][2026-12-29] MD-041
                child["text_markings"] = first_child["text_markings"]
            if "secrets" in first_child:   # [bong][2026-12-29] MD-044
                child["secrets"], child["secrets_note"] = first_child["secrets"], first_child["secrets_note"]
            if "document" in first_child:   # [bong][2026-12-22] MD-026 : 구간 요약도 재사용
                child["document"] = first_child["document"]
            if "fingerprint" in first_child:   # [bong][2026-12-22] MD-027 : 같은 내용이면 원본 지문 일치도 재사용
                child["fingerprint"] = first_child["fingerprint"]
            if "public_match" in first_child:   # [bong][2026-12-24] MD-034
                child["public_match"] = first_child["public_match"]
            child["dedup_of"] = first_child["path_in_container"]
            child_stats["dedup_count"] += 1
            children.append(child)
            continue

        #-------------------------------------------------------------------
        # 3) 분류 : 작업 폴더 안 경로인지 확인한 뒤 _classify_dispatch 재귀 호출 (컨테이너 감지는 끔)
        #-------------------------------------------------------------------
        assert is_path_inside_dir(path=entry["local_path"], base_dir=work_dir), f'child path escapes work_dir: {entry["local_path"]}'
        child_request_id = f"{request_id}#{index + 1}"
        this_child_options = child_options
        #-------------------------------------------------------------------
        # [bong][2026-12-17] MD-017 : 음성 항목은 남은 예산만큼만 받아씀, 예산을 다 썼으면 미검사
        #-------------------------------------------------------------------
        is_audio_entry = entry["source_type"] == "audio"
        has_audio_budget = audio_budget_sec > 0
        if is_audio_entry and has_audio_budget:
            remaining_sec = audio_budget_sec - child_stats["audio_sec_used"]
            if remaining_sec < 1:
                child["status"] = "skipped"
                child["skipped"] = AUDIO_BUDGET_SKIP
                child["note"] = f"요청 하나의 음성 받아쓰기 총 길이 상한({int(audio_budget_sec)}초)을 다 써서 미검사"
                child_stats["audio_budget_skipped"] += 1
                child_stats["skipped_count"] += 1
                children.append(child)
                continue
            item_max_sec = int(min(remaining_sec, audio_item_max_sec))
            this_child_options = child_options.model_copy(update={"max_audio_sec": item_max_sec})
        child_request = ClassifyRequest(source_type=entry["source_type"], path=entry["local_path"], options=this_child_options)
        try:
            child_response = _classify_dispatch(request=child_request, request_id=child_request_id,
                                                start_time=time.time(), allow_container=False)
        except Exception as e:
            print(f"[error]_classify_container_children=>{entry['path_in_container']}:{e}")
            traceback.print_exc()
            child_response = _error_response(request=child_request, request_id=child_request_id, start_time=time.time(),
                                             code="INTERNAL_ERROR", message=f"하위 항목 분류 중 예상하지 못한 오류: {e}")
        child_stats["classified_count"] += 1

        if child_response.status == Status.SUCCESS and child_response.result is not None:
            _fill_child_from_response(child=child, child_response=child_response)
            child_stats["extracted_text_length"] += child_response.result.processing.extracted_text_length
            child_stats["pages_processed"] += child_response.result.processing.pages_processed
            child_stats["frames_analyzed"] += child_response.result.processing.frames_analyzed
            # [bong][2026-12-17] MD-017 : 받아쓴 길이만큼 예산 차감 (소리만 든 영상 항목도 음성으로 판정됐으면 포함)
            child_audio_info = child_response.result.processing.audio or {}
            if child_audio_info:
                child_stats["audio_sec_used"] += float(child_audio_info.get("transcribed_sec", 0.0) or 0.0)
                if child_response.result.processing.audio_transcribed:
                    child_stats["audio_transcribed"] = True

            # 하위 트리아지 (MD-003 규칙 그대로, 표본만 끔) → needs_review 면 컨테이너도 검토 (수용 시나리오 9)
            child_audio_flags = _audio_review_flags(child_response)   # [bong][2026-12-17] MD-017 음성 잘림 · 말소리 없음
            if is_triage_on:
                child_review = decide_review_status(code=child["code"], probs=child["probs"], request_id=child_request_id,
                                                    triage_settings=child_triage_settings,
                                                    low_resolution=_is_low_resolution_preview(child_response),
                                                    marking_grade=_marking_review_grade(child_response),
                                                    audio_truncated=child_audio_flags["truncated"],   # [bong][2026-12-17] MD-017
                                                    no_speech=child_audio_flags["no_speech"],         # [bong][2026-12-17] MD-017
                                                    doc_chunks_truncated=text_chunk_judge.is_document_truncated(child_response.result),   # [bong][2026-12-22] MD-026
                                                    text_marking_grade=_text_marking_review_grade(child_response),   # [bong][2026-12-29] MD-041
                                                    secret_grade=highest_grade(child_response.result.secrets))      # [bong][2026-12-29] MD-044
                child["review_status"] = child_review["review_status"]
                child["review_reason"] = child_review["review_reason"]
                child["provisional_grade"] = child_review["provisional_grade"]
        else:
            child["status"] = "error"
            error_info = child_response.error
            if error_info is not None:
                child["error"] = f"{error_info.code}: {error_info.message}"
            child_stats["error_count"] += 1

        if entry["sha256"]:
            results_by_sha[entry["sha256"]] = child
        children.append(child)

    # 검토가 필요한 하위 항목 목록 (중복 재사용 항목은 원본 하나만)
    for child in children:
        if child.get("review_status") == REVIEW_NEEDS_REVIEW and not child.get("dedup_of"):
            child_stats["review_children"].append({"path_in_container": child["path_in_container"],
                                                   "review_reason": child["review_reason"],
                                                   "provisional_grade": child["provisional_grade"]})
    return children, child_stats


#------------------------------------------------------------------
# 성공한 하위 응답의 판정 값을 하위 결과 dict 에 옮긴다.
#------------------------------------------------------------------
def _fill_child_from_response(child:dict, child_response:ClassifyResponse):
    result = child_response.result
    child["status"] = "success"
    child["code"] = result.code
    child["label"] = result.label
    child["confidence"] = result.confidence
    child["probs"] = dict(result.probs)
    child["policy_item"] = result.rationale.policy_item
    child["estimated_item"] = result.rationale.estimated_item or None
    child["primary_reason"] = result.rationale.primary_reason
    child["keywords"] = list(result.rationale.keywords or [])
    # [bong][2026-12-21] MD-023 : 하위 항목마다 문서유형 (꺼져 있으면 칸을 만들지 않음 — 예전 children 모양 그대로)
    if result.doc_type is not None:
        child["doc_type"] = result.doc_type
    # [bong][2026-12-29] MD-041 : 하위 문서에 적힌 등급 표시 (없으면 칸 없음)
    if result.processing is not None and result.processing.text_markings is not None:
        child["text_markings"] = result.processing.text_markings
    # [bong][2026-12-29] MD-044 : 하위 문서의 비밀값 유형 · 건수 (꺼져 있으면 칸 없음). 등급 상향은 겉 결과에서 한 번
    if result.secrets is not None:
        child["secrets"], child["secrets_note"] = result.secrets, result.secrets_note
    # [bong][2026-12-22] MD-026 : 하위 문서의 구간 판정 요약 (꺼져 있으면 칸 없음, 구간 목록 · 발췌는 뺌)
    if result.document is not None:
        child["document"] = text_chunk_judge.child_document_info(result.document)
    # [bong][2026-12-22] MD-027 : 하위 문서가 원본 지문과 일치했으면 (없으면 칸을 만들지 않음). 등급 상향은 겉 결과에서 한 번
    if result.fingerprint is not None:
        child["fingerprint"] = result.fingerprint
    # [bong][2026-12-24] MD-034 : 하위 문서가 공표 원문과 겹쳤으면 참고로 (없으면 칸 없음)
    #   => 하위 항목의 검토 사유 · 겉 결과에는 올리지 않음 : 다른 항목이 민감할 수 있고,
    #      하위의 '확신 낮음' 사유를 public_match 가 가리면 겉 결과가 검토에서 빠질 수 있음
    _g_fingerprint.judge_public(result=result)
    if result.public_match is not None:
        child["public_match"] = result.public_match


#------------------------------------------------------------------
# 하위 결과를 합쳐 컨테이너 응답을 만든다. (FR-005 최고 등급 · FR-005a noisy-OR · FR-006 children · partial)
# -in : request · request_id · start_time = 원본 요청 정보
# -in : container_type:str = 'zip' | '7z' | 'eml' | 'msg'
# -in : expander:ContainerExpander = 풀기 결과 (partial · 건너뜀 · 암호 · 경고)
# -in : children:list · child_stats:dict = _classify_container_children 결과
# -in : container_settings:dict = CONTAINER 설정
# -out: response:ClassifyResponse
#------------------------------------------------------------------
def _build_container_response(request:ClassifyRequest, request_id:str, start_time:float, container_type:str,
                              expander:ContainerExpander, children:list, child_stats:dict,
                              container_settings:dict) -> ClassifyResponse:
    container_label = CONTAINER_LABELS.get(container_type, "컨테이너")
    encrypted_count = expander.encrypted_count

    # 1) 암호 정책 (기본 needs_review — 못 본 내용을 O 로 확정하지 않음)
    encrypted_as = str(container_settings.get("ENCRYPTED_AS", "needs_review"))
    if encrypted_as not in ENCRYPTED_AS_VALUES:
        print(f"[warn]_build_container_response=>ENCRYPTED_AS 값이 잘못됨: {encrypted_as} → needs_review")
        encrypted_as = "needs_review"
    if encrypted_count > 0 and encrypted_as == "error":
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code="ENCRYPTED", message=f"{container_label}에 암호화로 검사할 수 없는 항목이 {encrypted_count}건 있습니다.",
                               detail="CONTAINER.ENCRYPTED_AS=error")

    # 2) 합칠 확률 목록 (같은 내용은 한 번만)
    probs_list:list = []
    for child in children:
        if child["status"] == "success" and not child["dedup_of"]:
            probs_list.append(child["probs"])
    treat_encrypted_as_s = encrypted_count > 0 and encrypted_as == "S"
    if treat_encrypted_as_s:
        probs_list.append({"critical": 0.0, "secure": 1.0, "open": 0.0})   # 암호 항목 = 확실한 S 로 간주

    # 3) 볼 수 있는 항목이 하나도 없고 못 본 내용도 없으면 오류 (빈 압축 · 모두 지원 안 하는 형식)
    # [bong][2026-12-17] MD-017 : 음성 예산으로 미검사한 항목도 '못 본 내용' (partial)
    audio_budget_skipped = int(child_stats.get("audio_budget_skipped", 0))
    is_partial = expander.partial or audio_budget_skipped > 0
    has_unseen = is_partial or encrypted_count > 0
    if not probs_list and not has_unseen:
        error_texts:list = []
        for child in children:
            if child["error"]:
                error_texts.append(f"{child['path_in_container']}: {child['error']}")
        return _error_response(request=request, request_id=request_id, start_time=start_time,
                               code="EXTRACTION_ERROR",
                               message=f"{container_label}에서 분류할 수 있는 항목이 없습니다 (항목 {len(children)}건).",
                               detail=" | ".join(error_texts[:5]))

    # 4) 겉 확률 (noisy-OR) · 겉 등급 (최고 등급)
    min_p = float(container_settings.get("COMBINE_MIN_P", 0.0) or 0.0)
    combined = combine_noisy_or(probs_list=probs_list, min_p=min_p)
    if probs_list:
        probs = combined_to_probs(combined)
    else:
        probs = {"critical": 0.0, "secure": 0.0, "open": 1.0}   # 본 항목이 없음 (모두 암호 · 상한) → 검토로 감

    deciding_child = pick_deciding_child(children)
    code = "O"
    confidence = 0.0
    policy_item = "O"
    keywords:list = []
    estimated_item = ""
    if deciding_child is not None:
        code = deciding_child["code"]
        confidence = float(deciding_child["confidence"])
        policy_item = deciding_child["policy_item"] or "O"
        estimated_item = deciding_child["estimated_item"] or ""

    # 4-1) 암호 항목을 S 로 간주하는 정책이면 겉 등급의 바닥은 S
    raised_by_encrypted = treat_encrypted_as_s and GRADE_RANK[code] < GRADE_RANK["S"]
    if raised_by_encrypted:
        code = "S"
        confidence = 1.0
        policy_item = "5~8"
        estimated_item = ""

    # 5) 근거
    if raised_by_encrypted:
        primary_reason = f"암호 항목 {encrypted_count}건을 정책(ENCRYPTED_AS=S)에 따라 S 로 간주 — {container_label} 최고 등급"
    elif deciding_child is not None:
        primary_reason = build_inherit_reason(deciding_child=deciding_child, container_label=container_label)
    else:
        primary_reason = (f"{container_label}에서 검사한 항목이 없음 (암호 {encrypted_count}건 · 상한 · 안전 검사로 미검사) "
                          f"— 사람 검토 필요")
    if deciding_child is not None:
        keywords = list(deciding_child.get("keywords") or [])   # 결정 항목의 핵심 키워드

    skipped_total = 0
    for skipped_count in expander.skipped_counts.values():
        skipped_total += skipped_count
    skipped_reasons = dict(expander.skipped_counts)
    if audio_budget_skipped > 0:   # [bong][2026-12-17] MD-017
        skipped_total += audio_budget_skipped
        skipped_reasons[AUDIO_BUDGET_SKIP] = audio_budget_skipped
    notes:list = []
    for child in children:
        if child["note"]:
            notes.append(f"{child['path_in_container']}: {child['note']}")

    container_info = {
        "container_type": container_type,
        "deciding_child": deciding_child["path_in_container"] if deciding_child is not None else None,
        "items_listed": len(children),                                   # children 에 올린 항목 수
        "classified_count": child_stats["classified_count"],            # 실제로 분류기를 부른 수 (중복 제외, SC-005)
        "dedup_count": child_stats["dedup_count"],
        "skipped_count": skipped_total,                                  # 목록에 안 올린 상한 뒤 항목까지 포함
        "skipped_reasons": skipped_reasons,                              # [bong][2026-12-17] MD-017 : audio_budget 포함
        "encrypted_count": encrypted_count,
        "encrypted_as": encrypted_as,
        "encrypted_review": encrypted_count > 0 and encrypted_as == "needs_review",   # → container_encrypted
        "error_count": child_stats["error_count"],
        "partial": is_partial,                                           # [bong][2026-12-17] MD-017 : 음성 예산 미검사 포함
        "warnings": list(expander.warnings),
        "notes": notes,
        "review_children": child_stats["review_children"],
        "max_depth_seen": expander.max_depth_seen,
        "total_bytes": expander.total_bytes,
    }
    detail = build_container_detail(container_info=container_info, children=children, combined=combined)

    rationale = Rationale(primary_reason=primary_reason, detail=detail, policy_item=policy_item,
                          keywords=keywords, estimated_item=estimated_item)
    processing = ProcessingInfo(
        extracted_text_length=child_stats["extracted_text_length"],
        pages_processed=child_stats["pages_processed"],
        frames_analyzed=child_stats["frames_analyzed"],
        audio_transcribed=bool(child_stats.get("audio_transcribed")),   # [bong][2026-12-17] MD-017 : 음성 항목을 받아썼으면 true
        embedding_matched_docs=0,
    )

    container_response = ClassifyResponse(
        request_id=request_id,
        source_type=request.source_type,
        input_path=request.path,
        status=Status.SUCCESS,
        result=ClassifyResult(
            label=CODE_TO_LABEL[code],
            code=code,
            confidence=confidence,
            probs=probs,
            rationale=rationale,
            processing=processing,
            children=children,
            partial=is_partial,   # [bong][2026-12-17] MD-017 : 음성 예산 미검사 포함
            probs_combined=combined,
            container=container_info,
        ),
        error=None,
        elapsed_ms=int((time.time() - start_time) * 1000),
    )
    # [bong][2026-12-29] MD-044 : 하위 문서들의 비밀값을 유형별로 합침 (같은 내용의 파일은 한 번만). 상향은 _apply_secret_grade 가
    scanned_children = [child for child in children if child.get("secrets") is not None and not child["dedup_of"]]
    if scanned_children:
        notes_found = [child["secrets_note"] for child in scanned_children if child["secrets_note"]]
        container_response.result.secrets = merge_summaries([child["secrets"] for child in scanned_children])
        container_response.result.secrets_note = NOTE_ERROR if NOTE_ERROR in notes_found else (notes_found[0] if notes_found else None)
    return container_response


#######################################################################################################
# [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회 (RAG · AI 활용 등급 게이트 1단계)
#   => 인덱서 · 외부 AI 프록시가 색인 · 전송 직전에 문서 ID 묶음으로 지금 등급을 묻는다 (읽기 전용, 모델 호출 없음).
#   => 규칙은 src/server/grades.py, 계약은 specs/MD-007-grades-lookup-api/MD-007_등급조회_연동계약.md
#######################################################################################################

#------------------------------------------------------------------
# 등급 조회 설정을 돌려준다. 꺼져 있으면 503.
# -out: grades_settings:dict = merge_grades_settings() 결과
#------------------------------------------------------------------
def _require_grades_api() -> dict:
    grades_settings = merge_grades_settings(_load_settings())
    if not grades_settings.get("ENABLED", True):
        raise HTTPException(status_code=503,
                            detail="등급 조회가 꺼져 있습니다. settings.yaml 의 GRADES_API.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요.")
    return grades_settings


#------------------------------------------------------------------
# 문서 ID 목록으로 등급 조회 응답을 만든다. (GET · POST 가 같이 씀)
# -in : raw_ids:list = ['DOC-1', 'DOC-2', ...] (정리 전)
# -out: response:GradesResponse = 요청 순서대로 문서마다 GradeEntry (중복은 한 번)
#------------------------------------------------------------------
def _lookup_grades(raw_ids:list) -> GradesResponse:
    # 1) 설정 · 입력 검사 (꺼짐 503, 비었거나 너무 많거나 너무 긴 ID 400)
    grades_settings = _require_grades_api()
    max_ids = int(grades_settings["MAX_IDS"])
    max_id_length = int(grades_settings["MAX_ID_LENGTH"])
    doc_ids, error_message = normalize_doc_ids(raw_ids=raw_ids, max_ids=max_ids, max_id_length=max_id_length)
    if error_message:
        raise HTTPException(status_code=400, detail=error_message)

    # 2) 문서마다 최신 결과 (쿼리 1회)
    result_store = get_result_store()
    latest_rows = result_store.get_latest_by_doc_ids(doc_ids=doc_ids)

    # 3) 최신 결과가 실패인 문서만 직전 성공 결과를 한 번 더 찾음 (참고용 last_success_grade)
    failed_doc_ids:list = []
    for doc_id in doc_ids:
        row = latest_rows.get(doc_id)
        if row is not None and row.get("status") != "success":
            failed_doc_ids.append(doc_id)
    last_success_rows:dict = {}
    if len(failed_doc_ids) > 0:
        last_success_rows = result_store.get_latest_by_doc_ids(doc_ids=failed_doc_ids, success_only=True)

    # 4) 요청 순서대로 항목 만들기
    items:list = []
    for doc_id in doc_ids:
        entry = build_grade_entry(doc_id=doc_id, row=latest_rows.get(doc_id),
                                  last_success_row=last_success_rows.get(doc_id), grades_settings=grades_settings)
        items.append(GradeEntry(**entry))

    return GradesResponse(count=len(items), max_ids=max_ids, items=items)


#------------------------------------------------------------------
# GET /grades?doc_ids=DOC-1,DOC-2 — 문서 ID 묶음의 지금 등급 · 외부 AI 전송 허용 여부
# -in : doc_ids:str = 쉼표로 나눈 문서 ID 'DOC-1,DOC-2,DOC-3'
# -out: GradesResponse = {"count": 3, "max_ids": 500, "items": [GradeEntry, ...]}
#       => 400 : ID 없음 · 상한 초과 · 너무 긴 ID / 401 : API 키 / 503 : GRADES_API.ENABLED=false
#------------------------------------------------------------------
@app.get("/grades", response_model=GradesResponse)
def get_grades(doc_ids:str = ""):
    raw_ids = doc_ids.split(",")   # 'A,B,,C' → ['A', 'B', '', 'C'] (빈 값은 normalize_doc_ids 가 버림)
    return _lookup_grades(raw_ids=raw_ids)


#------------------------------------------------------------------
# POST /grades/lookup — GET /grades 와 같은 조회를 본문으로 (ID 가 많아 URL 이 길어질 때)
# -in : request:GradesLookupRequest = {"doc_ids": ["DOC-1", "DOC-2"]}
# -out: GradesResponse (GET /grades 와 같음)
#------------------------------------------------------------------
@app.post("/grades/lookup", response_model=GradesResponse)
def lookup_grades(request:GradesLookupRequest):
    return _lookup_grades(raw_ids=request.doc_ids)


#######################################################################################################
# [bong][2026-12-17] MD-014 짧은 텍스트 실시간 등급 판정 (생성형 AI 게이트 · DLP 가 외부로 보내기 직전에 부름)
#   => 파일 없이 텍스트를 받아 문서 경로와 같은 LLM 판정(classify_with_rationale, 첫 토큰 logits)으로 C/S/O 를 돌려준다.
#   => 1초 목표를 위해 세부 호수 추정(VLM 8085) · 택소노미는 하지 않는다 (FR-011, plan R3).
#   => 같은 텍스트는 해시 키 캐시로 바로, 몰리면 대기 제한 뒤 BUSY(503) (US3).
#   => 원문은 캐시 · 로그 · DB 어디에도 남기지 않는다 (해시 · 길이만, FR-007).
#   => 규격 : specs/MD-014-text-classify-api, 도우미 : src/server/text_api.py
#######################################################################################################

# 텍스트 판정 상태 (처음 쓸 때 또는 서버 시작 때 _text_api_state 가 만듦)
_g_text_cache:Optional[TextResultCache] = None
_g_text_gate:Optional[TextGate] = None
_g_text_metrics:Optional[TextApiMetrics] = None
_g_text_state_lock = threading.Lock()

# 오류 코드 → HTTP 상태 코드 (plan 'API 계약')
TEXT_ERROR_HTTP_STATUS = {
    "TEXT_EMPTY": 400,          # 빈 글 · 공백만 · 최소 길이 미만
    "TEXT_INVALID": 400,        # NUL 문자
    "AGENT_INVALID": 400,       # [bong][2026-12-23] MD-029 agent 칸 이름 · 방향 값이 틀림
    "TEXT_TOO_LONG": 413,       # 허용 길이 초과
    "TEXT_API_DISABLED": 404,   # TEXT_API.ENABLED=false
    "BUSY": 503,                # 동시 한도 대기 시간 초과 (Retry-After 헤더)
    "MODEL_ERROR": 503,         # 분류기 없음 · LLM 점검 실패 · LLM 오류
    "MODEL_TIMEOUT": 504,       # LLM 제한 시간 초과
    "INTERNAL_ERROR": 500,      # 예상하지 못한 오류
}


#------------------------------------------------------------------
# 텍스트 판정 캐시 · 동시 한도 · 지표를 돌려준다. 없으면 설정값으로 만든다.
# -in : text_settings:dict = merge_text_api_settings() 결과
# -out: (cache:TextResultCache, gate:TextGate, metrics:TextApiMetrics)
#------------------------------------------------------------------
def _text_api_state(text_settings:dict):
    global _g_text_cache, _g_text_gate, _g_text_metrics
    with _g_text_state_lock:
        if _g_text_cache is None:
            _g_text_cache = TextResultCache(max_entries=int(text_settings["CACHE_SIZE"]),
                                            ttl_sec=float(text_settings["CACHE_TTL_SEC"]))
        if _g_text_gate is None:
            _g_text_gate = TextGate(max_concurrency=int(text_settings["MAX_CONCURRENCY"]))
        if _g_text_metrics is None:
            _g_text_metrics = TextApiMetrics(window=int(text_settings["METRICS_WINDOW"]))
        return _g_text_cache, _g_text_gate, _g_text_metrics


#------------------------------------------------------------------
# 텍스트 판정 상태를 비운다. (서버 시작 · 시험에서 설정을 바꾼 뒤 — 다음 요청 때 새 설정으로 다시 만듦)
#------------------------------------------------------------------
def _reset_text_api_state():
    global _g_text_cache, _g_text_gate, _g_text_metrics
    with _g_text_state_lock:
        _g_text_cache = None
        _g_text_gate = None
        _g_text_metrics = None


#------------------------------------------------------------------
# 텍스트 판정 오류 응답을 만든다. (HTTP 상태 코드는 TEXT_ERROR_HTTP_STATUS)
# -in : request_id:str, start_time:float = 요청 시작 시각
# -in : code:str = 'TEXT_EMPTY' 등, message:str = 설명 (원문을 넣지 말 것)
# -option : detail:str = 상세 (default="")
# -option : policy_version:str = 정책 묶음 지문 (default=None)
# -out: (response:TextClassifyResponse, http_status:int)
#------------------------------------------------------------------
def _text_error(request_id:str, start_time:float, code:str, message:str, detail:str="",
                policy_version:Optional[str]=None):
    elapsed_ms = int((time.time() - start_time) * 1000)
    response = TextClassifyResponse(
        request_id=request_id,
        status=Status.ERROR,
        result=None,
        error=ErrorInfo(code=code, message=message, detail=detail),
        cached=False,
        policy_version=policy_version,
        elapsed_ms=elapsed_ms,
    )
    http_status = TEXT_ERROR_HTTP_STATUS.get(code, 500)
    return response, http_status


#------------------------------------------------------------------
# 텍스트 판정용 트리아지 신호를 계산한다. (검토 목록에는 올리지 않음, FR-012)
# => 표본 점검(SAMPLE_RATE)은 끈다. 사람이 볼 검토 목록이 없으므로 무작위 '검토 필요'는 게이트 동작만 흔든다.
# -in : code:str = 'O', probs:dict = {critical, secure, open}, request_id:str
# -in : text_settings:dict = TEXT_API 설정 (APPLY_TRIAGE_HINT)
# -out: (review_status:str|None, review_reason:str|None) — 꺼져 있거나 실패하면 (None, None)
#------------------------------------------------------------------
def _text_triage_hint(code:str, probs:dict, request_id:str, text_settings:dict, final_code:Optional[str] = None,
                      secret_grade:Optional[str] = None):   # [bong][2026-12-29] MD-044 : final_code · secret_grade
    if not text_settings.get("APPLY_TRIAGE_HINT", True):
        return None, None
    try:
        triage_settings = merge_triage_settings(_load_settings().get("TRIAGE"))
        if not triage_settings.get("ENABLED"):
            return None, None

        hint_settings = dict(triage_settings)
        hint_settings["SAMPLE_RATE"] = 0.0     # 표본 점검 끔 (위 설명)
        hint_settings["SAMPLE_RATES"] = {}
        decided = decide_review_status(code=code, probs=probs, request_id=request_id, triage_settings=hint_settings,
                                       final_code=final_code, secret_grade=secret_grade)
        return decided.get("review_status"), decided.get("review_reason")
    except Exception as e:
        print(f"[error]_text_triage_hint=>{type(e).__name__}")   # 원문이 섞일 수 없지만 예외 문구도 남기지 않음
        return None, None


#------------------------------------------------------------------
# 캐시에 넣을 판정 값 (원문 · span 없음) 을 만든다.
# -in : classify_result:dict = classify_with_rationale 결과, review:tuple = (review_status, review_reason), model_ms:int
# -out: cache_value:dict = {label, code, confidence, probs, primary_reason, detail, policy_item, keywords, review_status, review_reason, model_ms}
#------------------------------------------------------------------
def _text_cache_value(classify_result:dict, review:tuple, model_ms:int) -> dict:
    rationale_data = classify_result.get("rationale") or {}
    return {
        "label": classify_result["grade"],
        "code": classify_result["code"],
        "confidence": classify_result["confidence"],
        "probs": dict(classify_result["probs"]),
        "primary_reason": rationale_data.get("primary_reason", ""),
        "detail": rationale_data.get("detail", ""),           # 잘림 문구는 요청마다 붙임 (원문 길이에 따라 다름)
        "policy_item": rationale_data.get("policy_item", "O"),
        "keywords": list(rationale_data.get("keywords") or []),   # 사전 단어 목록뿐 (원문 아님)
        "review_status": review[0],
        "review_reason": review[1],
        "model_ms": int(model_ms),
    }


#------------------------------------------------------------------
# 캐시 값 + 이번 요청 원문으로 응답 결과를 조립한다. (span 은 원문으로 매번 계산)
# -in : cache_value:dict = _text_cache_value() 결과
# -in : original_text:str = 요청 원문, normalized_text:str = 정규화 글
# -in : judge_max_chars:int = 1500, want_spans:bool = span 을 돌려줄지
# -out: result:TextClassifyResult
#------------------------------------------------------------------
# [bong][2026-12-29] MD-044 : secret_scan(_scan_secrets 결과) 이 있으면 secrets · final_grade · grade_source 칸을 채움
def _build_text_result(cache_value:dict, original_text:str, normalized_text:str, judge_max_chars:int,
                       want_spans:bool, secret_scan:Optional[dict] = None) -> TextClassifyResult:
    secret_fields:dict = {}
    if secret_scan is not None:
        final_code = _text_final_grade(code=cache_value["code"], secret_scan=secret_scan)
        secret_fields = {"secrets": secret_scan["summary"], "secrets_note": secret_scan["note"], "final_grade": final_code,
                         "grade_source": SOURCE_SECRET if final_code != cache_value["code"] else "content"}
    # 1) 잘림 여부 · 판정 글자 수
    is_truncated = len(normalized_text) > judge_max_chars
    judged_chars = len(normalized_text)
    if is_truncated:
        judged_chars = judge_max_chars

    detail = cache_value.get("detail", "")
    if secret_scan is not None and secret_scan["summary"]:   # [bong][2026-12-29] MD-044
        detail = f"{detail} | {describe(secret_scan['summary'])}".lstrip(" |")
    if is_truncated:
        detail = detail + f" | 텍스트가 길어 앞 {judged_chars}자만 보고 판정함"   # 문서 경로의 표시와 같은 취지 (US1 시나리오 4)

    # 2) 키워드 위치 : 원문 기준. 잘렸으면 원문에서 판정 범위 끝을 구해 in_judged_part 표시 (US2 시나리오 3)
    spans:list = []
    if want_spans:
        judged_len = -1   # 음수 = 전체가 판정 범위
        if is_truncated:
            judged_len = judged_end_in_original(original_text=original_text, judged_chars=judged_chars)
        # [bong][2026-12-24] MD-028 : 정책 프로파일의 근거 낱말 (없으면 None = 공공용 목록)
        keyword_list = None
        profile_policy = active_profile(getattr(_g_classifier, "policy", None))
        if profile_policy is not None:
            keyword_list = profile_policy.keywords
        for span in find_keyword_spans(text=original_text, judged_len=judged_len, keyword_list=keyword_list):
            spans.append(KeywordSpan(**span))

    return TextClassifyResult(
        label=cache_value["label"],
        code=cache_value["code"],
        confidence=cache_value["confidence"],
        probs=cache_value["probs"],
        primary_reason=cache_value.get("primary_reason", ""),
        detail=detail,
        policy_item=cache_value.get("policy_item", "O"),
        keywords=cache_value.get("keywords", []),
        spans=spans,
        truncated=is_truncated,
        judged_chars=judged_chars,
        text_length=len(original_text),
        review_status=cache_value.get("review_status"),
        review_reason=cache_value.get("review_reason"),
        display=_display_of(cache_value["code"]),   # [bong][2026-12-24] MD-028
        **secret_fields,
    )


#------------------------------------------------------------------
# [bong][2026-12-29] MD-044 : 짧은 글의 최종 등급 = 내용 판정과 비밀값 등급 중 높은 쪽 (APPLY_GRADE 가 꺼져 있으면 내용 판정)
#------------------------------------------------------------------
def _text_final_grade(code:str, secret_scan:Optional[dict]) -> str:
    secret_grade = highest_grade(secret_scan["summary"]) if secret_scan is not None else None
    if secret_grade is None or not merge_secret_settings(_load_settings())["APPLY_GRADE"]:
        return code
    return secret_grade if GRADE_RANK[secret_grade] > GRADE_RANK[code] else code


#------------------------------------------------------------------
# 텍스트 판정 결과를 저장한다. (TEXT_API.SAVE_RESULTS=true 일 때만, 원문 · 발췌 없이 — FR-013)
# => input_path = 'text:sha256:<정규화 글 해시>', source_type = 'text'. 검토 목록에는 올리지 않음(review 컬럼 NULL)
# -in : response:TextClassifyResponse = 성공 응답, normalized_text:str = 해시용
#------------------------------------------------------------------
def _save_text_result(response:TextClassifyResponse, normalized_text:str):
    try:
        result = response.result
        response_dict = {
            "request_id": response.request_id,
            "source_type": SOURCE_TYPE_TEXT,
            # [bong][2026-12-29] MD-044 : 비밀값이 든 글은 해시도 남기지 않음 (짧은 비밀번호는 해시로 되찾을 수 있음)
            "input_path": f"text:secret:{response.request_id}" if result.secrets else "text:sha256:" + text_sha256(normalized_text),
            "status": "success",
            "result": {
                "label": result.label,
                "code": result.code,
                "confidence": result.confidence,
                "probs": result.probs,
                "rationale": {"primary_reason": result.primary_reason, "detail": result.detail,
                              "policy_item": result.policy_item, "keywords": result.keywords},
                "processing": {"extracted_text_length": result.judged_chars,
                               "policy_version": response.policy_version, "models": _current_models(),
                               **({"secrets": result.secrets} if result.secrets else {})},   # [bong][2026-12-29] MD-044
                "final_grade": result.final_grade or result.code,
                **({"grade_source": result.grade_source} if result.grade_source else {}),
            },
            "error": None,
            "elapsed_ms": response.elapsed_ms,
            "timestamp": response.timestamp,
        }
        get_result_store().save_result(response_dict, policy_version=response.policy_version,
                                       engine_version=_engine_version())
    except Exception as e:
        print(f"[error]_save_text_result=>{type(e).__name__}: 저장 실패 (request_id={response.request_id})")


#------------------------------------------------------------------
# 텍스트를 판정한다. (plan '처리 순서')
#   1) 켜짐 · 입력 검사 → 정규화   2) 캐시 조회   3) 분류기 · LLM 점검   4) 동시 한도
#   5) LLM 판정 (TIMEOUT_SEC)      6) span · 트리아지 신호   7) 캐시 · (선택) 저장
# -in : request:TextClassifyRequest = {"text": "...", "context": "paste", "include_spans": true}
# -in : request_id:str, start_time:float
# -out: (response:TextClassifyResponse, http_status:int, headers:dict, normalized_text:str)
#------------------------------------------------------------------
def _classify_text(request:TextClassifyRequest, request_id:str, start_time:float):
    settings = _load_settings()
    text_settings = merge_text_api_settings(settings)
    original_text = request.text or ""
    policy_version = _g_policy_registry.version or None

    # 1) 켜짐 · 입력 검사 (모델 호출 없음)
    if not text_settings.get("ENABLED", True):
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="TEXT_API_DISABLED",
                                            message="텍스트 판정 API 가 꺼져 있습니다 (settings.yaml TEXT_API.ENABLED).")
        return response, http_status, {}, ""

    input_ok, input_code, input_message = validate_text_input(text=original_text, settings=settings)
    if not input_ok:
        detail = ""
        if input_code == "TEXT_TOO_LONG":
            detail = f"max_input_chars={text_settings['MAX_INPUT_CHARS']}"   # 허용 길이를 기계가 읽을 수 있게 (US1 시나리오 3)
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code=input_code,
                                            message=input_message, detail=detail, policy_version=policy_version)
        return response, http_status, {}, ""

    normalized_text = normalize_text(original_text)
    judge_max_chars = int(text_settings["JUDGE_MAX_CHARS"])
    want_spans = bool(request.include_spans) and bool(text_settings.get("INCLUDE_SPANS", True))
    cache, gate, metrics = _text_api_state(text_settings=text_settings)

    # 2) 캐시 조회 (키 = 정규화 글 ‖ 정책 지문 ‖ 모델 ‖ LoRA ‖ 판정 상한)
    model_name = ""
    if _g_classifier is not None:
        model_name = str(getattr(_g_classifier, "model", "") or "")
    key = cache_key(normalized_text=normalized_text, policy_version=policy_version or "", model=model_name,
                    lora=_g_lora_label, judge_max_chars=judge_max_chars)
    # [bong][2026-12-29] MD-044 : 비밀값은 요청마다 원문에서 다시 훑음 (위치가 원문 기준이고, 캐시에는 값을 넣지 않으려고)
    secret_scan = _scan_secrets(text=original_text) if merge_secret_settings(settings)["TEXT_API"] else None
    cached_value = cache.get(key)
    if cached_value is not None:
        result = _build_text_result(cache_value=cached_value, original_text=original_text, normalized_text=normalized_text,
                                    judge_max_chars=judge_max_chars, want_spans=want_spans, secret_scan=secret_scan)
        response = TextClassifyResponse(request_id=request_id, status=Status.SUCCESS, result=result, cached=True,
                                        policy_version=policy_version, model_ms=0,
                                        elapsed_ms=int((time.time() - start_time) * 1000))
        return response, 200, {}, normalized_text

    # 3) 분류기 · LLM 점검 (문서 경로와 같은 규칙, FR-010)
    if _g_classifier is None:
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="MODEL_ERROR",
                                            message="LLM 분류기가 초기화되지 않았습니다. 서버 로그를 확인하세요.",
                                            policy_version=policy_version)
        return response, http_status, {}, normalized_text
    llm_allowed, llm_check_message = _check_llm_ready()
    if not llm_allowed:
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="MODEL_ERROR",
                                            message="LLM 분류 서버 점검 실패로 분류하지 않았습니다.",
                                            detail=llm_check_message, policy_version=policy_version)
        return response, http_status, {}, normalized_text

    # 4) 동시 한도 : QUEUE_WAIT_MS 안에 자리를 못 얻으면 BUSY + Retry-After (FR-008)
    if not gate.acquire(wait_ms=int(text_settings["QUEUE_WAIT_MS"])):
        retry_after = str(int(text_settings["RETRY_AFTER_SEC"]))
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="BUSY",
                                            message=f"판정 요청이 몰려 있습니다. {retry_after}초 뒤 다시 보내세요.",
                                            detail=f"max_concurrency={gate.max_concurrency}", policy_version=policy_version)
        return response, http_status, {"Retry-After": retry_after}, normalized_text

    # 5) LLM 판정 (앞 judge_max_chars 글자만, 이 경로 전용 제한 시간 — FR-004 · FR-009)
    try:
        model_start = time.time()
        classify_result, classify_error = _g_classifier.classify_with_rationale(
            normalized_text, timeout=float(text_settings["TIMEOUT_SEC"]), max_chars=judge_max_chars)
        model_ms = int((time.time() - model_start) * 1000)
    finally:
        gate.release()

    if classify_error == ERROR_TIMEOUT:
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="MODEL_TIMEOUT",
                                            message=f"LLM 판정이 제한 시간({text_settings['TIMEOUT_SEC']}초)을 넘겼습니다.",
                                            policy_version=policy_version)
        return response, http_status, {}, normalized_text
    if classify_error != 0:
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="MODEL_ERROR",
                                            message=f"LLM 분류 실패 (code={classify_error})", policy_version=policy_version,
                                            detail=_classifier_error_detail(classify_error=classify_error))   # [bong][2026-12-18] MD-019
        return response, http_status, {}, normalized_text

    # 6) 트리아지 신호 · 캐시 저장 (span 은 캐시하지 않음)
    review = _text_triage_hint(code=classify_result["code"], probs=classify_result["probs"], request_id=request_id,
                               text_settings=text_settings,
                               final_code=_text_final_grade(code=classify_result["code"], secret_scan=secret_scan),   # [bong][2026-12-29] MD-044
                               secret_grade=highest_grade(secret_scan["summary"]) if secret_scan is not None else None)
    cache_value = _text_cache_value(classify_result=classify_result, review=review, model_ms=model_ms)
    if secret_scan is not None:   # [bong][2026-12-29] MD-044 : 근거에 섞인 값을 가린 뒤 캐시에 넣음
        for name in ("primary_reason", "detail", "keywords"):
            cache_value[name] = mask_values(cache_value[name], secret_scan["findings"])
    cache.put(key, cache_value)

    # 7) 응답 조립
    result = _build_text_result(cache_value=cache_value, original_text=original_text, normalized_text=normalized_text,
                                judge_max_chars=judge_max_chars, want_spans=want_spans, secret_scan=secret_scan)
    response = TextClassifyResponse(request_id=request_id, status=Status.SUCCESS, result=result, cached=False,
                                    policy_version=policy_version, model_ms=model_ms,
                                    elapsed_ms=int((time.time() - start_time) * 1000))

    # 8) (선택) 저장 — 원문 없음
    if text_settings.get("SAVE_RESULTS"):
        _save_text_result(response=response, normalized_text=normalized_text)
    return response, 200, {}, normalized_text


#==============================================================
# [bong][2026-12-23] MD-029 에이전트 등급 가드 : 상태 · 기록
#==============================================================
_g_agent_guard = None                      # (guard_settings:dict, store:AgentGuardStore|None) — 처음 쓸 때 만듦
_g_agent_guard_lock = threading.Lock()


#------------------------------------------------------------------
# 가드 설정과 기록 저장소를 돌려준다. 없으면 만든다.
# -out: (guard_settings:dict, store:AgentGuardStore|None) — 꺼져 있으면 store 는 None (DB 를 열지 않음)
#------------------------------------------------------------------
def _agent_guard_state():
    global _g_agent_guard
    with _g_agent_guard_lock:
        if _g_agent_guard is None:
            guard_settings = merge_agent_guard_settings(_load_settings())
            store = None
            if guard_settings["ENABLED"]:
                store = AgentGuardStore(db_path=get_result_store().db_path, keep_days=guard_settings["KEEP_DAYS"])
            _g_agent_guard = (guard_settings, store)
        return _g_agent_guard


#------------------------------------------------------------------
# 가드 상태를 비운다. (서버 시작 · 시험에서 설정을 바꾼 뒤)
#------------------------------------------------------------------
def _reset_agent_guard_state():
    global _g_agent_guard
    with _g_agent_guard_lock:
        _g_agent_guard = None


#------------------------------------------------------------------
# 판정 응답에 가드 판단을 붙이고 기록 한 줄을 남긴다. (원문 없음, 기록이 실패해도 응답은 그대로)
# -in : request:TextClassifyRequest = agent 칸이 있는 요청
# -in : response:TextClassifyResponse = 판정 응답 (성공 · 오류 모두), guard 칸을 채움
# -in : error_code:str = 'BUSY' ("" 이면 성공), text_sha12:str = 정규화 글 해시 앞 12자
#------------------------------------------------------------------
def _apply_agent_guard(request:TextClassifyRequest, response:TextClassifyResponse, error_code:str, text_sha12:str):
    guard_settings, store = _agent_guard_state()

    # 1) 가드 판단
    code = None
    confidence = None
    if response.result is not None:
        code = response.result.final_grade or response.result.code   # [bong][2026-12-29] MD-044 : 비밀값으로 올라간 등급으로 판단
        confidence = response.result.confidence
    guard = decide_guard(code=code, status=status_for_error(error_code), guard_settings=guard_settings)
    response.guard = GuardDecision(**guard)

    # 2) 기록
    event = dict(guard)                                    # mode · would_block · decision · status
    event["agent"] = request.agent.name or "unknown"
    event["tool_name"] = request.agent.tool_name or "unknown"
    event["direction"] = request.agent.direction or "other"
    event["code"] = code
    event["confidence"] = confidence
    event["error_code"] = error_code
    event["text_sha12"] = text_sha12
    event["text_len"] = len(request.text or "")
    event["cached"] = response.cached
    event["policy_version"] = response.policy_version
    event["request_id"] = response.request_id
    event["client_ref"] = safe_client_ref(request.client_ref)
    event["elapsed_ms"] = response.elapsed_ms
    if response.result is not None and response.result.secrets:   # [bong][2026-12-29] MD-044 : 유형 · 건수만
        event["secrets"] = json.dumps([{"type": item["type"], "count": item["count"]} for item in response.result.secrets])
    store.save_event(event)


#------------------------------------------------------------------
# POST /classify/text — 텍스트 실시간 C/S/O 판정
# [bong][2026-12-23] MD-029 : agent 칸이 있으면 guard 칸 + 원문 없는 기록. 칸이 없는 기존 호출은 응답이 그대로
# -in : request:TextClassifyRequest = {"text": "이 파일은 영업비밀이며 고객 계좌 목록을 담고 있습니다", "context": "paste"}
# -out: JSON TextClassifyResponse
#       => 200 성공 / 400 TEXT_EMPTY · TEXT_INVALID / 413 TEXT_TOO_LONG / 404 꺼짐 / 401 API 키
#          503 BUSY(Retry-After) · MODEL_ERROR / 504 MODEL_TIMEOUT
#       => 예) {"status":"success","cached":false,"result":{"code":"S","probs":{...},"keywords":["영업비밀","계좌"],
#               "spans":[{"keyword":"영업비밀","start":7,"end":11,"in_judged_part":true}, ...]}, "elapsed_ms":431}
#------------------------------------------------------------------
@app.post("/classify/text", response_model=TextClassifyResponse)
def classify_text(request:TextClassifyRequest):
    request_id = str(uuid4())
    start_time = time.time()
    normalized_text = ""

    # [bong][2026-12-23] MD-029 : agent 칸 검사 (가드가 꺼져 있으면 칸을 무시). 틀리면 판정 · 기록하지 않고 400
    use_agent_guard = request.agent is not None and _agent_guard_state()[0]["ENABLED"]
    if use_agent_guard:
        agent_ok, agent_code, agent_message = validate_agent_context(agent=request.agent.model_dump())
        if not agent_ok:
            response, http_status = _text_error(request_id=request_id, start_time=start_time, code=agent_code,
                                                message=agent_message)
            return JSONResponse(status_code=http_status, content=response.model_dump(mode="json", exclude={"guard"}))

    try:
        response, http_status, headers, normalized_text = _classify_text(request=request, request_id=request_id,
                                                                         start_time=start_time)
    except Exception as e:
        # 예상하지 못한 오류 : 예외 문구에 원문이 섞일 수 있어 종류만 남김 (FR-007)
        print(f"[error]classify_text=>{type(e).__name__} (request_id={request_id})")
        response, http_status = _text_error(request_id=request_id, start_time=start_time, code="INTERNAL_ERROR",
                                            message="텍스트 판정 중 서버 오류가 났습니다. 서버 로그를 확인하세요.")
        headers = {}

    # 지표 기록 (꺼짐 응답은 상태가 없을 수 있으므로 지표가 있을 때만)
    error_code = ""
    if response.error is not None:
        error_code = response.error.code
    if _g_text_metrics is not None and error_code != "TEXT_API_DISABLED":
        _g_text_metrics.record(elapsed_ms=response.elapsed_ms, cached=response.cached, error_code=error_code)

    # 로그 : 원문 대신 길이 · 해시 앞 12자 · 등급 · 지연만 (T014)
    hash_prefix = "-"
    if normalized_text:
        hash_prefix = text_sha256(normalized_text)[:12]
    if response.result is not None and response.result.secrets:   # [bong][2026-12-29] MD-044 : 비밀값이 든 글은 해시도 남기지 않음
        hash_prefix = "-"
    grade_text = error_code
    if response.result is not None:
        grade_text = response.result.code
    client_ref_text = request.client_ref or "-"
    if use_agent_guard:
        client_ref_text = safe_client_ref(request.client_ref) or "-"   # [bong][2026-12-23] MD-029 : 원문이 섞인 추적 ID 는 남기지 않음
    print(f"*[text] request_id={request_id} client_ref={client_ref_text} context={request.context.value} "
          f"len={len(request.text or '')} hash={hash_prefix} result={grade_text} cached={response.cached} "
          f"model_ms={response.model_ms} elapsed_ms={response.elapsed_ms}")

    # [bong][2026-12-23] MD-029 : 가드 판단 · 기록. agent 칸 없는 호출은 응답에서 guard 키를 빼서 예전 형식 그대로 (SC-005)
    if use_agent_guard:
        _apply_agent_guard(request=request, response=response, error_code=error_code, text_sha12=hash_prefix)
        content = response.model_dump(mode="json")
    else:
        content = response.model_dump(mode="json", exclude={"guard"})
    return JSONResponse(status_code=http_status, content=content, headers=headers)


#------------------------------------------------------------------
# [bong][2026-12-23] MD-029 : 가드 조회 공통 — 저장소와 기간을 돌려준다.
# -in : since · until:str = '2026-12-23' 또는 ISO 시각 (빈 값이면 제한 없음)
# -out: (guard_settings, store, since_time, until_time)
#       => 503 : AGENT_GUARD.ENABLED=false / 400 : 날짜 형식이 틀림
#------------------------------------------------------------------
def _agent_guard_query(since:Optional[str], until:Optional[str]):
    guard_settings, store = _agent_guard_state()
    if store is None:
        raise HTTPException(status_code=503, detail="에이전트 가드가 꺼져 있습니다 (settings.yaml AGENT_GUARD.ENABLED).")
    try:
        since_time = parse_period_time(text=since, is_until=False)
        until_time = parse_period_time(text=until, is_until=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="since · until 은 '2026-12-23' 또는 ISO 8601 시각이어야 합니다.")
    return guard_settings, store, since_time, until_time


#------------------------------------------------------------------
# GET /agent-guard/events — 가드 기록 (최근 순, 원문 없음)
# -option : since · until · agent · tool_name · code(C|S|O) · would_block = 거르기
# -option : limit:int = 최대 건수 (default=AGENT_GUARD.EVENTS_LIMIT, 이보다 크게는 안 됨)
# -out: AgentGuardEventsResponse = {"count": 2, "items": [...]}
#------------------------------------------------------------------
@app.get("/agent-guard/events", response_model=AgentGuardEventsResponse)
def list_agent_guard_events(since:Optional[str] = None, until:Optional[str] = None, agent:Optional[str] = None,
                            tool_name:Optional[str] = None, code:Optional[str] = None,
                            would_block:Optional[bool] = None, limit:Optional[int] = None):
    guard_settings, store, since_time, until_time = _agent_guard_query(since=since, until=until)
    max_limit = int(guard_settings["EVENTS_LIMIT"])
    if limit is None:
        limit = max_limit
    limit = max(1, min(limit, max_limit))   # 1 ~ EVENTS_LIMIT

    events = store.list_events(limit=limit, since=since_time, until=until_time, agent=agent, tool_name=tool_name,
                               code=code, would_block=would_block)
    for event in events:   # [bong][2026-12-29] MD-044 : JSON 글 → 목록
        event["secrets"] = json.loads(event["secrets"]) if event.get("secrets") else None
    items = [AgentGuardEvent(**event) for event in events]   # DB 행 → 응답 모양
    return AgentGuardEventsResponse(count=len(items), items=items)


#------------------------------------------------------------------
# GET /agent-guard/stats — 가드 기록 집계
# -option : since · until = 기간 ('2026-12-23' 이면 그날 하루)
# -out: AgentGuardStatsResponse = {total, by_agent_tool, by_code, would_block, busy, errors_by_code}
#------------------------------------------------------------------
@app.get("/agent-guard/stats", response_model=AgentGuardStatsResponse)
def get_agent_guard_stats(since:Optional[str] = None, until:Optional[str] = None):
    _, store, since_time, until_time = _agent_guard_query(since=since, until=until)
    return AgentGuardStatsResponse(**store.get_stats(since=since_time, until=until_time))


#------------------------------------------------------------------
# GET /classify/text/stats — 텍스트 판정 경로 지표 (FR-014)
# -out: TextApiStats = {requests, cache_hits, cache_hit_rate, busy_rejects, errors_by_code, p50_ms, p95_ms, ...}
#       => 404 : TEXT_API.ENABLED=false
#------------------------------------------------------------------
@app.get("/classify/text/stats", response_model=TextApiStats)
def classify_text_stats():
    text_settings = merge_text_api_settings(_load_settings())
    if not text_settings.get("ENABLED", True):
        raise HTTPException(status_code=404, detail="텍스트 판정 API 가 꺼져 있습니다 (settings.yaml TEXT_API.ENABLED).")

    cache, gate, metrics = _text_api_state(text_settings=text_settings)
    stats = metrics.snapshot()
    stats["cache_entries"] = cache.size()
    stats["max_concurrency"] = gate.max_concurrency
    stats["in_flight"] = gate.in_flight()
    return TextApiStats(**stats)


#######################################################################################################
# [bong][2026-12-17] MD-015 정보시스템 단위 등급 집계 (N2SF 보안성검토 근거, US2)
#   => 분류 요청 options.system_id · repository 로 붙인 태그별로 '문서 단위 최신 결과'의 현재 등급을 센다.
#   => 시스템 등급 후보 = 가장 높은 현재 등급 (N2SF : 시스템 등급 = 처리 정보 중 최고 등급). 확정은 보안 담당자.
#   => API 키는 다른 엔드포인트와 같은 전역 검사(_verify_api_key) 아래 (FR-010)
#   => [bong][2026-12-17] US3 : format=html · csv 제출용 리포트 (근거 표본 · 하향 이력 · 정책 · 모델 · 취급 등급)
#   => 규격 : specs/MD-015-n2sf-system-report, 집계 규칙 : src/server/report_n2sf.py
#######################################################################################################
REPORT_FORMAT_JSON = "json"
REPORT_FORMAT_HTML = "html"   # [bong][2026-12-17] US3 단일 파일 HTML
REPORT_FORMAT_CSV = "csv"     # [bong][2026-12-17] US3 문서 행 CSV (UTF-8 BOM)
REPORT_FORMATS = [REPORT_FORMAT_JSON, REPORT_FORMAT_HTML, REPORT_FORMAT_CSV]
REPORT_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}"   # 기간 인자는 'YYYY-MM-DD' 또는 그 뒤에 시각이 붙은 ISO 형식


#------------------------------------------------------------------
# 집계 조회 인자를 검사한다. (틀리면 HTTPException)
# -in : system_id · repository · since · until · format · samples (GET /reports/n2sf 의 인자 그대로)
# -out: 없음 (422 : 태그 · 기간 · 표본 수 형식 오류, 400 : 모르는 형식 · system_id 없이 html/csv)
# [bong][2026-12-17] MD-015 US3 : html · csv 허용 (시스템 하나일 때만), samples 범위 검사 추가
#------------------------------------------------------------------
def _check_report_query(system_id:Optional[str], repository:Optional[str], since:Optional[str], until:Optional[str],
                        report_format:str, samples:Optional[int] = None):
    # 1) 출력 형식 : json · html · csv, 파일(html · csv)은 시스템 하나의 리포트만
    if report_format not in REPORT_FORMATS:
        raise HTTPException(status_code=400, detail=f"format={report_format} 은 지원하지 않습니다 (json · html · csv).")
    if report_format != REPORT_FORMAT_JSON and system_id is None:
        raise HTTPException(status_code=400, detail=f"format={report_format} 은 system_id 를 함께 줘야 합니다 (시스템별 요약 목록은 json 만).")

    # 1-1) 표본 수 : 0 ~ SAMPLE_LIMIT_MAX
    if samples is not None and (samples < 0 or samples > SAMPLE_LIMIT_MAX):
        raise HTTPException(status_code=422, detail=f"samples 는 0 ~ {SAMPLE_LIMIT_MAX} 이어야 합니다.")

    # 2) 태그 : 요청 options 와 같은 형식 (시스템 이름은 '(미지정)' 도 허용)
    if system_id is not None and not is_valid_tag_query(value=system_id, allow_unassigned=True):
        raise HTTPException(status_code=422, detail="system_id 형식이 틀렸습니다 (영문 · 숫자 · 한글 · . _ : / - 1~100자, 또는 '(미지정)').")
    if repository is not None and not is_valid_tag_query(value=repository):
        raise HTTPException(status_code=422, detail="repository 형식이 틀렸습니다 (영문 · 숫자 · 한글 · . _ : / - 1~100자).")

    # 3) 기간 : 'YYYY-MM-DD' 로 시작해야 함 (created_at 과 글자로 비교하므로 다른 형식이면 결과가 틀어짐)
    for period_name, period_value in [("since", since), ("until", until)]:
        if period_value and re.match(REPORT_DATE_PATTERN, period_value) is None:
            raise HTTPException(status_code=422, detail=f"{period_name} 는 'YYYY-MM-DD' 또는 ISO 시각이어야 합니다.")


#------------------------------------------------------------------
# GET /reports/n2sf — 정보시스템별 등급 집계 · 제출용 리포트
# -option : system_id:str = 'HR-01' 이면 그 시스템 리포트, 없으면 시스템별 요약 목록 ('(미지정)' = 태그 없는 결과)
# -option : repository:str = 'nas1' 이면 그 저장소만 (system_id 와 함께)
# -option : since · until:str = 기간 'YYYY-MM-DD' (결과는 만든 시각, 하향 이력은 이력 시각 기준. until 이 날짜만이면 그날 끝까지)
# -option : format:str = 'json' (default) | 'html' (단일 파일) | 'csv' (문서 행, UTF-8 BOM) — html · csv 는 system_id 필요
# -option : samples:int = 등급별 근거 표본 수 0~100 (default=REPORT_N2SF.SAMPLE_PER_GRADE)
# -out: N2sfSummaryResponse (system_id 없음) 또는 N2sfReportResponse (system_id 있음) 또는 HTML · CSV 파일
#       => 결과 0건인 시스템도 200 (total 0, candidate_grade null)
#       => 파일 응답 머리 : Content-Disposition (n2sf_{system_id}_{YYYYMMDD}.html|csv), X-Report-Handling-Grade (취급 등급)
#       => 400 : 모르는 형식 · system_id 없이 html/csv / 422 : 인자 형식 / 401 : API 키 / 503 : REPORT_N2SF.ENABLED=false
# [bong][2026-12-17] MD-015 US3 : 표본 · 이력 · 정책 · 모델 · 취급 등급을 JSON 에 더하고 html · csv 출력 추가
#------------------------------------------------------------------
@app.get("/reports/n2sf")
def get_n2sf_report(system_id:Optional[str] = None, repository:Optional[str] = None, since:Optional[str] = None,
                    until:Optional[str] = None, format:str = REPORT_FORMAT_JSON, samples:Optional[int] = None):
    # 1) 켜짐 확인 · 설정
    report_settings = merge_report_settings(_load_settings())
    if not report_settings.get("ENABLED", True):
        raise HTTPException(status_code=503, detail="정보시스템 등급 집계가 꺼져 있습니다 (settings.yaml REPORT_N2SF.ENABLED).")

    # 2) 인자 검사
    _check_report_query(system_id=system_id, repository=repository, since=since, until=until, report_format=format,
                        samples=samples)

    # 3) system_id 가 없으면 시스템별 요약 목록
    store = get_result_store()
    if system_id is None:
        summary = build_system_summary(store=store, report_settings=report_settings, since=since or "", until=until or "")
        return N2sfSummaryResponse(**summary)

    #==============================================================
    # 4) CSV : 문서 단위 최신 결과 전부 (표본 · 이력은 넣지 않음 — plan '문서 단위 행은 CSV 에만')
    #==============================================================
    if format == REPORT_FORMAT_CSV:
        scope = make_scope(report_settings=report_settings, system_id=system_id, repository=repository,
                           since=since or "", until=until or "")
        document_rows = store.get_document_rows(**scope)
        # [bong][2026-12-29] MD-043 : 점검이 켜져 있으면 허용 등급 · 위반 칸을 끝에 더함
        zone_rules = build_zone_rules(_load_settings()) if merge_zone_settings(_load_settings())["ENABLED"] else None
        csv_text, handling_grade = render_csv(document_rows=document_rows, zone_rules=zone_rules, system_id=system_id,
                                              mask_c=bool(report_settings.get("MASK_C_SAMPLES")))
        print(f"*[n2sf] csv system_id={system_id} rows={len(document_rows)} handling={handling_grade}")
        return Response(content=csv_text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers=_report_file_headers(system_id=system_id, extension=REPORT_FORMAT_CSV,
                                                     handling_grade=handling_grade))

    #==============================================================
    # 5) JSON · HTML : 집계 + 표본 + 이력 + 정책 · 모델 + 취급 등급
    #==============================================================
    report = build_full_report(store=store, report_settings=report_settings, system_id=system_id, repository=repository,
                               since=since or "", until=until or "", sample_limit=samples,
                               zone_builder=lambda scope, mask_c: build_report_section(store=store, settings=_load_settings(),   # [bong][2026-12-29] MD-043
                                                                                       scope=scope, mask_c=mask_c))
    print(f"*[n2sf] system_id={system_id} repository={repository or '-'} format={format} total={report['summary']['total']} "
          f"candidate={report['summary']['candidate_grade']} pending={report['summary']['pending']} "
          f"lowering={len(report['lowering'])} handling={report['handling_grade']}")
    if format == REPORT_FORMAT_HTML:
        html_text = render_html(report=report)
        return Response(content=html_text.encode("utf-8"), media_type="text/html; charset=utf-8",
                        headers=_report_file_headers(system_id=system_id, extension=REPORT_FORMAT_HTML,
                                                     handling_grade=report["handling_grade"]))
    return N2sfReportResponse(**report)


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : GET /reports/zone-violations — 저장소에 둘 수 있는 등급보다 높은 문서 목록
# -option : system_id · repository:str = 이 저장소만, limit:int = 1~1000 (default=100), offset:int
# -out: ZoneViolationReportResponse
#       => 503 : ZONE_CHECK.ENABLED=false / 422 : 태그 · 쪽 형식 / 401 : API 키
#------------------------------------------------------------------
@app.get("/reports/zone-violations", response_model=ZoneViolationReportResponse)
def get_zone_violations(system_id:Optional[str] = None, repository:Optional[str] = None, limit:int = 100, offset:int = 0):
    settings = _load_settings()
    if not merge_zone_settings(settings)["ENABLED"]:
        raise HTTPException(status_code=503, detail="망 등급 점검이 꺼져 있습니다 (settings.yaml ZONE_CHECK.ENABLED).")
    for name, value in (("system_id", system_id), ("repository", repository)):
        if value is not None and not is_valid_tag_query(value=value):
            raise HTTPException(status_code=422, detail=f"{name} 형식이 틀렸습니다 (영문 · 숫자 · 한글 · . _ : / - 1~100자).")
    if not 1 <= limit <= 1000 or offset < 0:
        raise HTTPException(status_code=422, detail="limit 은 1~1000, offset 은 0 이상이어야 합니다.")
    systems, files = collect_violations(store=get_result_store(), settings=settings, system_id=system_id, repository=repository)
    return ZoneViolationReportResponse(enabled=True, systems=systems, files=files[offset:offset + limit], total=len(files))


#------------------------------------------------------------------
# 리포트 파일 응답 머리 (내려받기 파일 이름 · 취급 등급)
# => 파일 이름에 한글이 있을 수 있어 RFC 5987 filename* (UTF-8 퍼센트 인코딩) 과 ASCII 대체 이름을 함께 줌
# -in : system_id:str = 'HR-01', extension:str = 'html' | 'csv', handling_grade:str = 'C'
# -out: headers:dict = {Content-Disposition, X-Report-Handling-Grade}
# [bong][2026-12-17] 새로 추가 (MD-015 US3)
#------------------------------------------------------------------
def _report_file_headers(system_id:str, extension:str, handling_grade:str) -> dict:
    file_name = report_file_name(system_id=system_id, extension=extension)
    # ASCII 대체 이름 : ASCII 가 아닌 글자(한글 등)는 '_' 로
    ascii_name = ""
    for character in file_name:
        if ord(character) < 128:
            ascii_name = ascii_name + character
        else:
            ascii_name = ascii_name + "_"
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{url_quote(file_name)}"
    return {"Content-Disposition": disposition, "X-Report-Handling-Grade": handling_grade}


#######################################################################################################
# [bong][2026-12-17] MD-015 US4 기존 결과에 태그 일괄 지정 (POST /reports/tags · /reports/tags/{batch_id}/undo · GET /reports/tags)
#   => 태그 도입 전 결과를 다시 분류하지 않고 시스템 리포트에 넣으려고. 등급 · 검토 상태 · 이력은 바꾸지 않는다 (FR-011)
#   => 운영 DB 안전 장치 : 미리보기 기본(dry_run=true) → 실제 적용은 미리보기 건수(expected_updates) 확인 + 실행자 필수
#      → 바꾼 행의 이전 태그를 남겨 되돌리기(undo) 가능, 다른 태그가 붙은 행은 overwrite=true 일 때만, 한 번 상한 TAG_MAX_ROWS
#######################################################################################################
TAG_NOTE_DRY_RUN = "미리보기입니다 — 아무것도 바꾸지 않았습니다. 적용하려면 dry_run=false, expected_updates={to_update} 로 다시 보내세요."
TAG_NOTE_APPLIED = "적용했습니다. 되돌리려면 POST /reports/tags/{batch_id}/undo"


#------------------------------------------------------------------
# 태그 일괄 지정 요청을 검사한다. (틀리면 HTTPException)
# -in : request:TagAssignRequest
# -out: 없음 (422 : 조건 둘 다 · 둘 다 없음 · 제어문자 · 빈 doc_id · 적용인데 expected_updates 없음)
#------------------------------------------------------------------
def _check_tag_request(request:TagAssignRequest):
    # 1) 조건은 경로 접두 · doc_id 목록 둘 중 하나만 (둘 다면 뜻이 모호 — AND 인지 OR 인지)
    has_prefix = request.path_prefix is not None
    has_doc_ids = request.doc_ids is not None
    if has_prefix == has_doc_ids:
        raise HTTPException(status_code=422, detail="path_prefix 와 doc_ids 중 하나만 주세요.")

    # 2) 경로 접두 : 제어문자 없음 (로그 · 비교를 흐리지 않게)
    if has_prefix:
        for character in request.path_prefix:
            if ord(character) < 32 or ord(character) == 127:
                raise HTTPException(status_code=422, detail="path_prefix 에 제어문자가 있습니다.")

    # 3) doc_id : 빈 값 · 너무 긴 값 없음
    if has_doc_ids:
        for doc_id in request.doc_ids:
            if not doc_id.strip() or len(doc_id) > 500:
                raise HTTPException(status_code=422, detail="doc_ids 에 빈 값이나 500자를 넘는 값이 있습니다.")

    # 4) 실제 적용이면 미리보기 건수 필수
    if not request.dry_run and request.expected_updates is None:
        raise HTTPException(status_code=422,
                            detail="dry_run=false 면 expected_updates(미리보기의 to_update)가 필요합니다. 먼저 dry_run=true 로 보내 건수를 확인하세요.")


#------------------------------------------------------------------
# POST /reports/tags — 기존 결과에 태그 일괄 지정 (미리보기 기본)
# -in : request:TagAssignRequest = {path_prefix | doc_ids, system_id, repository?, overwrite, dry_run, expected_updates}
# -option : X-Reviewer 헤더 = 실행자 (본문 actor 가 비었을 때, 실제 적용이면 필수)
# -out: TagAssignResponse
#       => 400 : 실제 적용인데 실행자 없음 / 409 : 미리보기 뒤 대상이 바뀜(expected_updates 다름) /
#          422 : 형식 · 조건 오류 · TAG_MAX_ROWS 초과 / 503 : REPORT_N2SF.ENABLED=false / 401 : API 키
#------------------------------------------------------------------
@app.post("/reports/tags", response_model=TagAssignResponse)
def assign_report_tags(request:TagAssignRequest, x_reviewer:Optional[str] = Header(default=None)):
    # 1) 켜짐 · 설정
    report_settings = merge_report_settings(_load_settings())
    if not report_settings.get("ENABLED", True):
        raise HTTPException(status_code=503, detail="정보시스템 등급 집계가 꺼져 있습니다 (settings.yaml REPORT_N2SF.ENABLED).")

    # 2) 검사 · 실행자 (미리보기는 실행자 없어도 됨)
    _check_tag_request(request=request)
    actor = (request.actor or "").strip() or (x_reviewer or "").strip()
    if not request.dry_run:
        actor = _resolve_actor(body_value=request.actor, header_value=x_reviewer, field_name="actor")

    # 3) 실행 (미리보기 · 적용 모두 저장소 한 함수 — 같은 계산이라 건수가 어긋나지 않음)
    batch_id = ""
    if not request.dry_run:
        batch_id = "tag-" + uuid4().hex
    max_rows = int(report_settings.get("TAG_MAX_ROWS") or 100000)
    result, error = get_result_store().assign_tags(
        system_id=request.system_id, repository=request.repository, path_prefix=request.path_prefix,
        doc_ids=request.doc_ids, overwrite=request.overwrite, dry_run=request.dry_run,
        expected_updates=request.expected_updates, max_rows=max_rows, actor=actor,
        exclude_source_types=report_settings.get("EXCLUDE_SOURCE_TYPES") or [], batch_id=batch_id)

    # 4) 오류 → HTTP
    if error == TAG_ERROR_EXPECTED_MISMATCH:
        raise HTTPException(status_code=409, detail=f"미리보기 뒤 대상이 바뀌었습니다 (expected_updates={request.expected_updates}, "
                                                    f"지금 to_update={result['to_update']}). 다시 미리보기 하세요.")
    if error == TAG_ERROR_TOO_MANY:
        raise HTTPException(status_code=422, detail=f"바꿀 행이 {result['to_update']}개로 한 번 상한(REPORT_N2SF.TAG_MAX_ROWS={max_rows})을 넘습니다. "
                                                    "경로 접두를 좁혀 나눠 보내세요.")
    if error:
        raise HTTPException(status_code=500, detail="태그 일괄 지정 중 DB 오류가 났습니다 (아무것도 바꾸지 않았습니다).")

    # 5) 응답 (미리보기면 다음에 보낼 값을 안내)
    note = TAG_NOTE_DRY_RUN.format(to_update=result["to_update"])
    if not request.dry_run:
        note = TAG_NOTE_APPLIED.format(batch_id=batch_id)
    print(f"*[n2sf-tags] dry_run={request.dry_run} system_id={request.system_id} repository={request.repository or '-'} "
          f"matched={result['matched']} to_update={result['to_update']} updated={result['updated']} actor={actor or '-'}")
    return TagAssignResponse(system_id=request.system_id, repository=request.repository, overwrite=request.overwrite,
                             note=note, **result)


#------------------------------------------------------------------
# POST /reports/tags/{batch_id}/undo — 태그 일괄 지정 한 번 되돌리기
# -in : batch_id:str = 'tag-…' (POST /reports/tags 응답의 batch_id)
# -option : X-Reviewer 헤더 = 되돌린 사람 (필수)
# -out: TagUndoResponse (404 : 없는 배치 / 409 : 이미 되돌림 / 400 : 실행자 없음)
#------------------------------------------------------------------
@app.post("/reports/tags/{batch_id}/undo", response_model=TagUndoResponse)
def undo_report_tags(batch_id:str, x_reviewer:Optional[str] = Header(default=None)):
    actor = _resolve_actor(body_value="", header_value=x_reviewer, field_name="actor")
    result, error = get_result_store().undo_tag_assignment(batch_id=batch_id, actor=actor)
    if error == TAG_ERROR_NOT_FOUND:
        raise HTTPException(status_code=404, detail=f"태그 일괄 지정 배치 {batch_id} 가 없습니다.")
    if error == TAG_ERROR_ALREADY_UNDONE:
        raise HTTPException(status_code=409, detail=f"배치 {batch_id} 는 이미 되돌렸습니다.")
    if error:
        raise HTTPException(status_code=500, detail="되돌리는 중 DB 오류가 났습니다 (아무것도 바꾸지 않았습니다).")
    print(f"*[n2sf-tags] undo batch={batch_id} restored={result['restored']} skipped={result['skipped_changed']} actor={actor}")
    return TagUndoResponse(**result)


#------------------------------------------------------------------
# GET /reports/tags — 태그 일괄 지정 기록 (최근 순)
# -option : limit:int = 50 (1~500)
# -out: TagAssignmentListResponse
#------------------------------------------------------------------
@app.get("/reports/tags", response_model=TagAssignmentListResponse)
def list_report_tags(limit:int = 50):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="limit 은 1 ~ 500 이어야 합니다.")
    return TagAssignmentListResponse(batches=get_result_store().list_tag_assignments(limit=limit))


#==============================================================
# [bong][2026-12-17] MD-012 기록물 등록부 공개구분 점검 라우트 (POST /audit/batch · GET /audit/{audit_id} · /report)
#   => 점검 코드는 src/server/audit_api.py · registry_audit.py 에 있고, 여기서는 판정 · 설정 · 저장소 함수만 넘긴다.
#   => 아래 감싼 함수들은 '부를 때' 이 모듈의 함수를 찾으므로, 시험에서 _load_settings 등을 바꿔 끼워도 그대로 따라간다.
#==============================================================
from src.server.audit_api import register_audit_routes   # [bong][2026-12-17] MD-012 (파일 끝 import — 아래 함수들이 모두 정의된 뒤 등록)


#------------------------------------------------------------------
# 점검용 판정 : 일반 분류와 똑같이 판정 + 저장, batch_id 에 점검 ID 를 남김 (점검 출처 표시)
#   => history_cause 는 넘기지 않음 — 등급 변경 원인은 정책 · 모델 · 본문 비교로 자동으로 매겨야 정확해서 (plan 의 'audit' 원인 대신)
# -in : request:ClassifyRequest, audit_id:str = 'audit-…'
# -out: response:ClassifyResponse
# [bong][2026-12-17] 새로 추가 (MD-012)
#------------------------------------------------------------------
def _audit_classify(request:ClassifyRequest, audit_id:str) -> ClassifyResponse:
    return _classify_and_save(request=request, batch_id=audit_id)


#------------------------------------------------------------------
# 점검용 설정 · 정책 지문 · 본문 해시 (부를 때 이 모듈 함수를 찾도록 감쌈)
# [bong][2026-12-17] 새로 추가 (MD-012)
#------------------------------------------------------------------
def _audit_settings() -> dict:
    return _load_settings()


def _audit_policy_version() -> str:
    return _g_policy_registry.version


def _audit_content_sha256(path:str) -> Optional[str]:
    return _content_sha256_of(path=path)


register_audit_routes(fastapi_app=app, settings_fn=_audit_settings, classify_fn=_audit_classify,
                      result_store_fn=get_result_store, policy_version_fn=_audit_policy_version,
                      sha256_fn=_audit_content_sha256,
                      retention_fn=lambda: _g_retention.table_for_audit())   # [bong][2026-12-21] MD-024 등록부 보존기간 점검
# [bong][2026-12-21] MD-024 GET /policy/retention (본체는 src/server/retention_service.py)
register_retention_routes(fastapi_app=app, service=_g_retention)
# [bong][2026-12-22] MD-027 /fingerprints* (본체는 src/server/fingerprint_store.py)
register_fingerprint_routes(fastapi_app=app, service=_g_fingerprint, resolve_actor=_resolve_actor)
# [bong][2026-12-22] MD-013 /clusters* (본체는 src/server/cluster.py) — 설정 · 저장소는 부를 때마다 이 모듈에서 찾음
_g_cluster = ClusterService(settings_fn=lambda: _load_settings(), result_store_fn=lambda: get_result_store(),
                            commit_fn=_commit_review)
register_cluster_routes(fastapi_app=app, service=_g_cluster, actor_fn=_resolve_actor)


# [bong][2026-12-28] MD-035 /discovery* 새 문서 범주 찾기 (본체는 src/server/category_discovery.py)
def _enabled_detector_store() -> DetectorStore:
    _require_detectors_enabled()   # 탐지기 기능이 꺼져 있으면 503
    return _detector_store()


# 분류체계의 유형 이름 + 지금까지 만든 탐지기 이름 (제안 이름이 겹치는지 보려고)
def _known_category_names(taxonomy:str) -> list:
    names:list = []
    classifier = _g_taxonomy_classifiers.get(taxonomy)
    if classifier is not None:
        for node in classifier.taxonomy.nodes.values():
            names.append(node.title)
    for detector in get_result_store().list_detectors(status=""):
        names.append(detector["name"])
    return names


_g_discovery = DiscoveryService(settings_fn=lambda: _load_settings(), result_store_fn=lambda: get_result_store(), cluster_service=_g_cluster,
                                detector_store_fn=_enabled_detector_store, extract_text_fn=lambda path: _extract_text_for_detector(path),
                                sha256_fn=lambda path: _content_sha256_of(path=path), validate_path_fn=validate_source_path,
                                known_names_fn=_known_category_names)
register_discovery_routes(fastapi_app=app, service=_g_discovery, actor_fn=_resolve_actor)


# [bong][2026-12-23] MD-031 /scans* 공유폴더 증분 스캔 (본체는 src/server/repo_scanner.py) — 워커 · 저장소는 부를 때마다 찾음
_g_repo_scan = RepoScanService(settings_fn=lambda: _load_settings(), job_store_fn=lambda: _g_job_store,
                               db_path_fn=lambda: get_result_store().db_path,
                               policy_version_fn=lambda: _g_policy_registry.version, wake_fn=_wake_job_worker)
register_scan_routes(fastapi_app=app, service=_g_repo_scan)

# [bong][2026-12-24] MD-037 /ui 최소 웹 화면 (본체는 src/server/web_ui.py) — 판정은 /classify 와 같은 _classify_and_save
_g_web_ui = WebUiService(settings_fn=lambda: _load_settings(), classify_fn=lambda request: _classify_and_save(request=request),
                         result_store_fn=lambda: get_result_store(), policy_fn=lambda: _g_policy,
                         redact_fn=lambda row: _redact_row(row=row, channel="web_ui"))   # [bong][2026-12-28] MD-038
register_web_ui_routes(fastapi_app=app, service=_g_web_ui)

# [bong][2026-12-31] MD-040 /agent/* 직원 PC 문서 에이전트 · 관리자 리포트
_g_pc_agent = PcAgentService(settings_fn=lambda: _load_settings(), result_store_fn=lambda: get_result_store(), job_store_fn=lambda: _g_job_store,
                             policy_version_fn=lambda: _g_policy_registry.version or None,
                             wake_fn=lambda: _g_job_worker.wake() if _g_job_worker is not None else None)
register_pc_agent_routes(fastapi_app=app, service=_g_pc_agent)
register_pc_agent_report_routes(fastapi_app=app, service=_g_pc_agent)
_g_web_ui.pc_agent_fn = _g_pc_agent.is_enabled

# [bong][2026-12-31] MD-050 /actions/* 등급별 보호 조치 (본체는 src/server/actions/) — 판정 저장 · 사람 확정 뒤에 불림
_g_actions = ActionService(settings_fn=lambda: _load_settings(), db_path_fn=lambda: get_result_store().db_path, base_dir=MOAI_DECIDE_DIR)
register_action_routes(fastapi_app=app, service=_g_actions, actor_fn=_resolve_actor)

# [bong][2026-12-30] MD-046 /addin/* Word 작성 시점 등급 권고 (본체는 src/server/addin_api.py) — 판정은 POST /classify/text 와 같은 함수
_g_addin = AddinService(settings_fn=lambda: _load_settings(), classify_text_fn=lambda request: classify_text(request),
                        db_path_fn=lambda: get_result_store().db_path, policy_fn=lambda: _g_policy, engine_version_fn=lambda: _engine_version(),
                        lexicon_fn=lambda: _keyword_lexicon())
register_addin_routes(fastapi_app=app, service=_g_addin)


#==============================================================
# [bong][2026-12-29] MD-047 기준 관리 화면 (본체는 src/server/criteria_admin.py)
#   => 여기서는 '지금 쓰는 기준 알려 주기' 와 '기준 바꿔 끼우기' 만 한다. 다시 읽기는 POST /policy/reload 와 같은 함수
#==============================================================
#------------------------------------------------------------------
# 지금 쓰는 기준 (꺼져 있거나 못 읽었으면 None)
# -out: info:dict = {item_estimate, policy_path, agency:{key, name, edition, count, path, sha256}|None, retention:{…}|None}
#------------------------------------------------------------------
def _criteria_info() -> dict:
    policy_path = str((_load_settings().get("POLICY") or {}).get("PATH") or "config/cso_policy.yaml")
    info:dict = {"item_estimate": _g_item_estimator is not None, "policy_path": os.path.join(MOAI_DECIDE_DIR, policy_path), "agency": None, "retention": None}
    criteria = _g_agency_criteria
    if criteria is not None:
        info["agency"] = {"key": criteria.key, "name": criteria.name, "edition": str(criteria.source_version or ""),
                          "count": sum(criteria.item_counts().values()), "path": criteria.path, "sha256": criteria.fingerprint}
    table = _g_retention.table
    if table is not None:
        with open(_g_retention.file_path, encoding="utf-8") as rule_file:
            source = (yaml.safe_load(rule_file) or {}).get("SOURCE") or {}
        source = source if isinstance(source, dict) else {}
        info["retention"] = {"key": os.path.splitext(os.path.basename(_g_retention.file_path))[0], "name": str(source.get("name") or "보존기간 규칙"),
                             "edition": str(source.get("edition") or ""), "count": sum(table.rule_counts().values()), "path": _g_retention.file_path,
                             "sha256": _g_policy_registry.fingerprints().get("retention_rules", "")}
    return info


#------------------------------------------------------------------
# 설정 절 하나를 바꾸고 기준을 다시 읽는다. (재시작 없이)
#   => 실패하면 설정 · 메모리 · 정책 지문을 모두 전으로 되돌리고 까닭을 돌려준다
# -in : kind:str = 'agency' | 'retention', section:dict = 새 설정 절
# -out: error:str = '' 이면 성공
#------------------------------------------------------------------
def _apply_criteria_section(kind:str, section:dict) -> str:
    settings = _load_settings()
    section_name = CRITERIA_SECTIONS[kind]
    previous_section = settings.get(section_name)
    had_retention_rules = _g_retention.table is not None
    settings[section_name] = section
    try:
        error = _reload_agency_criteria(settings=settings) if kind == "agency" else _g_retention.reload()
    except Exception as e:                       # 파일을 읽다 난 뜻밖의 오류도 '적용 실패' 로
        print(f"[error]_apply_criteria_section=>{type(e).__name__}: {e}")
        error = f"기준을 읽지 못했습니다 ({type(e).__name__})"
    if error:
        settings[section_name] = previous_section    # 기준 자체는 다시 읽기 함수가 이미 되돌려 둠
        if kind == "retention" and not had_retention_rules:
            _g_retention.load()                  # 전에 꺼져 있었으면 reload 가 오류 상태를 남기므로 다시 '꺼짐' 으로
        return error
    if _g_text_cache is not None:
        _g_text_cache.clear()                    # 옛 기준으로 판정한 짧은 글 결과를 다시 쓰지 않게
    return ""


# 지금과 다른 기준으로 판정된 결과 수 (저절로 다시 판정하지 않음 — 화면에서 알리기만 함)
def _outdated_result_count() -> int:
    _, selection = _select_reclassify_targets({"policy_version_not": _g_policy_registry.version})
    return selection["summary"]["total"]


_g_criteria_admin = CriteriaAdminService(settings_fn=lambda: _load_settings(), base_dir=MOAI_DECIDE_DIR, apply_fn=lambda kind, section: _apply_criteria_section(kind, section),
                                         info_fn=lambda: _criteria_info(), outdated_fn=lambda: _outdated_result_count())
register_criteria_admin_routes(fastapi_app=app, service=_g_criteria_admin, web_service=_g_web_ui)
#==============================================================
