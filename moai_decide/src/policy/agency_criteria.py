#----------------------------------------------------------------------
# 기관 비공개 세부기준 읽기 · 검사 (MD-016 기관별 비공개 세부기준 오버레이)
# - 설치 : pip install PyYAML (이미 서버 의존성)
# - 실행 : from src.policy.agency_criteria import load_agency_dir
# - 출처 : cli_decide/specs/MD-016-agency-criteria-overlay (FR-001 · FR-002 · FR-009, plan data-model)
#----------------------------------------------------------------------
# 왜 필요한가 :
#   => 정보공개법 제9조 1~8호는 범위가 넓다. 기관(예: 서울시)은 호마다 '비공개 대상 정보' 세부기준을 공개해 두었다.
#   => 세부 호수 추정(ItemEstimator) 뒤, 고른 호 안에서 기관 세부항목을 하나 더 골라 근거에 남기면
#      담당자가 판정을 자기 기관 기준 문서와 바로 대조할 수 있다.
#   => 등급(C/S/O)과 확률은 바꾸지 않는다 (사용자 결정 2026-12-17 : 검토 신호만).
#
# 파일 형식 : config/agency_criteria/README.md
#   AGENCY · NAME · SOURCE · SOURCE_VERSION · SOURCE_URL · ITEMS{"1"~"8": [{ID, NAME, DESCRIPTION, EXAMPLES, DEFAULT_GRADE}]}
#
# 보안 :
#   => 기관 키는 파일 이름에서만 얻고, 폴더 바로 아래의 *.yaml 만 읽는다 (하위 폴더 · 심볼릭 링크 · 숨김 파일 무시).
#   => 요청 값으로 파일 경로를 만들지 않는다 (사용자 결정 2026-12-17 : 요청별 기관 선택 없음, 설정 DEFAULT 하나).
#----------------------------------------------------------------------
# 호출 예시
# agencies, errors = load_agency_dir(folder="config/agency_criteria", max_choices=10)
# seoul = agencies["seoul"]
# seoul.choices_for("6")      # [('1', CriteriaItem(6-01 …)), ('2', CriteriaItem(6-02 …)), …]  ('0' 은 '해당 없음')
# seoul.hint_for("6")         # '개인 식별 · 연락처 정보 · 인사 기록 · …'
# seoul.cso_summary(grade="secure", max_chars=600)   # ('[서울특별시 세부기준] 5호: …', '')
#----------------------------------------------------------------------

import os
import re
from typing import Dict, List, Optional, Tuple

import yaml   # pip install PyYAML

from src.policy.policy_version import files_sha256

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
VALID_ITEM_NUMBERS:List[str] = ["1", "2", "3", "4", "5", "6", "7", "8"]   # 정보공개법 제9조 제1항 호
VALID_GRADES:List[str] = ["C", "S", "O"]                                  # 세부항목 기본 등급 값
AGENCY_KEY_PATTERN = re.compile(r"^[a-z0-9_]{1,40}$")                      # 기관 키 (파일 이름과 같아야 함)
GRADE_TO_ITEM_NUMBERS:Dict[str, List[str]] = {                            # 등급별 호 (item_estimator.GRADE_ITEMS 와 같음)
    "critical": ["1", "2", "3", "4"],
    "secure": ["5", "6", "7", "8"],
}
DEFAULT_MAX_CHOICES:int = 10      # '해당 없음'(0) 포함 보기 상한 → 호당 세부항목은 9개까지 (숫자 첫 토큰 1자리)
HINT_MAX_NAMES:int = 9            # 호 보기 설명에 덧붙일 세부항목 이름 최대 수
EXAMPLES_IN_CHOICE:int = 3        # 세부항목 보기 한 줄에 넣을 예시 최대 수


