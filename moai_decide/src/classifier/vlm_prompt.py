#----------------------------------------------------------------------
# 이미지 설명 프롬프트 모듈 (moai_decide Phase 2)
# - 설치 : 없음
# - 실행 : from src.classifier.vlm_prompt import build_image_prompt
# - 출처 : moai_decide design.md Phase 2 (2-3 이미지 설명 + 텍스트 판독 프롬프트)
#----------------------------------------------------------------------
# VLM(Qwen4.0)에게 이미지를 보내고 다음을 받는다:
#   1) 이미지 전체 설명 (무엇이 그려져 있는지)
#   2) 이미지 내 텍스트 모두 추출 (문서 스캔, 표, 스크린샷 등)
#   3) 개인정보 포함 여부 판단 (주민등록번호, 계좌번호 등)
#----------------------------------------------------------------------

import re
from typing import Tuple, List

# [bong][2026-12-09] 개인정보 응답을 조각으로 나눌 구분자 (줄바꿈, 쉼표, 슬래시, 가운뎃점, 세미콜론, 한중 쉼표)
PII_SEGMENT_SPLIT_PATTERN = r"[\n,，/·;、]"

# [bong][2026-12-09] '없다'는 뜻의 부정 표현 => 이 표현이 들어간 조각의 키워드는 개인정보로 보지 않는다
PII_NEGATION_WORDS = [
    "없음", "없다", "없습니다", "없어", "없고",
    "포함되지 않", "포함되어 있지 않", "보이지 않", "확인되지 않", "해당 없",
    "none", "not ",
]


#------------------------------------------------------------------
# 개인정보 응답에 '실제로 있다는' 키워드 조각이 하나라도 있는지 판단한다.
# => 쉼표·줄바꿈 등으로 조각을 나눠서, 키워드가 있고 부정 표현이 없는 조각을 찾는다.
# -in : pii_info:str = '주민등록번호 있음, 계좌번호는 없음' (VLM 의 [개인정보] 응답)
# -in : pii_keywords:list = ['주민등록번호', '계좌번호', ...]
# -out: has_pii:bool = True 면 개인정보 있음 (위 예시는 True : 주민등록번호 조각에 부정이 없음)
#------------------------------------------------------------------
def has_positive_pii(pii_info:str, pii_keywords:List[str]) -> bool:
    assert pii_keywords is not None, f'pii_keywords is None'

    # 1) 조각으로 나누기
    segments = re.split(PII_SEGMENT_SPLIT_PATTERN, pii_info)

    # 2) 조각마다 키워드 · 부정 표현 확인
    for segment in segments:
        segment_lower = segment.strip().lower()   # 대소문자 무시 (영어 키워드용)
        if not segment_lower:
            continue   # 빈 조각은 건너뜀

        # 2-1) 이 조각에 개인정보 키워드가 있는지
        has_keyword = False
        for keyword in pii_keywords:
            if keyword.lower() in segment_lower:
                has_keyword = True
                break

        if not has_keyword:
            continue   # 키워드가 없는 조각은 판단 대상 아님

        # 2-2) 이 조각에 '없다'는 부정 표현이 있는지
        is_negated = False
        for negation_word in PII_NEGATION_WORDS:
            if negation_word in segment_lower:
                is_negated = True
                break

        # 2-3) 키워드가 있고 부정이 없으면 => 개인정보 있음
        if not is_negated:
            return True

    # 3) 끝까지 못 찾으면 개인정보 없음
    return False

# VLM 시스템 프롬프트 (역할 지정)
VLM_SYSTEM_PROMPT = "You are a helpful image analysis assistant. Describe images accurately and extract all visible text."

# 이미지 분석 프롬프트 템플릿
# 중괄호 {} 안의 내용을 채워서 사용한다.
IMAGE_ANALYSIS_PROMPT = """이 이미지를 주의 깊게 분석해서 다음 세 가지를 답변하세요.

1. **이미지 설명**: 이 이미지에는 무엇이 그려져 있나요? (문서, 표, 스크린샷, 사진 등)
   - 이미지에 텍스트가 없다면, 시각적 특징(색상, 도형, 패턴)을 설명하세요.
   - 문서의 경우: 제목, 날짜, 발행사, 수신처 등을 설명하세요.

2. **텍스트 추출**: 이미지에 포함된 모든 텍스트를 그대로 추출하세요.
   - 문서 스캔, 표, 스크린샷의 글자까지 모두 읽어서 적으세요.
   - 텍스트가 전혀 없다면 "없음"이라고만 작성하세요.

3. **개인정보 여부**: 이미지에 주민등록번호, 계좌번호, 전화번호, 주소, 여권번호 등 개인정보가 포함되어 있나요?
   - 개인정보가 있다면 어떤 종류인지 적으세요 (예: "주민등록번호, 계좌번호").
   - 개인정보가 없다면 "없음"이라고만 작성하세요.

**중요**: 각 섹션은 반드시 [설명], [텍스트], [개인정보] 형식으로 시작하세요.

답변 형식:
[설명]
(여기에 이미지 설명)

[텍스트]
(여기에 추출된 텍스트, 없으면 "없음")

[개인정보]
(여기에 개인정보 종류, 없으면 "없음")"""

