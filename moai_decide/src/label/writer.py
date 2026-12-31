#----------------------------------------------------------------------
# moai_decide 등급 라벨 사본 기록 — Office 사용자 정의 속성 · PDF XMP
# - 설치 : pip install pikepdf  (PDF 만. Office 는 표준 zipfile · xml 로 custom.xml 만 바꿈)
# - 실행 : from src.label.writer import write_copy, read_copy_properties, detect_protected
# - 출처 : specs/MD-002-label-writeback (US2, FR-004 · FR-005, plan.md 결정 2 · 위험과 대책)
#----------------------------------------------------------------------
# 원칙 :
#   - 원본은 '읽기만' 한다. 사본은 출력 폴더에 새 파일로 만든다.
#   - Office(docx · xlsx · pptx) : zip 안의 다른 항목은 바이트 그대로 복사하고 docProps/custom.xml 만 새로 쓴다.
#     (python-docx 등으로 열었다 저장하면 서식이 바뀔 수 있어 저수준 zip 편집을 씀)
#     이미 있는 사용자 정의 속성(예: MS 보안 라벨 MSIP_Label_*)은 그대로 두고, 'Moai' 로 시작하는 속성만 바꾼다.
#   - PDF : pikepdf 로 XMP 메타데이터에 moai 네임스페이스 속성을 넣고 새 파일로 저장.
#   - 암호화 · DRM 이 의심되면(Office 인데 zip 이 아님, PDF 암호화) 사본을 만들지 않는다 → 부르는 쪽이 보조 꼬리표로.
#
# 사본에 넣는 속성 (Office 사용자 정의 속성 이름 = PDF XMP moai: 이름) :
#   MoaiGrade(C/S/O) · MoaiLabel(critical/secure/open) · MoaiPolicyItem(추정 호수, 없으면 범위)
#   MoaiDocId · MoaiContentSha256(원본 본문 해시) · MoaiPolicyVersion · MoaiDecidedAt
#   MoaiKeyId · MoaiLabelSig(서명) · MoaiLabelJson(라벨 묶음 전체 JSON — 검증용)
#----------------------------------------------------------------------
# 호출 예시
# ok, message = write_copy(source_path='/a/보고서.docx', output_path='/out/보고서.S.25b8eec0.docx', bundle=bundle)
# properties = read_copy_properties('/out/보고서.S.25b8eec0.docx')
# => {'MoaiGrade': 'S', 'MoaiPolicyItem': '6', 'MoaiLabelSig': '…', ...}
#----------------------------------------------------------------------

import json
import os
import re
import tempfile
import xml.etree.ElementTree as ElementTree
import zipfile
from typing import Optional, Tuple


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
OFFICE_EXTENSIONS = [".docx", ".xlsx", ".pptx"]   # 사본 속성을 넣을 수 있는 Office 형식
PDF_EXTENSIONS = [".pdf"]                          # 사본 속성을 넣을 수 있는 PDF 형식
# [bong][2026-12-16] MD-011 : 컨테이너(압축 · 메일)는 안을 고쳐 다시 묶지 않는다 (원본 변경 · 서명 깨짐, spec Edge Cases)
#   => 라벨은 겉 파일에만 보조 꼬리표(ADS · 사이드카)로. 안 항목은 결과 저장소에 따로 저장하지 않으므로 라벨 대상도 아님 (FR-009)
CONTAINER_EXTENSIONS = [".zip", ".7z", ".eml", ".msg"]

# OOXML 이름공간 · 형식
CUSTOM_PROPS_NS = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
VT_NS = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
PACKAGE_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CUSTOM_PROPS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties"
CUSTOM_PROPS_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.custom-properties+xml"
CUSTOM_PROPS_FMTID = "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}"   # 사용자 정의 속성의 고정 형식 id (Office 규격)
DEFAULT_CUSTOM_PART = "docProps/custom.xml"                     # custom.xml 이 없을 때 새로 만들 위치

# PDF XMP 이름공간 (moai 전용)
MOAI_XMP_NS = "https://moai.local/ns/label/1.0/"
MOAI_XMP_PREFIX = "moai"