#######################################################################################################
# 세부항목 하나
#######################################################################################################
class CriteriaItem:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : item_id:str = '6-03' (파일 안 ID), item_number:str = '6' (상위 호), name:str = '징계 · 범죄 기록'
    # -option : description:str · examples:list · default_grade:str ('C'/'S'/'O' 또는 '')
    #------------------------------------------------------------------
    def __init__(self, item_id:str, item_number:str, name:str, description:str="",
                 examples:Optional[list]=None, default_grade:str=""):
        assert item_id, f'item_id is empty'
        assert item_number in VALID_ITEM_NUMBERS, f'item_number is wrong: {item_number}'
        assert name, f'name is empty'
        self.item_id = item_id                       # 세부항목 ID (예 '6-03')
        self.item_number = item_number               # 상위 호 (예 '6')
        self.name = name                             # 이름
        self.description = description               # 설명 (없으면 '')
        self.examples = list(examples or [])         # 예시 목록
        self.default_grade = default_grade           # 기관 기본 등급 (없으면 '')

    #------------------------------------------------------------------
    # 세부항목 보기 한 줄 글 => '징계 · 범죄 기록 — 개인의 징계 내역과 범죄 경력 (예: 범죄사실 기록, …)'
    #------------------------------------------------------------------
    def choice_text(self) -> str:
        text = self.name
        if self.description:
            text = f"{text} — {self.description}"
        shown_examples = self.examples[:EXAMPLES_IN_CHOICE]   # 앞 3개만 (프롬프트 길이 제한)
        if shown_examples:
            text = f"{text} (예: {', '.join(shown_examples)})"
        return text

    #------------------------------------------------------------------
    # 조회 API 용 dict
    #------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"id": self.item_id, "item": self.item_number, "name": self.name, "description": self.description,
                "examples": self.examples, "default_grade": self.default_grade or None}


