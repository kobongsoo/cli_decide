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
#----------------------------------------------------------------------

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
)
from src.loader.doc_loader import load_document, is_url, is_youtube_url
from src.loader.image_loader import load_image, to_data_uri
from src.extractor.doc_parser import parse_document
from src.extractor.doc_parser import close_all_parsers  # [bong][2026-12-09] 서버 종료 때 파서 정리
from src.extractor.text_extractor import extract_text, has_sufficient_text
# [bong][2026-12-08] Phase 3: 동영상 추출·분류 모듈 추가
from src.extractor.video_extractor import extract_video
# [bong][2026-12-15] CAD 분류 블록 (DXF · DWG · STEP · IGES · STL)
from src.cad.cad_extractor import is_cad_path, native_cad_hint   # [bong][2026-12-15] 상용 CAD 형식 안내
from src.cad.cad_classifier import classify_cad
from src.policy.policy_loader import load_policy
# [bong][2026-12-09] 근거 조문 범위(1~4 / 5~8 / O)를 만드는 공통 함수
from src.policy.policy_loader import build_policy_reason
# [bong][2026-12-09] 등급 설명 문장 공통 함수 (L3)
from src.policy.policy_loader import build_grade_detail
# [bong][2026-12-15] 세부 호수 추정 (참고용)
from src.classifier.item_estimator import ItemEstimator, apply_item_estimate
from src.classifier.llm_classifier import LlmClassifier
from src.classifier.vlm_classifier import VlmClassifier
from src.classifier.video_classifier import VideoClassifier
# [bong][2026-12-09] 8082 에 C/S/O LoRA 어댑터가 붙었는지 점검
from src.classifier.llm_selfcheck import LlmSelfCheck
# [bong][2026-12-08] Phase 4: 결과 저장소 모듈 추가
from src.server.result_store import get_result_store
# [bong][2026-12-09] 보안 검사 (입력 경로 제한 · API 키)
from src.server.security import validate_source_path, is_api_key_valid

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 설정 파일 경로
SETTINGS_PATH = os.path.join(os.path.dirname(__file__), "../../config/settings.yaml")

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

    given_key = request.headers.get("X-API-Key", "")
    if not is_api_key_valid(given_key=given_key, settings=_load_settings()):
        raise HTTPException(status_code=401, detail="API 키가 없거나 틀립니다. 헤더 X-API-Key 를 확인하세요.")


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
    yield
    close_all_parsers()   # 열어 둔 문서 파서(DocParser) 닫기
    print("*서버 종료: 문서 파서 정리 완료")


# FastAPI 앱 생성
# [bong][2026-12-09] dependencies : 모든 엔드포인트에 API 키 검사를 붙임
# [bong][2026-12-09] lifespan : 시작 · 종료 처리 (on_event 대체)
app = FastAPI(
    title="moai_decide",
    description="문서·이미지·동영상을 C/S/O로 분류하는 API 서버",
    version="0.1.0",
    dependencies=[Depends(_verify_api_key)],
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
# [bong][2026-12-15] 세부 호수 추정기 (settings ITEM_ESTIMATE.ENABLED 일 때만 만듦)
_g_item_estimator:Optional[ItemEstimator] = None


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

    return _g_settings


#------------------------------------------------------------------
# 서버 시작 시 초기화: 설정, 정책, 분류기 로드
#----------------------------------------------------------------------
# [bong][2026-12-09] @app.on_event("startup") 제거 → 위 _lifespan() 이 호출함 (L6)
def startup_event():
    """서버 시작 시 초기화."""
    global _g_policy, _g_classifier, _g_vlm_classifier, _g_video_classifier, _g_llm_selfcheck, _g_item_estimator   # [bong][2026-12-15] 세부 호수 추정기

    print("=" * 80)
    print("moai_decide 서버 시작")
    print("=" * 80)

    # 1) 설정 로드
    settings = _load_settings()
    print(f"*설정 파일: {len(settings)}개 키")

    # 2) 분류 기준(cso_policy) 로드
    policy_path = settings.get("POLICY", {}).get("PATH", "config/cso_policy.yaml")
    # 상대 경로를 서버 루트 기준으로 변환
    if not os.path.isabs(policy_path):
        # settings.yaml이 있는 디렉터리의 상위에서 찾기
        base_dir = os.path.dirname(os.path.abspath(SETTINGS_PATH))
        policy_path = os.path.normpath(os.path.join(base_dir, "..", policy_path))

    policy, error = load_policy(policy_path)
    if error != 0:
        print(f"[error]startup=>정책 로드 실패 (code={error}): {policy_path}")
    else:
        _g_policy = policy
        print(f"*정책 로드 완료: {policy_path}")

    # 3) LLM 분류기 초기화
    llm_base_url = settings.get("MODELS", {}).get("LLM_BASE_URL", "http://localhost:8082")
    llm_model = settings.get("MODELS", {}).get("LLM_MODEL", "")  # settings.yaml에서 지정한 모델 경로
    if _g_policy:
        try:
            # [bong][2026-12-09] settings 의 CLASSIFIER.BIAS · TOP_LOGPROBS 를 실제로 전달 (M1)
            #   => 예전에는 settings.yaml 에 값을 적어도 코드 기본값(10.0 · 11)만 쓰였다.
            classifier_settings = settings.get("CLASSIFIER", {})
            _g_classifier = LlmClassifier(
                policy=_g_policy,
                base_url=llm_base_url,
                model=llm_model if llm_model else None,  # None이면 loaded_model()이 자동 선택
                bias=float(classifier_settings.get("BIAS", 10.0)),              # 라벨 토큰(A/B/C) 보정 점수
                top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)),  # 후보 토큰 수
            )
            print(f"*LLM 분류기 초기화 완료: {llm_base_url}, model={_g_classifier.model}")

            #==============================================================
            # [bong][2026-12-09] 어댑터가 실제로 붙었는지 점검 (정답이 분명한 문장 3개)
            #   => 서버가 꺼져 있으면 '미확인'으로 두고, 첫 문서 요청 때 다시 점검한다.
            #==============================================================
            _g_llm_selfcheck = LlmSelfCheck(settings=settings)
            _g_llm_selfcheck.run(classifier=_g_classifier)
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
    return _classify_and_save(request=request, batch_id=None)


