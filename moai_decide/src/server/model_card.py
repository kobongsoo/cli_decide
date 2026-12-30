#----------------------------------------------------------------------
# AI 모델 카드 · 데이터 처리 고지 자동 생성 (MD-025, GET /models/card)
# - 설치 : 없음 (PyYAML · FastAPI 는 서버가 이미 씀, 그 밖은 표준 라이브러리 ipaddress · urllib.parse · html)
# - 실행 : 서버(src/server/app.py)가 register_model_card_routes() 로 GET /models/card 를 붙인다.
#          curl 'localhost:9100/models/card'              → JSON
#          curl 'localhost:9100/models/card?format=html'  → 인쇄용 단일 HTML (외부 자원 없음)
#          curl 'localhost:9100/models/card?format=md'    → Markdown
# - 출처 : cli_decide/specs/MD-025-model-card (spec-v2.md · plan-v2.md · tasks.md)
#----------------------------------------------------------------------
# 카드에 모으는 재료 3가지 :
#   ① 서버 상태    : GET /models 의 역할별 모델 · 백엔드 · 점검 상태, GET /policy/version 의 모델 지문(_current_models)
#                    · 정책 묶음 지문 · 엔진 판  => 지문은 새로 계산하지 않고 같은 값을 그대로 씀 (FR-002, SC-001)
#   ② 사람이 쓰는 YAML (config/model_card.yaml) : 평가 수치 · 학습 데이터 출처 · 한계 · 고지 문구
#                    => 보고서 글에서 숫자를 자동으로 뽑지 않는다 (실측 · 모의 · 합성셋 맥락을 잃기 때문).
#                       대신 적힌 수치의 '원문 구절'이 그 보고서 파일에 정말 있는지 검사한다 (FR-005)
#   ③ settings.yaml 의 바깥으로 나가는 주소 : 이 컴퓨터(loopback) · 사설망 · 공인망으로 나눠
#                    공인 주소가 하나라도 있으면 '외부 전송 없음' 문구를 자동으로 쓰지 않고 경고한다 (FR-003)
#
# 카드 절 구성 (2026-12-21 확정 — KOSA 확인서 · 고객 보안성검토 양식을 얻기 전까지는 일반 모델 카드 절) :
#   모델 개요 · 용도 · 학습 데이터 · 평가 · 한계 · 데이터 처리 · 갱신 이력
#   => 학습 데이터 · 고지 문구는 법무 검토 전이면 "법무 검토 전" 표시가 붙는다 (YAML LEGAL_REVIEWED)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.model_card import load_card_source, build_card, render_html, render_md, scan_outbound
# source, source_warnings = load_card_source(path="config/model_card.yaml")
# card = build_card(state=state, source=source, source_warnings=source_warnings, settings=settings,
#                   root_dir="/…/moai_decide", source_path="/…/moai_decide/config/model_card.yaml")
# html_text = render_html(card=card)
# outbound = scan_outbound(settings=settings)   # [{key, host, url, scope}, …]
#----------------------------------------------------------------------

import html
import ipaddress
import json
import os
import re
import socket
import time
from datetime import datetime
from typing import Callable, Optional
from urllib.parse import urlsplit

import yaml   # pip install PyYAML

from fastapi import FastAPI, HTTPException   # pip install fastapi
from fastapi.responses import Response

from src.policy.policy_version import now_local_iso
from src.server.schemas import ModelCardResponse


#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
CARD_FORMAT_VERSION = 1                       # 카드 형식 판 (JSON 키 구성이 바뀌면 올림, FR-008)

# 설정 MODEL_CARD 절 기본값 (settings.yaml 에 절이 없어도 이 값으로 동작)
DEFAULT_MODEL_CARD_SETTINGS = {
    "ENABLED": True,                          # false 면 GET /models/card 가 503
    "FILE": "config/model_card.yaml",         # 사람이 관리하는 카드 원본 (상대 경로는 moai_decide 기준)
    "DOC_DIR": "../doc",                      # 평가 보고서 폴더 (상대 경로는 moai_decide 기준, YAML 에는 파일 이름만)
    "FORMATS": ["json", "html", "md"],        # 허용 출력 형식 (이 목록 밖이면 400)
    "SERVER_NAME": "",                        # 카드에 적을 서버 이름 (빈 값이면 컴퓨터 이름)
    "PRIVATE_HOST_SUFFIXES": [],              # 사설망으로 볼 기관 내부 도메인 꼬리 (예: [".corp.example.kr"])
}
KNOWN_FORMATS = ["json", "html", "md"]        # 코드가 만들 줄 아는 형식 (설정에 다른 값을 넣어도 이것만)

# 모델 카드 원본 파일 이름 — 판정 기준이 아니므로 정책 지문 구성 요소에 넣지 않는다
#   => app._unregistered_policy_files() 가 이 이름을 '등록 안 된 정책 파일' 경고에서 뺀다 (plan Constitution Check)
MODEL_CARD_NOT_POLICY_FILES = ["model_card.yaml"]

# 측정 종류 (YAML kind) → 카드에 그대로 보일 글 (spec US1 수용 3 : "모의 값(실측 아님)")
KIND_ACTUAL = "실측"
KIND_MOCK = "모의"
KIND_SYNTHETIC = "합성셋"
KIND_LABELS = {
    KIND_ACTUAL: "실측",
    KIND_MOCK: "모의 값(실측 아님)",
    KIND_SYNTHETIC: "합성셋 측정(실데이터 아님)",
}
KIND_UNKNOWN_LABEL = "측정 종류 확인 필요"   # 허용값이 아닌 kind 를 적었을 때 카드에 보일 글

# 평가 수치 항목의 필수 키
EVALUATION_REQUIRED_KEYS = ["name", "value", "kind", "report", "quote"]

# 법무 검토 표시
LEGAL_PENDING_MARK = "법무 검토 전"
LEGAL_DONE_MARK = "법무 검토 완료"

# 나가는 주소 구분
SCOPE_LOOPBACK = "loopback"                  # 이 컴퓨터
SCOPE_PRIVATE = "private"                    # 사설망 (기관 내부망)
SCOPE_PUBLIC = "public"                      # 공인망 (밖)
SCOPE_LABELS = {SCOPE_LOOPBACK: "이 컴퓨터", SCOPE_PRIVATE: "사설망(기관 내부)", SCOPE_PUBLIC: "공인망(외부)"}

# 주소 훑기에서 뺄 설정 — 서버가 '받는' 주소(바인드 주소)라 바깥으로 나가는 주소가 아님
INBOUND_SETTING_KEYS = ["SERVER.HOST"]
# 주소 훑기에서 뺄 절 — 모델 카드 설정 자신 (도메인 꼬리 목록 등이 주소로 잘못 잡히지 않게)
SKIPPED_SETTING_SECTIONS = ["MODEL_CARD"]
# 점(.)이 있어도 사설망으로 보는 이름 꼬리 (이름 해석 없이 글자로만 판단)
PRIVATE_NAME_SUFFIXES = [".local", ".lan", ".internal", ".intranet", ".corp", ".home.arpa", ".localdomain"]

# 고지 문구 기본값 (YAML DATA_HANDLING 에 없을 때)
DEFAULT_LOCAL_TEXT = "분류할 문서 글 · 이미지를 이 서버 밖으로 보내지 않음"
DEFAULT_PRIVATE_TEXT = "분류할 문서 글 · 이미지를 기관 내부망 서버로만 보냄"
DEFAULT_NO_TRAINING_TEXT = "고객 데이터를 모델 학습에 쓰지 않음"
PUBLIC_BLOCKED_TEXT = "외부 주소가 설정돼 있어 자동 고지를 쓰지 않음 (경고 확인 후 담당자가 직접 작성)"

# 카드 머리 안내 (plan 위험과 대책 : 카드 문구가 법적 효력처럼 읽히지 않게)
CARD_NOTICE = "이 카드는 생성 시점의 서버 설정 · 상태를 기준으로 자동 생성되었습니다. 수치 · 문구의 출처는 각 항목에 적힌 보고서와 config/model_card.yaml 입니다."

# 글 안에 든 주소 찾기 ('see http://10.0.0.5/x 참고' → 'http://10.0.0.5/x')
URL_IN_TEXT_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s'\"<>]+")