#######################################################################################################
# 기관 하나의 세부기준 묶음
#######################################################################################################
class AgencyCriteria:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : key:str = 'seoul', name:str = '서울특별시', path:str = 읽은 파일 경로
    # -in : items:dict = {'6': [CriteriaItem, …], …}
    # -option : source · source_version · source_url = 원문 출처 · 판 · 주소
    # -option : max_choices:int = '해당 없음' 포함 보기 상한 (default=10)
    #------------------------------------------------------------------
    def __init__(self, key:str, name:str, path:str, items:Dict[str, List[CriteriaItem]],
                 source:str="", source_version:str="", source_url:str="", max_choices:int=DEFAULT_MAX_CHOICES):
        assert key, f'key is empty'
        assert max_choices >= 2, f'max_choices is wrong'
        self.key = key                               # 기관 키
        self.name = name or key                      # 표시 이름
        self.path = path                             # 파일 경로 (지문 등록용)
        self.items = items                           # 호 → 세부항목 목록
        self.source = source                         # 원문 제목
        self.source_version = source_version         # 원문 판
        self.source_url = source_url                 # 원문 주소
        self.max_choices = max_choices               # 보기 상한
        self.fingerprint = files_sha256([path]) if path else ""   # 파일 바이트 sha256 (정책 지문과 같은 계산)

        # 보기 상한을 넘는 호 → 그 호만 매칭을 건너뜀 (spec Edge Cases)
        self.over_limit_numbers:List[str] = []
        self.warnings:List[str] = []
        for number in VALID_ITEM_NUMBERS:
            item_count = len(self.items.get(number, []))
            if item_count > max_choices - 1:
                self.over_limit_numbers.append(number)
                self.warnings.append(f"{number}호 세부항목 {item_count}개가 보기 상한 {max_choices - 1}개를 넘어 이 호는 매칭하지 않음")

    #------------------------------------------------------------------
    # 호의 세부항목 목록 (없으면 빈 목록)
    #------------------------------------------------------------------
    def items_for(self, item_number:str) -> List[CriteriaItem]:
        return list(self.items.get(str(item_number), []))

    #------------------------------------------------------------------
    # 세부항목 보기 (숫자 첫 토큰 판정용으로 '1'부터 다시 매김, '0' 은 '해당 없음' 자리)
    # -in : item_number:str = '6'
    # -out: choices:list = [('1', CriteriaItem), ('2', CriteriaItem), …]
    #       => 세부항목이 없거나 보기 상한을 넘는 호면 빈 목록
    #------------------------------------------------------------------
    def choices_for(self, item_number:str) -> List[Tuple[str, CriteriaItem]]:
        number = str(item_number)
        if number in self.over_limit_numbers:
            return []
        choices:list = []
        for index, criteria_item in enumerate(self.items_for(number), 1):
            choices.append((str(index), criteria_item))
        return choices

    #------------------------------------------------------------------
    # ID 로 세부항목 찾기 => '6-03' 또는 'seoul:6-03' 모두 받음 (없으면 None)
    #------------------------------------------------------------------
    def find(self, item_id:str) -> Optional[CriteriaItem]:
        plain_id = str(item_id or "")
        prefix = f"{self.key}:"
        if plain_id.startswith(prefix):
            plain_id = plain_id[len(prefix):]
        for number in VALID_ITEM_NUMBERS:
            for criteria_item in self.items.get(number, []):
                if criteria_item.item_id == plain_id:
                    return criteria_item
        return None

    #------------------------------------------------------------------
    # 호별 세부항목 수 => {'1': 9, '2': 7, …} (세부항목이 없는 호는 뺌)
    #------------------------------------------------------------------
    def item_counts(self) -> Dict[str, int]:
        counts:dict = {}
        for number in VALID_ITEM_NUMBERS:
            item_count = len(self.items.get(number, []))
            if item_count > 0:
                counts[number] = item_count
        return counts

    #------------------------------------------------------------------
    # 세부 호수 보기 설명에 덧붙일 세부항목 이름들 (INJECT_ITEM)
    # -in : item_number:str = '6'
    # -out: hint:str = '개인 식별 · 연락처 정보 / 인사 기록 / …' (세부항목이 없으면 '')
    #------------------------------------------------------------------
    def hint_for(self, item_number:str) -> str:
        names:list = []
        for criteria_item in self.items_for(item_number)[:HINT_MAX_NAMES]:
            names.append(criteria_item.name)
        return " / ".join(names)

    #------------------------------------------------------------------
    # C/S/O 본 판정 보기 설명에 붙일 요약 (US2, INJECT_CSO — 기본 끔)
    #   => 1단계 : 호마다 '이름(첫 예시)' 를 이어 붙임
    #   => 2단계 : 최대 길이를 넘으면 예시를 뺀 '이름' 만
    #   => 3단계 : 그래도 넘으면 앞에서 max_chars 까지 자르고 경고
    # -in : grade:str = 'critical' 또는 'secure' (open 이면 '')
    # -in : max_chars:int = 600
    # -out: summary:str, warning:str (자르지 않았으면 '')
    #------------------------------------------------------------------
    def cso_summary(self, grade:str, max_chars:int):
        assert max_chars > 0, f'max_chars is wrong'
        item_numbers = GRADE_TO_ITEM_NUMBERS.get(grade, [])
        if not item_numbers:
            return "", ""

        # 1) 예시를 넣은 판 · 이름만 넣은 판을 함께 만든다
        with_example_parts:list = []
        name_only_parts:list = []
        for number in item_numbers:
            criteria_items = self.items_for(number)
            if not criteria_items:
                continue
            with_example_names:list = []
            names:list = []
            for criteria_item in criteria_items:
                names.append(criteria_item.name)
                if criteria_item.examples:
                    with_example_names.append(f"{criteria_item.name}(예: {criteria_item.examples[0]})")
                else:
                    with_example_names.append(criteria_item.name)
            with_example_parts.append(f"{number}호: " + ", ".join(with_example_names))
            name_only_parts.append(f"{number}호: " + ", ".join(names))
        if not name_only_parts:
            return "", ""

        head = f"[{self.name} 세부기준] "
        with_example_text = head + "; ".join(with_example_parts)
        name_only_text = head + "; ".join(name_only_parts)

        # 2) 길이 단계별로 고르기
        if len(with_example_text) <= max_chars:
            return with_example_text, ""
        if len(name_only_text) <= max_chars:
            return name_only_text, ""
        warning = f"{self.key} {grade} 세부기준 요약이 {len(name_only_text)}자라 앞 {max_chars}자만 씀"
        return name_only_text[:max_chars], warning

    #------------------------------------------------------------------
    # 조회 API(GET /policy/agency-criteria) 용 dict
    # -option : with_items:bool = 세부항목 목록까지 (default=False → 수만)
    #------------------------------------------------------------------
    def to_dict(self, with_items:bool=False) -> dict:
        result = {
            "key": self.key, "name": self.name, "source": self.source, "source_version": self.source_version,
            "source_url": self.source_url, "path": self.path, "fingerprint": self.fingerprint,
            "item_counts": self.item_counts(), "over_limit_items": list(self.over_limit_numbers),
            "warnings": list(self.warnings),
        }
        if with_items:
            items_by_number:dict = {}
            for number, criteria_items in self.item_counts().items():
                item_dicts:list = []
                for criteria_item in self.items_for(number):
                    item_dicts.append(criteria_item.to_dict())
                items_by_number[number] = item_dicts
            result["items"] = items_by_number
        return result


