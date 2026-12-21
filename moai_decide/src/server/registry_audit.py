#----------------------------------------------------------------------
# MD-012 기록물 등록부 공개구분 점검 — 등록부 읽기 · 정규화 · 기대 등급 · 비교 · 점검 실행
# - 설치 : 없음 (표준 csv · re · concurrent.futures 만 사용)
# - 실행 : from src.server.registry_audit import read_registry, run_audit
# - 출처 : cli_decide/specs/MD-012-registry-audit/spec.md · plan.md
#----------------------------------------------------------------------
# 기능 개요:
#   - 기관 등록부 CSV(문서 경로 · 공개구분 · 비공개 호수 …)를 읽어 행 목록으로 만든다.
#     => 글자 인코딩은 AUDIT.ENCODINGS 순서로 시도 (UTF-8 BOM → CP949), 열 이름은 AUDIT.COLUMNS 별칭으로 찾음
#   - 공개구분 표기("비공개(7)", "부분 공개", "공개 ")를 정규 값(public · partial · private)으로 바꾸고,
#     호수("5,7호", "제7호")를 ['5', '7'] 로 읽어 기대 등급(O · S · C)을 만든다. 대응 규칙은 settings.yaml AUDIT 절.
#   - moai_decide 판정(등급 · 확률 · 세부 호수 추정)과 비교해 행마다 불일치 유형 하나를 매긴다.
#   - 등급 · 검토 상태는 절대 바꾸지 않는다 (점검만, FR-004). 판정 함수는 밖에서 넣어 준다 (app.py 의 _classify_and_save).
#----------------------------------------------------------------------
# 호출 예시
# from src.server.registry_audit import load_audit_settings, decode_registry_bytes, read_registry, run_audit
# audit_settings = load_audit_settings(settings=settings)
# csv_text, encoding = decode_registry_bytes(raw=open('등록부.csv','rb').read(), encodings=audit_settings['ENCODINGS'])
# rows, error_message = read_registry(csv_text=csv_text, audit_settings=audit_settings, base_dir='/Volumes/데이터/dataset/등록부')
# items, summary = run_audit(rows=rows, audit_settings=audit_settings, judge_fn=judge, reuse_fn=reuse,
#                            path_check_fn=check, reuse_existing=True, parallel=1)
#----------------------------------------------------------------------

import csv
import io
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional

# [bong][2026-12-21] MD-024 등록부 보존기간 점검 : 행에 보존기간 · 업무 키 칸을 같이 읽어 둠 (비교는 retention_audit.py)
from src.server.retention_audit import retention_column_aliases, retention_row_fields

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 불일치 유형 코드 (DB · 응답 · CSV 에 그대로 남는 값)
TYPE_MATCH = "match"                         # 일치
TYPE_UNDER_DISCLOSURE = "under_disclosure"   # 과소 공개구분 의심 : 판정 등급이 등록부 기대 등급보다 높음 (정보 유출 위험 — 가장 먼저 봄)
TYPE_ITEM_MISMATCH = "item_mismatch"         # 호수 불일치 : 등급은 같은데 추정 호수가 등록부 호수에 없음
TYPE_OVER_RESTRICTION = "over_restriction"   # 과대 비공개 의심 : 판정 등급이 등록부 기대 등급보다 낮음
TYPE_PARTIAL_NO_ITEM = "partial_no_item"     # 부분공개(호수 미기재) : 비교 기준이 없어 따로 셈 (AUDIT.PARTIAL_WITHOUT_ITEM=separate)
TYPE_REGISTER_UNPARSED = "register_unparsed" # 등록부 값 해석 불가 : 공개구분 · 호수를 대응 규칙으로 못 읽음
TYPE_JUDGE_FAILED = "judge_failed"           # 판정 불가 : 경로 없음 · 허용 폴더 밖 · 분류 실패

# 표시 순서 = 위험한 것부터 (plan Phase 0 : 과소 공개구분 > 호수 불일치 > 과대 비공개 > 해석 불가 > 판정 불가)
MISMATCH_TYPES:list = [
    TYPE_UNDER_DISCLOSURE,
    TYPE_ITEM_MISMATCH,
    TYPE_OVER_RESTRICTION,
    TYPE_PARTIAL_NO_ITEM,
    TYPE_REGISTER_UNPARSED,
    TYPE_JUDGE_FAILED,
    TYPE_MATCH,
]

# 유형 코드 → 사람이 읽는 이름 (리포트 · 응답 label)
MISMATCH_LABELS:dict = {
    TYPE_MATCH: "일치",
    TYPE_UNDER_DISCLOSURE: "과소 공개구분 의심",
    TYPE_ITEM_MISMATCH: "호수 불일치",
    TYPE_OVER_RESTRICTION: "과대 비공개 의심",
    TYPE_PARTIAL_NO_ITEM: "부분공개(호수 미기재)",
    TYPE_REGISTER_UNPARSED: "등록부 값 해석 불가",
    TYPE_JUDGE_FAILED: "판정 불가",
}

# 호수 비교 결과 (SC-005 호수 일치율 계산용)
ITEM_COMPARE_MATCH = "match"            # 추정 1위가 등록부 호수 중 하나
ITEM_COMPARE_MISMATCH = "mismatch"      # 추정 1위가 등록부 호수에 없음
ITEM_COMPARE_UNRELIABLE = "unreliable"  # 추정 실패 · 확률이 MIN_ITEM_PROB 미만 → 참고 불가
ITEM_COMPARE_NONE = "none"              # 등록부에 호수가 없거나 등급이 달라 비교하지 않음

# 등급 순위 (높을수록 비공개 정도가 큼)
GRADE_RANK:dict = {"O": 0, "S": 1, "C": 2}
RANK_TO_GRADE:dict = {0: "O", 1: "S", 2: "C"}

# 등급 코드 → 확률 dict 의 키 (응답 probs = {'critical':…, 'secure':…, 'open':…})
GRADE_TO_PROB_KEY:dict = {"C": "critical", "S": "secure", "O": "open"}

# 공개구분 정규 값
DISCLOSURE_PUBLIC = "public"
DISCLOSURE_PARTIAL = "partial"
DISCLOSURE_PRIVATE = "private"
DISCLOSURE_VALUES:list = [DISCLOSURE_PUBLIC, DISCLOSURE_PARTIAL, DISCLOSURE_PRIVATE]

# 정보공개법 제9조 호수 범위 (1~8호만 비교, 그 밖은 해석 불가 — spec Assumptions)
VALID_ITEMS:list = ["1", "2", "3", "4", "5", "6", "7", "8"]

# 필수 열
REQUIRED_COLUMNS:list = ["path", "disclosure"]