# C/S/O 등급 분류용 프롬프트 (VLM이 텍스트 추출 후 LLM에 전달)
CLASSIFICATION_HINT = """이미지에서 추출된 텍스트를 바탕으로 C/S/O 등급을 판단하세요.
- Critical: 국가안보, 국방, 외교, 국민의 생명·신체·재산 보호, 진행 중인 재판·수사 등
- Secure: 인사, 감사, 내부 규정, 개인정보 등 제한 공개
- Open: 보도자료, 일반 정보 등 공개 가능"""


#------------------------------------------------------------------
# 이미지 분석 프롬프트 조립
# -in : include_classification:bool = C/S/O 분류 힌트 포함 여부 (default=False)
# -out: prompt:str = VLM에 보낼 사용자 프롬프트
#------------------------------------------------------------------
def build_image_prompt(include_classification: bool = False) -> str:
    """이미지 분석용 프롬프트를 조립한다."""
    prompt = IMAGE_ANALYSIS_PROMPT

    # 분류 힌트를 추가할지 말지 선택
    if include_classification:
        prompt += "\n\n" + CLASSIFICATION_HINT

    return prompt


#------------------------------------------------------------------
# VLM 시스템 프롬프트 반환
# -out: system_prompt:str = 시스템 프롬프트
#------------------------------------------------------------------
def get_system_prompt() -> str:
    """VLM에 보낼 시스템 프롬프트를 반환한다."""
    return VLM_SYSTEM_PROMPT


#------------------------------------------------------------------
# 이미지 설명 텍스트 파싱 (VLM 응답에서 구조화된 정보 추출)
# -in : vlm_response:str = VLM의 응답 텍스트
# -out: description:str = 이미지 설명 부분
# -out: extracted_text:str = 추출된 텍스트 부분
# -out: pii_info:str = 개인정보 관련 부분
#------------------------------------------------------------------
def parse_image_analysis(vlm_response: str) -> Tuple[str, str, str]:
    """VLM 응답에서 [설명], [텍스트], [개인정보] 섹션을 분리한다."""
    description = ""
    extracted_text = ""
    pii_info = ""

    # 각 섹션 마커로 분리
    lines = vlm_response.split('\n')
    current_section = ""

    for line in lines:
        line_stripped = line.strip()

        # 섹션 마커 감지
        if '[설명]' in line_stripped or '설명:' in line_stripped:
            current_section = "description"
            continue
        elif '[텍스트]' in line_stripped or '텍스트:' in line_stripped:
            current_section = "text"
            continue
        elif '[개인정보]' in line_stripped or '개인정보:' in line_stripped:
            current_section = "pii"
            continue

        # 현재 섹션에 라인 추가
        if current_section == "description":
            description += line + "\n"
        elif current_section == "text":
            extracted_text += line + "\n"
        elif current_section == "pii":
            pii_info += line + "\n"

    # 앞뒤 공백 제거
    description = description.strip()
    extracted_text = extracted_text.strip()
    pii_info = pii_info.strip()

    return description, extracted_text, pii_info


#------------------------------------------------------------------
# 개인정보 감지 결과에 따른 등급 상향 판정
# -in : pii_info:str = 개인정보 관련 텍스트
# -in : current_label:str = 현재 판정된 등급 (critical/secure/open)
# -in : pii_keywords:List[str] = 개인정보 감지 키워드 목록 (cso_policy.yaml에서 로드)
# -out: final_label:str = 최종 등급 (개인정보 있으면 secure 이상)
#------------------------------------------------------------------
#
# [bong][2026-12-09] 부정 판단을 '전체 문자열'이 아니라 '문장 조각' 단위로 바꿈
#   => 예전에는 pii_info 어디에든 '없음' 이 있으면 바로 상향을 포기했다.
#      예) '주민등록번호 있음, 계좌번호는 없음' → '없음' 때문에 open 그대로 (주민번호를 놓침)
#   => 이제 쉼표·줄바꿈 등으로 조각을 나누고, 키워드가 있으면서 부정 표현이 없는 조각이 하나라도 있으면 상향한다.
#   => 애매하면 올리는 쪽(더 안전한 쪽)으로 판단한다.
#      예) '주민등록번호, 계좌번호 없음' → '주민등록번호' 조각이 부정 없이 남으므로 상향 (과잉 상향 가능성은 감수)
def adjust_label_for_pii(pii_info: str, current_label: str, pii_keywords: List[str] = None) -> str:
    """개인정보가 감지되면 등급을 최소한 secure로 올린다."""
    # 개인정보 응답이 비어 있으면 그대로
    if not pii_info or not pii_info.strip():
        return current_label

    # [bong][2026-12-08] cso_policy.yaml에서 로드한 키워드 사용
    # 키워드 목록이 없으면 기본값 사용 (하위 호환)
    if pii_keywords is None:
        pii_keywords = ['주민등록번호', '계좌번호', '연락처', '주소', '여권번호',
                        'Driver license', 'phone', 'address', 'passport']

    # [bong][2026-12-09] 조각 단위로 개인정보 포함 여부 판단
    has_pii = has_positive_pii(pii_info=pii_info, pii_keywords=pii_keywords)

    if has_pii:
        # 현재가 open이면 secure로 올림
        if current_label == "open":
            return "secure"
        # 현재가 secure면 그대로 (critical은 이미 더 높음)
        return current_label

    return current_label

