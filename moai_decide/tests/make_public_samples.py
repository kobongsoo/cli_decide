#----------------------------------------------------------------------
# MD-034 공표 원문 평가셋 만들기 (모두 지어낸 글 — 실제 기관 · 사람 · 사업 정보 없음)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from tests.make_public_samples import build_public_split   (파일로 쓰지 않고 메모리에서 바로 씀)
# - 출처 : cli_decide/specs/MD-034-public-registry (SC-001 ~ SC-003)
#----------------------------------------------------------------------
# 구성 (묶음마다) :
#   공표 원문 20 (보도자료 10 · 공고 10, 1,000 ~ 3,500자)
#   고친 문서 40 = 서식변경 10 · 앞뒤덧붙임 10 · 문단삭제 10 · 낱말수정 10            → 제안이 붙어야 함
#   민감 문단 끼운 문서 30 = 100자쯤 10 · 300자쯤 10 · 600자쯤 10                     → 등급이 내려가면 안 됨
#   무관 문서 100 (30건은 공표 원문과 같은 보도자료 · 공고 양식)                       → 제안이 붙으면 안 됨
# 왜 tune · eval 로 나누나 :
#   => 문턱(0.7 · 0.8 · 0.9)은 tune 으로만 살피고 SC 는 eval 로만 잰다. 낱말 · 문장 틀은 MD-027 표본의 두 묶음을 그대로 써서 겹치지 않는다.
#   => 보도자료 양식도 묶음마다 다르다.
#----------------------------------------------------------------------

import random

from tests.make_fingerprint_samples import TextMaker, derive_restyle, render

# 전역 변수들 선언
#----------------------------------------------------------------------
PUBLIC_COUNT = 20            # 공표 원문 수
UNRELATED_COUNT = 100        # 무관 문서 수
FORM_UNRELATED_COUNT = 30    # 그중 공표 원문과 양식이 같은 문서 수
EDIT_VARIANTS = ["서식변경", "앞뒤덧붙임", "문단삭제", "낱말수정"]
SENSITIVE_LENGTHS = [100, 300, 600]   # 끼우는 민감 문단의 대략 글자 수
WORD_EDIT_RATE = 0.02        # 낱말수정 : 낱말 50개 중 1개를 바꿈 (날짜 · 수치 · 용어를 손본 정도)

# 보도자료 · 공고 양식 ({org} 자리는 문서마다 다른 이름)
PUBLIC_FORMS = {
    "tune": [
        {"head": ["보 도 자 료", "{org} 홍보팀에서 알려 드립니다.", "이 자료는 나누어 드린 때부터 바로 보도하실 수 있습니다."],
         "tail": ["더 궁금한 점은 {org} 홍보팀으로 전화하시면 친절하게 답해 드리겠습니다.", "사진과 그림은 누리집 알림마당에서 내려받을 수 있습니다."]},
        {"head": ["알 림", "{org} 이용 안내를 다음과 같이 알려 드리니 널리 참고해 주시기 바랍니다."],
         "tail": ["신청서는 누리집에서 내려받아 적은 뒤 전자우편이나 우편으로 보내 주시면 됩니다.", "보내신 서류는 돌려드리지 않으며 결과는 따로 알려 드립니다."]},
    ],
    "eval": [
        {"head": ["보도자료", "보도시점 : 배포 즉시 / 배포기관 : {org} 대변인실",
                  "이 보도자료와 관련하여 보다 자세한 내용이나 취재를 원하시면 담당자에게 연락주시기 바랍니다."],
         "tail": ["{org}은 앞으로도 국민이 체감할 수 있는 성과를 만들어 가기 위해 최선을 다하겠다고 밝혔다.",
                  "본 저작물은 공공누리 제1유형에 따라 출처를 표시하면 누구나 자유롭게 이용할 수 있습니다."]},
        {"head": ["공 고", "{org} 공고 제0000-000호",
                  "관련 규정에 따라 아래와 같이 공고하오니 참여를 희망하는 기관은 기한 내에 신청하여 주시기 바랍니다."],
         "tail": ["제출한 서류의 기재 내용이 사실과 다를 경우 선정을 취소할 수 있으며, 제출한 서류는 일체 반환하지 아니한다.",
                  "기타 자세한 사항은 {org} 누리집의 공고문을 참고하거나 담당 부서로 문의하시기 바랍니다."]},
    ],
}


#------------------------------------------------------------------
# 정한 길이가 될 때까지 문장을 이어 붙인다.
# -in : maker:TextMaker, target_length:int = 300
#------------------------------------------------------------------
def make_passage(maker:TextMaker, target_length:int) -> str:
    sentences:list = []
    total_length = 0
    while total_length < target_length:
        sentence = maker.sentence()
        sentences.append(sentence)
        total_length += len(sentence) + 1
    return " ".join(sentences)


#------------------------------------------------------------------
# 공표 원문의 구조 (블록 목록 — make_fingerprint_samples.render 가 글로 바꿈)
#------------------------------------------------------------------
def make_public_blocks(maker:TextMaker, form:dict) -> list:
    org = maker.org_name()
    blocks:list = [("title", f"# {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.verbs)}")]
    for line in form["head"]:
        blocks.append(("form", line.format(org=org)))
    target_length = maker.rng.randint(1000, 3500)
    body_length = 0
    while body_length < target_length:
        paragraph = maker.paragraph()
        body_length += len(paragraph)
        blocks.append(("para", paragraph))
    if maker.rng.random() < 0.5:
        blocks.append(("table", maker.table(row_count=maker.rng.randint(3, 6))))
    for line in form["tail"]:
        blocks.append(("form", line.format(org=org)))
    return blocks