# 설정이 없을 때 쓸 기본값 (settings.yaml AUDIT 절과 같은 값)
DEFAULT_AUDIT_SETTINGS:dict = {
    "ENABLED": True,
    "MAX_ROWS": 0,
    "MAX_PARALLEL": 4,
    "REUSE_EXISTING": True,
    "MAX_CSV_BYTES": 5 * 1024 * 1024,
    "ENCODINGS": ["utf-8-sig", "cp949"],
    "COLUMNS": {
        "path": ["문서경로", "경로", "파일경로", "path"],
        "disclosure": ["공개구분", "공개여부", "disclosure"],
        "items": ["비공개호수", "호수", "비공개사유", "items"],
        "register_no": ["등록번호", "문서번호", "register_no"],
        "title": ["제목", "title"],
    },
    "DISCLOSURE_MAP": {"공개": "public", "부분공개": "partial", "비공개": "private",
                       "open": "public", "partial": "partial", "closed": "private"},
    "PUBLIC_GRADE": "O",
    "ITEM_TO_GRADE": {"1": "C", "2": "C", "3": "C", "4": "C", "5": "S", "6": "S", "7": "S", "8": "S"},
    "PRIVATE_WITHOUT_ITEM": "S",
    "PARTIAL_WITHOUT_ITEM": "separate",
    "MIN_ITEM_PROB": 0.3,
    "MIN_GRADE_PROB": 0.0,
    "REASON_MAX_CHARS": 200,
    "ITEMS_LIMIT": 1000,
}

# PARTIAL_WITHOUT_ITEM 의 '따로 셈' 값
PARTIAL_SEPARATE = "separate"

# 판정 근거에 붙이는 호수 추정 안내 (FR-009)
ITEM_NOTE = "호수 추정은 참고용"


#------------------------------------------------------------------
# settings.yaml 의 AUDIT 절을 기본값과 합쳐 돌려준다.
# => 키가 빠진 설정 파일(예전 판)이어도 동작하도록 빠진 키만 기본값으로 채운다.
# => MAX_ROWS 가 0 이면 LIMITS.MAX_BATCH_SIZE(기본 100)와 같게 한다 (plan : 동기 API 상한).
# -in : settings:dict = settings.yaml 전체
# -out: audit_settings:dict = DEFAULT_AUDIT_SETTINGS 모양의 dict
#------------------------------------------------------------------
def load_audit_settings(settings:dict) -> dict:
    assert isinstance(settings, dict), f'settings must be dict'

    # 1) 기본값을 복사해 두고 설정 파일 값으로 덮어씀
    audit_settings:dict = dict(DEFAULT_AUDIT_SETTINGS)
    user_section = settings.get("AUDIT") or {}
    for key, value in user_section.items():
        audit_settings[key] = value

    # 2) 행 상한 : 0 · 빈 값이면 일괄 분류 상한과 같게
    max_rows = int(audit_settings.get("MAX_ROWS") or 0)
    if max_rows <= 0:
        limits = settings.get("LIMITS") or {}
        max_rows = int(limits.get("MAX_BATCH_SIZE", 100))
    audit_settings["MAX_ROWS"] = max_rows

    return audit_settings


#------------------------------------------------------------------
# 등록부 CSV 바이트를 글자로 바꾼다. (인코딩을 차례로 시도)
# -in : raw:bytes = 파일 내용
# -in : encodings:list = ['utf-8-sig', 'cp949']
# -out: csv_text:str = 디코딩한 글
# -out: used_encoding:str = 성공한 인코딩 이름
# => 모든 인코딩이 실패하면 ValueError (호출하는 쪽이 400 으로 바꿈)
#------------------------------------------------------------------
def decode_registry_bytes(raw:bytes, encodings:list):
    assert raw is not None, f'raw is empty'
    assert encodings, f'encodings is empty'

    for encoding in encodings:
        try:
            csv_text = raw.decode(encoding)
            return csv_text, encoding
        except (UnicodeDecodeError, LookupError):
            continue   # 다음 인코딩 시도

    raise ValueError(f"등록부 글자 인코딩을 읽을 수 없습니다 (시도: {', '.join(encodings)})")


#------------------------------------------------------------------
# 열 이름 비교용으로 다듬는다. => 공백 · BOM 을 빼고 소문자로
# -in : name:str = ' 공개 구분 '
# -out: compact:str = '공개구분'
#------------------------------------------------------------------
def _compact_name(name:str) -> str:
    text = str(name or "")
    text = text.replace("﻿", "")    # BOM 이 첫 열 이름에 붙어 오는 경우
    text = re.sub(r"\s+", "", text)      # 모든 공백 제거
    return text.lower()


#------------------------------------------------------------------
# 머리글에서 각 논리 열(path · disclosure · …)이 몇 번째 칸인지 찾는다.
# -in : header:list = ['문서경로', '공개구분', …]
# -in : column_aliases:dict = AUDIT.COLUMNS
# -out: column_index:dict = {'path': 0, 'disclosure': 1, 'items': 2, …} (못 찾은 열은 빠짐)
#------------------------------------------------------------------
def find_columns(header:list, column_aliases:dict) -> dict:
    assert header is not None, f'header is empty'

    # 1) 머리글 이름을 비교용으로 다듬어 둠
    compact_header:list = []
    for header_name in header:
        compact_header.append(_compact_name(header_name))

    # 2) 논리 열마다 별칭을 차례로 찾아봄 (먼저 적은 별칭이 우선)
    column_index:dict = {}
    for logical_name, aliases in column_aliases.items():
        for alias in aliases:
            compact_alias = _compact_name(alias)
            if compact_alias in compact_header:
                column_index[logical_name] = compact_header.index(compact_alias)
                break

    return column_index


#------------------------------------------------------------------
# 호수 글을 ['5', '7'] 로 읽는다.
# => "5,7호" · "제7호" · "5·7" · "제5호, 제7호" · "제9조 제1항 제5호" · "7" 을 받는다.
# -in : text:str = '5,7호'
# -out: items:list = ['5', '7'] (중복 없이 작은 수부터, 빈칸이면 [])
# -out: ok:bool = False 면 읽을 수 없는 조각이 있음 (1~8 밖의 수 · 기관 고유 코드 등)
#------------------------------------------------------------------
def parse_items(text:Optional[str]):
    items:list = []
    if text is None:
        return items, True

    # 1) 공백 제거 후 빈칸이면 호수 없음
    compact = re.sub(r"\s+", "", str(text))
    if compact == "":
        return items, True

    # 2) 조문 머리 '제9조제1항' 같은 부분을 지움 (호수만 남김)
    compact = re.sub(r"(정보공개법)?제?9조(제?1항)?", "", compact)

    # 3) 꾸밈 글자 지움 : '제', '호', 괄호
    for decoration in ["제", "호", "(", ")", "（", "）", "[", "]"]:
        compact = compact.replace(decoration, "")
    if compact == "":
        return items, True

    # 4) 구분자로 나눔 : 쉼표 · 가운뎃점 · 빗금 · 세미콜론 · '및'
    pieces = re.split(r"[,·/;、ㆍ]|및", compact)

    # 5) 조각마다 1~8 인지 확인
    ok:bool = True
    for piece in pieces:
        if piece == "":
            continue
        if piece in VALID_ITEMS:
            if piece not in items:
                items.append(piece)
        else:
            ok = False   # '9', '가', 'A01' 등은 해석 불가

    items.sort(key=lambda item: int(item))   # 작은 호부터
    return items, ok