#------------------------------------------------------------------
# 기관 세부기준 파일 하나를 읽고 검사한다.
# -in : path:str = 'config/agency_criteria/seoul.yaml'
# -option : max_choices:int = '해당 없음' 포함 보기 상한 (default=10)
# -out: criteria:AgencyCriteria (실패면 None), error:str (성공이면 '')
#------------------------------------------------------------------
def load_agency_file(path:str, max_choices:int=DEFAULT_MAX_CHOICES):
    assert path, f'path is empty'

    # 1) 기관 키 = 파일 이름 (확장자 뺌)
    file_name = os.path.basename(path)
    key = os.path.splitext(file_name)[0]
    if not AGENCY_KEY_PATTERN.match(key):
        return None, f"{file_name}: 파일 이름(기관 키)은 영소문자 · 숫자 · '_' 만 쓸 수 있음"

    # 2) YAML 읽기
    try:
        with open(path, "r", encoding="utf-8") as source_file:
            data = yaml.safe_load(source_file)
    except Exception as e:
        return None, f"{file_name}: YAML 읽기 실패 ({type(e).__name__}: {e})"
    if not isinstance(data, dict):
        return None, f"{file_name}: 최상위가 사전(dict)이 아님"

    # 3) 머리 값 검사
    agency_value = str(data.get("AGENCY") or "").strip()
    if agency_value != key:
        return None, f"{file_name}: AGENCY({agency_value!r})가 파일 이름({key!r})과 다름"
    raw_items = data.get("ITEMS")
    if not isinstance(raw_items, dict) or not raw_items:
        return None, f"{file_name}: ITEMS 가 비었거나 사전이 아님"

    # 4) 호별 세부항목 검사
    items:Dict[str, List[CriteriaItem]] = {}
    seen_ids:list = []
    for raw_number, raw_list in raw_items.items():
        number = str(raw_number).strip()
        if number not in VALID_ITEM_NUMBERS:
            return None, f"{file_name}: 호 키 {raw_number!r} 는 1~8 이 아님"
        if not isinstance(raw_list, list):
            return None, f"{file_name}: {number}호 값이 목록이 아님"

        criteria_items:list = []
        for raw_entry in raw_list:
            criteria_item, entry_error = _parse_item(entry=raw_entry, number=number)
            if entry_error:
                return None, f"{file_name}: {number}호 — {entry_error}"
            if criteria_item.item_id in seen_ids:
                return None, f"{file_name}: 세부항목 ID {criteria_item.item_id} 가 겹침"
            seen_ids.append(criteria_item.item_id)
            criteria_items.append(criteria_item)
        items[number] = criteria_items

    # 5) 묶음 만들기 (보기 상한을 넘는 호는 안에서 경고로 표시)
    criteria = AgencyCriteria(
        key=key, name=str(data.get("NAME") or key), path=os.path.abspath(path), items=items,
        source=str(data.get("SOURCE") or ""), source_version=str(data.get("SOURCE_VERSION") or ""),
        source_url=str(data.get("SOURCE_URL") or ""), max_choices=max_choices,
    )
    return criteria, ""


