#----------------------------------------------------------------------
# 같은 호의 후보 행을 세부항목(호당 최대 9개)으로 묶기 (MD-030 FR-004 · FR-005)
# - 모델이 있으면 : 1) 행 목록을 보고 묶음 이름을 제안 → 2) 행마다 어느 묶음인지 고름 → 3) 원문 행이 없는 묶음은 버림
# - 모델이 없거나 답이 틀리면 : 글자가 비슷한 것끼리 묶고 대표 행의 글을 이름으로 씀
#----------------------------------------------------------------------

import re
from dataclasses import dataclass, field
from typing import List

MAX_LISTED_ROWS:int = 200       # 이름을 제안받을 때 보여 줄 행 수 (넘으면 고르게 건너뛰며 뽑음)
MAX_NAME_CHARS:int = 40
MAX_DESCRIPTION_CHARS:int = 120
MAX_EXAMPLE_CHARS:int = 60


#------------------------------------------------------------------
# 세부항목 초안 하나 : members = [(Candidate, 묶음 확률), …]
#------------------------------------------------------------------
@dataclass
class DraftItem:
    item_id:str
    number:int
    name:str
    description:str = ""
    grade:str = ""
    members:list = field(default_factory=list)
    examples:list = field(default_factory=list)

    #------------------------------------------------------------------
    # 확신도 = (호 배정 확신도 × 묶음 확률) 의 평균
    #------------------------------------------------------------------
    @property
    def confidence(self) -> float:
        values = [candidate.confidence * probability for candidate, probability in self.members]
        return round(sum(values) / len(values), 3) if values else 0.0


#------------------------------------------------------------------
# 예시로 쓸 짧은 글 ([’19년 제18차 정보공개심의회] · '※ …' 덧붙임을 떼고 길면 자름)
#------------------------------------------------------------------
def clean_example(text:str) -> str:
    cleaned = re.sub(r"\[[^\]]*심의회[^\]]*\]", " ", text)
    cleaned = cleaned.split("※")[0]
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        cleaned = " ".join(text.split())
    if len(cleaned) > MAX_EXAMPLE_CHARS:
        cleaned = cleaned[:MAX_EXAMPLE_CHARS - 1].rstrip() + "…"
    return cleaned


#------------------------------------------------------------------
# 글자 두 개씩 묶음의 겹침 비율 (0~1, 띄어쓰기 무시)
#------------------------------------------------------------------
def bigrams(text:str) -> set:
    squeezed = re.sub(r"\s+", "", text)
    return {squeezed[index:index + 2] for index in range(len(squeezed) - 1)} or {squeezed}


def similarity(first:set, second:set) -> float:
    union_size = len(first | second)
    return len(first & second) / union_size if union_size else 0.0


#------------------------------------------------------------------
# 모델 없이 묶기 : 서로 가장 다른 행을 대표로 뽑고, 나머지는 가장 비슷한 대표에 붙임
# -out: groups:list = [(이름, 설명, [(candidate, 확률), …]), …]
#------------------------------------------------------------------
def _group_by_letters(candidates:list, max_items:int) -> list:
    letter_sets = [bigrams(candidate.target_text) for candidate in candidates]
    leaders:list = [0]
    best_similarity = [similarity(letters, letter_sets[0]) for letters in letter_sets]
    while len(leaders) < min(max_items, len(candidates)):
        farthest = min(range(len(candidates)), key=lambda index: best_similarity[index])
        if best_similarity[farthest] >= 1.0:     # 남은 행이 모두 대표와 같은 글
            break
        leaders.append(farthest)
        for index, letters in enumerate(letter_sets):
            best_similarity[index] = max(best_similarity[index], similarity(letters, letter_sets[farthest]))

    members:dict = {leader: [] for leader in leaders}
    for index, candidate in enumerate(candidates):
        leader = max(leaders, key=lambda position: similarity(letter_sets[index], letter_sets[position]))
        members[leader].append((candidate, round(similarity(letter_sets[index], letter_sets[leader]), 4)))
    groups:list = []
    for leader in sorted(leaders):
        name = clean_example(candidates[leader].target_text)[:MAX_NAME_CHARS]
        groups.append((name, "", members[leader]))
    return groups


#------------------------------------------------------------------
# 모델이 지은 글에서 한자(중국어)를 떼어 냄 => 실제로 '의료·건강 관련个人隐私' 같은 이름이 나온 적이 있음
#------------------------------------------------------------------
def _korean_only(text) -> str:
    without_hanja = re.sub(r"[\u3400-\u9fff\uf900-\ufaff]+", " ", str(text or ""))
    return " ".join(without_hanja.split())