#------------------------------------------------------------------
# 공개구분 원문을 정규 값으로 바꾼다. (괄호 · 뒤에 붙은 호수는 따로 돌려줌)
# => "비공개(7)" → ('private', '7') / "부분 공개" → ('partial', '') / "공개 " → ('public', '')
# -in : raw:str = 등록부 공개구분 칸 값
# -in : disclosure_map:dict = AUDIT.DISCLOSURE_MAP (표기 → public|partial|private)
# -out: normalized:str = 'public' | 'partial' | 'private' | '' (해석 불가)
# -out: attached_items_text:str = 공개구분 칸에 함께 적힌 호수 글 ('7' 등, 없으면 '')
#------------------------------------------------------------------
def normalize_disclosure(raw:Optional[str], disclosure_map:dict):
    assert isinstance(disclosure_map, dict), f'disclosure_map must be dict'

    # 1) 공백 제거
    compact = re.sub(r"\s+", "", str(raw or ""))
    if compact == "":
        return "", ""

    # 2) 앞의 글자 부분(공개구분)과 뒤의 호수 부분을 나눔
    #    => 숫자 · 여는 괄호 · '제' 가 처음 나오는 곳에서 자름 ('비공개(7)', '비공개7호', '비공개제5호')
    split_match = re.match(r"^([^\d(（\[제]+)(.*)$", compact)
    if split_match is None:
        return "", ""
    word_part = split_match.group(1)
    attached_items_text = split_match.group(2)

    # 3) 대응표도 같은 방식(공백 제거 · 소문자)으로 맞춰 찾음
    word_key = word_part.lower()
    for map_key, map_value in disclosure_map.items():
        compact_key = re.sub(r"\s+", "", str(map_key)).lower()
        if compact_key == word_key and map_value in DISCLOSURE_VALUES:
            return map_value, attached_items_text

    return "", attached_items_text


#------------------------------------------------------------------
# 공개구분 · 호수로 기대 등급 범위를 만든다.
# => 범위로 돌려주는 이유 : '비공개인데 호수 빈칸' 은 S 이상이면 모두 맞음 (최소 등급만 정해짐)
# -in : disclosure:str = 'public' | 'partial' | 'private'
# -in : items:list = ['5', '7']
# -in : audit_settings:dict = load_audit_settings() 결과
# -out: expected:Optional[dict] = {'label': 'S' | 'S 이상' | 'O', 'min_rank': 1, 'max_rank': 1}
#        None 이면 비교 기준 없음 (부분공개 · 호수 빈칸 · PARTIAL_WITHOUT_ITEM=separate)
# -out: error:str = 대응 규칙에 없는 값이면 사유 (그 행은 '해석 불가')
#------------------------------------------------------------------
def expected_grade(disclosure:str, items:list, audit_settings:dict):
    assert disclosure in DISCLOSURE_VALUES, f'disclosure is wrong'

    #------------------------------------------------------------
    # 1) 공개 → PUBLIC_GRADE (기본 O)
    #------------------------------------------------------------
    if disclosure == DISCLOSURE_PUBLIC:
        public_grade = str(audit_settings.get("PUBLIC_GRADE", "O"))
        if public_grade not in GRADE_RANK:
            return None, f"PUBLIC_GRADE 설정 값이 등급(C/S/O)이 아닙니다: {public_grade}"
        public_rank = GRADE_RANK[public_grade]
        return {"label": public_grade, "min_rank": public_rank, "max_rank": public_rank}, ""

    #------------------------------------------------------------
    # 2) 비공개 · 부분공개 + 호수 → 호수별 등급 중 가장 높은 등급
    #    => '3, 7호' 처럼 C 호와 S 호가 함께 적혔으면 C 내용이 들어 있다는 뜻이라 C 를 기대
    #------------------------------------------------------------
    if items:
        item_to_grade = audit_settings.get("ITEM_TO_GRADE") or {}
        highest_rank = -1
        for item in items:
            item_grade = str(item_to_grade.get(str(item), ""))
            if item_grade not in GRADE_RANK:
                return None, f"ITEM_TO_GRADE 에 {item}호 대응이 없습니다"
            if GRADE_RANK[item_grade] > highest_rank:
                highest_rank = GRADE_RANK[item_grade]
        return {"label": RANK_TO_GRADE[highest_rank], "min_rank": highest_rank, "max_rank": highest_rank}, ""

    #------------------------------------------------------------
    # 3) 호수 빈칸 : 비공개는 PRIVATE_WITHOUT_ITEM, 부분공개는 PARTIAL_WITHOUT_ITEM
    #------------------------------------------------------------
    if disclosure == DISCLOSURE_PRIVATE:
        fallback_value = str(audit_settings.get("PRIVATE_WITHOUT_ITEM", "S"))
    else:
        fallback_value = str(audit_settings.get("PARTIAL_WITHOUT_ITEM", PARTIAL_SEPARATE))

    if fallback_value == PARTIAL_SEPARATE:
        return None, ""   # 부분공개(호수 미기재) — 따로 셈

    if fallback_value not in GRADE_RANK:
        return None, f"호수 빈칸 기본 등급 설정이 등급(C/S/O)이 아닙니다: {fallback_value}"

    # 최소 등급만 정해짐 (그보다 높은 판정도 맞음). O 면 O~C 모두 허용이 아니라 'O' 로 정확히 비교
    fallback_rank = GRADE_RANK[fallback_value]
    if fallback_rank == GRADE_RANK["O"]:
        return {"label": "O", "min_rank": 0, "max_rank": 0}, ""
    return {"label": f"{fallback_value} 이상", "min_rank": fallback_rank, "max_rank": GRADE_RANK["C"]}, ""