MOAI_PROPERTY_PREFIX = "Moai"   # 우리가 넣는 속성 이름 앞머리 (이것만 바꾸고 나머지 속성은 손대지 않음)
MAX_PROPERTY_CHARS = 250      # [bong][2026-12-30] MD-046 : Word 속성 글 한도 255자보다 조금 짧게
# [bong][2026-12-30] MD-046 : 서명된 묶음에도 있어 문서에 따로 쓰지 않아도 되는 속성 (없는 것은 괜찮고, 있는데 다르면 위조로 봄)
BUNDLE_ONLY_PROPERTIES = ("MoaiPolicyItem", "MoaiDocId", "MoaiContentSha256", "MoaiPolicyVersion", "MoaiDecidedAt", "MoaiKeyId")

# ElementTree 로 다시 쓸 때 'ns0:' 대신 원래 접두사를 쓰도록 등록
ElementTree.register_namespace("", CUSTOM_PROPS_NS)
ElementTree.register_namespace("vt", VT_NS)


#------------------------------------------------------------------
# 라벨 묶음에서 사본에 넣을 속성 dict 를 만든다.
# -in : bundle:dict = 서명된 라벨 묶음
# -out: properties:dict = {'MoaiGrade': 'S', 'MoaiPolicyItem': '6', ...} (값은 모두 문자열)
#------------------------------------------------------------------
def build_copy_properties(bundle:dict) -> dict:
    # 세부 호수 추정이 있으면 그것(예: '6'), 없으면 범위(예: '5~8')
    policy_item = bundle.get("estimated_item") or bundle.get("policy_item") or ""

    properties = {
        "MoaiGrade": bundle.get("grade") or "",
        "MoaiLabel": bundle.get("label") or "",
        "MoaiPolicyItem": str(policy_item),
        "MoaiDocId": bundle.get("doc_id") or "",
        "MoaiContentSha256": bundle.get("content_sha256") or "",
        "MoaiPolicyVersion": bundle.get("policy_version") or "",
        "MoaiDecidedAt": bundle.get("decided_at") or "",
        "MoaiKeyId": bundle.get("key_id") or "",
        "MoaiLabelSig": bundle.get("signature") or "",
        "MoaiLabelJson": json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
    }
    return properties


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : Word 작업창이 쓸 속성만 남긴다.
#   => Word 는 날짜처럼 생긴 글(MoaiDecidedAt)을 날짜 형식으로 바꿔 저장해, 다시 읽으면 서명한 값과 달라진다 (윈도우 Word 16 시험).
#      판 번호 · 호수 · 키 이름도 날짜나 수로 보일 수 있어 함께 뺀다. 모두 서명된 묶음(MoaiLabelJson) 안에 있어 잃는 것은 없다
# -in : properties:dict = build_copy_properties() 결과
# -out: kept:dict = {'MoaiGrade': 'S', 'MoaiLabel': 'secure', 'MoaiLabelSig': '…', 'MoaiLabelJson': '…'}
#------------------------------------------------------------------
def drop_bundle_only_properties(properties:dict) -> dict:
    kept:dict = {}
    for name, value in properties.items():
        if name not in BUNDLE_ONLY_PROPERTIES:
            kept[name] = value
    return kept


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : 긴 속성 값을 여러 속성으로 나눈다. (Word 데스크톱은 사용자 지정 속성 글을 255자에서 자름)
#   => 출처 : https://learn.microsoft.com/en-us/javascript/api/word/word.customproperty
#   => 'MoaiLabelJson' 이 600자면 MoaiLabelJson · MoaiLabelJson_2 · MoaiLabelJson_3. 빈 값은 뺀다 (읽는 쪽은 빈 값과 없는 값을 같게 봄)
# -in : properties:dict = build_copy_properties() 결과
# -out: split:dict = 값이 모두 MAX_PROPERTY_CHARS 이하인 속성
#------------------------------------------------------------------
def split_long_properties(properties:dict) -> dict:
    split:dict = {}
    for name, value in properties.items():
        pieces:list = []
        piece = ""
        piece_units:int = 0
        for character in value:
            units = 2 if ord(character) > 0xFFFF else 1      # Word 는 16비트 단위로 셈 (그림 글자는 두 칸)
            if piece_units + units > MAX_PROPERTY_CHARS:
                pieces.append(piece)
                piece = ""
                piece_units = 0
            piece += character
            piece_units += units
        if piece:
            pieces.append(piece)
        for index, text in enumerate(pieces):
            split[name if index == 0 else f"{name}_{index + 1}"] = text
    return split


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : 나뉜 속성을 이어 붙인다. (나뉘지 않은 속성은 그대로)
# -in : properties:dict = 파일에서 읽은 속성 (다른 프로그램의 속성이 섞여 있어도 됨)
# -out: joined:dict = 'MoaiLabelJson_2' 같은 조각이 앞 속성에 합쳐진 속성
#------------------------------------------------------------------
def join_long_properties(properties:dict) -> dict:
    joined = dict(properties)
    for name in properties:
        if not name.startswith(MOAI_PROPERTY_PREFIX) or name.rpartition("_")[2].isdigit():
            continue
        index = 2
        while f"{name}_{index}" in joined:                   # 번호가 끊기면 거기까지만 (모자라면 서명 확인에서 걸림)
            joined[name] += joined.pop(f"{name}_{index}")
            index += 1
    return joined