# 보고서 파일 이름의 날짜 꼬리 ('세부호수추정_평가보고서_20261215.md' → 줄기 '세부호수추정_평가보고서', 날짜 '20261215')
REPORT_NAME_PATTERN = re.compile(r"^(?P<stem>.+?)_(?P<date>\d{8})\.md$")
SPEC_FOLDER_PATTERN = re.compile(r"^[A-Z]+-\d+-")   # 스펙 폴더 이름 'MD-014-text-classify-api'
MTIME_SLACK_SEC:int = 60                            # 내려받기 · 설치 때 파일이 놓이는 순서 차이는 '나중에 바뀜' 으로 보지 않음


#######################################################################################################
# 설정 · YAML 읽기
#######################################################################################################

#------------------------------------------------------------------
# settings 의 MODEL_CARD 절을 기본값과 합친다.
# -in : settings:dict = 서버 설정 전체
# -out: card_settings:dict = {ENABLED, FILE, DOC_DIR, FORMATS, SERVER_NAME, PRIVATE_HOST_SUFFIXES}
#------------------------------------------------------------------
def merge_card_settings(settings:dict) -> dict:
    card_settings:dict = dict(DEFAULT_MODEL_CARD_SETTINGS)
    section = (settings or {}).get("MODEL_CARD")
    if isinstance(section, dict):
        for key, value in section.items():
            card_settings[key] = value
    return card_settings


#------------------------------------------------------------------
# 상대 경로를 moai_decide 폴더 기준 절대 경로로 바꾼다.
# -in : path:str = 'config/model_card.yaml', root_dir:str = '/…/moai_decide'
# -out: absolute_path:str
#------------------------------------------------------------------
def resolve_path(path:str, root_dir:str) -> str:
    if os.path.isabs(path):
        return os.path.normpath(path)
    return os.path.normpath(os.path.join(root_dir, path))


#------------------------------------------------------------------
# 사람이 관리하는 카드 원본 YAML 을 읽고 형식을 검사한다. (T005)
#   => 파일이 없거나 깨져도 예외를 내지 않는다 — 카드는 서버 상태만으로라도 만들고 경고를 붙인다.
# -in : path:str = '/…/config/model_card.yaml'
# -out: source:dict = {CARD_TITLE, INTENDED_USE, TRAINING_DATA, EVALUATIONS, LIMITATIONS, DATA_HANDLING, LEGAL_REVIEWED, …}
#                     (읽지 못하면 {})
# -out: warnings:list = ['모델 카드 원본 YAML 없음: …', …]
#------------------------------------------------------------------
def load_card_source(path:str):
    source:dict = {}
    warnings:list = []
    assert path, f'path is empty'

    # 1) 파일이 있는지
    if not os.path.isfile(path):
        warnings.append(f"모델 카드 원본 YAML 없음: {os.path.basename(path)} — 평가 수치 · 학습 데이터 · 고지 문구 없이 만듦")
        return source, warnings

    # 2) YAML 읽기 (깨진 파일이면 경고만)
    try:
        with open(path, "r", encoding="utf-8") as yaml_file:
            loaded = yaml.safe_load(yaml_file)
    except Exception as e:
        print(f"[error]load_card_source=>{e}")
        warnings.append(f"모델 카드 원본 YAML 을 읽지 못함 ({os.path.basename(path)}): {e}")
        return source, warnings

    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        warnings.append(f"모델 카드 원본 YAML 맨 위가 사전(dict)이 아님: {os.path.basename(path)}")
        return source, warnings
    source = loaded

    # 3) 목록이어야 하는 키 검사 (없으면 빈 목록, 형식이 틀리면 경고 후 빈 목록)
    for list_key in ["EVALUATIONS", "TRAINING_DATA", "LIMITATIONS"]:
        value = source.get(list_key)
        if value is None:
            warnings.append(f"모델 카드 원본에 {list_key} 가 없음")
            source[list_key] = []
        elif not isinstance(value, list):
            warnings.append(f"모델 카드 원본 {list_key} 는 목록이어야 함")
            source[list_key] = []

    # 4) DATA_HANDLING 은 사전
    data_handling = source.get("DATA_HANDLING")
    if data_handling is None:
        warnings.append("모델 카드 원본에 DATA_HANDLING 이 없음 — 기본 고지 문구를 씀")
        source["DATA_HANDLING"] = {}
    elif not isinstance(data_handling, dict):
        warnings.append("모델 카드 원본 DATA_HANDLING 은 사전이어야 함 — 기본 고지 문구를 씀")
        source["DATA_HANDLING"] = {}

    # 5) 평가 수치 항목마다 필수 키 · kind 허용값 검사 (틀린 항목도 카드에는 '확인 필요'로 남김)
    checked_evaluations:list = []
    for index, item in enumerate(source["EVALUATIONS"]):
        item_number = index + 1
        if not isinstance(item, dict):
            warnings.append(f"평가 수치 {item_number}번이 사전이 아님 — 뺌")
            continue
        missing_keys:list = []
        for required_key in EVALUATION_REQUIRED_KEYS:
            value = item.get(required_key)
            if value is None or str(value).strip() == "":
                missing_keys.append(required_key)
        item_name = str(item.get("name") or f"{item_number}번")
        if missing_keys:
            warnings.append(f"평가 수치 '{item_name}' 에 필수 키 없음: {', '.join(missing_keys)}")
        kind = str(item.get("kind") or "").strip()
        if kind and kind not in KIND_LABELS:
            warnings.append(f"평가 수치 '{item_name}' 의 kind '{kind}' 는 허용값이 아님 (실측 · 모의 · 합성셋)")
        checked_item = dict(item)
        checked_item["_format_ok"] = (len(missing_keys) == 0) and (kind in KIND_LABELS)   # 형식 검사 통과 여부 (내부용)
        checked_evaluations.append(checked_item)
    source["EVALUATIONS"] = checked_evaluations

    return source, warnings


#######################################################################################################
# 나가는 주소 점검 (US2, FR-003 · FR-006)
#######################################################################################################

#------------------------------------------------------------------
# 주소 글에서 호스트 · 보여 줄 주소를 뽑는다. (사용자 정보 · 경로 · 쿼리 · 조각은 버림 — 비밀값이 섞일 수 있어서, FR-006)
# -in : raw_value:str = 'http://user:pw@10.0.0.5:8085/v1?token=abc' 또는 호스트만 'dms.local'
# -out: host:str = '10.0.0.5' ('' 이면 호스트 없음)
# -out: safe_url:str = 'http://10.0.0.5:8085' (호스트만 받은 경우 'dms.local')
#------------------------------------------------------------------
def split_host(raw_value:str):
    text = str(raw_value or "").strip()
    if not text:
        return "", ""

    # 스킴이 없으면 '//' 를 붙여야 urlsplit 이 호스트로 읽음
    has_scheme = "://" in text
    if has_scheme:
        parts = urlsplit(text)
    else:
        parts = urlsplit("//" + text)

    # 호스트 (소문자, IPv6 괄호 없음)
    host = (parts.hostname or "").strip().lower()
    if not host:
        return "", ""

    # 포트 (잘못된 포트면 빼고 보여 줌)
    try:
        port = parts.port
    except ValueError:
        port = None

    # 보여 줄 주소 = 스킴 + 호스트 + 포트 (IPv6 는 괄호를 다시 씌움)
    display_host = host
    if ":" in host:
        display_host = f"[{host}]"
    if port:
        display_host = f"{display_host}:{port}"
    if has_scheme and parts.scheme:
        safe_url = f"{parts.scheme}://{display_host}"
    else:
        safe_url = display_host
    return host, safe_url