#------------------------------------------------------------------
# 등록부 경로 칸을 서버가 읽을 경로로 바꾼다.
# => 상대 경로('files/1.hwpx')는 base_dir(보통 등록부 CSV 가 있는 폴더) 기준으로 붙임, URL 은 그대로
# -in : path_text:str = 'files/37684538.hwpx'
# -in : base_dir:str = '/Volumes/데이터/dataset/등록부' (없으면 '')
# -out: resolved_path:str = '/Volumes/데이터/dataset/등록부/files/37684538.hwpx'
#------------------------------------------------------------------
def resolve_row_path(path_text:str, base_dir:str) -> str:
    path_text = str(path_text or "").strip()
    if path_text == "":
        return ""

    lower_path = path_text.lower()
    is_url_path = lower_path.startswith("http://") or lower_path.startswith("https://")
    if is_url_path:
        return path_text

    if os.path.isabs(path_text):
        return os.path.normpath(path_text)

    if base_dir:
        joined_path = os.path.join(base_dir, path_text)
        return os.path.normpath(joined_path)   # '..' 은 normpath 로 풀고, 허용 폴더 검사는 validate_source_path 가 realpath 로 다시 함

    return path_text   # 기준 폴더가 없는 상대 경로 → 그대로 두고 경로 검사에서 거름


#------------------------------------------------------------------
# 등록부 CSV 글을 행 목록으로 읽는다.
# -in : csv_text:str = CSV 글 (decode_registry_bytes 결과)
# -in : audit_settings:dict = load_audit_settings() 결과
# -option : base_dir:str = 상대 경로 기준 폴더 (default='')
# -out: rows:list = [{row_no, path, path_raw, register_no, title, disclosure_raw, items_raw,
#                     disclosure_norm, register_items, register_error}] (빈 줄은 건너뜀, row_no 는 데이터 1행부터)
# -out: error_message:str = 열 누락 등 전체 오류 (있으면 rows 는 [])
#------------------------------------------------------------------
def read_registry(csv_text:str, audit_settings:dict, base_dir:str="") -> tuple:
    assert csv_text is not None, f'csv_text is empty'
    assert isinstance(audit_settings, dict), f'audit_settings must be dict'

    rows:list = []

    # 1) CSV 읽기 (BOM 이 남아 있으면 지움)
    if csv_text.startswith("﻿"):
        csv_text = csv_text[1:]
    reader = csv.reader(io.StringIO(csv_text))
    all_lines:list = []
    for line in reader:
        all_lines.append(line)
    if not all_lines:
        return [], "등록부가 비어 있습니다 (머리글 없음)."

    # 2) 머리글에서 열 찾기 → 필수 열 확인
    header = all_lines[0]
    # [bong][2026-12-21] MD-024 : 보존기간 · 업무 키 열 별칭을 합쳐서 찾음 (설정에 없으면 기본 별칭, 필수 열은 그대로)
    column_aliases = retention_column_aliases(column_aliases=audit_settings.get("COLUMNS") or {})
    column_index = find_columns(header=header, column_aliases=column_aliases)
    has_retention_column = "retention" in column_index   # 보존기간 열이 있어야 보존기간 점검을 함
    missing_columns:list = []
    for required_name in REQUIRED_COLUMNS:
        if required_name not in column_index:
            aliases = (audit_settings.get("COLUMNS") or {}).get(required_name, [required_name])
            missing_columns.append(f"{required_name}({'/'.join(aliases)})")
    if missing_columns:
        return [], f"등록부 필수 열이 없습니다: {', '.join(missing_columns)} — 받은 머리글: {', '.join(header)}"

    # 3) 데이터 행 → 행 dict
    disclosure_map = audit_settings.get("DISCLOSURE_MAP") or {}
    data_row_no = 0
    for line in all_lines[1:]:
        # 3-1) 칸이 모두 빈 줄은 건너뜀 (엑셀이 끝에 붙이는 빈 줄)
        is_blank_line = True
        for cell in line:
            if str(cell).strip() != "":
                is_blank_line = False
                break
        if is_blank_line:
            continue
        data_row_no += 1

        # 3-2) 논리 열 값 꺼내기
        path_raw = _cell(line=line, column_index=column_index, name="path")
        disclosure_raw = _cell(line=line, column_index=column_index, name="disclosure")
        items_raw = _cell(line=line, column_index=column_index, name="items")
        register_no = _cell(line=line, column_index=column_index, name="register_no")
        title = _cell(line=line, column_index=column_index, name="title")

        # 3-3) 공개구분 정규화 + 호수 읽기 (공개구분 칸에 붙은 호수 + 호수 칸)
        parsed = parse_register_value(disclosure_raw=disclosure_raw, items_raw=items_raw, disclosure_map=disclosure_map)

        row:dict = {
            "row_no": data_row_no,                                         # 데이터 몇 번째 행인지 (머리글 제외, 1부터)
            "path": resolve_row_path(path_text=path_raw, base_dir=base_dir),   # 서버가 읽을 경로
            "path_raw": path_raw,                                          # 등록부에 적힌 그대로
            "register_no": register_no,
            "title": title,
            "disclosure_raw": disclosure_raw,
            "items_raw": items_raw,
            "disclosure_norm": parsed["disclosure_norm"],
            "register_items": parsed["register_items"],
            "register_error": parsed["register_error"],
        }
        # [bong][2026-12-21] MD-024 보존기간 점검 칸 (열이 없으면 retention_column=False → not_checked)
        row.update(retention_row_fields(
            has_column=has_retention_column,
            retention_raw=_cell(line=line, column_index=column_index, name="retention"),
            business_code=_cell(line=line, column_index=column_index, name="business_code"),
            dc_id=_cell(line=line, column_index=column_index, name="dc_id"),
            folder_path=_cell(line=line, column_index=column_index, name="folder"),
        ))
        rows.append(row)

    return rows, ""


#------------------------------------------------------------------
# 줄(list)에서 논리 열 값을 꺼낸다. (열이 없거나 칸이 모자라면 '')
#------------------------------------------------------------------
def _cell(line:list, column_index:dict, name:str) -> str:
    if name not in column_index:
        return ""
    position = column_index[name]
    if position >= len(line):
        return ""
    return str(line[position]).strip()