#------------------------------------------------------------------
# 암호화 · DRM 이 걸린 파일인지 간단히 판단한다. (걸렸으면 사본을 만들지 않음)
# => Office : 정상 OOXML 은 zip 이고 [Content_Types].xml 이 있다. 암호화된 Office · 국내 DRM 감싼 파일은 zip 이 아니다.
# => PDF   : pikepdf 로 열 때 암호 오류이거나 is_encrypted 면 보호된 것으로 본다.
# -in : path:str = '/a/보고서.docx'
# -out: is_protected:bool = True 면 보호(사본 기록 안 함)
# -out: reason:str = 판단 이유
#------------------------------------------------------------------
def detect_protected(path:str) -> Tuple[bool, str]:
    extension = os.path.splitext(path)[1].lower()

    #-------------------------------------------------------------------
    # Office
    #-------------------------------------------------------------------
    if extension in OFFICE_EXTENSIONS:
        if not zipfile.is_zipfile(path):
            return True, "Office 파일인데 zip 형식이 아님 (암호화 · DRM 의심)"
        try:
            with zipfile.ZipFile(path) as office_zip:
                if "[Content_Types].xml" not in office_zip.namelist():
                    return True, "OOXML 구성 파일([Content_Types].xml)이 없음 (DRM 의심)"
        except Exception as e:
            return True, f"zip 을 열 수 없음 ({e})"
        return False, ""

    #-------------------------------------------------------------------
    # PDF
    #-------------------------------------------------------------------
    if extension in PDF_EXTENSIONS:
        try:
            import pikepdf   # pip install pikepdf
        except Exception:
            return True, "pikepdf 가 설치되지 않아 PDF 사본을 만들 수 없음"
        try:
            with pikepdf.open(path) as pdf:
                if pdf.is_encrypted:
                    return True, "암호화된 PDF"
        except pikepdf.PasswordError:
            return True, "암호가 걸린 PDF"
        except Exception as e:
            return True, f"PDF 를 열 수 없음 ({e})"
        return False, ""

    return True, f"사본 기록을 지원하지 않는 형식 ({extension})"