#------------------------------------------------------------------
# 분류 진입점 : 입력 검사 → 유형별 분류 → (성공·실패 모두) 결과 저장
# [bong][2026-12-09] 새로 추가
#   => 예전 문제 1) 성공한 결과만 저장해서 /statistics 의 failed 가 항상 0 이었다.
#   => 예전 문제 2) 일괄 처리의 batch_id 를 한 번도 저장하지 않았다.
#   => 예전 문제 3) 분류 중 예외가 나면 HTTP 500 이 나고, 일괄 처리에서는 배치 전체가 실패했다.
#   => 이 함수는 예외를 밖으로 던지지 않고 항상 ClassifyResponse 를 돌려준다.
# -in : request:ClassifyRequest = 분류 요청
# -option : batch_id:str = 일괄 처리 id (단일 요청이면 None)
# -out: response:ClassifyResponse = 분류 결과 (오류여도 status=error 응답)
#------------------------------------------------------------------
def _classify_and_save(request:ClassifyRequest, batch_id:Optional[str]=None) -> ClassifyResponse:
    # 요청 시간 기록, request_id 생성
    start_time = time.time()
    request_id = str(uuid4())
    response:Optional[ClassifyResponse] = None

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

    # 4) 결과 저장 (성공·실패 모두, 일괄 처리면 batch_id 도 함께)
    result_store = get_result_store()
    response_dict = response.model_dump(mode="json")   # mode="json" : Enum 을 'success' 같은 문자열로 바꿔서 저장
    result_store.save_result(response_dict, batch_id=batch_id)

    return response