#------------------------------------------------------------------
# 한 행의 공개구분 · 호수를 정규화한다. (CSV 행 · JSON 행 공통)
# -in : disclosure_raw:str = '비공개(7)'
# -in : items_raw:str = '5' (호수 칸, 없으면 '')
# -in : disclosure_map:dict = AUDIT.DISCLOSURE_MAP
# -out: parsed:dict = {disclosure_norm, register_items, register_error} — register_error 가 있으면 '해석 불가'
#------------------------------------------------------------------
def parse_register_value(disclosure_raw:str, items_raw:str, disclosure_map:dict) -> dict:
    parsed:dict = {"disclosure_norm": "", "register_items": [], "register_error": ""}

    # 1) 공개구분
    disclosure_norm, attached_items_text = normalize_disclosure(raw=disclosure_raw, disclosure_map=disclosure_map)
    parsed["disclosure_norm"] = disclosure_norm
    if disclosure_norm == "":
        parsed["register_error"] = f"공개구분 값을 대응 규칙으로 읽을 수 없습니다: '{disclosure_raw}'"
        return parsed

    # 2) 호수 : 공개구분 칸에 붙은 것 + 호수 칸 (둘 다 있으면 합침)
    attached_items, attached_ok = parse_items(text=attached_items_text)
    column_items, column_ok = parse_items(text=items_raw)
    all_items:list = []
    for item in attached_items + column_items:
        if item not in all_items:
            all_items.append(item)
    all_items.sort(key=lambda item: int(item))
    parsed["register_items"] = all_items

    if not attached_ok or not column_ok:
        parsed["register_error"] = f"비공개 호수를 읽을 수 없습니다 (1~8호만 비교): '{attached_items_text or items_raw}'"
        return parsed

    # 3) 공개인데 호수가 적힌 행은 앞뒤가 맞지 않음 → 해석 불가
    if disclosure_norm == DISCLOSURE_PUBLIC and all_items:
        parsed["register_error"] = f"공개인데 비공개 호수가 적혀 있습니다: {','.join(all_items)}호"
    return parsed


#------------------------------------------------------------------
# JSON 요청의 rows([{path, disclosure, items, register_no, title}])를 read_registry 와 같은 행 dict 로 바꾼다.
# -in : json_rows:list = [{'path': '/a.hwpx', 'disclosure': '비공개', 'items': '7'}, …]
# -in : audit_settings:dict
# -option : base_dir:str = 상대 경로 기준 폴더
# -out: rows:list = read_registry 와 같은 모양
#------------------------------------------------------------------
def rows_from_json(json_rows:list, audit_settings:dict, base_dir:str="") -> list:
    assert json_rows is not None, f'json_rows is empty'

    rows:list = []
    disclosure_map = audit_settings.get("DISCLOSURE_MAP") or {}
    row_no = 0
    for json_row in json_rows:
        row_no += 1

        # items 는 글('5,7') · 목록(['5','7']) 둘 다 받음
        items_value = json_row.get("items")
        if isinstance(items_value, list):
            item_texts:list = []
            for item_value in items_value:
                item_texts.append(str(item_value))
            items_raw = ",".join(item_texts)
        else:
            items_raw = str(items_value or "")

        path_raw = str(json_row.get("path") or "").strip()
        disclosure_raw = str(json_row.get("disclosure") or "").strip()
        parsed = parse_register_value(disclosure_raw=disclosure_raw, items_raw=items_raw, disclosure_map=disclosure_map)
        json_row_dict:dict = {
            "row_no": row_no,
            "path": resolve_row_path(path_text=path_raw, base_dir=base_dir),
            "path_raw": path_raw,
            "register_no": str(json_row.get("register_no") or ""),
            "title": str(json_row.get("title") or ""),
            "disclosure_raw": disclosure_raw,
            "items_raw": items_raw,
            "disclosure_norm": parsed["disclosure_norm"],
            "register_items": parsed["register_items"],
            "register_error": parsed["register_error"],
        }
        # [bong][2026-12-21] MD-024 보존기간 점검 칸 (JSON 행에 retention 값이 있으면 점검, 없으면 not_checked)
        retention_value = json_row.get("retention")
        json_row_dict.update(retention_row_fields(
            has_column=retention_value is not None,
            retention_raw=str(retention_value or ""),
            business_code=str(json_row.get("business_code") or ""),
            dc_id=str(json_row.get("dc_id") or ""),
            folder_path=str(json_row.get("folder_path") or ""),
        ))
        rows.append(json_row_dict)
    return rows


#------------------------------------------------------------------
# 판정 결과의 '비교용 요약' 빈 틀 (판정 함수 · 재사용 함수가 이 모양으로 돌려줌)
# -out: judged:dict = {ok, request_id, grade, ai_code, prob, probs, estimated_item, estimated_prob,
#                      estimated_items, reason, error, reused, elapsed_ms, review_status}
#------------------------------------------------------------------
def empty_judged() -> dict:
    return {
        "ok": False,             # 판정 성공 여부
        "request_id": None,      # classify_results.request_id (새 판정 · 재사용 모두)
        "grade": None,           # 비교에 쓰는 등급 = 최종 등급(final_grade, 사람 확정 · 업무 상속 반영) 없으면 AI 판정 code
        "ai_code": None,         # AI 판정 등급 (code)
        "prob": None,            # grade 의 확률
        "probs": {},             # 세 등급 확률
        "estimated_item": "",    # 세부 호수 추정 1위 ('7')
        "estimated_prob": None,  # 그 확률
        "estimated_items": [],   # 호별 추정 확률 [{item, prob}]
        "reason": "",            # 판정 근거 요약 (primary_reason)
        "error": "",             # 실패 사유
        "reused": False,         # 기존 결과를 재사용했는지
        "elapsed_ms": 0,         # 판정에 걸린 시간 (재사용이면 0)
        "review_status": None,   # 트리아지 검토 상태 (참고)
    }