#------------------------------------------------------------------
# 호스트 글자만 보고 이 컴퓨터 · 사설망 · 공인망을 가른다. (이름 해석(DNS) 없음 — 카드 생성이 느려지거나 밖으로 묻지 않게)
#   loopback : localhost · *.localhost · 127.0.0.0/8 · ::1 · 0.0.0.0
#   private  : 사설 IP(10/8 · 172.16/12 · 192.168/16 · fc00::/7 · 링크 로컬) · 점 없는 이름(gpu-srv) · .local 등 내부 꼬리
#              · 설정 PRIVATE_HOST_SUFFIXES 에 적은 기관 도메인
#   public   : 그 밖 모두 (확인할 수 없는 이름은 밖으로 봄 — 고지 문구가 틀리는 쪽보다 경고가 나은 쪽)
# -in : host:str = '10.0.0.5', extra_private_suffixes:list = ['.corp.example.kr']
# -out: scope:str = 'loopback' | 'private' | 'public'
#------------------------------------------------------------------
def classify_host(host:str, extra_private_suffixes:Optional[list] = None) -> str:
    host = str(host or "").strip().lower().strip("[]").rstrip(".")
    assert host, f'host is empty'

    # 1) 이름 localhost
    if host == "localhost" or host.endswith(".localhost"):
        return SCOPE_LOOPBACK

    # 2) IP 주소면 ipaddress 규칙
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if address.is_loopback or address.is_unspecified:
            return SCOPE_LOOPBACK
        if address.is_private or address.is_link_local:
            return SCOPE_PRIVATE
        return SCOPE_PUBLIC

    # 3) 이름 : 점이 없으면 내부 이름 (gpu-srv, dms)
    if "." not in host:
        return SCOPE_PRIVATE

    # 4) 이름 : 내부 꼬리 (.local 등) + 설정에 적은 기관 도메인
    private_suffixes:list = list(PRIVATE_NAME_SUFFIXES)
    for suffix in extra_private_suffixes or []:
        suffix_text = str(suffix or "").strip().lower()
        if not suffix_text:
            continue
        if not suffix_text.startswith("."):
            suffix_text = "." + suffix_text
        private_suffixes.append(suffix_text)
    for suffix in private_suffixes:
        if host.endswith(suffix) or ("." + host) == suffix:
            return SCOPE_PRIVATE

    # 5) 그 밖은 공인망
    return SCOPE_PUBLIC


#------------------------------------------------------------------
# 설정 값 하나가 '나가는 주소'인지 본다.
#   => 키가 _URL 로 끝나는 글 값, 또는 '://' 가 든 글 값
# -in : key:str = 'LLM_BASE_URL', value = 'http://localhost:8082'
# -out: is_address:bool
#------------------------------------------------------------------
def _is_address_value(key:str, value) -> bool:
    if not isinstance(value, str):
        return False
    if not value.strip():
        return False
    key_upper = str(key).upper()
    if key_upper.endswith("_URL"):
        return True
    if "://" in value:
        return True
    return False


#------------------------------------------------------------------
# 설정 트리를 돌며 주소 후보를 모은다. (재귀)
# -in : node = 설정의 한 부분, path:list = ['MODELS'], found:list = 결과를 담을 목록
#------------------------------------------------------------------
def _walk_settings(node, path:list, found:list):
    #-------------------------------------------------------------------
    # 사전 : 키마다 들어감
    #-------------------------------------------------------------------
    if isinstance(node, dict):
        for key, value in node.items():
            child_path = path + [str(key)]
            dotted_key = ".".join(child_path)
            if len(child_path) == 1 and str(key) in SKIPPED_SETTING_SECTIONS:
                continue
            if dotted_key in INBOUND_SETTING_KEYS:
                continue
            key_upper = str(key).upper()
            is_host_list = isinstance(value, list) and (key_upper.endswith("_HOSTS") or key_upper.endswith("_URLS"))
            if is_host_list:
                # 콜백 허용 호스트 목록 같은 것 : 항목마다 주소 하나
                for index, item in enumerate(value):
                    if isinstance(item, str) and item.strip():
                        found.append((f"{dotted_key}[{index}]", item))
                continue
            if _is_address_value(key=key, value=value):
                found.append((dotted_key, value))
                continue
            _walk_settings(node=value, path=child_path, found=found)
        return

    #-------------------------------------------------------------------
    # 목록 : 항목마다 들어감 (키 이름이 없으니 '://' 든 글만 주소로)
    #-------------------------------------------------------------------
    if isinstance(node, list):
        for index, item in enumerate(node):
            dotted_key = ".".join(path) + f"[{index}]"
            if isinstance(item, str) and "://" in item:
                found.append((dotted_key, item))
                continue
            # 목록 안의 사전 · 목록 : 경로 끝에 [번호] 를 붙여 더 들어감 (예: ['CONTAINER', 'RULES[0]'])
            if path:
                item_path = path[:-1] + [f"{path[-1]}[{index}]"]
            else:
                item_path = [f"[{index}]"]
            _walk_settings(node=item, path=item_path, found=found)


#------------------------------------------------------------------
# settings.yaml 의 바깥으로 나가는 주소를 모두 모아 구분한다. (T012)
#   => 키 이름 목록을 코드에 고정하지 않는다 : *_URL 키, '://' 든 값, *_HOSTS · *_URLS 목록을 모두 훑는다 (plan Technical Context)
#   => 서버가 받는 주소(SERVER.HOST)는 뺀다.
# -in : settings:dict = 서버 설정 전체
# -out: outbound:list = [{key:'MODELS.LLM_BASE_URL', host:'localhost', url:'http://localhost:8082',
#                         scope:'loopback', scope_label:'이 컴퓨터'}]  (키 이름순)
#------------------------------------------------------------------
def scan_outbound(settings:dict) -> list:
    outbound:list = []
    card_settings = merge_card_settings(settings)
    extra_private_suffixes = card_settings.get("PRIVATE_HOST_SUFFIXES") or []

    # 1) 주소 후보 모으기
    found:list = []
    _walk_settings(node=settings or {}, path=[], found=found)

    # 2) 후보마다 호스트 뽑고 구분
    for dotted_key, raw_value in found:
        # [bong][2026-12-23] MD-029 : 'env:이름' 값(MCP.MOAI_URL 등)은 환경변수의 실제 주소로 점검, 없으면 건너뜀
        if raw_value.strip().startswith("env:"):
            env_name = raw_value.strip()[len("env:"):]
            raw_value = os.environ.get(env_name, "")
            if not raw_value.strip():
                continue
        # 글 안에 주소가 섞여 있으면('… http://x … 참고') 주소만 골라냄 (여러 개면 모두)
        address_texts:list = []
        if "://" in raw_value:
            address_texts = URL_IN_TEXT_PATTERN.findall(raw_value)
        if not address_texts:
            address_texts = [raw_value]
        for address_text in address_texts:
            host, safe_url = split_host(raw_value=address_text)
            if not host:
                continue   # 호스트가 없는 값 (file:// 등) — 나가는 주소가 아님
            scope = classify_host(host=host, extra_private_suffixes=extra_private_suffixes)
            outbound.append({"key": dotted_key, "host": host, "url": safe_url, "scope": scope,
                             "scope_label": SCOPE_LABELS[scope]})

    # 3) 키 이름순
    outbound = sorted(outbound, key=lambda entry: entry["key"])
    return outbound


