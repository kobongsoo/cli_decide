#----------------------------------------------------------------------
# 파일에 이미 붙어 있는 라벨 읽기 (MD-039) — MS 보안 라벨(MSIP) · 이전 Moai 라벨
# - 설치 : 없음 (표준 라이브러리)
# - 실행 : 서버(app.py _attach_existing_labels)가 판정 뒤 · 검토 규칙 앞에서 부른다
# - 출처 : cli_decide/specs/MD-039-existing-label-read/spec.md
#----------------------------------------------------------------------
# 어디서 읽나 :
#   1) docProps/custom.xml 의 'MSIP_Label_<라벨ID>_Enabled · _Name · _Method · _SetDate' 속성
#   2) docMetadata/LabelInfo.xml (최신 Office 가 쓰는 자리. 이름은 없고 라벨 ID 만 있음)
#   3) docProps/custom.xml 의 'Moai*' 속성 (MD-002 사본) · ADS · 사이드카 꼬리표
# 지키는 것 :
#   => 원본은 읽기만 한다. 압축을 풀지 않고 필요한 조각 하나씩만 읽는다 (조각 크기 상한)
#   => 정해진 칸만 돌려준다. 라벨 속성에는 붙인 사람 · 조직 ID 도 들어 있는데 그것은 넣지 않는다 (FR-011)
#   => 라벨은 참고다. 등급 · 확률은 바꾸지 않는다. 서명이 틀린 Moai 라벨은 견주지 않는다
#----------------------------------------------------------------------
# 호출 예시
# from src.label.reader import read_existing_labels, compare_labels
# labels, note = read_existing_labels(path='/a/계약서.docx', label_settings=settings['EXISTING_LABEL'], label_keys={})
# labels, label_grade = compare_labels(labels=labels, final_code='S')
#----------------------------------------------------------------------

import json
import os
import re
import zipfile
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree

from src.label.bundle import GRADE_CODES, file_sha256, verify_bundle
from src.label.tag import read_tag
from src.label.writer import (BUNDLE_ONLY_PROPERTIES, CUSTOM_PROPS_NS, MOAI_PROPERTY_PREFIX, OFFICE_EXTENSIONS, _find_custom_part, build_copy_properties,
                              detect_protected, join_long_properties)   # [bong][2026-12-30] MD-046 join_long_properties

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_EXISTING_LABEL_SETTINGS = {
    "ENABLED": False,
    "FORMATS": list(OFFICE_EXTENSIONS),
    "MAX_PART_BYTES": 1024 * 1024,
    "READ_MOAI": True,
    "READ_MOAI_TAG": False,
    "MSIP_MAP": {"BY_ID": {}, "BY_NAME": {}},
}
LABEL_INFO_PART = "docMetadata/LabelInfo.xml"
MSIP_PATTERN = re.compile(r"^MSIP_Label_([0-9A-Fa-f-]{36})_(Enabled|Name|Method|SetDate)$")
MAX_TEXT_CHARS = 200                     # 라벨 이름 등 한 칸의 최대 글자
GRADE_RANK = {"O": 0, "S": 1, "C": 2}

SOURCE_MSIP = "msip"
SOURCE_MOAI = "moai"
SOURCE_MOAI_TAG = "moai_tag"

NOTE_NOT_OFFICE = "not_office"           # 읽을 수 있는 형식이 아님
NOTE_URL_INPUT = "url_input"             # 주소로 받은 문서 (1단계는 로컬 파일만)
NOTE_PROTECTED = "protected"             # 암호 · DRM
NOTE_TOO_LARGE = "too_large"             # 라벨 조각이 상한보다 큼
NOTE_BAD_XML = "bad_xml"                 # 깨졌거나 위험한 XML
NOTE_READ_ERROR = "read_error"


#------------------------------------------------------------------
# 라벨 조각을 읽지 못한 이유를 나르는 예외 (note 값)
#------------------------------------------------------------------
class LabelPartError(Exception):
    def __init__(self, note:str):
        super().__init__(note)
        self.note = note