#------------------------------------------------------------------
# 모델에게 묶음 이름을 제안받는다. (이름이 없거나 겹치는 것은 버림, 못 쓰면 빈 목록)
#------------------------------------------------------------------
def _propose_names(candidates:list, number:int, max_items:int, model) -> list:
    step = max(1, -(-len(candidates) // MAX_LISTED_ROWS))    # 올림 나눗셈
    lines = [f"- {clean_example(candidate.target_text)}" for candidate in candidates[::step]]
    limit = min(max_items, max(1, len(candidates)))
    prompt = (f"다음은 공공기관이 정보공개법 제9조 제1항 제{number}호로 비공개하는 정보의 목록이다.\n"
              f"비슷한 것끼리 최대 {limit}개 세부항목으로 묶을 때의 이름을 정하라.\n"
              "- 목록에 있는 내용만 쓴다. 서로 겹치지 않게, 목록 전체를 덮게 나눈다.\n"
              "- 한글로만 쓴다. 한자 · 중국어 글자는 쓰지 않는다.\n"
              "- name 은 25자 이내의 명사형, description 은 60자 이내의 한 문장.\n"
              '- 형식: [{"name": "…", "description": "…"}]\n\n' + "\n".join(lines))
    names:list = []
    seen:set = set()
    for entry in model.generate_json(prompt=prompt) or []:
        if not isinstance(entry, dict):
            continue
        name = _korean_only(entry.get("name"))[:MAX_NAME_CHARS]
        if not name or name in seen:
            continue
        seen.add(name)
        names.append((name, _korean_only(entry.get("description"))[:MAX_DESCRIPTION_CHARS]))
    return names[:max_items]


#------------------------------------------------------------------
# 모델로 묶기 : 이름 제안 → 행마다 고르기
#------------------------------------------------------------------
def _group_with_model(candidates:list, number:int, max_items:int, model, progress) -> list:
    names = _propose_names(candidates=candidates, number=number, max_items=max_items, model=model)
    if not names:
        return _group_by_letters(candidates=candidates, max_items=max_items)
    choices = [str(index + 1) for index in range(len(names))]
    option_lines = [f"{index + 1}: {name} — {description}" for index, (name, description) in enumerate(names)]
    members:list = [[] for _ in names]
    for candidate in candidates:
        if len(names) == 1:
            members[0].append((candidate, 1.0))
            continue
        prompt = ("아래 비공개 대상 정보가 들어갈 세부항목을 하나 고르라.\n\n보기:\n" + "\n".join(option_lines)
                  + f"\n\n[소관사항] {candidate.task[:200]}\n[대상 정보] {candidate.target_text[:1000]}\n\nAnswer with one number:")
        choice, probability = model.choose_number(prompt=prompt, numbers=choices)
        members[int(choice) - 1].append((candidate, round(probability, 4)))
        if progress:
            progress(number, len(names))
    groups:list = []
    for (name, description), group_members in zip(names, members):
        if group_members:                       # 원문 행이 하나도 없는 묶음은 버림 (근거 없는 항목 방지)
            groups.append((name, description, group_members))
    return groups


#------------------------------------------------------------------
# 묶음의 기본 등급 : 원문 등급 칸이 있고 모든 행이 같을 때만 (FR-005)
#------------------------------------------------------------------
def _common_grade(members:list) -> str:
    grades = {candidate.grade for candidate, _ in members}
    return grades.pop() if len(grades) == 1 else ""


#------------------------------------------------------------------
# 후보 → 세부항목 초안 목록
# -in : candidates:list, max_items:int = 9 (호당), max_examples:int = 5
# -in : model = LocalModel 또는 None (글자 비슷한 것끼리)
# -out: items:list = [DraftItem, …] (호 · 순번 순서)
#------------------------------------------------------------------
def build_items(candidates:list, max_items:int, max_examples:int, model, progress=None) -> List[DraftItem]:
    items:list = []
    for number in range(1, 9):
        chosen = [candidate for candidate in candidates if number in candidate.numbers]
        if not chosen:
            continue
        if model is None:
            groups = _group_by_letters(candidates=chosen, max_items=max_items)
        else:
            groups = _group_with_model(candidates=chosen, number=number, max_items=max_items, model=model, progress=progress)
        for index, (name, description, members) in enumerate(groups):
            item = DraftItem(item_id=f"{number}-{index + 1:02d}", number=number, name=name, description=description,
                             grade=_common_grade(members), members=members)
            for candidate, _ in sorted(members, key=lambda pair: pair[0].confidence * pair[1], reverse=True):
                example = clean_example(candidate.target_text)
                if example not in item.examples and len(item.examples) < max_examples:
                    item.examples.append(example)
            items.append(item)
    return items