#------------------------------------------------------------------
# 나가는 주소 점검 결과로 데이터 처리 고지를 만든다. (US2 수용 1 · 2 · 3)
#   모두 이 컴퓨터  → YAML local_text + "(설정 점검: 주소 n개 모두 이 컴퓨터)"
#   사설망 있음     → YAML private_text + "(설정 점검: 주소 n개 중 사설망 k개 — 10.0.0.5 …)"
#   공인망 하나라도 → 고지 문구를 자동으로 쓰지 않음 + 경고 "외부 주소 있음: …"
# -in : outbound:list = scan_outbound() 결과, data_handling_source:dict = YAML DATA_HANDLING, legal_mark:str
# -out: data_handling:dict = {statement, statement_auto, scope_summary, outbound, no_training_on_customer_data,
#                             training_statement, legal_review}
# -out: warnings:list
#------------------------------------------------------------------
def make_data_handling(outbound:list, data_handling_source:dict, legal_mark:str):
    warnings:list = []
    source = data_handling_source or {}

    # 1) 구분별로 나눔
    loopback_entries:list = []
    private_entries:list = []
    public_entries:list = []
    for entry in outbound:
        if entry["scope"] == SCOPE_LOOPBACK:
            loopback_entries.append(entry)
        elif entry["scope"] == SCOPE_PRIVATE:
            private_entries.append(entry)
        else:
            public_entries.append(entry)
    total_count = len(outbound)

    # 2) 고지 문구 고르기
    local_text = str(source.get("local_text") or DEFAULT_LOCAL_TEXT).strip()
    private_text = str(source.get("private_text") or DEFAULT_PRIVATE_TEXT).strip()
    statement:str = ""
    statement_auto:bool = False
    scope_summary:str = ""

    #-------------------------------------------------------------------
    # 공인 주소가 하나라도 있음 → 자동 문구 안 씀 + 경고
    #-------------------------------------------------------------------
    if public_entries:
        public_texts:list = []
        for entry in public_entries:
            public_texts.append(f"{entry['key']}={entry['url']}")
        warnings.append("외부 주소 있음: " + ", ".join(public_texts) + " — '외부 전송 없음' 고지를 자동으로 쓰지 않음")
        statement = PUBLIC_BLOCKED_TEXT
        statement_auto = False
        scope_summary = SCOPE_PUBLIC
    #-------------------------------------------------------------------
    # 사설망 주소가 있음 (공인 없음) → 내부망 문구
    #-------------------------------------------------------------------
    elif private_entries:
        private_hosts:list = []
        for entry in private_entries:
            if entry["host"] not in private_hosts:
                private_hosts.append(entry["host"])
        statement = (f"{private_text}({', '.join(private_hosts)}) "
                     f"(설정 점검: 주소 {total_count}개 중 사설망 {len(private_entries)}개, 나머지 이 컴퓨터)")
        statement_auto = True
        scope_summary = SCOPE_PRIVATE
    #-------------------------------------------------------------------
    # 모두 이 컴퓨터 (주소가 하나도 없어도 여기)
    #-------------------------------------------------------------------
    else:
        statement = f"{local_text}(설정 점검: 주소 {total_count}개 모두 이 컴퓨터)"
        statement_auto = True
        scope_summary = SCOPE_LOOPBACK

    # 3) 학습 사용 여부 (사람이 YAML 에 선언한 값을 그대로 — 시스템이 확인할 수 있는 값이 아님)
    no_training = source.get("no_training_on_customer_data")
    training_statement:str = ""
    if no_training is True:
        training_statement = str(source.get("no_training_text") or DEFAULT_NO_TRAINING_TEXT).strip()
    elif no_training is False:
        training_statement = "고객 데이터를 모델 학습에 쓸 수 있음 (YAML 선언)"
    else:
        training_statement = "고객 데이터 학습 사용 여부 미기재"
        warnings.append("DATA_HANDLING.no_training_on_customer_data 가 없음 — 학습 사용 여부를 적어야 함")

    data_handling = {
        "statement": statement,
        "statement_auto": statement_auto,
        "scope_summary": scope_summary,
        "outbound": outbound,
        "outbound_counts": {SCOPE_LOOPBACK: len(loopback_entries), SCOPE_PRIVATE: len(private_entries),
                            SCOPE_PUBLIC: len(public_entries)},
        "no_training_on_customer_data": no_training,
        "training_statement": training_statement,
        "legal_review": legal_mark,
    }
    return data_handling, warnings


#######################################################################################################
# 평가 수치 근거 검사 (US3, FR-005)
#######################################################################################################

#------------------------------------------------------------------
# 구절 비교용 글 다듬기 : Markdown 강조(*, `) 를 지우고 공백을 하나로
#   => 보고서는 '**295건(86%)**' 처럼 굵게 쓴 곳이 많아, 사람이 구절을 옮겨 적을 때 별표를 빼도 맞게
# -in : text:str = '342건 중 **295건(86%)** 에서'
# -out: normalized:str = '342건 중 295건(86%) 에서'
#------------------------------------------------------------------
def normalize_text(text:str) -> str:
    cleaned = str(text or "")
    cleaned = cleaned.replace("*", "")
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


#------------------------------------------------------------------
# [bong][2026-12-30] MD-025 : 보고서를 찾을 폴더들. 스펙 보고서를 스펙 폴더로 옮겨서 DOC_DIR 옆 specs/ 의 스펙 폴더도 본다
# -in : doc_dir:str = '/…/cli_decide/doc'
# -out: folders:list = ['/…/cli_decide/doc', '/…/cli_decide/specs/MD-001-…', …] (있는 폴더만)
#------------------------------------------------------------------
def list_report_folders(doc_dir:str) -> list:
    folders:list = []
    if os.path.isdir(doc_dir):
        folders.append(doc_dir)
    specs_dir = os.path.join(os.path.dirname(os.path.normpath(doc_dir)), "specs")
    if os.path.isdir(specs_dir):
        for folder_name in sorted(os.listdir(specs_dir)):
            folder_path = os.path.join(specs_dir, folder_name)
            if SPEC_FOLDER_PATTERN.match(folder_name) and os.path.isdir(folder_path):
                folders.append(folder_path)
    return folders


#------------------------------------------------------------------
# YAML 에 적은 보고서 이름을 DOC_DIR 이나 스펙 폴더 안의 실제 파일로 찾는다.
#   => 파일 이름만 받는다 (경로 · '..' 거부 — 서버 밖 파일을 읽지 않게, plan Constitution Check security)
#   => 정확한 이름이 있으면 그 파일. 없으면 날짜 없는 줄기 이름('세부호수추정_평가보고서')으로 보고 날짜가 가장 늦은 판
# -in : doc_dir:str = '/…/cli_decide/doc', report_name:str = '세부호수추정_평가보고서_20261215.md'
# -out: report_path:str ('' 이면 못 찾음)
# -out: problem:str = 못 찾은 이유 ('' 이면 찾음)
# -out: newer_name:str = 같은 줄기의 더 새 판 파일 이름 ('' 이면 없음)
#------------------------------------------------------------------
def resolve_report_file(doc_dir:str, report_name:str):
    name = str(report_name or "").strip()
    if not name:
        return "", "보고서 이름 없음", ""

    # 1) 파일 이름만 허용
    is_plain_name = (os.path.basename(name) == name) and ("\\" not in name) and (name not in [".", ".."])
    if not is_plain_name:
        return "", f"보고서는 파일 이름만 적어야 함: {name}", ""
    report_folders = list_report_folders(doc_dir)
    if not report_folders:
        return "", f"보고서 폴더 없음: {doc_dir}", ""

    # 2) 같은 줄기의 판들 모으기 [(날짜, 파일 이름, 경로), …]
    name_match = REPORT_NAME_PATTERN.match(name)
    if name_match:
        stem = name_match.group("stem")
    else:
        stem = name[:-3] if name.endswith(".md") else name
    versions:list = []
    exact_path:str = ""
    for folder in report_folders:
        for file_name in sorted(os.listdir(folder)):
            file_path = os.path.join(folder, file_name)
            if file_name == name and not exact_path and os.path.isfile(file_path):
                exact_path = file_path
            file_match = REPORT_NAME_PATTERN.match(file_name)
            if file_match and file_match.group("stem") == stem:
                versions.append((file_match.group("date"), file_name, file_path))
    versions = sorted(versions)   # 날짜 오름차순

    # 3) 정확한 이름이 있으면 그것 + 더 새 판이 있는지
    if exact_path:
        newer_name:str = ""
        if name_match and versions:
            latest_date, latest_name, _latest_path = versions[-1]
            if latest_date > name_match.group("date"):
                newer_name = latest_name
        return exact_path, "", newer_name

    # 4) 정확한 이름이 없으면 줄기 이름으로 가장 늦은 판 (YAML 에 날짜 없이 적었을 때)
    if not name_match and versions:
        return versions[-1][2], "", ""

    return "", f"보고서 파일 없음: {name}", ""


