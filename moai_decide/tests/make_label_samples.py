#----------------------------------------------------------------------
# MD-039 기존 라벨 시험 파일 만들기 (라벨 ID · 이름은 모두 지어낸 값)
# - 설치 : 없음 (tests/samples/label 의 작은 Office 파일에 속성만 끼워 넣음)
# - 실행 : cd moai_decide && .venv/bin/python tests/make_label_samples.py <만들 폴더>
#          => SC-001 용 30개(docx · xlsx · pptx 각 10)와 정답 manifest.json
# - 출처 : cli_decide/specs/MD-039-existing-label-read/spec.md
#----------------------------------------------------------------------

import json
import os
import sys
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.label.writer import (DEFAULT_CUSTOM_PART, _add_custom_relationship, _ensure_content_type,   # noqa: E402
                              build_custom_xml)

BASE_DIR = os.path.join(ROOT_DIR, "tests", "samples", "label")
BASE_FILES = {".docx": "보고서.docx", ".xlsx": "단가표.xlsx", ".pptx": "발표.pptx"}
ID_SECRET = "11111111-aaaa-4bbb-8ccc-000000000001"
ID_INTERNAL = "11111111-aaaa-4bbb-8ccc-000000000002"
ID_GENERAL = "11111111-aaaa-4bbb-8ccc-000000000003"
ID_PROJECT = "11111111-aaaa-4bbb-8ccc-000000000004"
MSIP_MAP = {"BY_ID": {ID_SECRET: "C"}, "BY_NAME": {"내부용": "S", "일반": "O"}}     # 시험용 매핑
NAME_OF = {ID_SECRET: "대외비", ID_INTERNAL: "내부용", ID_GENERAL: "일반", ID_PROJECT: "프로젝트-알파"}
GRADE_OF = {ID_SECRET: "C", ID_INTERNAL: "S", ID_GENERAL: "O", ID_PROJECT: None}
OWNER = "kim@corp.example"                 # 라벨을 붙인 사람 : 결과에 나오면 안 되는 값


# MSIP 라벨 하나의 속성들 (Office 가 쓰는 이름 그대로)
def msip_properties(label_id:str, enabled:bool = True, name:str = "") -> dict:
    head = f"MSIP_Label_{label_id}_"
    return {head + "Enabled": "true" if enabled else "false", head + "SetDate": "2026-11-02T09:10:00Z", head + "Method": "Standard",
            head + "Name": name or NAME_OF[label_id], head + "SiteId": "99999999-0000-4000-8000-000000000000", head + "Owner": OWNER}


# LabelInfo.xml (최신 Office)
def label_info_xml(label_id:str, enabled:str = "1", removed:str = "0") -> bytes:
    return (f'<?xml version="1.0" encoding="utf-8"?><clbl:labelList xmlns:clbl="http://schemas.microsoft.com/office/2020/mipLabelMetadata">'
            f'<clbl:label id="{{{label_id.upper()}}}" enabled="{enabled}" method="Privileged" siteId="{{9}}" removed="{removed}"/></clbl:labelList>').encode()


#------------------------------------------------------------------
# 바탕 파일에 속성을 넣은 새 파일을 만든다.
# -in : path:str = '/tmp/계약서.docx', properties:dict = {속성 이름: 값}
# -option : custom_xml:bytes = custom.xml 을 통째로 바꿀 때 (깨진 XML 시험), label_info:bytes = LabelInfo.xml
#------------------------------------------------------------------
def make_file(path:str, properties:dict = None, custom_xml:bytes = b"", label_info:bytes = b""):
    base_path = os.path.join(BASE_DIR, BASE_FILES[os.path.splitext(path)[1]])
    if properties and not custom_xml:
        custom_xml = build_custom_xml(existing_xml=None, properties=properties)
    with zipfile.ZipFile(base_path) as base_zip, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as new_zip:
        for name in base_zip.namelist():
            content = base_zip.read(name)
            if custom_xml and name == "_rels/.rels":
                content = _add_custom_relationship(content, DEFAULT_CUSTOM_PART)
            if custom_xml and name == "[Content_Types].xml":
                content = _ensure_content_type(content, DEFAULT_CUSTOM_PART)
            new_zip.writestr(name, content)
        if custom_xml:
            new_zip.writestr(DEFAULT_CUSTOM_PART, custom_xml)
        if label_info:
            new_zip.writestr("docMetadata/LabelInfo.xml", label_info)


#------------------------------------------------------------------
# SC-001 파일 30개 : 형식 3 × 경우 10
# -out: manifest:list = [{'path', 'expected': [[라벨ID, 이름, 등급], …]}]
#------------------------------------------------------------------
def make_all(out_dir:str) -> list:
    def expect(*label_ids) -> list:
        return [[label_id, NAME_OF[label_id], GRADE_OF[label_id]] for label_id in label_ids]
    cases = [
        ("대외비", msip_properties(ID_SECRET), b"", expect(ID_SECRET)),
        ("내부용", msip_properties(ID_INTERNAL), b"", expect(ID_INTERNAL)),
        ("일반", msip_properties(ID_GENERAL), b"", expect(ID_GENERAL)),
        ("매핑없음", msip_properties(ID_PROJECT), b"", expect(ID_PROJECT)),
        ("꺼진라벨", msip_properties(ID_SECRET, enabled=False), b"", []),
        ("꺼진것과켜진것", {**msip_properties(ID_SECRET, enabled=False), **msip_properties(ID_GENERAL)}, b"", expect(ID_GENERAL)),
        ("둘다켜짐", {**msip_properties(ID_INTERNAL), **msip_properties(ID_GENERAL)}, b"", expect(ID_INTERNAL, ID_GENERAL)),
        ("ID가이름보다먼저", msip_properties(ID_SECRET, name="일반"), b"", [[ID_SECRET, "일반", "C"]]),
        ("LabelInfo만", {}, label_info_xml(ID_SECRET), [[ID_SECRET, None, "C"]]),
        ("라벨없음", {}, b"", []),
    ]
    manifest:list = []
    for extension in BASE_FILES:
        for name, properties, label_info, expected in cases:
            path = os.path.join(out_dir, name + extension)
            make_file(path=path, properties=properties, label_info=label_info)
            manifest.append({"path": path, "expected": expected})
    return manifest


if __name__ == "__main__":
    assert len(sys.argv) == 2, '만들 폴더를 적으세요'
    os.makedirs(sys.argv[1], exist_ok=True)
    made = make_all(sys.argv[1])
    with open(os.path.join(sys.argv[1], "manifest.json"), "w", encoding="utf-8") as manifest_file:
        json.dump(made, manifest_file, ensure_ascii=False, indent=1)
    print(f"*라벨 시험 파일 {len(made)}개 => {sys.argv[1]}")
