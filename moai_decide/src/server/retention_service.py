#----------------------------------------------------------------------
# MD-024 보존기간 · 처리 권고 — 서버 연결 (규칙 적재 · 다시 읽기 · 응답에 붙이기 · GET /policy/retention)
# - 설치 : pip install fastapi PyYAML (서버와 같음, 새 패키지 없음)
# - 실행 : app.py 에서 RetentionService(...) 를 만들고, 시작 때 load(), 분류 저장 직전 apply(), 라우트는 register_retention_routes()
# - 출처 : cli_decide/specs/MD-024-retention-policy-output/spec-v2.md · plan.md (API · 계약)
#----------------------------------------------------------------------
# 왜 app.py 밖에 두나:
#   - app.py 는 여러 기능(MD-023 · MD-025 …)이 함께 고치는 파일이라 보존기간 처리 본체는 이 파일에 모으고,
#     app.py 에는 '부르는 한 줄'씩만 둔다 (병합 충돌을 줄이려고).
#   - 설정 · 정책 지문 등록부 · 분류체계는 함수로 받아 '부를 때' 찾는다
#     => 시험에서 app._load_settings · app._g_policy_registry 를 바꿔 끼워도 그대로 따라간다.
#----------------------------------------------------------------------
# 흐름 :
#   서버 시작 → load() : RETENTION.ENABLED 면 retention_rules.yaml 읽기 → 정책 지문 구성 요소 'retention_rules' 등록
#   분류 저장 직전 → apply() : 요청 options 의 business_code · dc_id · folder_path 로 규칙 찾기 → result.retention · retention_note
#                              (등급 · 확률 · grade_source 는 건드리지 않음 — FR-005)
#   POST /policy/reload → reload() : 다시 읽기, 실패면 이전 규칙 유지 (app 이 409)
#   GET /policy/retention → status() : 켜짐 · 파일 · 규칙 수 · 경고 · 오류
#----------------------------------------------------------------------
# 호출 예시
# service = RetentionService(settings_fn=lambda: _load_settings(), registry_fn=lambda: _g_policy_registry,
#                            taxonomy_fn=_taxonomy_of, base_dir=moai_decide_dir)
# service.load()
# service.apply(request=request, response=response)
#----------------------------------------------------------------------

import copy
import os
import time
import traceback
from typing import Callable, Optional

from src.policy.retention_rules import (
    load_retention_rules, resolve_retention, DEFAULT_ALLOWED_PERIODS, DEFAULT_DISPOSITIONS, NOTE_NO_RULE,
)

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
COMPONENT_NAME = "retention_rules"   # 정책 지문(MD-006) 구성 요소 이름 (FR-008)
MAX_APPLY_MS = 10                    # 응답에 붙이는 데 이보다 오래 걸리면 경고 (SC-004 : p95 10ms 미만)

# RETENTION 설정 기본값 (settings.yaml 에 키가 빠져 있어도 동작)
DEFAULT_RETENTION_SETTINGS:dict = {
    "ENABLED": False,                              # 기본 꺼짐 (FR-001)
    "FILE": "config/retention_rules.yaml",         # 규칙 파일 (상대 경로는 moai_decide 기준)
    "TAXONOMY": "",                                # dc_id 조상 상속용 분류체계 (비면 BUSINESS_GRADE.TAXONOMY)
    "ALLOWED_PERIODS": list(DEFAULT_ALLOWED_PERIODS),
    "DISPOSITIONS": list(DEFAULT_DISPOSITIONS),
}


