#----------------------------------------------------------------------
# 내용이 없는 구간 찾기 — 결재란 표 · 빈 신청서 서식 (MD-026)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.classifier.form_chunk_filter import is_form_only
#----------------------------------------------------------------------
# 왜 필요하나:
#   => 구간 판정 모델은 '감사' 한 낱말만 있는 결재란이나 '주민등록번호 :' 처럼 값이 빈 서식도 S · C 로 확신한다.
#      실제 공개 문서의 남은 오탐 일부가 이것이었다 (평가 보고서 9.5).
#
# 빼는 기준 (놓치면 유출이므로 좁게 잡음):
#   => '빈칸이 많다' 만으로는 빼지 않는다. | 징계 | 박지훈 | 정직 |  |  | 도 빈칸이 많기 때문.
#   => 남은 글자가 '모두' 해롭지 않다고 아는 것일 때만 뺀다. 모르는 낱말이 하나라도 있으면 그대로 판정한다.
#   => 뺀 글도 기준 판정(앞 1,500자를 한 번에 봄)에는 그대로 들어간다.
#----------------------------------------------------------------------
# 호출 예시
# is_form_only("| 감사 |  | 12/02 17:13 |  |  |")       # True  (결재란)
# is_form_only("| 징계 | 박지훈 | 정직 |  |  |  |")     # False ('징계' · '정직' 은 모르는 낱말)
#----------------------------------------------------------------------

import re

# 결재란에 나오는 낱말 (띄어쓰기를 없애고 비교)
APPROVAL_WORDS:set = {"결재", "승인", "결재승인", "협조", "전결", "대결", "감사", "일상감사", "시행", "접수", "경유",
                      "기안", "기안자", "검토", "검토자", "결재자", "협조자"}
# 결재란에 함께 나오는 직위 · 부서 낱말
POSITION_WORDS:set = {"주임", "대리", "과장", "차장", "부장", "팀장", "실장", "처장", "본부장", "국장", "이사", "사장", "원장",
                      "주무관", "사무관", "서기관", "담당", "담당자", "예산", "총무", "기획", "재무"}
# 서식의 항목 이름 (값이 아니라 '무엇을 적는 칸' 인지만 알려 주는 낱말)
FORM_LABEL_WORDS:set = {"소속", "사번", "성명", "성", "명", "이름", "직급", "직위", "부서", "주소", "연락처", "전화", "관계", "구분",
                        "입사일자", "생년월일", "주민등록번호", "전근무지", "동반가족", "해당체크", "신규", "추가", "이전", "연장",
                        "기존지원액", "추가신청액", "신청사항", "신청자", "신청인", "작성", "작성자", "접수번호", "접수일자", "처리기간",
                        "비고", "서명", "인", "현재", "앞쪽", "뒤쪽", "귀하", "사장", "기관장"}

MIN_EMPTY_RATIO:float = 0.5        # 결재란으로 볼 빈칸 비율 하한 (0~1, 작을수록 더 많이 뺌)
MIN_BLANK_MARKS:int = 2            # 빈 서식으로 볼 '값이 빈 자리' 개수 하한 (작을수록 더 많이 뺌)

DATE_OR_TIME = re.compile(r"(\d{4}\s*[.\-/]\s*)?\d{1,2}\s*[.\-/]\s*\d{1,2}\s*\.?(\s*\d{1,2}:\d{2})?")   # 2026. 12. 2. · 12/02 17:13
DOCUMENT_NUMBER = re.compile(r"[가-힣]{2,12}(부|과|팀|실|처|국|단)-\d{1,6}")                              # 가상관리부-1234
PERSON_NAME = re.compile(r"[가-힣]{3}")                                                                 # 홍길동 (세 글자)
BLANK_DATE = re.compile(r"(20)?\s*년\s*월\s*일")                                                        # 값이 빈 '년 월 일'
BLANK_VALUE = re.compile(r":[ \t]*(?=\(인\)|[,)\]|\n]|$)")                                              # 뒤에 값이 없는 쌍점
RECIPIENT_LINE = re.compile(r"[가-힣]{2,15}\s*(사장|기관장|위원장|이사장)?\s*귀하(\s*\(인\))?")          # ○○ 사장 귀하
FORM_TITLE_LINE = re.compile(r"[가-힣 ]{2,20}(신청서|보고서|승인신청서|확인서|동의서)")                   # 임차사택현황 보고서