#------------------------------------------------------------------
# 사본을 만든다. (형식에 따라 Office · PDF 로 나눔) — 원본은 읽기만 함
# -in : source_path:str = '/a/보고서.docx'
# -in : output_path:str = '/out/보고서.S.25b8eec0.docx' (이미 있으면 덮어씀)
# -in : bundle:dict = 서명된 라벨 묶음
# -out: ok:bool = True 면 성공
# -out: message:str = 실패 이유
#------------------------------------------------------------------
def write_copy(source_path:str, output_path:str, bundle:dict) -> Tuple[bool, str]:
    assert source_path, f'source_path is empty'
    assert output_path, f'output_path is empty'
    assert os.path.abspath(source_path) != os.path.abspath(output_path), f'output_path must differ from source_path'

    extension = os.path.splitext(source_path)[1].lower()
    properties = build_copy_properties(bundle=bundle)

    # 임시 파일에 먼저 쓰고 다 되면 이름을 바꿈 → 중간에 실패해도 반쯤 쓴 사본이 남지 않음
    output_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_dir, exist_ok=True)
    temp_handle, temp_path = tempfile.mkstemp(prefix=".moai_copy_", suffix=extension, dir=output_dir)
    os.close(temp_handle)

    try:
        if extension in CONTAINER_EXTENSIONS:   # [bong][2026-12-16] MD-011 컨테이너는 사본을 만들지 않음
            ok, message = False, f"컨테이너({extension})는 사본에 기록하지 않습니다 — 겉 파일 꼬리표(ADS · 사이드카)만 씁니다"
        elif extension in OFFICE_EXTENSIONS:
            ok, message = write_copy_office(source_path=source_path, output_path=temp_path, properties=properties)
        elif extension in PDF_EXTENSIONS:
            ok, message = write_copy_pdf(source_path=source_path, output_path=temp_path, properties=properties)
        else:
            ok, message = False, f"사본 기록을 지원하지 않는 형식 ({extension})"

        if ok:
            os.replace(temp_path, output_path)   # 같은 폴더 안 이름 바꾸기 → 한 번에 바뀜
        return ok, message
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)   # 실패했을 때 임시 파일 정리


#------------------------------------------------------------------
# custom.xml 을 만들거나 고친다. (Moai* 속성만 바꾸고 나머지는 그대로)
# -in : existing_xml:Optional[bytes] = 원래 custom.xml 내용 (없으면 None)
# -in : properties:dict = 넣을 Moai* 속성
# -out: new_xml:bytes = 새 custom.xml
#------------------------------------------------------------------
def build_custom_xml(existing_xml:Optional[bytes], properties:dict) -> bytes:
    property_tag = f"{{{CUSTOM_PROPS_NS}}}property"
    lpwstr_tag = f"{{{VT_NS}}}lpwstr"

    # 1) 원래 문서 읽기 (없으면 빈 Properties)
    if existing_xml:
        root = ElementTree.fromstring(existing_xml)
    else:
        root = ElementTree.Element(f"{{{CUSTOM_PROPS_NS}}}Properties")

    # 2) 원래 있던 Moai* 속성 지우기 (다시 기록하면 최신 값으로 바뀌도록), 남은 pid 중 가장 큰 값 찾기
    max_pid:int = 1   # 사용자 정의 속성 pid 는 2 부터 (Office 규격)
    for property_element in list(root.findall(property_tag)):
        property_name = property_element.get("name", "")
        if property_name.startswith(MOAI_PROPERTY_PREFIX):
            root.remove(property_element)
            continue
        try:
            max_pid = max(max_pid, int(property_element.get("pid", "1")))
        except ValueError:
            pass

    # 3) Moai* 속성 추가 (모두 문자열 lpwstr)
    next_pid = max_pid + 1
    for property_name, property_value in properties.items():
        property_element = ElementTree.SubElement(root, property_tag, {
            "fmtid": CUSTOM_PROPS_FMTID,
            "pid": str(next_pid),
            "name": property_name,
        })
        value_element = ElementTree.SubElement(property_element, lpwstr_tag)
        value_element.text = str(property_value)
        next_pid = next_pid + 1

    body = ElementTree.tostring(root, encoding="utf-8")   # xml 선언 없이 본문만 (아래에서 standalone 선언을 붙임)
    if body.startswith(b"<?xml"):
        body = body.split(b"?>", 1)[1].lstrip()
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + body


#------------------------------------------------------------------
# _rels/.rels 에서 custom-properties 관계의 대상 경로를 찾는다.
# -in : rels_xml:bytes = _rels/.rels 내용
# -out: target:str = 'docProps/custom.xml' (없으면 "")
#------------------------------------------------------------------
def _find_custom_part(rels_xml:bytes) -> str:
    root = ElementTree.fromstring(rels_xml)
    for relationship in root.findall(f"{{{PACKAGE_RELS_NS}}}Relationship"):
        if relationship.get("Type") == CUSTOM_PROPS_REL_TYPE:
            return relationship.get("Target", "").lstrip("/")
    return ""


