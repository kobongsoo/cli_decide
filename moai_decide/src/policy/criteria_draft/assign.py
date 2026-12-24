#----------------------------------------------------------------------
# 근거 호(정보공개법 제9조 제1항 1~8호) 정하기 (MD-030 FR-003)
# - 원칙 : 원문에 숫자가 있으면 규칙으로 정하고, 없을 때만 모델에게 묻는다. 확신이 낮으면 비워 둔다(지어내지 않음).
#----------------------------------------------------------------------
# 호출 예시
# find_numbers('제5호, 제6호')                      # [5, 6]
# find_numbers('공직자윤리법 제10조제2호')           # []   다른 법의 호는 세지 않음
# heading_numbers('5. 감사 관련 (법 제9조 제1항 제5호)')   # [5]
#----------------------------------------------------------------------

import re
from typing import List, Optional

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
OUR_ARTICLE = re.compile(r"제?\s*9\s*조\s*(?:제?\s*1\s*항|①)")                       # '제9조 제1항' · '제9조①'
FORM_NUMBER = re.compile(r"(?:별지\s*)?제?\s*\d+\s*호(?:의\s*\d+)?\s*서식")            # '별지 제1호서식' · '제1호의2서식'
OTHER_ARTICLE = re.compile(                                                         # 다른 법 조문 '제10조제2항제3호'
    r"제?\s*\d+\s*조(?:의\s*\d+)?(?:\s*제?\s*\d+\s*항)?(?:\s*제?\s*\d+\s*호(?:의\s*\d+)?)?")
OTHER_PARAGRAPH = re.compile(r"제?\s*\d+\s*항(?:\s*제?\s*\d+\s*호(?:의\s*\d+)?)?")      # 조 없이 '제2항 제3호'
JOINER = r"[·ㆍ․⋅,~∼]"                                                               # '5·6호' · '1호~3호' 의 이음표
NUMBER_LIST = re.compile(rf"(?<!\d)(?:제?\s*[1-8]\s*호?\s*{JOINER}\s*)*제?\s*[1-8]\s*호(?!\s*의\s*\d)")
AFTER_ARTICLE_DIGIT = re.compile(r"§\s*([1-8])(?!\d)")                                # '제9조①6' 처럼 '호' 글자가 없는 경우
HEADING_NUMBER = re.compile(r"^[\s○◦▣\-]*(?:\d\s*\.\s*)?(?:제\s*)?([1-8])\s*호\s*[:：]")   # '○ 3호 : …' · '4. 제4호 : …'
HEADING_BRACKET = re.compile(r"^\s*【\s*([1-8])\s*호\s*】\s*$")                          # '【2호】' 한 줄
NONE_CHOICE:str = "0"   # 모델 보기의 '해당 없음'


#------------------------------------------------------------------
# 글에서 정보공개법 제9조 제1항의 호 번호를 찾는다.
# -in : text:str = '제5호 제6호' (표의 근거 칸 등)
# -option : strict:bool = True 면 '제9조 제1항' 바로 뒤의 호만 (default=False)
#           => 조문 본문에서는 '제1호에 따라' 가 그 규정 자신의 호를 뜻하므로 strict 로 읽는다.
# -out: numbers:list = [5, 6] (작은 수부터, 겹치지 않게)
#------------------------------------------------------------------
def find_numbers(text:str, strict:bool=False) -> List[int]:
    # 1) 우리 조문은 표시(§)로 바꿔 지키고, 서식 번호 · 다른 법 조문은 지움
    working = FORM_NUMBER.sub(" ", text or "")
    working = OUR_ARTICLE.sub("§", working)
    working = OTHER_ARTICLE.sub(" ", working)
    working = OTHER_PARAGRAPH.sub(" ", working)
    if strict:
        if "§" not in working:
            return []
        working = working[working.index("§"):]

    # 2) 남은 글에서 '제n호' 묶음 찾기
    numbers:list = []
    for match in AFTER_ARTICLE_DIGIT.finditer(working):
        numbers.append(int(match.group(1)))
    for match in NUMBER_LIST.finditer(working):
        numbers.extend(_expand_range(match.group(0)))
        if strict:
            break
    return sorted(set(numbers))