#------------------------------------------------------------------
# 세부항목 항목 하나를 검사해 CriteriaItem 으로 (load_agency_file 안에서만 씀)
# -in : entry:dict = {ID, NAME, DESCRIPTION, EXAMPLES, DEFAULT_GRADE}, number:str = '6'
# -out: criteria_item:CriteriaItem (실패면 None), error:str
#------------------------------------------------------------------
def _parse_item(entry, number:str):
    if not isinstance(entry, dict):
        return None, "세부항목이 사전이 아님"

    item_id = str(entry.get("ID") or "").strip()
    name = str(entry.get("NAME") or "").strip()
    if not item_id:
        return None, "ID 가 비었음"
    if not item_id.startswith(f"{number}-"):
        return None, f"ID {item_id} 가 '{number}-' 로 시작하지 않음"
    if not name:
        return None, f"{item_id} 의 NAME 이 비었음"

    # 예시는 목록 또는 글 하나
    raw_examples = entry.get("EXAMPLES") or []
    examples:list = []
    if isinstance(raw_examples, str):
        examples.append(raw_examples.strip())
    elif isinstance(raw_examples, list):
        for example in raw_examples:
            example_text = str(example).strip()
            if example_text:
                examples.append(example_text)
    else:
        return None, f"{item_id} 의 EXAMPLES 가 목록이 아님"

    default_grade = str(entry.get("DEFAULT_GRADE") or "").strip().upper()
    if default_grade and default_grade not in VALID_GRADES:
        return None, f"{item_id} 의 DEFAULT_GRADE {default_grade!r} 는 C/S/O 가 아님"

    criteria_item = CriteriaItem(item_id=item_id, item_number=number, name=name,
                                 description=str(entry.get("DESCRIPTION") or "").strip(),
                                 examples=examples, default_grade=default_grade)
    return criteria_item, ""


#------------------------------------------------------------------
# 폴더의 기관 세부기준 파일을 모두 읽는다. (깨진 파일은 그 기관만 빼고 나머지는 적재)
#   => 폴더 바로 아래의 *.yaml · *.yml 만 (하위 폴더 · 심볼릭 링크 · '.' 으로 시작하는 파일 · *.draft.yaml 은 무시)
# -in : folder:str = 'config/agency_criteria'
# -option : max_choices:int = '해당 없음' 포함 보기 상한 (default=10)
# -out: agencies:dict = {'seoul': AgencyCriteria, …}, errors:dict = {'broken.yaml': '오류 설명', …}
#------------------------------------------------------------------
def load_agency_dir(folder:str, max_choices:int=DEFAULT_MAX_CHOICES):
    agencies:dict = {}
    errors:dict = {}
    if not folder or not os.path.isdir(folder):
        errors["(폴더)"] = f"세부기준 폴더가 없음: {folder}"
        return agencies, errors

    for file_name in sorted(os.listdir(folder)):
        # 1) 대상 파일만 고르기
        is_yaml = file_name.endswith(".yaml") or file_name.endswith(".yml")
        if not is_yaml or file_name.startswith("."):
            continue
        # [bong][2026-12-23] MD-030 : 자동 초안({기관}.draft.yaml)은 담당자가 승인하기 전이라 읽지 않음 (오류로도 세지 않음)
        if file_name.endswith(".draft.yaml") or file_name.endswith(".draft.yml"):
            continue
        full_path = os.path.join(folder, file_name)
        if os.path.islink(full_path) or not os.path.isfile(full_path):
            continue

        # 2) 읽기 (실패면 그 파일만 오류)
        criteria, error = load_agency_file(path=full_path, max_choices=max_choices)
        if error:
            errors[file_name] = error
            continue
        if criteria.key in agencies:
            errors[file_name] = f"기관 키 {criteria.key} 가 이미 적재됨 (.yaml · .yml 중복)"
            continue
        agencies[criteria.key] = criteria
    return agencies, errors