#------------------------------------------------------------------
# 평가 수치마다 출처 보고서 · 원문 구절 · 값이 실제로 있는지 검사한다. (T014)
#   검사 1 : 보고서 파일이 DOC_DIR 이나 스펙 폴더에 있는지 (파일 이름만)
#   검사 2 : 원문 구절이 그 보고서에 있는지 (Markdown 강조 · 공백 차이는 무시)
#   검사 3 : 적은 값이 그 구절 안에 있는지 (구절은 맞는데 값을 잘못 옮긴 경우)
#   검사 4 : 보고서가 YAML 보다 나중에 바뀌었는지 · 같은 보고서의 더 새 판이 있는지 (낡은 수치 경고)
# -in : evaluations:list = load_card_source() 의 EVALUATIONS, doc_dir:str, source_path:str = YAML 경로 (수정 시각 비교용)
# -out: checked:list = [{name, model, value, unit, kind, kind_label, report, report_file, quote, date, verified, warnings}]
# -out: warnings:list = 카드 전체 경고에 넣을 글
#------------------------------------------------------------------
def check_evidence(evaluations:list, doc_dir:str, source_path:str = ""):
    checked:list = []
    warnings:list = []

    # YAML 수정 시각 (없으면 0 — 비교 안 함)
    source_mtime:float = 0.0
    if source_path and os.path.isfile(source_path):
        source_mtime = os.path.getmtime(source_path)

    report_text_cache:dict = {}   # 같은 보고서를 여러 번 읽지 않게 {경로: 다듬은 글}
    for item in evaluations or []:
        name = str(item.get("name") or "").strip()
        kind = str(item.get("kind") or "").strip()
        value = str(item.get("value") if item.get("value") is not None else "").strip()
        quote = str(item.get("quote") or "").strip()
        report_name = str(item.get("report") or "").strip()
        item_warnings:list = []

        # 1) 형식 검사 결과 (load_card_source 가 이미 경고를 냄)
        format_ok = bool(item.get("_format_ok", True))
        if not format_ok:
            item_warnings.append("형식 확인 필요 (필수 키 · kind)")

        # 2) 보고서 파일 찾기
        report_path, problem, newer_name = resolve_report_file(doc_dir=doc_dir, report_name=report_name)
        if problem:
            item_warnings.append(problem)

        # 3) 원문 구절 · 값 검사
        if report_path:
            if report_path not in report_text_cache:
                try:
                    with open(report_path, "r", encoding="utf-8") as report_file:
                        report_text_cache[report_path] = normalize_text(report_file.read())
                except Exception as e:
                    print(f"[error]check_evidence=>{e}")
                    report_text_cache[report_path] = ""
                    item_warnings.append(f"보고서를 읽지 못함: {os.path.basename(report_path)}")
            report_text = report_text_cache[report_path]
            normalized_quote = normalize_text(quote)
            if normalized_quote and report_text and normalized_quote not in report_text:
                item_warnings.append(f"원문 구절이 보고서에 없음: {os.path.basename(report_path)}")
            normalized_value = normalize_text(value)
            if normalized_value and normalized_quote and normalized_value not in normalized_quote:
                item_warnings.append(f"값 '{value}' 이 원문 구절 안에 없음")

            # 4) 낡은 수치 경고
            if newer_name:
                item_warnings.append(f"같은 보고서의 더 새 판 있음: {newer_name} (수치 다시 확인)")
            if source_mtime > 0 and os.path.getmtime(report_path) > source_mtime + MTIME_SLACK_SEC:
                item_warnings.append(f"보고서가 YAML 보다 나중에 바뀜: {os.path.basename(report_path)} (수치 다시 확인)")

        # 5) 카드 항목
        kind_label = KIND_LABELS.get(kind, KIND_UNKNOWN_LABEL)
        verified = len(item_warnings) == 0
        checked.append({
            "name": name,
            "model": str(item.get("model") or "").strip(),
            "value": value,
            "unit": str(item.get("unit") or "").strip(),
            "kind": kind,
            "kind_label": kind_label,
            "report": report_name,
            "report_file": os.path.basename(report_path) if report_path else "",
            "quote": quote,
            "date": str(item.get("date") or "").strip(),
            "note": str(item.get("note") or "").strip(),
            "verified": verified,
            "warnings": item_warnings,
        })
        for item_warning in item_warnings:
            warnings.append(f"평가 수치 '{name}': {item_warning}")

    return checked, warnings


#######################################################################################################
# 갱신 이력 (US3, T015)
#######################################################################################################

#------------------------------------------------------------------
# 결과 저장소의 models 기록으로 모델 지문별 처음 · 마지막 날을 만든다.
#   => 지문이 처음 나온 날 = 그 모델 · 어댑터로 바뀐 날 (결과가 있어야 보임)
# -in : model_rows:list = ResultStore.get_model_history() 결과 [{models_json, first_seen, last_seen, result_count}]
# -in : current_models:dict = 지금 모델 {llm, lora, vlm, …}
# -out: history:list = [{role, value, first_seen, last_seen, result_count, current}] (처음 나온 순)
#------------------------------------------------------------------
def build_history(model_rows:list, current_models:dict) -> list:
    merged:dict = {}   # {(역할, 값): {first_seen, last_seen, result_count}}
    for row in model_rows or []:
        models_text = row.get("models_json")
        if not models_text:
            continue
        try:
            models = json.loads(models_text)
        except Exception:
            continue
        if not isinstance(models, dict):
            continue
        for role, value in models.items():
            merge_key = (str(role), str(value))
            first_seen = str(row.get("first_seen") or "")
            last_seen = str(row.get("last_seen") or "")
            count = int(row.get("result_count") or 0)
            if merge_key not in merged:
                merged[merge_key] = {"first_seen": first_seen, "last_seen": last_seen, "result_count": count}
                continue
            entry = merged[merge_key]
            if first_seen and (not entry["first_seen"] or first_seen < entry["first_seen"]):
                entry["first_seen"] = first_seen
            if last_seen > entry["last_seen"]:
                entry["last_seen"] = last_seen
            entry["result_count"] = entry["result_count"] + count

    history:list = []
    for (role, value), entry in merged.items():
        is_current = str((current_models or {}).get(role, "")) == value
        history.append({"role": role, "value": value, "first_seen": entry["first_seen"],
                        "last_seen": entry["last_seen"], "result_count": entry["result_count"], "current": is_current})
    history = sorted(history, key=lambda entry: (entry["first_seen"], entry["role"], entry["value"]))
    return history


#######################################################################################################
# 카드 만들기 (US1, T007)
#######################################################################################################

#------------------------------------------------------------------
# GET /models 의 모델 목록 + 지금 모델 지문 → 카드의 모델 개요 줄들
#   => 지문은 _current_models() 값 그대로 (GET /policy/version 과 같음, FR-002)
#   => LLM 에 붙은 LoRA 는 따로 한 줄 (어댑터 경로가 설정돼 있는데 지문이 없으면 '확인 불가')
# -in : models_info:list = [{role, name, base_url, loaded, check, check_message, backend}]
# -in : current_models:dict = {'llm': '…', 'lora': '…@3f9a21c0b4de', 'vlm': '…'}
# -in : adapter_path:str = settings MODELS.LLM_ADAPTER_PATH
# -out: rows:list = [{role, name, model_id, fingerprint, backend, loaded, status, base_url}]
# -out: warnings:list
#------------------------------------------------------------------
def _model_rows(models_info:list, current_models:dict, adapter_path:str):
    rows:list = []
    warnings:list = []
    for info in models_info or []:
        role = str(info.get("role") or "")
        loaded = bool(info.get("loaded"))
        _host, safe_url = split_host(raw_value=str(info.get("base_url") or ""))

        # 상태 글
        status:str = ""
        if loaded:
            status = "적재됨"
        elif role in ["llm", "vlm"]:
            status = "서버 응답 없음 · 미적재 (설정 값과 마지막 지문으로 작성)"
        else:
            status = "준비 안 됨"
        check = str(info.get("check") or "")
        if check:
            status = f"{status} · 점검 {check}"

        # 지문 (llm · vlm 은 기록하는 짧은 모델 이름, 그 밖 역할은 정책 지문에 없음)
        fingerprint = str(current_models.get(role, "") or "")
        rows.append({"role": role, "name": str(info.get("name") or ""), "model_id": fingerprint,
                     "fingerprint": fingerprint if fingerprint else "기록 안 함",
                     "backend": str(info.get("backend") or ""), "loaded": loaded, "status": status,
                     "base_url": safe_url})

        # LLM 바로 뒤에 LoRA 줄
        if role == "llm":
            lora_label = str(current_models.get("lora", "") or "")
            if lora_label:
                rows.append({"role": "lora", "name": "C/S/O LoRA 어댑터", "model_id": lora_label,
                             "fingerprint": lora_label, "backend": str(info.get("backend") or ""),
                             "loaded": loaded, "status": "LLM 서버에 붙임", "base_url": safe_url})
            elif adapter_path:
                rows.append({"role": "lora", "name": "C/S/O LoRA 어댑터", "model_id": "",
                             "fingerprint": "확인 불가", "backend": str(info.get("backend") or ""),
                             "loaded": False, "status": "어댑터 파일을 읽지 못함", "base_url": safe_url})
                warnings.append(f"LoRA 어댑터 지문 확인 불가: {os.path.basename(str(adapter_path).rstrip('/'))}")
    return rows, warnings