#------------------------------------------------------------------
# 분류 결과(응답 dict 또는 저장된 행 dict)를 비교용 요약으로 바꾼다.
# => 응답 : {'status', 'request_id', 'result': {code, confidence, probs, final_grade, rationale{…}}, 'error'}
#    저장 행 : {'status', 'request_id', 'code', 'confidence', 'probs', 'final_grade', 'rationale'{…}, 'error_message'}
#    두 모양을 다 받는다 (새 판정 · 재사용 공통).
# -in : result_dict:dict = ClassifyResponse.model_dump(mode='json') 또는 ResultStore.get_result() 결과
# -option : reused:bool = 재사용 결과인지 (default=False)
# -out: judged:dict = empty_judged() 모양
#------------------------------------------------------------------
def judged_from_result(result_dict:dict, reused:bool=False) -> dict:
    assert result_dict is not None, f'result_dict is empty'

    judged = empty_judged()
    judged["request_id"] = result_dict.get("request_id")
    judged["reused"] = reused
    judged["elapsed_ms"] = 0 if reused else int(result_dict.get("elapsed_ms") or 0)

    # 1) 응답 모양이면 result 안을, 저장 행 모양이면 그대로 씀
    inner = result_dict.get("result")
    if not isinstance(inner, dict):
        inner = result_dict

    # 2) 실패면 사유만
    if result_dict.get("status") != "success":
        error_info = result_dict.get("error") or {}
        if isinstance(error_info, dict) and error_info:
            judged["error"] = f"{error_info.get('code', '')}: {error_info.get('message', '')}".strip()
        else:
            judged["error"] = str(result_dict.get("error_message") or result_dict.get("error_code") or "분류 실패")
        return judged

    # 3) 등급 : 최종 등급(사람 확정 · 업무 상속) > AI 판정
    ai_code = inner.get("code")
    final_grade = inner.get("final_grade")
    if final_grade in GRADE_RANK:
        grade = final_grade
    else:
        grade = ai_code
    if grade not in GRADE_RANK:
        judged["error"] = f"판정 등급을 알 수 없습니다: {grade}"
        return judged

    # 4) 확률 : 그 등급의 확률 (없으면 confidence)
    probs = inner.get("probs") or {}
    prob_key = GRADE_TO_PROB_KEY[grade]
    if prob_key in probs:
        grade_prob = float(probs[prob_key])
    else:
        grade_prob = float(inner.get("confidence") or 0.0)

    # 5) 세부 호수 추정 (참고용)
    rationale = inner.get("rationale") or {}
    estimated_item = str(rationale.get("estimated_item") or "")
    estimated_items = rationale.get("estimated_items") or []
    estimated_prob = None
    for estimated_entry in estimated_items:
        if str(estimated_entry.get("item")) == estimated_item:
            estimated_prob = float(estimated_entry.get("prob") or 0.0)
            break

    judged["ok"] = True
    judged["grade"] = grade
    judged["ai_code"] = ai_code
    judged["prob"] = round(grade_prob, 4)
    judged["probs"] = probs
    judged["estimated_item"] = estimated_item
    judged["estimated_prob"] = estimated_prob
    judged["estimated_items"] = estimated_items
    judged["reason"] = str(rationale.get("primary_reason") or "")
    judged["review_status"] = inner.get("review_status")
    return judged


#------------------------------------------------------------------
# 같은 본문의 저장 결과 목록에서 '지금 정책 지문과 같은' 최신 성공 결과를 고른다. (US3 재사용)
# -in : stored_results:list = ResultStore.find_by_hash() 결과 (최신 순)
# -in : policy_version:str = 지금 정책 묶음 지문 (_g_policy_registry.version)
# -out: chosen:Optional[dict] = 고른 결과 dict (없으면 None → 새로 판정)
#------------------------------------------------------------------
def pick_reusable(stored_results:list, policy_version:Optional[str]) -> Optional[dict]:
    if not policy_version:
        return None   # 지금 지문을 모르면 같은 기준인지 알 수 없어 재사용하지 않음
    for stored_result in stored_results:
        is_success = stored_result.get("status") == "success"
        is_same_policy = stored_result.get("policy_version") == policy_version
        if is_success and is_same_policy:
            return stored_result
    return None


#------------------------------------------------------------------
# 한 행을 비교해 불일치 유형 하나를 매긴다.
# => 순서 : 등록부 해석 불가 → 판정 불가 → 부분공개(호수 미기재) → 등급 비교(과소 · 과대) → 호수 비교
# -in : row:dict = read_registry() 행
# -in : judged:dict = judged_from_result() 결과 (판정 못 했으면 ok=False)
# -in : audit_settings:dict
# -out: item:dict = 점검 항목 (DB audit_items 한 줄 · 응답 · 리포트 한 줄)
#------------------------------------------------------------------
def compare_row(row:dict, judged:dict, audit_settings:dict) -> dict:
    assert row is not None, f'row is empty'
    assert judged is not None, f'judged is empty'

    # 1) 항목 틀 : 등록부 값 + 판정 값
    item:dict = {
        "row_no": row["row_no"],
        "input_path": row.get("path", ""),
        "register_no": row.get("register_no", ""),
        "title": row.get("title", ""),
        "disclosure_raw": row.get("disclosure_raw", ""),
        "disclosure_norm": row.get("disclosure_norm", ""),
        "register_items": list(row.get("register_items") or []),
        "expected_grade": "",
        "request_id": judged.get("request_id"),
        "judged_grade": judged.get("grade"),
        "judged_prob": judged.get("prob"),
        "estimated_item": judged.get("estimated_item") or "",
        "estimated_prob": judged.get("estimated_prob"),
        "mismatch_type": TYPE_MATCH,
        "item_compare": ITEM_COMPARE_NONE,
        "reused": bool(judged.get("reused")),
        "judge_elapsed_ms": int(judged.get("elapsed_ms") or 0),
        "review_status": judged.get("review_status"),
        "reason": "",
    }
    reason_max_chars = int(audit_settings.get("REASON_MAX_CHARS", 200))
    judged_reason = _shorten(text=judged.get("reason") or "", max_chars=reason_max_chars)

    #------------------------------------------------------------
    # 2) 등록부 값을 못 읽은 행
    #------------------------------------------------------------
    if row.get("register_error"):
        item["mismatch_type"] = TYPE_REGISTER_UNPARSED
        item["reason"] = row["register_error"]
        return item

    # 3) 기대 등급 (대응 규칙 오류도 해석 불가)
    expected, expected_error = expected_grade(disclosure=row["disclosure_norm"], items=row.get("register_items") or [],
                                              audit_settings=audit_settings)
    if expected_error:
        item["mismatch_type"] = TYPE_REGISTER_UNPARSED
        item["reason"] = expected_error
        return item
    if expected is not None:
        item["expected_grade"] = expected["label"]

    #------------------------------------------------------------
    # 4) 판정 못 한 행 (경로 거부 · 분류 실패)
    #------------------------------------------------------------
    if not judged.get("ok"):
        item["mismatch_type"] = TYPE_JUDGE_FAILED
        item["reason"] = judged.get("error") or "판정 실패"
        return item

    judged_grade = judged["grade"]
    judged_rank = GRADE_RANK[judged_grade]
    prob_percent = _percent_text(value=judged.get("prob"))

    #------------------------------------------------------------
    # 5) 부분공개 + 호수 빈칸 → 따로 셈 (등급 비교 안 함)
    #------------------------------------------------------------
    if expected is None:
        item["mismatch_type"] = TYPE_PARTIAL_NO_ITEM
        item["reason"] = f"부분공개 · 호수 미기재 — 판정 {judged_grade}({prob_percent}) · {judged_reason}"
        return item

    #------------------------------------------------------------
    # 6) 등급 비교 : 판정이 기대보다 높으면 과소 공개구분 의심, 낮으면 과대 비공개 의심
    #------------------------------------------------------------
    register_text = _register_text(row=row)
    if judged_rank > expected["max_rank"]:
        item["mismatch_type"] = TYPE_UNDER_DISCLOSURE
        item["reason"] = (f"등록부 {register_text}(기대 {expected['label']}) ↔ 판정 {judged_grade}({prob_percent}) — "
                          f"{judged_reason}")
    elif judged_rank < expected["min_rank"]:
        item["mismatch_type"] = TYPE_OVER_RESTRICTION
        item["reason"] = (f"등록부 {register_text}(기대 {expected['label']}) ↔ 판정 {judged_grade}({prob_percent}) — "
                          f"{judged_reason}")
    else:
        #--------------------------------------------------------
        # 7) 등급 일치 → 등록부에 호수가 있으면 추정 호수와 비교 (참고용)
        #--------------------------------------------------------
        item["mismatch_type"] = TYPE_MATCH
        item["reason"] = f"등록부 {register_text} ↔ 판정 {judged_grade}({prob_percent})"
        _compare_items(item=item, row=row, judged=judged, audit_settings=audit_settings)

    # 8) 판정 확률이 낮으면 참고 표시만 덧붙임 (유형은 그대로)
    min_grade_prob = float(audit_settings.get("MIN_GRADE_PROB") or 0.0)
    judged_prob = judged.get("prob")
    if judged_prob is not None and judged_prob < min_grade_prob:
        item["reason"] = f"{item['reason']} (판정 확률 낮음, 참고)"
    return item