#------------------------------------------------------------------
# _rels/.rels 에 custom-properties 관계를 넣는다. (문자열로 닫는 태그 앞에 끼워 넣음 → 나머지 바이트는 그대로)
# -in : rels_xml:bytes = 원래 _rels/.rels
# -in : target:str = 'docProps/custom.xml'
# -out: new_rels:bytes
#------------------------------------------------------------------
def _add_custom_relationship(rels_xml:bytes, target:str) -> bytes:
    rels_text = rels_xml.decode("utf-8")

    # 쓰이지 않은 관계 id 고르기 (rIdMoai1, rIdMoai2 …)
    used_ids = re.findall(r'Id="([^"]+)"', rels_text)
    new_id_number:int = 1
    while f"rIdMoai{new_id_number}" in used_ids:
        new_id_number = new_id_number + 1
    new_id = f"rIdMoai{new_id_number}"

    relationship_xml = f'<Relationship Id="{new_id}" Type="{CUSTOM_PROPS_REL_TYPE}" Target="{target}"/>'
    close_position = rels_text.rfind("</Relationships>")
    new_text = rels_text[:close_position] + relationship_xml + rels_text[close_position:]
    return new_text.encode("utf-8")


#------------------------------------------------------------------
# [Content_Types].xml 에 custom.xml 형식 선언(Override)이 없으면 넣는다.
# -in : content_types_xml:bytes
# -in : part_name:str = '/docProps/custom.xml'
# -out: new_content_types:bytes
#------------------------------------------------------------------
def _ensure_content_type(content_types_xml:bytes, part_name:str) -> bytes:
    content_types_text = content_types_xml.decode("utf-8")
    if f'PartName="{part_name}"' in content_types_text:
        return content_types_xml   # 이미 있음

    override_xml = f'<Override PartName="{part_name}" ContentType="{CUSTOM_PROPS_CONTENT_TYPE}"/>'
    close_position = content_types_text.rfind("</Types>")
    new_text = content_types_text[:close_position] + override_xml + content_types_text[close_position:]
    return new_text.encode("utf-8")


#------------------------------------------------------------------
# Office(docx · xlsx · pptx) 사본을 만든다. custom.xml · _rels/.rels · [Content_Types].xml 만 바꾸고 나머지는 그대로 복사.
# -in : source_path:str = '/a/보고서.docx'
# -in : output_path:str = 사본 경로
# -in : properties:dict = 넣을 Moai* 속성
# -out: ok:bool = True 면 성공
# -out: message:str = 실패 이유
#------------------------------------------------------------------
def write_copy_office(source_path:str, output_path:str, properties:dict) -> Tuple[bool, str]:
    try:
        with zipfile.ZipFile(source_path) as source_zip:
            entry_names = source_zip.namelist()

            # 1) custom.xml 위치 찾기 (있으면 그 경로, 없으면 docProps/custom.xml 로 새로 만들고 관계 · 형식 추가)
            rels_xml = source_zip.read("_rels/.rels")
            custom_part = _find_custom_part(rels_xml)
            replaced_entries:dict = {}   # 이름 → 새 내용

            if custom_part and custom_part in entry_names:
                existing_custom_xml = source_zip.read(custom_part)
            else:
                existing_custom_xml = None
                if not custom_part:
                    custom_part = DEFAULT_CUSTOM_PART
                    replaced_entries["_rels/.rels"] = _add_custom_relationship(rels_xml=rels_xml, target=custom_part)

            replaced_entries[custom_part] = build_custom_xml(existing_xml=existing_custom_xml, properties=properties)

            content_types_xml = source_zip.read("[Content_Types].xml")
            replaced_entries["[Content_Types].xml"] = _ensure_content_type(
                content_types_xml=content_types_xml, part_name="/" + custom_part
            )

            # 2) 새 zip 쓰기 : 원래 순서대로 복사, 바꿀 항목만 새 내용으로
            with zipfile.ZipFile(output_path, "w") as output_zip:
                for entry_info in source_zip.infolist():
                    if entry_info.filename in replaced_entries:
                        new_bytes = replaced_entries.pop(entry_info.filename)
                        output_zip.writestr(entry_info, new_bytes, compress_type=zipfile.ZIP_DEFLATED)
                    else:
                        output_zip.writestr(entry_info, source_zip.read(entry_info.filename))

                # 3) 원래 없던 항목(새 custom.xml) 추가
                for new_name, new_bytes in replaced_entries.items():
                    output_zip.writestr(new_name, new_bytes, compress_type=zipfile.ZIP_DEFLATED)

        return True, ""
    except Exception as e:
        print(f"[error]write_copy_office=>{source_path}: {e}")
        return False, f"Office 사본 쓰기 실패: {e}"