#------------------------------------------------------------------
# 서버 상태 + YAML + 설정 → 모델 카드 dict (FR-001 · 002 · 004 · 008)
# -in : state:dict = {models:[ModelInfo dict…], current_models:{…}, policy:{policy_version, policy_loaded_at, components},
#                     engine_version:'moai_decide 0.2.0', adapter_path:'…', history_rows:[…]}
# -in : source:dict · source_warnings:list = load_card_source() 결과
# -in : settings:dict = 서버 설정 전체 (나가는 주소 · MODEL_CARD 절)
# -in : root_dir:str = moai_decide 폴더 (DOC_DIR 상대 경로 기준)
# -option : source_path:str = YAML 경로 (보고서보다 오래됐는지 비교, default='')
# -out: card:dict = ModelCardResponse 와 같은 키
#------------------------------------------------------------------
def build_card(state:dict, source:dict, source_warnings:list, settings:dict, root_dir:str, source_path:str = "") -> dict:
    assert state is not None, f'state is empty'
    start_time = time.time()
    card_settings = merge_card_settings(settings)
    source = source or {}
    warnings:list = list(source_warnings or [])

    # 1) 법무 검토 표시 (확정 전에는 '법무 검토 전', Clarifications 질문 2)
    legal_reviewed = source.get("LEGAL_REVIEWED") is True
    if legal_reviewed:
        legal_mark = LEGAL_DONE_MARK
    else:
        legal_mark = LEGAL_PENDING_MARK

    # 2) 모델 개요 (지문은 /policy/version 과 같은 값)
    current_models = dict(state.get("current_models") or {})
    models, model_warnings = _model_rows(models_info=state.get("models") or [], current_models=current_models,
                                         adapter_path=str(state.get("adapter_path") or ""))
    warnings.extend(model_warnings)

    # 3) 평가 수치 + 근거 검사
    doc_dir = resolve_path(path=str(card_settings.get("DOC_DIR") or "../doc"), root_dir=root_dir)
    evaluations, evidence_warnings = check_evidence(evaluations=source.get("EVALUATIONS") or [], doc_dir=doc_dir,
                                                    source_path=source_path)
    warnings.extend(evidence_warnings)

    # 4) 모델마다 평가 수치 수 (없으면 '평가 수치 없음' — 지어내지 않음)
    for model_row in models:
        evaluation_count = 0
        for evaluation in evaluations:
            if evaluation["model"] == model_row["role"]:
                evaluation_count += 1
        model_row["evaluation_count"] = evaluation_count
        if evaluation_count == 0:
            model_row["evaluation_note"] = "평가 수치 없음"
        else:
            model_row["evaluation_note"] = f"평가 수치 {evaluation_count}개"

    # 4-1) LoRA 는 LLM 서버에 붙인 채로 재므로, LoRA 자체 수치가 없고 LLM 수치가 있으면 그렇게 적음
    llm_evaluation_count = 0
    for evaluation in evaluations:
        if evaluation["model"] == "llm":
            llm_evaluation_count += 1
    for model_row in models:
        is_lora_without_own = model_row["role"] == "lora" and model_row["evaluation_count"] == 0
        if is_lora_without_own and llm_evaluation_count > 0:
            model_row["evaluation_note"] = "LLM 줄의 평가 수치에 포함 (LoRA 를 붙인 상태로 잼)"

    # 5) 학습 데이터 (YAML 그대로 + 법무 검토 표시)
    training_data:list = []
    for item in source.get("TRAINING_DATA") or []:
        if not isinstance(item, dict):
            warnings.append("TRAINING_DATA 항목이 사전이 아님 — 뺌")
            continue
        training_data.append({"model": str(item.get("model") or ""), "source": str(item.get("source") or ""),
                              "customer_data": item.get("customer_data"), "note": str(item.get("note") or ""),
                              "legal_review": legal_mark})

    # 6) 한계
    limitations:list = []
    for item in source.get("LIMITATIONS") or []:
        limitations.append(str(item))

    # 7) 데이터 처리 고지 (나가는 주소 점검)
    outbound = scan_outbound(settings=settings)
    data_handling, handling_warnings = make_data_handling(outbound=outbound,
                                                          data_handling_source=source.get("DATA_HANDLING") or {},
                                                          legal_mark=legal_mark)
    warnings.extend(handling_warnings)

    # 8) 갱신 이력
    history = build_history(model_rows=state.get("history_rows") or [], current_models=current_models)

    # 9) 정책 지문
    policy = state.get("policy") or {}
    policy_components:list = []
    for component in policy.get("components") or []:
        policy_components.append({"name": component.get("name"), "sha256": component.get("sha256"),
                                  "loaded_at": component.get("loaded_at")})

    # 10) 서버 이름 (설정이 비면 컴퓨터 이름)
    server_name = str(card_settings.get("SERVER_NAME") or "").strip()
    if not server_name:
        server_name = socket.gethostname()

    card = {
        "card_format": CARD_FORMAT_VERSION,
        "title": str(source.get("CARD_TITLE") or "moai_decide 모델 카드"),
        "notice": CARD_NOTICE,
        "generated_at": now_local_iso(),
        "server_name": server_name,
        "engine_version": str(state.get("engine_version") or ""),
        "policy_version": policy.get("policy_version") or None,
        "policy_loaded_at": policy.get("policy_loaded_at") or None,
        "policy_components": policy_components,
        "models_fingerprint": current_models,
        "models": models,
        "intended_use": str(source.get("INTENDED_USE") or ""),
        "training_data": training_data,
        "training_data_legal_review": legal_mark,
        "evaluations": evaluations,
        "limitations": limitations,
        "data_handling": data_handling,
        "history": history,
        "warnings": warnings,
        "elapsed_ms": 0,
    }
    card["elapsed_ms"] = int((time.time() - start_time) * 1000)
    return card


#######################################################################################################
# 출력 (HTML · Markdown, T009)
#######################################################################################################

# 인쇄용 인라인 CSS (외부 글꼴 · 그림 · 스크립트 없음, FR-007)
CARD_CSS = """
body{font-family:-apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;margin:24px;color:#222;font-size:13px}
h1{font-size:20px;margin:0 0 6px}h2{font-size:16px;margin:22px 0 8px;border-bottom:2px solid #333;padding-bottom:3px}
table{border-collapse:collapse;width:100%;margin:6px 0}th,td{border:1px solid #999;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#eee}.notice{background:#f6f6f6;border-left:4px solid #666;padding:6px 10px;margin:8px 0}
.warn{background:#fff4e5;border-left:4px solid #e08a00;padding:6px 10px;margin:8px 0}
.legal{display:inline-block;border:1px solid #c00;color:#c00;padding:0 6px;font-size:12px;margin-left:6px}
.mock{color:#c00;font-weight:bold}.ok{color:#070}.bad{color:#c00}.meta td:first-child{width:160px;background:#fafafa}
.foot{margin-top:24px;color:#666;font-size:11px}
@media print{body{margin:10mm}h2{page-break-after:avoid}table{page-break-inside:auto}tr{page-break-inside:avoid}}
"""


#------------------------------------------------------------------
# HTML 칸 하나 (값은 모두 escape — YAML 에 <script> 가 들어 있어도 글로만 보임)
#------------------------------------------------------------------
def _html_cell(value) -> str:
    text = "" if value is None else str(value)
    return f"<td>{html.escape(text, quote=True)}</td>"


#------------------------------------------------------------------
# HTML 표 하나
# -in : headers:list = ['역할', '모델'], rows:list = [['llm', 'Qwen…'], …], empty_text:str = 줄이 없을 때 글
#------------------------------------------------------------------
def _html_table(headers:list, rows:list, empty_text:str) -> str:
    parts:list = ["<table><tr>"]
    for header in headers:
        parts.append(f"<th>{html.escape(header)}</th>")
    parts.append("</tr>")
    if not rows:
        parts.append(f'<tr><td colspan="{len(headers)}">{html.escape(empty_text)}</td></tr>')
    for row in rows:
        parts.append("<tr>")
        for value in row:
            parts.append(_html_cell(value))
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


#------------------------------------------------------------------
# 평가 수치 한 줄의 '측정 종류 · 검증' 글
#------------------------------------------------------------------
def _verify_text(evaluation:dict) -> str:
    if evaluation.get("verified"):
        return "원문 확인됨"
    return "확인 필요: " + " / ".join(evaluation.get("warnings") or [])