#------------------------------------------------------------------
# 등급이 일치한 행의 호수 비교 (compare_row 7단계)
# => 등록부 호수 중 하나가 추정 1위면 일치, 아니면 '호수 불일치'.
#    추정이 없거나 1위 확률이 MIN_ITEM_PROB 미만이면 '참고 불가' (유형은 일치 그대로)
# -in : item:dict = compare_row 가 만드는 항목 (여기서 고침)
#------------------------------------------------------------------
def _compare_items(item:dict, row:dict, judged:dict, audit_settings:dict):
    register_items = row.get("register_items") or []
    if not register_items:
        return   # 등록부에 호수 없음 → 비교 안 함 (item_compare='none')

    estimated_item = judged.get("estimated_item") or ""
    estimated_prob = judged.get("estimated_prob")
    min_item_prob = float(audit_settings.get("MIN_ITEM_PROB") or 0.0)

    # 1) 추정 실패 · 확률 낮음 → 참고 불가
    has_estimate = estimated_item != "" and estimated_prob is not None
    if not has_estimate or estimated_prob < min_item_prob:
        item["item_compare"] = ITEM_COMPARE_UNRELIABLE
        item["reason"] = f"{item['reason']} · 호수 비교 참고 불가(추정 없음 또는 확률 낮음, {ITEM_NOTE})"
        return

    estimate_text = f"{estimated_item}호 {_percent_text(value=estimated_prob)}"
    register_items_text = ",".join(register_items)

    # 2) 추정 1위가 등록부 호수 중 하나면 일치
    if estimated_item in register_items:
        item["item_compare"] = ITEM_COMPARE_MATCH
        item["reason"] = f"{item['reason']} · 호수 일치({register_items_text}호 ↔ {estimate_text}, {ITEM_NOTE})"
        return

    # 3) 아니면 호수 불일치
    item["item_compare"] = ITEM_COMPARE_MISMATCH
    item["mismatch_type"] = TYPE_ITEM_MISMATCH
    item["reason"] = f"{item['reason']} · 호수 불일치({register_items_text}호 ↔ {estimate_text}, {ITEM_NOTE})"


#------------------------------------------------------------------
# 등록부 값 표시 글 : '비공개 5,7호' · '공개' · '부분공개'
#------------------------------------------------------------------
def _register_text(row:dict) -> str:
    names = {DISCLOSURE_PUBLIC: "공개", DISCLOSURE_PARTIAL: "부분공개", DISCLOSURE_PRIVATE: "비공개"}
    text = names.get(row.get("disclosure_norm"), row.get("disclosure_raw", ""))
    register_items = row.get("register_items") or []
    if register_items:
        text = f"{text} {','.join(register_items)}호"
    return text


#------------------------------------------------------------------
# 0.912 → '91%' (None 이면 '-')
#------------------------------------------------------------------
def _percent_text(value) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.0f}%"


#------------------------------------------------------------------
# 글을 max_chars 까지 자름 (줄바꿈은 공백으로)
#------------------------------------------------------------------
def _shorten(text:str, max_chars:int) -> str:
    one_line = re.sub(r"\s+", " ", str(text or "")).strip()
    if max_chars > 0 and len(one_line) > max_chars:
        return one_line[:max_chars] + "…"
    return one_line


#------------------------------------------------------------------
# 판정 실패 요약을 만든다. (경로 거부 · 예외)
# -in : error:str = 'PATH_NOT_ALLOWED: 허용되지 않은 폴더…'
# -out: judged:dict = empty_judged() 에 error 만 채운 것
#------------------------------------------------------------------
def failed_judged(error:str) -> dict:
    judged = empty_judged()
    judged["error"] = error
    return judged


#------------------------------------------------------------------
# 경로 하나를 판정한다. (재사용 → 없으면 새 판정, 예외는 판정 실패로)
# -in : path:str = 판정할 경로
# -in : judge_fn:Callable[[str], dict] = 새 판정 함수 (path → judged dict)
# -in : reuse_fn:Callable[[str], Optional[dict]] = 재사용 함수 (path → judged dict 또는 None)
# -in : reuse_existing:bool = 재사용할지
# -out: judged:dict
#------------------------------------------------------------------
def _judge_one_path(path:str, judge_fn:Callable, reuse_fn:Optional[Callable], reuse_existing:bool) -> dict:
    try:
        # 1) 재사용 (같은 본문 · 같은 정책 지문의 성공 결과)
        if reuse_existing and reuse_fn is not None:
            reused_judged = reuse_fn(path)
            if reused_judged is not None:
                return reused_judged

        # 2) 새 판정
        return judge_fn(path)

    except Exception as e:
        # 한 행의 예외가 다른 행을 막지 않도록 (FR-007)
        print(f"[error]_judge_one_path=>{path} : {e}")
        return failed_judged(error=f"INTERNAL_ERROR: 판정 중 예외 {e}")