#------------------------------------------------------------------
# 고친 문서 4종 ('조금 고친' 의 뜻을 여기서 정함)
#------------------------------------------------------------------
# 1) 서식변경 : 제목 · 소제목 · 글머리표 · 띄어쓰기 · 표 모양 · 어미 (MD-027 '제목서식' 과 같음, 새 글 없음)
# 2) 앞뒤덧붙임 : 원문 앞뒤에 새 글을 원문 길이의 5 ~ 15% 만큼 (보도자료를 붙인 짧은 보고)
# 3) 문단삭제 : 문단 20 ~ 50% 를 지움 (새 글 없음 — 일부만 옮긴 문서)
# 4) 낱말수정 : 낱말 50개 중 1개를 다른 낱말로
def make_edited(variant:str, blocks:list, maker:TextMaker) -> str:
    rng = maker.rng
    if variant == "서식변경":
        return derive_restyle(blocks, maker)

    source_text = render(blocks)
    if variant == "앞뒤덧붙임":
        added_length = int(len(source_text) * rng.uniform(0.05, 0.15))
        head = make_passage(maker=maker, target_length=added_length // 2)
        tail = make_passage(maker=maker, target_length=added_length // 2)
        return f"{head}\n\n{source_text}\n{tail}\n"

    if variant == "문단삭제":
        delete_rate = rng.uniform(0.2, 0.5)
        kept:list = []
        for kind, value in blocks:
            is_deleted = kind == "para" and rng.random() < delete_rate
            if not is_deleted:
                kept.append((kind, value))
        return render(kept)

    assert variant == "낱말수정", f'variant is wrong: {variant}'
    words:list = []
    for word in source_text.split(" "):
        if rng.random() < WORD_EDIT_RATE:
            words.append(rng.choice(maker.nouns) + word[2:])
        else:
            words.append(word)
    return " ".join(words)


#------------------------------------------------------------------
# 공표 원문 가운데쯤에 새 문단(민감 문단 자리)을 끼운다.
#   => 지문은 뜻을 보지 않으므로 '공표 원문에 없는 글' 이면 된다. 표시 문구로 민감 문단임을 알 수 있게만 함
# -out: text:str · inserted:str = 끼운 글
#------------------------------------------------------------------
def insert_sensitive(blocks:list, maker:TextMaker, target_length:int):
    inserted = "[대외비 가상 문단] " + make_passage(maker=maker, target_length=target_length)
    changed = list(blocks)
    changed.insert(len(blocks) // 2, ("para", inserted))
    return render(changed), inserted


#------------------------------------------------------------------
# 묶음 하나를 만든다.
# -in : split:str = 'tune' | 'eval'
# -out: documents:list = [{name, kind(public|edited|sensitive|unrelated), variant, source, inserted, text}]
#------------------------------------------------------------------
def build_public_split(split:str) -> list:
    assert split in PUBLIC_FORMS, f'split is wrong: {split}'
    forms = PUBLIC_FORMS[split]
    documents:list = []

    def new_maker(name:str) -> TextMaker:
        return TextMaker(split=split, rng=random.Random(f"MD-034:{split}:{name}"))   # 이름마다 고정된 난수

    def add(name:str, kind:str, text:str, variant:str = "", source:str = "", inserted:str = ""):
        documents.append({"name": name, "kind": kind, "variant": variant, "source": source, "inserted": inserted, "text": text})

    # 1) 공표 원문 + 고친 문서 (원문마다 2종 → 40건) + 민감 문단 (원문 열 개마다 길이 3종 → 30건)
    for number in range(1, PUBLIC_COUNT + 1):
        name = f"공표_{number:02d}"
        blocks = make_public_blocks(maker=new_maker(name), form=forms[number % len(forms)])
        add(name=name, kind="public", text=render(blocks), source=name)
        first_variant = (number % 2) * 2   # 홀수 원문은 뒤 두 종류, 짝수 원문은 앞 두 종류
        for variant in EDIT_VARIANTS[first_variant:first_variant + 2]:
            edited_name = f"{name}_{variant}"
            text = make_edited(variant=variant, blocks=blocks, maker=new_maker(edited_name))
            add(name=edited_name, kind="edited", text=text, variant=variant, source=name)
        if number <= 10:
            for length in SENSITIVE_LENGTHS:
                sensitive_name = f"{name}_민감{length}"
                text, inserted = insert_sensitive(blocks=blocks, maker=new_maker(sensitive_name), target_length=length)
                add(name=sensitive_name, kind="sensitive", text=text, variant=str(length), source=name, inserted=inserted)

    # 2) 무관 문서 (앞 30건은 같은 양식)
    for number in range(1, UNRELATED_COUNT + 1):
        name = f"무관_{number:03d}"
        maker = new_maker(name)
        if number <= FORM_UNRELATED_COUNT:
            text = render(make_public_blocks(maker=maker, form=forms[number % len(forms)]))
            add(name=name, kind="unrelated", text=text, variant="양식공유")
        else:
            add(name=name, kind="unrelated", text=make_passage(maker=maker, target_length=maker.rng.randint(800, 5000)), variant="일반")
    return documents