#------------------------------------------------------------------
# source_type 에 따라 문서 / 이미지 / 동영상 분류 함수로 보낸다.
# [bong][2026-12-09] 예전 classify() 앞부분을 떼어 낸 함수
# -in : request:ClassifyRequest = 분류 요청
# -in : request_id:str = 요청 id
# -in : start_time:float = 요청 시작 시각
# -out: response:ClassifyResponse = 분류 결과
#------------------------------------------------------------------
def _classify_dispatch(request:ClassifyRequest, request_id:str, start_time:float) -> ClassifyResponse:
    source_type = request.source_type

    #==============================================================
    # [bong][2026-12-15] CAD 파일 : source_type=cad 이거나, 문서 · 이미지로 보냈어도 확장자가 CAD 면 CAD 블록으로
    #   => 예전에는 .dwg 를 document 로 보내면 문서 파서가 읽지 못해 '글 추출 실패' 가 났다.
    #==============================================================
    is_cad_request = source_type == SourceType.CAD

    # [bong][2026-12-15] 읽지 못하는 상용 CAD 원본(SolidWorks · CATIA · Inventor …)은 무엇으로 내보낼지 알려 줌
    #   => 문서 · 이미지로 보냈어도 같은 안내 (예전에는 문서 파서로 가서 엉뚱한 '추출 실패' 가 났음)
    unsupported_cad_hint = native_cad_hint(request.path)
    is_native_cad_sent = source_type in (SourceType.CAD, SourceType.DOCUMENT, SourceType.IMAGE) and bool(unsupported_cad_hint)
    if is_native_cad_sent:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="UNSUPPORTED_FORMAT", message=unsupported_cad_hint,
        )

    is_cad_file_sent_as_other = source_type in (SourceType.DOCUMENT, SourceType.IMAGE) and is_cad_path(request.path)
    if is_cad_request or is_cad_file_sent_as_other:
        return _classify_cad(request, request_id, start_time)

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
        llm_classifier=_g_classifier,
        vlm_classifier=_g_vlm_classifier,
        llm_ready_check=_check_llm_ready,
        item_estimator=_g_item_estimator,   # [bong][2026-12-15] 세부 호수 추정 (그림이 판정 중에만 있어서 안에서 함)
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
    )

    processing = ProcessingInfo(
        extracted_text_length=outcome["extracted_text_length"],
        pages_processed=0,
        # [bong][2026-12-15] 'vlm_combined'(그림 + 글 통합 판정)도 그림을 본 것으로 셈
        frames_analyzed=1 if ("vlm" in outcome["used"] or "vlm_combined" in outcome["used"]) else 0,   # 미리보기 그림 1장을 VLM 으로 봤으면 1
        audio_transcribed=False,
        embedding_matched_docs=0,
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
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )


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
#------------------------------------------------------------------
def _extract_document_text(request:ClassifyRequest, settings:dict):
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
            is_truncated = False
            if max_chars > 0 and len(full_text) > max_chars:
                full_text = full_text[:max_chars]   # 앞에서부터 max_chars 글자만
                is_truncated = True

            doc_text = full_text
            stats = {"format": "direct_text", "char_count": len(doc_text), "truncated": is_truncated, "pages": 0}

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
    doc_text, extraction_stats, error_code, error_message = _extract_document_text(request=request, settings=settings)
    if error_code:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code=error_code, message=error_message,
        )

    # 2) LLM 분류기 확인
    if _g_classifier is None:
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
    classify_result, classify_error = _g_classifier.classify_with_rationale(doc_text)
    if classify_error != 0:
        return _error_response(
            request=request, request_id=request_id, start_time=start_time,
            code="MODEL_ERROR", message=f"LLM 분류 실패 (code={classify_error})",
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
    item_estimate = _run_item_estimate(grade=classify_result["grade"], text=doc_text, kind="문서")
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
    )

    # processing 구조체 생성
    processing = ProcessingInfo(
        extracted_text_length=extraction_stats.get("char_count", len(doc_text)),
        pages_processed=extraction_stats.get("pages", 0),
        frames_analyzed=0,
        audio_transcribed=False,
        embedding_matched_docs=0,
    )

    # 최종 응답
    return ClassifyResponse(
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
        ),
        error=None,
        elapsed_ms=elapsed_ms,
    )


#------------------------------------------------------------------
# GET /health — 서버 상태 확인
#----------------------------------------------------------------------
@app.get("/health", response_model=HealthResponse)
def health():
    """서버 상태를 확인한다."""
    return HealthResponse(
        status="ok",
        version="0.1.0",
    )


#------------------------------------------------------------------
# LLM 분류 서버를 써도 되는지 확인한다. (필요하면 다시 점검)
# [bong][2026-12-09] 새로 추가
# -out: allowed:bool = True 면 분류 진행
# -out: message:str = 점검 결과 설명 (막을 때 오류 상세로 씀)
#------------------------------------------------------------------
def _check_llm_ready():
    if _g_llm_selfcheck is None or _g_classifier is None:
        return True, ""   # 점검기가 없으면(분류기 초기화 전 등) 기존 흐름대로 — 분류기 없음 오류는 따로 처리
    return _g_llm_selfcheck.ensure_checked(classifier=_g_classifier)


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

    return ModelsResponse(models=model_list)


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

    # 2) VLM 분석 + LLM 분류
    try:
        classification_result = _g_vlm_classifier.classify_image(image_b64, mime_type)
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
    )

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
      2) VLM(Qwen4.0)으로 각 장면 + 모자이크 설명 받기
      3) 3단계 LLM logits 판정 (화면만 / 소리만 / 통합)
      4) 개인정보 감지 시 등급 상향 (open → secure)
      5) JSON 결과 반환
    """
    settings = _load_settings()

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

    # 2) VLM 장면 설명 + 3단계 LLM 판정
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
            item_response = _classify_and_save(request=classify_request, batch_id=batch_id)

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
            item_response = _classify_and_save(request=classify_request, batch_id=batch_id)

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
@app.get("/results")
def get_results(limit:int = 100, offset:int = 0):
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
    result_store = get_result_store()
    results = result_store.list_results(limit=limit, offset=offset)

    # [bong][2026-12-09] total 을 '이번 페이지 건수'가 아니라 'DB 전체 건수'로 고침 (M6)
    #   => 예전에는 3건 저장 후 limit=1 로 조회하면 total=1 이 나와 페이지를 나눌 수 없었다.
    total_count = result_store.count_results()

    return {
        "total": total_count,        # DB 에 저장된 전체 결과 수
        "count": len(results),       # 이번 페이지에 담긴 결과 수
        "limit": limit,
        "offset": offset,
        "results": results,
    }


#----------------------------------------------------------------------
# [bong][2026-12-08] Phase 4: GET /results/{request_id} — 특정 결과 조회
#----------------------------------------------------------------------
@app.get("/results/{request_id}")
def get_result_by_id(request_id:str):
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

    return result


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