#------------------------------------------------------------------
# 카드 → 인쇄용 단일 HTML (인라인 CSS, 외부 자원 없음, 모든 값 escape) (FR-007)
# -in : card:dict = build_card() 결과
# -out: html_text:str
#------------------------------------------------------------------
def render_html(card:dict) -> str:
    assert card, f'card is empty'
    escape = html.escape
    legal_badge = f'<span class="legal">{escape(card.get("training_data_legal_review") or "")}</span>'
    parts:list = []

    # 머리
    parts.append('<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">')
    parts.append(f"<title>{escape(card.get('title') or '')}</title>")
    parts.append("<style>" + CARD_CSS + "</style></head><body>")
    parts.append(f"<h1>{escape(card.get('title') or '')}</h1>")
    parts.append(f'<div class="notice">{escape(card.get("notice") or "")}</div>')

    # 생성 정보
    policy_version = card.get("policy_version") or "(없음)"
    meta_rows = [["생성 시각", card.get("generated_at")], ["서버", card.get("server_name")],
                 ["엔진 판", card.get("engine_version")], ["정책 묶음 지문", policy_version],
                 ["카드 형식 판", card.get("card_format")]]
    parts.append('<table class="meta">')
    for label, value in meta_rows:
        parts.append(f"<tr><td>{escape(str(label))}</td>{_html_cell(value)}</tr>")
    parts.append("</table>")

    # 경고
    warnings = card.get("warnings") or []
    if warnings:
        parts.append('<div class="warn"><b>경고</b><ul>')
        for warning in warnings:
            parts.append(f"<li>{escape(str(warning))}</li>")
        parts.append("</ul></div>")

    # 1. 모델 개요
    parts.append("<h2>1. 모델 개요</h2>")
    model_rows:list = []
    for model in card.get("models") or []:
        model_rows.append([model.get("role"), model.get("name"), model.get("fingerprint"), model.get("backend"),
                           model.get("status"), model.get("base_url"), model.get("evaluation_note")])
    parts.append(_html_table(headers=["역할", "모델", "지문", "백엔드", "상태", "서버 주소", "평가"],
                             rows=model_rows, empty_text="모델 정보 없음"))

    # 2. 용도
    parts.append("<h2>2. 용도</h2>")
    parts.append(f"<p>{escape(card.get('intended_use') or '(미기재)')}</p>")

    # 3. 학습 데이터
    parts.append(f"<h2>3. 학습 데이터 {legal_badge}</h2>")
    training_rows:list = []
    for item in card.get("training_data") or []:
        customer_text = _customer_data_text(item.get("customer_data"))
        training_rows.append([item.get("model"), item.get("source"), customer_text, item.get("note")])
    parts.append(_html_table(headers=["모델", "출처", "고객 데이터", "비고"], rows=training_rows,
                             empty_text="학습 데이터 미기재"))

    # 4. 평가
    parts.append("<h2>4. 평가</h2>")
    parts.append("<table><tr><th>항목</th><th>모델</th><th>값</th><th>측정 종류</th><th>출처 보고서</th>"
                 "<th>원문 구절</th><th>날짜</th><th>검증</th></tr>")
    evaluations = card.get("evaluations") or []
    if not evaluations:
        parts.append('<tr><td colspan="8">평가 수치 없음</td></tr>')
    for evaluation in evaluations:
        value_text = f"{evaluation.get('value')} {evaluation.get('unit') or ''}".strip()
        kind_class = "mock" if evaluation.get("kind") != KIND_ACTUAL else ""
        verify_class = "ok" if evaluation.get("verified") else "bad"
        parts.append("<tr>")
        parts.append(_html_cell(evaluation.get("name")))
        parts.append(_html_cell(evaluation.get("model")))
        parts.append(_html_cell(value_text))
        parts.append(f'<td class="{kind_class}">{escape(str(evaluation.get("kind_label") or ""), quote=True)}</td>')
        parts.append(_html_cell(evaluation.get("report_file") or evaluation.get("report")))
        parts.append(_html_cell(evaluation.get("quote")))
        parts.append(_html_cell(evaluation.get("date")))
        parts.append(f'<td class="{verify_class}">{escape(_verify_text(evaluation), quote=True)}</td>')
        parts.append("</tr>")
    parts.append("</table>")

    # 5. 한계
    parts.append("<h2>5. 한계</h2>")
    limitations = card.get("limitations") or []
    if limitations:
        parts.append("<ul>")
        for limitation in limitations:
            parts.append(f"<li>{escape(str(limitation))}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p>(미기재)</p>")

    # 6. 데이터 처리
    data_handling = card.get("data_handling") or {}
    parts.append(f"<h2>6. 데이터 처리 {legal_badge}</h2>")
    statement_class = "" if data_handling.get("statement_auto") else "bad"
    parts.append(f'<p class="{statement_class}"><b>외부 전송:</b> {escape(str(data_handling.get("statement") or ""))}</p>')
    parts.append(f"<p><b>학습 사용:</b> {escape(str(data_handling.get('training_statement') or ''))}</p>")
    outbound_rows:list = []
    for entry in data_handling.get("outbound") or []:
        outbound_rows.append([entry.get("key"), entry.get("url"), entry.get("scope_label")])
    parts.append(_html_table(headers=["설정 키", "주소", "구분"], rows=outbound_rows, empty_text="나가는 주소 없음"))

    # 7. 갱신 이력
    parts.append("<h2>7. 갱신 이력 (결과 저장소의 모델 기록)</h2>")
    history_rows:list = []
    for entry in card.get("history") or []:
        current_text = "지금" if entry.get("current") else ""
        history_rows.append([entry.get("role"), entry.get("value"), entry.get("first_seen"), entry.get("last_seen"),
                             entry.get("result_count"), current_text])
    parts.append(_html_table(headers=["역할", "지문", "처음", "마지막", "결과 수", "지금 모델"], rows=history_rows,
                             empty_text="결과 저장소에 모델 기록 없음"))

    # 정책 구성 요소
    parts.append("<h2>부록. 정책 구성 요소 지문</h2>")
    component_rows:list = []
    for component in card.get("policy_components") or []:
        component_rows.append([component.get("name"), component.get("sha256"), component.get("loaded_at")])
    parts.append(_html_table(headers=["구성 요소", "지문", "적재 시각"], rows=component_rows, empty_text="등록된 구성 요소 없음"))

    parts.append(f'<p class="foot">moai_decide 모델 카드 형식 {escape(str(card.get("card_format")))} · '
                 f'{escape(str(card.get("generated_at") or ""))} 자동 생성</p>')
    parts.append("</body></html>")
    return "".join(parts)


#------------------------------------------------------------------
# 고객 데이터 칸 글 (True=사용, False=사용 안 함, 그 밖=미기재)
#------------------------------------------------------------------
def _customer_data_text(value) -> str:
    if value is True:
        return "사용"
    if value is False:
        return "사용 안 함"
    return "미기재"


#------------------------------------------------------------------
# Markdown 표 칸 다듬기 ('|' · 줄바꿈이 표를 깨지 않게)
#------------------------------------------------------------------
def _md_cell(value) -> str:
    text = "" if value is None else str(value)
    text = text.replace("|", "\\|")
    text = text.replace("\r", " ").replace("\n", " ")
    return text


#------------------------------------------------------------------
# Markdown 표 하나
#------------------------------------------------------------------
def _md_table(headers:list, rows:list, empty_text:str) -> list:
    lines:list = []
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("|" + "---|" * len(headers))
    if not rows:
        empty_row = [empty_text] + [""] * (len(headers) - 1)
        lines.append("| " + " | ".join(empty_row) + " |")
    for row in rows:
        cells:list = []
        for value in row:
            cells.append(_md_cell(value))
        lines.append("| " + " | ".join(cells) + " |")
    return lines