#######################################################################################################
# RetentionService 클래스 — 보존 규칙 상태 하나 (서버에 하나)
#######################################################################################################
class RetentionService:

    #------------------------------------------------------------------
    # -in : settings_fn:Callable[[], dict] = settings.yaml 전체 (app._load_settings 를 감싼 것)
    # -in : registry_fn:Callable[[], PolicyRegistry] = 정책 지문 등록부 (app._g_policy_registry 를 감싼 것)
    # -in : taxonomy_fn:Callable[[str], Optional[Taxonomy]] = 분류체계 이름 → 이미 읽어 둔 Taxonomy (없으면 None)
    # -in : base_dir:str = 상대 경로 기준 폴더 (moai_decide)
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, registry_fn:Callable, taxonomy_fn:Callable, base_dir:str):
        assert settings_fn is not None, f'settings_fn is empty'
        assert registry_fn is not None, f'registry_fn is empty'

        self.settings_fn = settings_fn   # 설정 (부를 때마다 새로 읽음)
        self.registry_fn = registry_fn   # 정책 지문 등록부
        self.taxonomy_fn = taxonomy_fn   # 분류체계 찾기
        self.base_dir = base_dir         # 상대 경로 기준

        self.table = None                # 지금 쓰는 규칙표 (RetentionRuleTable, 없으면 None)
        self.error:str = ""              # 마지막 로드 오류 ('' 이면 정상)
        self.warnings:list = []          # 무시한 줄 · 분류체계 경고
        self.file_path:str = ""          # 읽은 파일 (절대 경로)
        self.taxonomy_name:str = ""      # 상속에 쓴 분류체계 이름

    #------------------------------------------------------------------
    # RETENTION 설정 (빠진 키는 기본값)
    # -out: retention_settings:dict
    #------------------------------------------------------------------
    def settings(self) -> dict:
        retention_settings:dict = copy.deepcopy(DEFAULT_RETENTION_SETTINGS)
        all_settings = self.settings_fn() or {}
        for key, value in (all_settings.get("RETENTION") or {}).items():
            if value is not None:
                retention_settings[key] = value

        # 분류체계가 비면 업무 기본등급의 분류체계를 씀 (같은 상속 트리)
        taxonomy_name = str(retention_settings.get("TAXONOMY") or "").strip()
        if taxonomy_name == "":
            business_settings = all_settings.get("BUSINESS_GRADE") or {}
            taxonomy_name = str(business_settings.get("TAXONOMY") or "").strip()
        retention_settings["TAXONOMY"] = taxonomy_name
        return retention_settings

    #------------------------------------------------------------------
    # 기능이 켜져 있는지
    #------------------------------------------------------------------
    def enabled(self) -> bool:
        return bool(self.settings().get("ENABLED"))

    #------------------------------------------------------------------
    # 규칙 파일 절대 경로 (상대 경로면 moai_decide 기준 — business_grades 와 같은 방식)
    #------------------------------------------------------------------
    def _resolve_path(self, file_path:str) -> str:
        if os.path.isabs(file_path):
            return file_path
        return os.path.normpath(os.path.join(self.base_dir, file_path))

    #------------------------------------------------------------------
    # 규칙 파일을 읽어 새 상태를 만든다. (지금 상태는 바꾸지 않음 — load · reload 가 고름)
    # -out: (table, warnings:list, error:str, file_path:str, taxonomy_name:str)
    #------------------------------------------------------------------
    def _read(self):
        retention_settings = self.settings()
        file_path = self._resolve_path(file_path=str(retention_settings.get("FILE") or ""))
        warnings:list = []

        # 1) dc_id 조상 상속에 쓸 분류체계 (MD-004 에서 이미 읽어 둔 것)
        taxonomy = None
        taxonomy_name = retention_settings["TAXONOMY"]
        if taxonomy_name and self.taxonomy_fn is not None:
            taxonomy = self.taxonomy_fn(taxonomy_name)
            if taxonomy is None:
                warnings.append(f"분류체계 '{taxonomy_name}' 가 TAXONOMY.SETS 에 없거나 로드 실패 — 하위 분류 상속을 못 합니다.")

        # 2) 규칙 파일
        table, load_warnings, error = load_retention_rules(
            path=file_path, taxonomy=taxonomy,
            allowed_periods=list(retention_settings.get("ALLOWED_PERIODS") or DEFAULT_ALLOWED_PERIODS),
            dispositions=list(retention_settings.get("DISPOSITIONS") or DEFAULT_DISPOSITIONS),
        )
        warnings.extend(load_warnings)
        return table, warnings, error, file_path, taxonomy_name

    #------------------------------------------------------------------
    # 서버 시작 때 읽는다.
    #   => 꺼져 있으면 아무것도 읽지 않고 지문 구성 요소도 뺀다.
    #   => 깨진 파일이면 오류를 남기고 기능만 끈다 (분류는 그대로 — spec Edge Cases)
    # -out: error:str = '' 이면 성공 (꺼짐도 '')
    #------------------------------------------------------------------
    def load(self) -> str:
        registry = self.registry_fn()
        self.table = None
        self.error = ""
        self.warnings = []

        if not self.enabled():
            registry.unregister(COMPONENT_NAME)
            print("*보존기간 권고: 꺼짐 (RETENTION.ENABLED=false)")
            return ""

        table, warnings, error, file_path, taxonomy_name = self._read()
        self.warnings = warnings
        self.file_path = file_path
        self.taxonomy_name = taxonomy_name
        if table is None:
            self.error = error
            registry.unregister(COMPONENT_NAME)
            print(f"[error]보존 규칙 로드 실패 (보존기간 기능만 끔) => {error}")
            return error

        self.table = table
        registry.register_file(name=COMPONENT_NAME, path=file_path)   # FR-008 정책 지문 구성 요소
        counts = table.rule_counts()
        print(f"*보존 규칙: 코드 {counts['code']} · dc_id {counts['dc_id']} · 폴더 {counts['folder']} ({file_path})")
        for warning in warnings:
            print(f"[warn]보존 규칙 => {warning}")
        return ""

    #------------------------------------------------------------------
    # 다시 읽는다. (POST /policy/reload)
    #   => 지금 쓰는 규칙이 있는데 새 파일이 깨졌으면, 이전 규칙 · 지문을 그대로 두고 오류를 돌려준다 (부르는 쪽이 409)
    #      (먼저 새 파일을 시험으로 읽어 보고, 괜찮을 때만 load() 로 바꿔 끼움)
    # -out: error:str = '' 이면 성공
    #------------------------------------------------------------------
    def reload(self) -> str:
        has_current_rules = self.table is not None
        if self.enabled() and has_current_rules:
            trial_table, _, trial_error, _, _ = self._read()
            if trial_table is None:
                print(f"[error]보존 규칙 다시 읽기 실패 (이전 규칙 유지) => {trial_error}")
                return trial_error
        return self.load()

    #------------------------------------------------------------------
    # 분류 결과에 보존기간 · 처리 권고를 붙인다. (성공 결과만, FR-003 · FR-004 · FR-005)
    #   => 컨테이너(압축 · 메일) 하위 항목도 부모 요청의 업무 정보를 물려받아 같은 값 (spec Edge Cases)
    #   => 등급 · 확률 · grade_source 는 절대 건드리지 않는다
    # -in : request:ClassifyRequest · response:ClassifyResponse
    # -out: looked_up:bool = 규칙표를 실제로 찾아봤는지
    #------------------------------------------------------------------
    def apply(self, request, response) -> bool:
        try:
            # 1) 성공 결과 + 기능 켜짐일 때만
            if response is None or response.result is None:
                return False
            if str(getattr(response.status, "value", response.status)) != "success":
                return False
            if not self.enabled():
                return False

            start_time = time.perf_counter()
            options = request.options

            # 2) 규칙 찾기 (시스템이 준 업무 정보만 — AI 추정 업무는 넘기지 않음)
            retention, note, looked_up = resolve_retention(
                table=self.table,
                business_code=options.business_code or "", dc_id=options.dc_id or "",
                folder_path=options.folder_path or "",
            )

            # 3) 결과에 붙임 (note 가 '' 이면 null)
            result = response.result
            result.retention = retention
            result.retention_note = note or None

            # 4) 컨테이너 하위 항목 (성공 항목만, 같은 값을 복사)
            children = result.children or []
            for child in children:
                if not isinstance(child, dict):
                    continue
                if child.get("status") != "success":
                    continue
                if retention is not None:
                    child["retention"] = dict(retention)
                else:
                    child["retention"] = None
                child["retention_note"] = note or None

            elapsed_ms = (time.perf_counter() - start_time) * 1000
            if elapsed_ms > MAX_APPLY_MS:
                print(f"[warn]RetentionService.apply=>보존기간 찾기 {elapsed_ms:.1f}ms (목표 {MAX_APPLY_MS}ms 미만)")
            return looked_up

        except Exception as e:
            # 보존기간이 실패해도 분류 결과는 저장해야 함
            print(f"[error]RetentionService.apply=>{e}")
            traceback.print_exc()
            return False

    #------------------------------------------------------------------
    # 결과에 실제로 쓰인 정책 구성 요소 이름 (app._used_component_names 에 더함)
    #   => 규칙표를 찾아봤으면(찾았거나 '보존 규칙 없음') retention_rules,
    #      dc_id 상속에 분류체계를 썼으면 taxonomy:<이름> 도
    # -in : response:ClassifyResponse
    # -out: names:list
    #------------------------------------------------------------------
    def component_names(self, response) -> list:
        names:list = []
        if response is None or response.result is None:
            return names
        result = response.result
        retention = getattr(result, "retention", None)
        retention_note = getattr(result, "retention_note", None)

        looked_up = retention is not None or retention_note == NOTE_NO_RULE
        if not looked_up:
            return names
        names.append(COMPONENT_NAME)

        used_taxonomy = retention is not None and retention.get("source") == "dc_id" and bool(self.taxonomy_name)
        if used_taxonomy:
            names.append(f"taxonomy:{self.taxonomy_name}")
        return names

    #------------------------------------------------------------------
    # 등록부 점검에 쓸 규칙표 (꺼져 있으면 None → 보존기간 칸은 not_checked)
    #------------------------------------------------------------------
    def table_for_audit(self):
        if not self.enabled():
            return None
        return self.table

    #------------------------------------------------------------------
    # GET /policy/retention 응답
    # -out: {enabled, file, taxonomy, rule_counts{code, dc_id, folder}, warnings, error, header, fingerprint, rules}
    #------------------------------------------------------------------
    def status(self) -> dict:
        retention_settings = self.settings()
        file_path = self.file_path
        if not file_path:
            file_path = self._resolve_path(file_path=str(retention_settings.get("FILE") or ""))

        rule_counts = {"code": 0, "dc_id": 0, "folder": 0}
        header:dict = {}
        rules = None
        if self.table is not None:
            rule_counts = self.table.rule_counts()
            header = self.table.header
            rules = self.table.to_dict()

        return {
            "enabled": bool(retention_settings.get("ENABLED")),
            "file": file_path,
            "taxonomy": retention_settings.get("TAXONOMY") or None,
            "allowed_periods": list(retention_settings.get("ALLOWED_PERIODS") or []),
            "dispositions": list(retention_settings.get("DISPOSITIONS") or []),
            "rule_counts": rule_counts,
            "warnings": list(self.warnings),
            "error": self.error or None,
            "header": header,
            "fingerprint": self.registry_fn().fingerprints().get(COMPONENT_NAME),
            "rules": rules,
            "note": "처리(disposition)는 권고입니다 — 시스템은 파일을 지우거나 옮기지 않습니다.",
        }


#------------------------------------------------------------------
# GET /policy/retention 라우트를 앱에 붙인다. (앱 전역 의존성 = API 키 검사가 그대로 붙음)
# -in : fastapi_app:FastAPI · service:RetentionService
#------------------------------------------------------------------
def register_retention_routes(fastapi_app, service:RetentionService):
    assert fastapi_app is not None, f'fastapi_app is empty'
    assert service is not None, f'service is empty'

    def get_retention_policy():
        return service.status()

    fastapi_app.add_api_route("/policy/retention", get_retention_policy, methods=["GET"])