#------------------------------------------------------------------
# 설정을 기본값과 합치고 틀린 매핑을 알려 준다.
# -in : settings:dict = settings.yaml 전체
# -out: label_settings:dict = 라벨 ID 는 소문자 · 중괄호 없음으로 맞춘 설정
# -out: warnings:list = ["켜져 있지만 매핑이 0건 …"] (꺼져 있으면 빈 목록)
#------------------------------------------------------------------
def merge_existing_label_settings(settings:Optional[dict]) -> Tuple[dict, List[str]]:
    label_settings = dict(DEFAULT_EXISTING_LABEL_SETTINGS)
    for key, value in ((settings or {}).get("EXISTING_LABEL") or {}).items():
        if value is not None:
            label_settings[key] = value

    warnings:List[str] = []
    given_map = label_settings["MSIP_MAP"] or {}
    clean_map:Dict[str, dict] = {"BY_ID": {}, "BY_NAME": {}}
    for map_key in clean_map:
        for name, grade in (given_map.get(map_key) or {}).items():
            if grade not in GRADE_CODES:
                warnings.append(f"EXISTING_LABEL.MSIP_MAP.{map_key} 의 '{name}' 등급은 C · S · O 중 하나여야 합니다: {grade}")
                continue
            clean_name = _clean_id(str(name)) if map_key == "BY_ID" else str(name).strip()
            clean_map[map_key][clean_name] = grade
    label_settings["MSIP_MAP"] = clean_map

    if not label_settings["ENABLED"]:
        return label_settings, []
    if not clean_map["BY_ID"] and not clean_map["BY_NAME"]:
        warnings.append("EXISTING_LABEL 이 켜져 있지만 MSIP_MAP 매핑이 0건이라 MS 보안 라벨을 등급과 견주지 못합니다")
    return label_settings, warnings


# '{ABCD-…}' → 'abcd-…'
def _clean_id(label_id:str) -> str:
    return label_id.strip().strip("{}").lower()


#------------------------------------------------------------------
# zip 안의 XML 조각 하나를 안전하게 읽는다.
#   => DOCTYPE · ENTITY 가 있으면 파싱하지 않음 (작은 파일이 메모리에서 수 GB 로 불어나는 '엔티티 폭탄' 방지)
# -in : office_zip:ZipFile, part_name:str = 'docProps/custom.xml', max_bytes:int = 상한
# -out: xml_bytes:bytes (조각이 없으면 b"")
#------------------------------------------------------------------
def _read_xml_part(office_zip:zipfile.ZipFile, part_name:str, max_bytes:int) -> bytes:
    if part_name not in office_zip.namelist():
        return b""
    # 적힌 크기를 믿지 않고 상한보다 1바이트 더 읽어 봄 (크기를 속인 압축 대비)
    with office_zip.open(part_name) as part_file:
        xml_bytes = part_file.read(max_bytes + 1)
    if len(xml_bytes) > max_bytes:
        raise LabelPartError(NOTE_TOO_LARGE)
    plain_bytes = xml_bytes.replace(b"\x00", b"").upper()       # UTF-16 으로 써도 찾도록 0 바이트를 뺌
    if b"<!DOCTYPE" in plain_bytes or b"<!ENTITY" in plain_bytes:
        raise LabelPartError(NOTE_BAD_XML)
    return xml_bytes


#------------------------------------------------------------------
# custom.xml 의 속성을 모두 읽는다.
# -out: properties:dict = {'MSIP_Label_…_Name': '일반', 'MoaiGrade': 'S', …}
#------------------------------------------------------------------
def _read_custom_properties(office_zip:zipfile.ZipFile, max_bytes:int) -> dict:
    properties:dict = {}
    rels_xml = _read_xml_part(office_zip=office_zip, part_name="_rels/.rels", max_bytes=max_bytes)
    custom_part = _find_custom_part(rels_xml) if rels_xml else ""
    if not custom_part:
        return properties
    custom_xml = _read_xml_part(office_zip=office_zip, part_name=custom_part, max_bytes=max_bytes)
    if not custom_xml:
        return properties
    for property_element in ElementTree.fromstring(custom_xml).findall(f"{{{CUSTOM_PROPS_NS}}}property"):
        value_text = ""
        for value_element in property_element:
            value_text = value_element.text or ""
        properties[property_element.get("name", "")] = value_text
    return properties