#------------------------------------------------------------------
# 결재란 표인지 본다.
# => 빈칸이 절반 이상이고, 글자가 있는 칸이 모두 결재 낱말 · 직위 · 날짜 · 문서번호 · 세 글자 이름일 때만 True
# -in : text:str = '| 감사 |  | 12/02 17:13 |  |  |'
# -out: bool
#------------------------------------------------------------------
def _is_approval_table(text:str) -> bool:
    if "|" not in text:
        return False

    # 1) 칸으로 나눔 (줄 앞뒤의 | 는 칸이 아님)
    cells:list = []
    for line in text.split("\n"):
        line = line.strip()
        if line == "":
            continue
        for cell in line.strip("|").split("|"):
            cells.append(cell.strip())

    # 2) 빈칸을 세고, 글자가 있는 칸은 하나씩 확인
    empty_count:int = 0
    approval_count:int = 0
    for cell in cells:
        word = cell.replace(" ", "")
        if word in ["", "(", ")", "-"]:
            empty_count += 1
        elif word in APPROVAL_WORDS:
            approval_count += 1
        elif word in POSITION_WORDS or PERSON_NAME.fullmatch(word):
            continue
        elif DATE_OR_TIME.fullmatch(cell) or DOCUMENT_NUMBER.fullmatch(word):
            continue
        else:
            return False                 # 모르는 글이 있으면 빼지 않음
    is_mostly_empty = empty_count / len(cells) >= MIN_EMPTY_RATIO
    return approval_count > 0 and is_mostly_empty


#------------------------------------------------------------------
# 값을 적지 않은 빈 서식인지 본다.
# => 값이 빈 자리가 2곳 이상이고, 그 밖의 낱말이 모두 항목 이름일 때만 True
# -in : text:str = '주민등록번호 :\n성 명: (인)\n( 년 월 일 현재)'
# -out: bool
#------------------------------------------------------------------
def _is_blank_form(text:str) -> bool:
    # 1) 받는 곳 · 서식 제목 줄은 뺌
    remaining_lines:list = []
    for line in text.split("\n"):
        line = line.strip()
        if RECIPIENT_LINE.fullmatch(line) or FORM_TITLE_LINE.fullmatch(line):
            continue
        remaining_lines.append(line)
    remaining = "\n".join(remaining_lines)

    # 2) 값이 빈 자리를 세면서 지움
    remaining, date_count = BLANK_DATE.subn(" ", remaining)
    remaining, value_count = BLANK_VALUE.subn(" ", remaining)
    if date_count + value_count < MIN_BLANK_MARKS:
        return False

    # 3) 줄 앞 번호('1. ')와 기호를 지우고 남은 낱말이 모두 항목 이름인지 확인
    # => 쌍점 · 숫자 · 표시한 칸(■)은 지우지 않음 → 값이 적힌 서식은 여기서 걸러짐
    remaining = re.sub(r"(?m)^\s*\d{1,2}\.\s", " ", remaining)
    remaining = re.sub(r"[|\[\](),□]", " ", remaining)
    for word in remaining.split():
        if word not in FORM_LABEL_WORDS:
            return False
    return True


#------------------------------------------------------------------
# 내용이 없는 구간(결재란 표 또는 빈 서식)인지 본다.
# -in : text:str = 구간 글
# -out: bool = True 면 판정하지 않아도 되는 구간
#------------------------------------------------------------------
def is_form_only(text:str) -> bool:
    return _is_approval_table(text=text) or _is_blank_form(text=text)