#------------------------------------------------------------------
# 카드 → Markdown
# -in : card:dict = build_card() 결과
# -out: md_text:str
#------------------------------------------------------------------
def render_md(card:dict) -> str:
    assert card, f'card is empty'
    legal_mark = card.get("training_data_legal_review") or ""
    lines:list = []

    # 머리 · 생성 정보
    lines.append(f"# {_md_cell(card.get('title'))}")
    lines.append("")
    lines.append(f"> {_md_cell(card.get('notice'))}")
    lines.append("")
    lines.extend(_md_table(headers=["항목", "값"], rows=[
        ["생성 시각", card.get("generated_at")], ["서버", card.get("server_name")],
        ["엔진 판", card.get("engine_version")], ["정책 묶음 지문", card.get("policy_version") or "(없음)"],
        ["카드 형식 판", card.get("card_format")]], empty_text=""))
    lines.append("")

    # 경고
    warnings = card.get("warnings") or []
    if warnings:
        lines.append("**경고**")
        lines.append("")
        for warning in warnings:
            lines.append(f"- {_md_cell(warning)}")
        lines.append("")

    # 1. 모델 개요
    lines.append("## 1. 모델 개요")
    lines.append("")
    model_rows:list = []
    for model in card.get("models") or []:
        model_rows.append([model.get("role"), model.get("name"), model.get("fingerprint"), model.get("backend"),
                           model.get("status"), model.get("base_url"), model.get("evaluation_note")])
    lines.extend(_md_table(headers=["역할", "모델", "지문", "백엔드", "상태", "서버 주소", "평가"], rows=model_rows,
                           empty_text="모델 정보 없음"))
    lines.append("")

    # 2. 용도
    lines.append("## 2. 용도")
    lines.append("")
    lines.append(_md_cell(card.get("intended_use") or "(미기재)"))
    lines.append("")

    # 3. 학습 데이터
    lines.append(f"## 3. 학습 데이터 ({legal_mark})")
    lines.append("")
    training_rows:list = []
    for item in card.get("training_data") or []:
        training_rows.append([item.get("model"), item.get("source"), _customer_data_text(item.get("customer_data")),
                              item.get("note")])
    lines.extend(_md_table(headers=["모델", "출처", "고객 데이터", "비고"], rows=training_rows,
                           empty_text="학습 데이터 미기재"))
    lines.append("")

    # 4. 평가
    lines.append("## 4. 평가")
    lines.append("")
    evaluation_rows:list = []
    for evaluation in card.get("evaluations") or []:
        value_text = f"{evaluation.get('value')} {evaluation.get('unit') or ''}".strip()
        evaluation_rows.append([evaluation.get("name"), evaluation.get("model"), value_text,
                                evaluation.get("kind_label"), evaluation.get("report_file") or evaluation.get("report"),
                                evaluation.get("quote"), evaluation.get("date"), _verify_text(evaluation)])
    lines.extend(_md_table(headers=["항목", "모델", "값", "측정 종류", "출처 보고서", "원문 구절", "날짜", "검증"],
                           rows=evaluation_rows, empty_text="평가 수치 없음"))
    lines.append("")

    # 5. 한계
    lines.append("## 5. 한계")
    lines.append("")
    limitations = card.get("limitations") or []
    if not limitations:
        lines.append("(미기재)")
    for limitation in limitations:
        lines.append(f"- {_md_cell(limitation)}")
    lines.append("")

    # 6. 데이터 처리
    data_handling = card.get("data_handling") or {}
    lines.append(f"## 6. 데이터 처리 ({legal_mark})")
    lines.append("")
    lines.append(f"- 외부 전송: {_md_cell(data_handling.get('statement'))}")
    lines.append(f"- 학습 사용: {_md_cell(data_handling.get('training_statement'))}")
    lines.append("")
    outbound_rows:list = []
    for entry in data_handling.get("outbound") or []:
        outbound_rows.append([entry.get("key"), entry.get("url"), entry.get("scope_label")])
    lines.extend(_md_table(headers=["설정 키", "주소", "구분"], rows=outbound_rows, empty_text="나가는 주소 없음"))
    lines.append("")

    # 7. 갱신 이력
    lines.append("## 7. 갱신 이력 (결과 저장소의 모델 기록)")
    lines.append("")
    history_rows:list = []
    for entry in card.get("history") or []:
        current_text = "지금" if entry.get("current") else ""
        history_rows.append([entry.get("role"), entry.get("value"), entry.get("first_seen"), entry.get("last_seen"),
                             entry.get("result_count"), current_text])
    lines.extend(_md_table(headers=["역할", "지문", "처음", "마지막", "결과 수", "지금 모델"], rows=history_rows,
                           empty_text="결과 저장소에 모델 기록 없음"))
    lines.append("")
    return "\n".join(lines)


#######################################################################################################
# API 등록 (T010)
#######################################################################################################

#------------------------------------------------------------------
# 내려받기 파일 이름 'model_card_20261221.html'
#------------------------------------------------------------------
def card_file_name(extension:str) -> str:
    return f"model_card_{datetime.now().strftime('%Y%m%d')}.{extension}"


#------------------------------------------------------------------
# GET /models/card 를 앱에 붙인다. (app.py 는 이 함수만 부름 — 다른 기능과 같은 파일을 덜 건드리려고)
# -in : fastapi_app:FastAPI = 서버 앱
# -in : settings_fn:Callable = 부를 때마다 지금 설정 dict 를 돌려주는 함수
# -in : state_fn:Callable = 부를 때마다 서버 상태 dict 를 돌려주는 함수 (build_card 의 state, history_rows 는 빼도 됨)
# -in : result_store_fn:Callable = ResultStore 를 돌려주는 함수 (갱신 이력용, get_model_history 사용)
# -in : root_dir:str = moai_decide 폴더
#------------------------------------------------------------------
def register_model_card_routes(fastapi_app:FastAPI, settings_fn:Callable, state_fn:Callable, result_store_fn:Callable,
                               root_dir:str):
    assert fastapi_app is not None, f'fastapi_app is empty'
    assert root_dir, f'root_dir is empty'

    #------------------------------------------------------------------
    # GET /models/card — 모델 카드 (JSON 기본, format=html · md)
    # -option : format:str = 'json' (default) | 'html' (인쇄용 단일 파일) | 'md'
    # -out: ModelCardResponse (JSON) 또는 HTML · Markdown 파일
    #       => 400 : 모르는 형식 / 401 : API 키 / 503 : MODEL_CARD.ENABLED=false
    #------------------------------------------------------------------
    def get_model_card(format:str = "json"):
        # 1) 켜짐 · 형식 확인
        settings = settings_fn() or {}
        card_settings = merge_card_settings(settings)
        if not card_settings.get("ENABLED", True):
            raise HTTPException(status_code=503, detail="모델 카드가 꺼져 있습니다 (settings.yaml MODEL_CARD.ENABLED).")
        allowed_formats:list = []
        for format_name in card_settings.get("FORMATS") or []:
            if format_name in KNOWN_FORMATS:
                allowed_formats.append(format_name)
        requested_format = str(format or "json").strip().lower()
        if requested_format not in allowed_formats:
            raise HTTPException(status_code=400, detail=f"format 은 {', '.join(allowed_formats)} 중 하나여야 합니다.")

        # 2) 서버 상태 + 갱신 이력
        state = dict(state_fn() or {})
        history_rows:list = []
        try:
            store = result_store_fn()
            if store is not None:
                history_rows = store.get_model_history()
        except Exception as e:
            print(f"[error]get_model_card=>갱신 이력 읽기 실패 {e}")
        state["history_rows"] = history_rows

        # 3) YAML + 카드
        source_path = resolve_path(path=str(card_settings.get("FILE") or "config/model_card.yaml"), root_dir=root_dir)
        source, source_warnings = load_card_source(path=source_path)
        card = build_card(state=state, source=source, source_warnings=source_warnings, settings=settings,
                          root_dir=root_dir, source_path=source_path)
        print(f"*[model_card] format={requested_format} models={len(card['models'])} "
              f"evaluations={len(card['evaluations'])} warnings={len(card['warnings'])} "
              f"scope={card['data_handling']['scope_summary']} elapsed_ms={card['elapsed_ms']}")

        # 4) 형식별 응답
        if requested_format == "html":
            html_text = render_html(card=card)
            headers = {"Content-Disposition": f'inline; filename="{card_file_name(extension="html")}"'}
            return Response(content=html_text.encode("utf-8"), media_type="text/html; charset=utf-8", headers=headers)
        if requested_format == "md":
            md_text = render_md(card=card)
            headers = {"Content-Disposition": f'inline; filename="{card_file_name(extension="md")}"'}
            return Response(content=md_text.encode("utf-8"), media_type="text/markdown; charset=utf-8", headers=headers)
        return ModelCardResponse(**card)

    # 라우트 등록 (app.add_api_route → 앱 전역 의존성(API 키)이 붙음)
    fastapi_app.add_api_route("/models/card", get_model_card, methods=["GET"])