#------------------------------------------------------------------
# MSIP 라벨을 라벨 ID 별로 묶는다. (FR-002, 켜진 라벨만)
# -in : properties:dict = custom.xml 속성, label_info_xml:bytes = LabelInfo.xml (없으면 b"")
# -in : msip_map:dict = {'BY_ID': {…}, 'BY_NAME': {…}}
# -out: labels:list = [{'source': 'msip', 'label_id', 'name', 'method', 'set_at', 'grade'}]
#------------------------------------------------------------------
def _msip_labels(properties:dict, label_info_xml:bytes, msip_map:dict) -> List[dict]:
    fields_of_id:Dict[str, dict] = {}

    # 1) custom.xml
    for property_name, value in properties.items():
        found = MSIP_PATTERN.match(property_name)
        if found is not None:
            fields_of_id.setdefault(_clean_id(found.group(1)), {})[found.group(2)] = value.strip()

    # 2) LabelInfo.xml : custom.xml 에 없는 라벨만 더함 (같은 ID 면 이름이 있는 custom.xml 쪽이 자세함)
    if label_info_xml:
        for element in ElementTree.fromstring(label_info_xml).iter():
            is_label = element.tag.rsplit("}", 1)[-1] == "label"
            if not is_label or not element.get("id"):
                continue
            is_removed = element.get("removed", "0").lower() in ("1", "true")
            is_enabled = element.get("enabled", "0").lower() in ("1", "true") and not is_removed
            fields_of_id.setdefault(_clean_id(element.get("id")), {"Enabled": str(is_enabled), "Method": element.get("method", "")})

    # 3) 켜진 라벨만, 등급은 라벨 ID 먼저 · 이름 다음
    labels:List[dict] = []
    for label_id, fields in fields_of_id.items():
        if fields.get("Enabled", "").lower() != "true":
            continue
        name = fields.get("Name", "")[:MAX_TEXT_CHARS]
        grade = msip_map["BY_ID"].get(label_id) or msip_map["BY_NAME"].get(name)
        labels.append({"source": SOURCE_MSIP, "label_id": label_id, "name": name or None,
                       "method": fields.get("Method", "")[:MAX_TEXT_CHARS] or None,
                       "set_at": fields.get("SetDate", "")[:MAX_TEXT_CHARS] or None, "grade": grade})
    return labels


#------------------------------------------------------------------
# 이전 Moai 라벨 하나를 정리한다. (서명 확인 포함)
# -in : source:str = 'moai' | 'moai_tag', bundle:dict = 라벨 묶음, label_keys:dict = {'k1': '비밀값'}
# -option : properties:dict = 사본의 Moai* 속성 (묶음과 다르게 고쳤는지 봄)
# -out: label:dict = {'source', 'grade', 'policy_version', 'decided_at', 'signature': 'valid'|'invalid'|'unknown_key'}
#------------------------------------------------------------------
def _moai_label(source:str, bundle, label_keys:dict, properties:Optional[dict] = None) -> dict:
    is_valid, reason = verify_bundle(bundle=bundle, keys=label_keys)
    signature = "valid" if is_valid else "invalid"
    if reason == "unknown_key":
        signature = "unknown_key"                       # 위조가 아니라 이 서버에 키가 없는 것
    if not isinstance(bundle, dict):
        bundle = {}

    # 보이는 속성(MoaiGrade 등)만 손으로 고친 경우 : 서명된 묶음과 달라지므로 위조로 봄
    if properties is not None and is_valid:
        for property_name, signed_value in build_copy_properties(bundle).items():
            # [bong][2026-12-30] MD-046 : Word 애드인은 묶음에만 두는 값을 따로 쓰지 않음 => 없는 것은 넘어감
            if property_name in BUNDLE_ONLY_PROPERTIES and property_name not in properties:
                continue
            if properties.get(property_name, "") != signed_value:
                signature = "invalid"

    grade = (properties or {}).get("MoaiGrade") or bundle.get("grade")
    return {"source": source, "grade": grade if grade in GRADE_CODES else None,
            "policy_version": str(bundle.get("policy_version") or "")[:MAX_TEXT_CHARS] or None,
            "decided_at": str(bundle.get("decided_at") or "")[:MAX_TEXT_CHARS] or None, "signature": signature}


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : Moai* 속성 묶음을 읽고 서명을 확인한다. (파일에서 읽은 것 · Word 작업창이 보낸 것 모두)
#   => Word 애드인은 긴 값을 나눠 쓰므로 먼저 이어 붙인다
# -out: label:dict = _moai_label 결과
#------------------------------------------------------------------
def read_moai_properties(properties:dict, label_keys:dict) -> dict:
    joined = join_long_properties(properties)
    try:
        bundle = json.loads(joined.get("MoaiLabelJson", ""))
    except (ValueError, RecursionError):
        bundle = {}                                      # 묶음이 깨졌으면 서명 확인에서 invalid 가 됨
    return _moai_label(source=SOURCE_MOAI, bundle=bundle, label_keys=label_keys, properties=joined)