#------------------------------------------------------------------
# 점검을 실행한다. (행마다 경로 검사 → 판정 · 재사용 → 비교)
# => 같은 경로가 여러 행에 나오면 판정은 한 번만 하고 결과를 나눠 씀 (spec Edge Case)
# => 한 행의 실패(경로 거부 · 판정 예외)는 그 행만 '판정 불가' 로 (FR-007)
# -in : rows:list = read_registry() · rows_from_json() 결과
# -in : audit_settings:dict
# -in : judge_fn:Callable[[str], dict] = 새 판정 (path → judged dict)
# -in : path_check_fn:Callable[[str], tuple] = 경로 검사 (path → (ok:bool, message:str))
# -option : reuse_fn:Callable[[str], Optional[dict]] = 재사용 (default=None → 재사용 안 함)
# -option : reuse_existing:bool = 재사용할지 (default=True)
# -option : parallel:int = 동시에 판정할 수 (1 = 차례로, default=1)
# -out: items:list = compare_row() 결과 목록 (행 순서)
# -out: summary:dict = {total, counts{유형: 수}, reused, judged_new, duplicates, judge_elapsed_ms_sum, item_compare{…}}
#------------------------------------------------------------------
def run_audit(rows:list, audit_settings:dict, judge_fn:Callable, path_check_fn:Callable,
              reuse_fn:Optional[Callable]=None, reuse_existing:bool=True, parallel:int=1) -> tuple:
    assert rows is not None, f'rows is empty'
    assert judge_fn is not None, f'judge_fn is empty'
    assert path_check_fn is not None, f'path_check_fn is empty'

    #==============================================================
    # 1) 경로마다 한 번만 판정하도록 모음 (경로 검사 실패는 바로 실패 결과)
    #==============================================================
    judged_by_path:dict = {}      # 경로 → judged dict
    paths_to_judge:list = []      # 판정할 경로 (중복 없이, 처음 나온 순서)
    duplicate_count:int = 0       # 앞 행과 같은 경로라 판정을 건너뛴 행 수
    for row in rows:
        path = row.get("path") or ""

        # 1-1) 경로가 빈 행
        if path == "":
            continue   # 비교 단계에서 '경로 없음' 실패로 처리

        # 1-2) 이미 본 경로
        if path in judged_by_path or path in paths_to_judge:
            duplicate_count += 1
            continue

        # 1-3) 등록부 값 해석 불가 행도 판정은 함 (판정 등급을 리포트에서 참고로 보이려고)
        path_ok, path_message = path_check_fn(path)
        if not path_ok:
            judged_by_path[path] = failed_judged(error=f"PATH_NOT_ALLOWED: {path_message}")
            continue

        # 1-4) 파일이 없는 로컬 경로는 판정 서버까지 가지 않고 바로 실패
        lower_path = path.lower()
        is_url_path = lower_path.startswith("http://") or lower_path.startswith("https://")
        if not is_url_path and not os.path.isfile(path):
            judged_by_path[path] = failed_judged(error=f"FILE_NOT_FOUND: 파일이 없습니다: {path}")
            continue

        paths_to_judge.append(path)

    #==============================================================
    # 2) 판정 (차례로 또는 병렬)
    #==============================================================
    parallel_count = max(1, int(parallel or 1))
    if parallel_count == 1 or len(paths_to_judge) <= 1:
        for path in paths_to_judge:
            judged_by_path[path] = _judge_one_path(path=path, judge_fn=judge_fn, reuse_fn=reuse_fn,
                                                   reuse_existing=reuse_existing)
    else:
        with ThreadPoolExecutor(max_workers=parallel_count) as executor:
            future_to_path:dict = {}
            for path in paths_to_judge:
                future = executor.submit(_judge_one_path, path, judge_fn, reuse_fn, reuse_existing)
                future_to_path[future] = path
            for future in as_completed(future_to_path):
                path = future_to_path[future]
                judged_by_path[path] = future.result()   # _judge_one_path 가 예외를 삼키므로 여기서 예외 없음

    #==============================================================
    # 3) 행마다 비교
    #==============================================================
    items:list = []
    for row in rows:
        path = row.get("path") or ""
        if path == "":
            judged = failed_judged(error="PATH_EMPTY: 문서 경로가 비어 있습니다")
        else:
            judged = judged_by_path[path]
        item = compare_row(row=row, judged=judged, audit_settings=audit_settings)
        items.append(item)

    # 4) 요약
    summary = summarize_items(items=items)
    summary["duplicates"] = duplicate_count
    return items, summary


#------------------------------------------------------------------
# 점검 항목 목록의 요약 (유형별 건수 · 재사용 · 호수 일치율)
# -in : items:list = compare_row() 결과 목록
# -out: summary:dict = {total, counts{유형:수 — 모든 유형 키 포함}, reused, judged_new,
#        judge_elapsed_ms_sum, item_compare{match, mismatch, unreliable, none}, item_match_rate}
#------------------------------------------------------------------
def summarize_items(items:list) -> dict:
    counts:dict = {}
    for mismatch_type in MISMATCH_TYPES:
        counts[mismatch_type] = 0   # 0 건인 유형도 키를 둠 (HTML · CSV 합계 비교가 쉬움)

    item_compare_counts:dict = {ITEM_COMPARE_MATCH: 0, ITEM_COMPARE_MISMATCH: 0,
                                ITEM_COMPARE_UNRELIABLE: 0, ITEM_COMPARE_NONE: 0}
    reused_count = 0
    judged_new_count = 0
    judge_elapsed_ms_sum = 0
    seen_request_ids:list = []   # 중복 행이 같은 판정을 나눠 쓰면 시간은 한 번만 더함

    for item in items:
        counts[item["mismatch_type"]] = counts.get(item["mismatch_type"], 0) + 1
        item_compare_counts[item["item_compare"]] = item_compare_counts.get(item["item_compare"], 0) + 1
        if item.get("reused"):
            reused_count += 1

        request_id = item.get("request_id")
        is_new_judgement = request_id and not item.get("reused") and request_id not in seen_request_ids
        if is_new_judgement:
            seen_request_ids.append(request_id)
            judged_new_count += 1
            judge_elapsed_ms_sum += int(item.get("judge_elapsed_ms") or 0)

    # 호수 일치율 (SC-005) : 비교 가능한 행(일치 + 불일치) 중 일치 비율, 없으면 None
    comparable_count = item_compare_counts[ITEM_COMPARE_MATCH] + item_compare_counts[ITEM_COMPARE_MISMATCH]
    item_match_rate = None
    if comparable_count > 0:
        item_match_rate = round(item_compare_counts[ITEM_COMPARE_MATCH] / comparable_count, 4)

    return {
        "total": len(items),
        "counts": counts,
        "reused": reused_count,
        "judged_new": judged_new_count,
        "judge_elapsed_ms_sum": judge_elapsed_ms_sum,
        "item_compare": item_compare_counts,
        "item_match_rate": item_match_rate,
    }