#------------------------------------------------------------------
# '1호 ~ 3호' → [1,2,3], '5·6호' → [5,6]
#------------------------------------------------------------------
def _expand_range(text:str) -> List[int]:
    numbers:list = []
    is_range:bool = False
    for token in re.findall(r"[1-8]|[~∼]", text):
        if token in "~∼":
            is_range = True
            continue
        number = int(token)
        if is_range and numbers and number > numbers[-1]:
            numbers.extend(range(numbers[-1] + 1, number))   # 사이의 호
        numbers.append(number)
        is_range = False
    return numbers


#------------------------------------------------------------------
# 표 위 제목이 '여기부터 몇 호' 인지 알려 주는지 본다.
# -in : text:str = '5. 감사 관련 정보 (법 제9조 제1항 제5호)'
# -out: numbers = [5] | [] (여러 호를 한꺼번에 말함 → 앞 문맥을 지움) | None (호 이야기가 아님 → 앞 문맥 유지)
#------------------------------------------------------------------
def heading_numbers(text:str) -> Optional[List[int]]:
    for pattern in (HEADING_NUMBER, HEADING_BRACKET):
        match = pattern.match(text)
        if match:
            return [int(match.group(1))]
    numbers = find_numbers(text=text, strict=True)
    if not numbers:
        return None
    if len(numbers) > 1:
        return []
    return numbers


#------------------------------------------------------------------
# 호를 고르는 질문 글
# -in : candidate = Candidate, item_texts:dict = {'5': '감사 · 감독 …', …} (cso_policy.yaml 의 호 설명)
#------------------------------------------------------------------
def build_prompt(candidate, item_texts:dict) -> str:
    option_lines:list = [f"{NONE_CHOICE}: 비공개 대상을 정한 글이 아니거나 어느 호인지 알 수 없음"]
    for number in sorted(item_texts):
        option_lines.append(f"{number}: {item_texts[number]}")
    detail_lines:list = []
    if candidate.task:
        detail_lines.append(f"[소관사항] {candidate.task[:200]}")
    detail_lines.append(f"[대상 정보] {candidate.target_text[:1000]}")
    if candidate.reason_text:
        detail_lines.append(f"[사유] {candidate.reason_text[:400]}")
    return ("아래는 공공기관 규정에서 뽑은 한 항목이다. 정보공개법 제9조 제1항의 몇 호에 근거한 비공개 대상인지 하나 고르라.\n\n"
            "보기:\n" + "\n".join(option_lines) + "\n\n" + "\n".join(detail_lines) + "\n\nAnswer with one number:")


#------------------------------------------------------------------
# 호가 비어 있는 후보만 모델에게 묻는다. (숫자가 적힌 행은 건드리지 않음)
# -in : candidates:list, model = LocalModel, item_texts:dict = 호 설명
# -in : min_prob:float = 0.5 (이 확률보다 낮으면 미배정으로 둠)
# -option : progress = 진행 알림 함수 (끝난 수, 전체 수)
# -out: asked:int = 모델에게 물은 행 수
#------------------------------------------------------------------
def assign_with_model(candidates:list, model, item_texts:dict, min_prob:float, progress=None) -> int:
    targets = [candidate for candidate in candidates if not candidate.numbers]
    choices = [NONE_CHOICE] + ["1", "2", "3", "4", "5", "6", "7", "8"]
    for index, candidate in enumerate(targets):
        number, probability = model.choose_number(prompt=build_prompt(candidate=candidate, item_texts=item_texts), numbers=choices)
        candidate.confidence = round(probability, 4)
        candidate.method = "llm"
        if number != NONE_CHOICE and probability >= min_prob:
            candidate.numbers = [int(number)]
        candidate.refresh_status()
        if progress:
            progress(index + 1, len(targets))
    return len(targets)