#------------------------------------------------------------------
# 파일에 이미 붙은 라벨을 읽는다. => 실패해도 예외를 내지 않는다 (분류를 막지 않음, FR-012)
# -in : path:str = '/a/계약서.docx'
# -in : label_settings:dict = merge_existing_label_settings 결과
# -in : label_keys:dict = {'k1': '비밀값'} (Moai 라벨 서명 확인용)
# -option : tag_settings:dict = {'stream_name', 'sidecar_suffix'} (READ_MOAI_TAG 일 때)
# -out: labels:list = 아직 relation 이 없는 라벨들 (없으면 [])
# -out: note:str|None = 읽지 못한 이유 (다 읽었으면 None)
#------------------------------------------------------------------
def read_existing_labels(path:str, label_settings:dict, label_keys:dict, tag_settings:Optional[dict] = None) -> Tuple[List[dict], Optional[str]]:
    labels:List[dict] = []
    note:Optional[str] = None
    try:
        # 1) 옆에 붙은 꼬리표 (형식과 상관없음)
        if label_settings["READ_MOAI_TAG"] and tag_settings:
            bundle, _tag_source = read_tag(path=path, stream_name=tag_settings["stream_name"], sidecar_suffix=tag_settings["sidecar_suffix"])
            if bundle is not None:
                label = _moai_label(source=SOURCE_MOAI_TAG, bundle=bundle, label_keys=label_keys)
                # 꼬리표를 붙인 뒤 파일이 바뀌었거나 다른 파일의 꼬리표면 믿지 않음
                if label["signature"] == "valid" and bundle.get("content_sha256") != file_sha256(path):
                    label["content_changed"] = True
                labels.append(label)

        # 2) Office 파일 안
        extension = os.path.splitext(path)[1].lower()
        is_readable = extension in OFFICE_EXTENSIONS and extension in label_settings["FORMATS"]
        if not is_readable:
            return labels, NOTE_NOT_OFFICE
        is_protected, _reason = detect_protected(path)
        if is_protected:
            return labels, NOTE_PROTECTED

        max_bytes = int(label_settings["MAX_PART_BYTES"])
        with zipfile.ZipFile(path) as office_zip:
            properties = _read_custom_properties(office_zip=office_zip, max_bytes=max_bytes)
            label_info_xml = _read_xml_part(office_zip=office_zip, part_name=LABEL_INFO_PART, max_bytes=max_bytes)
        labels += _msip_labels(properties=properties, label_info_xml=label_info_xml, msip_map=label_settings["MSIP_MAP"])

        has_moai = any(name.startswith(MOAI_PROPERTY_PREFIX) for name in properties)
        if label_settings["READ_MOAI"] and has_moai:
            labels.append(read_moai_properties(properties=properties, label_keys=label_keys))   # [bong][2026-12-30] MD-046 함수로 뺌
    except LabelPartError as e:
        note = e.note
    except ElementTree.ParseError:
        note = NOTE_BAD_XML
    except Exception as e:
        print(f"[warn]read_existing_labels=>{type(e).__name__}")   # 예외 글에 라벨 값이 섞일 수 있어 종류만
        note = NOTE_READ_ERROR
    return labels, note


#------------------------------------------------------------------
# 라벨마다 최종 등급과의 관계를 붙인다. (FR-004)
#   higher = 기존 라벨이 더 높음 | lower = 더 낮음 | same | unmapped = 등급을 모름 | untrusted = 서명을 믿을 수 없음
# -in : labels:list = read_existing_labels 결과, final_code:str = 'S'
# -out: compared:list = relation 이 붙은 새 목록
# -out: label_grade:str|None = 견줄 수 있는 라벨 중 가장 높은 등급 (없으면 None)
#------------------------------------------------------------------
def compare_labels(labels:List[dict], final_code:str) -> Tuple[List[dict], Optional[str]]:
    assert final_code in GRADE_RANK, f'final_code is wrong: {final_code}'
    compared:List[dict] = []
    label_grade:Optional[str] = None
    for label in labels:
        grade = label.get("grade")
        is_untrusted = label.get("signature", "valid") != "valid" or bool(label.get("content_changed"))
        if is_untrusted:
            relation = "untrusted"
        elif grade is None:
            relation = "unmapped"
        elif GRADE_RANK[grade] > GRADE_RANK[final_code]:
            relation = "higher"
        elif GRADE_RANK[grade] < GRADE_RANK[final_code]:
            relation = "lower"
        else:
            relation = "same"
        compared.append({**label, "relation": relation})

        is_comparable = relation in ("higher", "lower", "same")
        if is_comparable and (label_grade is None or GRADE_RANK[grade] > GRADE_RANK[label_grade]):
            label_grade = grade
    return compared, label_grade