#==============================================================
# [bong][2026-12-16] MD-009 CAD 표제란 크롭 (specs/MD-009)
#==============================================================
# 표제란 후보 이름(cad_titleblock.TITLEBLOCK_CANDIDATES 의 name) → 사람이 읽는 위치 이름
TITLEBLOCK_REGION_NAMES = {
    "bottom_right": "오른쪽 아래",
    "bottom_left": "왼쪽 아래",
    "bottom_band": "아래쪽 띠",
}

# 표제란 판독(US2)에서 VLM 에게 받을 필드 이름 (이 순서로 한 줄 답)
TITLEBLOCK_FIELDS = ["기관", "부서", "도면명", "도번", "작성자", "보안 표시"]

# 표제란 판독 프롬프트 => 보이는 글자만 옮기게 하고 추측을 막는다 (판독 결과는 근거 글에만 쓰고 등급에는 쓰지 않음)
TITLEBLOCK_READ_PROMPT = (
    "이 그림은 CAD 도면의 표제란(제목란) 부근을 고해상도로 확대한 것이다.\n"
    "그림에 실제로 보이는 글자만 그대로 옮겨 아래 형식 한 줄로 답하라.\n"
    "보이지 않거나 해당 칸이 없으면 '없음'이라고 쓴다. 추측하거나 지어내지 않는다. 다른 설명은 쓰지 않는다.\n"
    "형식: 기관: … / 부서: … / 도면명: … / 도번: … / 작성자: … / 보안 표시: …"
)


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 표제란 확대 그림을 함께 넣을 때 프롬프트에 붙일 안내 글 (FR-003)
# -in : region_name:str = 'bottom_right' (cad_titleblock 후보 이름, 모르면 '' )
# -out: note:str = '[그림 안내] 첫 번째 그림은 … 두 번째 그림은 표제란 확대 …'
#------------------------------------------------------------------
def build_titleblock_image_note(region_name:str = "") -> str:
    region_text = TITLEBLOCK_REGION_NAMES.get(region_name, "표제란 후보 영역")
    note = (
        "[그림 안내] 그림이 두 장이다. 첫 번째 그림은 도면 전체 미리보기이고, "
        f"두 번째 그림은 표제란 후보 영역({region_text})을 고해상도로 다시 그린 확대 그림이다. "
        "표제란의 기관 · 부서 · 도면명 · 도번 · 작성자 · 보안 표시는 두 번째 그림에서 읽어 "
        "첫 번째 그림의 형상 · 파일에서 뽑은 글과 함께 판단한다."
    )
    return note


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 표제란 판독 응답(한 줄)을 정리한다. (US2)
# => 모든 필드가 '없음' 이거나 비어 있으면 판독 불가로 본다.
# -in : vlm_response:str = '기관: ○○방산 / 부서: 없음 / 도면명: … / 도번: 없음 / 작성자: 없음 / 보안 표시: 대외비'
# -out: fields_text:str = '기관: ○○방산 / 도면명: … / 보안 표시: 대외비' ('없음' 필드는 뺌, 판독 불가면 "")
# -out: field_count:int = 읽은 필드 수 (0 이면 판독 불가)
#------------------------------------------------------------------
def parse_titleblock_reading(vlm_response:str) -> Tuple[str, int]:
    if not vlm_response:
        return "", 0

    # 1) 줄바꿈 · 생각 꼬리표를 정리하고 한 줄로
    cleaned = re.sub(r"<think>.*?</think>", " ", vlm_response, flags=re.DOTALL)
    cleaned = " ".join(cleaned.split())

    # 2) '이름: 값' 조각 찾기 => 다음 필드 이름(또는 끝) 앞까지가 값 (구분자가 '/' 든 줄바꿈이든 상관없게)
    field_names_pattern = "|".join(re.escape(name) for name in TITLEBLOCK_FIELDS)   # '기관|부서|…' 정규식 보기
    field_pattern = re.compile(
        rf"({field_names_pattern})\s*[:：]\s*(.*?)(?=\s*/?\s*(?:{field_names_pattern})\s*[:：]|$)"
    )
    kept_parts:List[str] = []
    seen_fields:set = set()
    for match in field_pattern.finditer(cleaned):
        field_name = match.group(1)
        field_value = match.group(2).strip().strip("/").strip().strip("…").strip()
        if field_name in seen_fields:
            continue   # 같은 필드를 두 번 쓰면 처음 것만
        seen_fields.add(field_name)
        is_empty = field_value in ("", "없음", "-", "해당 없음", "알 수 없음", "N/A", "n/a")
        if is_empty:
            continue
        kept_parts.append(f"{field_name}: {field_value}")

    return " / ".join(kept_parts), len(kept_parts)