#------------------------------------------------------------------
# PDF 사본을 만든다. XMP 메타데이터에 moai: 속성을 넣는다.
# -in : source_path:str = '/a/보고서.pdf'
# -in : output_path:str = 사본 경로
# -in : properties:dict = 넣을 Moai* 속성 (XMP 에서는 앞의 'Moai' 를 뗀 이름 : moai:Grade …)
# -out: ok:bool = True 면 성공
# -out: message:str = 실패 이유
#------------------------------------------------------------------
def write_copy_pdf(source_path:str, output_path:str, properties:dict) -> Tuple[bool, str]:
    try:
        import pikepdf                         # pip install pikepdf
        import lxml.etree as lxml_etree        # pikepdf 와 함께 설치됨

        # XMP 에서 'moai:' 접두사로 보이도록 등록 (안 하면 ns0: ns1: 로 써짐 — 뜻은 같지만 읽기 어려움)
        lxml_etree.register_namespace(MOAI_XMP_PREFIX, MOAI_XMP_NS)

        with pikepdf.open(source_path) as pdf:
            # set_pikepdf_as_editor=False : '편집 프로그램' 기록을 pikepdf 로 바꾸지 않음
            with pdf.open_metadata(set_pikepdf_as_editor=False) as metadata:
                for property_name, property_value in properties.items():
                    xmp_name = property_name[len(MOAI_PROPERTY_PREFIX):]   # 'MoaiGrade' → 'Grade'
                    metadata[f"{{{MOAI_XMP_NS}}}{xmp_name}"] = str(property_value)
            pdf.save(output_path)
        return True, ""
    except Exception as e:
        print(f"[error]write_copy_pdf=>{source_path}: {e}")
        return False, f"PDF 사본 쓰기 실패: {e}"


#------------------------------------------------------------------
# 사본에 들어 있는 Moai* 속성을 읽는다. (검증 · 시험용)
# -in : path:str = 사본 경로
# -out: properties:dict = {'MoaiGrade': 'S', ...} (없으면 {})
#------------------------------------------------------------------
def read_copy_properties(path:str) -> dict:
    extension = os.path.splitext(path)[1].lower()
    properties:dict = {}

    try:
        #-------------------------------------------------------------------
        # Office : custom.xml 의 property 들
        #-------------------------------------------------------------------
        if extension in OFFICE_EXTENSIONS:
            with zipfile.ZipFile(path) as office_zip:
                custom_part = _find_custom_part(office_zip.read("_rels/.rels"))
                if not custom_part or custom_part not in office_zip.namelist():
                    return properties
                root = ElementTree.fromstring(office_zip.read(custom_part))
            for property_element in root.findall(f"{{{CUSTOM_PROPS_NS}}}property"):
                property_name = property_element.get("name", "")
                value_text = ""
                for value_element in property_element:
                    value_text = value_element.text or ""   # vt:lpwstr 등 값 요소 하나
                properties[property_name] = value_text

        #-------------------------------------------------------------------
        # PDF : XMP 의 moai: 속성
        #-------------------------------------------------------------------
        elif extension in PDF_EXTENSIONS:
            import pikepdf
            with pikepdf.open(path) as pdf:
                metadata = pdf.open_metadata()
                for key in list(metadata.keys()):
                    namespace_prefix = f"{{{MOAI_XMP_NS}}}"
                    if key.startswith(namespace_prefix):
                        properties[MOAI_PROPERTY_PREFIX + key[len(namespace_prefix):]] = str(metadata[key])
    except Exception as e:
        print(f"[warn]read_copy_properties=>{path}: {e}")

    return join_long_properties(properties)   # [bong][2026-12-30] MD-046 : Word 애드인이 나눠 쓴 값을 이어 붙임
