#----------------------------------------------------------------------
# MD-027 원본 지문 평가셋 만들기 (모두 지어낸 글 — 실제 기관 · 사람 · 사업 정보 없음)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : cd moai_decide && .venv/bin/python tests/make_fingerprint_samples.py
#          옵션 --split eval|tune|both (default=both), --out 폴더 (default=tests/samples/fingerprint/generated)
# - 결과 : <out>/<split>/originals/원본_01.txt … , derived/원본_01_표수정.txt … , unrelated/무관_001.txt … ,
#          boilerplate.yaml(양식 문구), manifest.json(파일마다 종류 · 원본 · sha256)
# - 같은 코드면 늘 같은 글이 나온다 (난수 씨앗 고정). 만든 파일은 저장소에 넣지 않고 manifest 의 sha256 으로 같은지 확인한다.
#----------------------------------------------------------------------
# 왜 tune · eval 로 나누나 :
#   => 조각 크기 · 정규화 · 문턱은 tune 으로만 고르고, SC-001 · SC-002 는 eval 로만 잰다.
#   => 두 묶음은 낱말 목록 · 문장 틀 · 양식 · 난수 씨앗이 모두 다르다 (겹치는 파일 없음).
# 무엇을 닮게 했나 :
#   => 문장은 낱말을 무작위로 이은 것이라 뜻은 통하지 않는다. 지문은 글자 겹침만 보므로 겹침 구조(같은 문단 · 같은 양식)만 맞춘다.
#   => 원본 10건 중 4건은 무관 문서와 같은 양식을 쓴다 → '양식만 같은 무관 문서' 오탐이 실제로 일어날 수 있다.
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import os
import random
import unicodedata

# 전역 변수들 선언
#----------------------------------------------------------------------
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "tests", "samples", "fingerprint", "generated")

ORIGINAL_COUNT = 10             # 원본 수
FORM_ORIGINAL_COUNT = 4         # 그중 공통 양식을 쓰는 원본 수
UNRELATED_COUNT = 100           # 무관 문서 수
FORM_UNRELATED_COUNT = 30       # 그중 양식만 공유하는 문서 수
VARIANTS = ["표수정", "문단삭제", "발췌", "제목서식"]   # 파생 4종 (SC-001)

# 묶음마다 다른 낱말 · 문장 틀 (tune 과 eval 은 하나도 겹치지 않게)
WORDS = {
    "tune": {
        "nouns": """물류 창고 운송 배차 화물 냉장 포장 하역 재고 납품 검수 반품 노선 차량 정비 연료 타이어 운전 안전 교육
                    상담 고객 회원 멤버십 쿠폰 매장 진열 계산 영수 환불 직원 근무 급여 휴가 복지 채용 면접 평가 승진 인사
                    건물 승강기 소방 전기 배관 청소 경비 주차 조명 공조 도색 방수 균열 보수 점검 임대 계약 보증 관리 입주
                    서버 백업 장애 복구 배포 버전 로그 화면 버튼 메뉴 알림 검색 번역 음성 사진 영상 자막 색상 글꼴 배치
                    밀가루 설탕 버터 효모 반죽 오븐 크림 과일 시럽 포도 딸기 커피 원두 추출 우유 거품 접시 메뉴판 주방 위생""",
        "verbs": "정리 보관 확인 전달 교체 보충 기록 비교 조정 수거 접수 처리 공지 연기 취소 승인 요청 배정 측정 안내",
        "adverbs": "먼저 함께 다시 매주 천천히 따로 빠르게 고르게 새로 가끔",
    },
    "eval": {
        "nouns": """항법 추진 유도 탐지 표적 궤적 관성 위성 안테나 주파수 변조 증폭 필터 잡음 신호 수신 송신 암호 인증 열쇠
                    합금 용접 주조 단조 열처리 균질 피로 파단 인장 압축 비틀림 공차 치수 도면 금형 절삭 연마 도금 부식 윤활
                    예산 결산 전망 투자 회수 지분 인수 합병 실사 협상 조건 가격 원가 이익 환율 금리 채권 담보 상환 공시
                    촉매 반응 농도 용매 증류 결정 고분자 수지 접착 점도 분산 유화 산화 환원 이온 전극 전해 분리막 셀 모듈
                    댐 수문 제방 유량 강우 침수 배수 펌프 하천 퇴적 지반 말뚝 교량 터널 굴착 발파 계측 변위 침하 보강""",
        "verbs": "설계 검증 분석 산출 적용 제안 보완 도출 구축 시험 협의 개선 이관 폐쇄 통합 반영 추적 모의 해석 확보",
        "adverbs": "우선 별도로 병행하여 단계적으로 추가로 독립적으로 정밀하게 조기에 전면 반복",
    },
}
SENTENCE_PATTERNS = {
    "tune": [
        "{n1} {n2} {n3}은 {a1} {v1}했습니다.",
        "{n1}에서 {n2} {n3}을 {v1}하고 {n4}까지 {v2}했습니다.",
        "이번 달 {n1} {n2} 건수는 {d1}건으로 지난달보다 {d2}건 많습니다.",
        "{n1}와 {n2}는 {a1} {v1}하는 편이 좋겠습니다.",
        "{n1} {n2} 담당은 {n3} {n4}을 {v1}해 주세요.",
        "{d1}일부터 {n1} {n2}을 {v1}합니다.",
        "{n1}이 늦어져 {n2} {n3} 일정을 {v1}했습니다.",
    ],
    "eval": [
        "{n1}{n2} {n3}의 {n4}를 {a1} {v1}하여 {n5} 기준 {d1}까지 {v2}하였다.",
        "{n1} {n2} 구간에서 {n3} 값이 {d1}.{d2}로 나타나 {n4} {n5}를 {v1}한다.",
        "{n1}·{n2} {v1} 결과 {n3} {n4}에 {d1}% 여유가 있음을 {v2}함.",
        "{a1} {n1} {n2}를 {v1}하고 {n3} {n4} {v2} 계획을 세운다.",
        "{n1} {n2} {v1}에는 {d1}억 원, {n3} {v2}에는 {d2}억 원이 든다.",
        "{n1}{n2}은 {n3} {n4} 조건에 따라 {v1} 방식이 달라진다.",
        "{n1} {n2} 담당 조직은 {n3}{n4} {v1} 자료를 {d1}월까지 {v2}한다.",
    ],
}
# 양식 : 머리 · 꼬리 · 조항 문구 (여러 문서가 그대로 공유). {…} 자리는 문서마다 다른 값
FORMS = {
    "tune": [
        {"head": ["주간 업무 보고서", "보고 부서 : {org}", "아래와 같이 한 주의 업무 진행 상황을 보고드리오니 살펴보시기 바랍니다.",
                  "본 보고서는 매주 금요일 오후에 작성하며, 다음 주 월요일 회의 자료로 씁니다."],
         "tail": ["특이 사항이 있을 때에는 부서장에게 바로 알리고 이 보고서의 해당 칸에도 적어 주십시오.",
                  "작성 요령 : 진행 중인 일은 완료 예정일을 함께 적고, 늦어진 일은 까닭과 대책을 두 줄 안으로 적습니다."]},
        {"head": ["물품 매매 약정서", "사는 쪽 {org}와 파는 쪽은 아래 내용으로 물품 매매 약정을 맺는다.",
                  "이 약정에서 정하지 않은 사항은 두 쪽이 의논하여 정하고, 의논이 되지 않으면 상거래 관례에 따른다."],
         "tail": ["이 약정의 내용을 바꾸려면 두 쪽이 서명한 문서로 하여야 하며, 말로 한 약속은 효력이 없는 것으로 한다.",
                  "이 약정을 맺은 증거로 문서 두 부를 만들어 서명한 뒤 한 부씩 나누어 갖는다."]},
    ],
    "eval": [
        {"head": ["수신 내부결재", "(경유)", "제목 {org} 업무 추진 계획(안) 보고",
                  "1. 관련 근거에 따라 다음과 같이 추진하고자 하오니 검토 후 재가하여 주시기 바랍니다.",
                  "2. 귀 부서의 무궁한 발전을 기원하며, 협조하여 주신 데 대하여 깊이 감사드립니다."],
         "tail": ["붙임 1. 세부 추진 계획 1부. 2. 소요 예산 내역 1부. 3. 관련 법령 발췌본 1부. 끝.",
                  "이 문서는 전자문서시스템으로 결재 · 시행하며, 접수한 부서는 처리 결과를 기한 안에 회신하여야 합니다.",
                  "우편번호 00000 가상특별시 가상구 가상로 0 / 전화 00-0000-0000 / 전송 00-0000-0000 / 비공개(5)"]},
        {"head": ["용역 표준 계약서", "발주기관 {org}(이하 \"갑\"이라 한다)과 계약상대자(이하 \"을\"이라 한다)는 신의성실의 원칙에 따라 다음과 같이 계약을 체결한다.",
                  "제1조(목적) 이 계약은 갑이 의뢰한 용역을 을이 성실하게 수행하고 갑이 그 대가를 지급하는 데 필요한 사항을 정함을 목적으로 한다.",
                  "제2조(비밀유지) 을은 계약을 이행하면서 알게 된 갑의 업무상 비밀을 제3자에게 누설하거나 다른 목적으로 사용하여서는 아니 된다."],
         "tail": ["제9조(계약의 해지) 갑 또는 을은 상대방이 계약상의 의무를 이행하지 아니하는 경우 서면으로 이행을 최고하고, 정한 기간 안에 이행하지 아니하면 계약을 해지할 수 있다.",
                  "제10조(분쟁의 해결) 이 계약과 관련하여 분쟁이 생긴 때에는 상호 협의하여 해결하되, 협의가 이루어지지 아니하면 갑의 소재지를 관할하는 법원의 판결에 따른다.",
                  "이 계약의 성립을 증명하기 위하여 계약서 2부를 작성하여 갑과 을이 기명날인한 후 각각 1부씩 보관한다."]},
        {"head": ["회의 결과 보고", "회의 개요 : {org} 정례 협의",
                  "본 회의 자료는 참석자 확인을 거쳐 작성되었으며 이견이 있는 경우 회의일부터 3일 안에 주관 부서로 알려 주시기 바랍니다."],
         "tail": ["향후 일정 : 다음 회의는 주관 부서가 따로 알리며, 회의 자료는 회의 전날까지 참석자에게 보낸다.",
                  "본 결과 보고에 적힌 조치 사항은 담당 부서가 책임지고 이행하며, 이행 상황은 다음 회의에서 점검한다."]},
    ],
}


#------------------------------------------------------------------
# 글 하나를 만드는 도구 (묶음별 낱말 · 문장 틀을 들고 있음)
#------------------------------------------------------------------
class TextMaker:

    def __init__(self, split:str, rng:random.Random):
        self.split = split                              # 'tune' | 'eval'
        self.rng = rng                                  # 문서마다 새 난수 (씨앗 고정)
        self.nouns = WORDS[split]["nouns"].split()
        self.verbs = WORDS[split]["verbs"].split()
        self.adverbs = WORDS[split]["adverbs"].split()

    def sentence(self) -> str:
        rng = self.rng
        values:dict = {"a1": rng.choice(self.adverbs), "v1": rng.choice(self.verbs), "v2": rng.choice(self.verbs),
                       "d1": rng.randint(2, 97), "d2": rng.randint(2, 97)}
        for number in range(1, 6):
            values[f"n{number}"] = rng.choice(self.nouns)
        return rng.choice(SENTENCE_PATTERNS[self.split]).format(**values)

    def paragraph(self) -> str:
        sentences:list = []
        for _ in range(self.rng.randint(3, 6)):
            sentences.append(self.sentence())
        return " ".join(sentences)

    def heading(self) -> str:
        return f"## {self.rng.choice(self.nouns)} {self.rng.choice(self.nouns)} {self.rng.choice(self.verbs)}"

    def org_name(self) -> str:
        syllables = "가나다라마바사아자차카타파하고노도로모보소오조초코토포호"
        name = "".join(self.rng.choice(syllables) for _ in range(3))   # 지어낸 이름 3글자
        return f"가상{name}원"

    #------------------------------------------------------------------
    # 표 : 줄마다 칸 4개 [[이름, 수량, 단가, 비고], …]
    #------------------------------------------------------------------
    def table(self, row_count:int) -> list:
        rows:list = [["구분", "수량", "단가", "비고"]]
        for _ in range(row_count):
            rows.append([f"{self.rng.choice(self.nouns)} {self.rng.choice(self.nouns)}", str(self.rng.randint(1, 999)),
                         f"{self.rng.randint(10, 9999)},000", self.rng.choice(self.verbs)])
        return rows


#------------------------------------------------------------------
# 문서 구조(블록 목록) → 글
#   블록 : ('title'|'heading'|'para'|'form', 글) 또는 ('table', 줄 목록)
#------------------------------------------------------------------
def render(blocks:list, table_style:str = "pipe") -> str:
    lines:list = []
    for kind, value in blocks:
        if kind == "table":
            for row in value:
                if table_style == "pipe":
                    lines.append("| " + " | ".join(row) + " |")
                else:
                    lines.append("\t".join(row))
        else:
            lines.append(value)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


#------------------------------------------------------------------
# 원본 하나의 구조 (5천 ~ 1만 5천 자)
#------------------------------------------------------------------
def make_original(split:str, maker:TextMaker, form:dict = None) -> list:
    org = maker.org_name()
    blocks:list = [("title", f"# {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.nouns)} 추진 원본")]
    if form is not None:
        for line in form["head"]:
            blocks.append(("form", line.format(org=org)))
    for _ in range(maker.rng.randint(7, 14)):
        blocks.append(("heading", maker.heading()))
        for _ in range(maker.rng.randint(3, 5)):
            blocks.append(("para", maker.paragraph()))
    for _ in range(2):
        position = maker.rng.randint(len(blocks) // 2, len(blocks))
        blocks.insert(position, ("table", maker.table(row_count=maker.rng.randint(8, 14))))
    if form is not None:
        for line in form["tail"]:
            blocks.append(("form", line.format(org=org)))
    return blocks


#------------------------------------------------------------------
# 파생 4종
#------------------------------------------------------------------
# 1) 표수정 : 두 표의 숫자 · 이름 칸 대부분을 바꾸고 제목 · 첫머리 두 문단을 새로 씀
def derive_table_edit(blocks:list, maker:TextMaker) -> str:
    changed:list = []
    replaced_paragraphs = 0
    for kind, value in blocks:
        if kind == "title":
            changed.append((kind, f"# {maker.rng.choice(maker.nouns)} 현황 자료"))
        elif kind == "table":
            changed.append((kind, maker.table(row_count=len(value) - 1)))
        elif kind == "para" and replaced_paragraphs < 2:
            changed.append((kind, maker.paragraph()))
            replaced_paragraphs += 1
        else:
            changed.append((kind, value))
    return render(changed)


# 2) 문단삭제 : 문단 30 ~ 60% 를 지우고, 새 문단을 남은 문단 수의 20 ~ 60% 만큼 끼움
def derive_paragraph_delete(blocks:list, maker:TextMaker) -> str:
    delete_rate = maker.rng.uniform(0.3, 0.6)
    insert_rate = maker.rng.uniform(0.2, 0.6)
    kept:list = []
    for kind, value in blocks:
        is_deleted = kind in ("para", "table", "heading") and maker.rng.random() < delete_rate
        if not is_deleted:
            kept.append((kind, value))
    new_count = int(len(kept) * insert_rate)
    for _ in range(new_count):
        kept.insert(maker.rng.randint(1, len(kept)), ("para", maker.paragraph()))
    return render(kept)


# 3) 발췌 : 원본 한 곳에서 이어진 700 ~ 1,500자만 떼고, 새 앞뒤 문장(150 ~ 500자쯤)을 붙임
def derive_excerpt(blocks:list, maker:TextMaker) -> str:
    body_text = render([block for block in blocks if block[0] in ("para", "table")])
    length = maker.rng.randint(700, 1500)
    start = maker.rng.randint(0, max(0, len(body_text) - length))
    excerpt = body_text[start:start + length]
    intro = " ".join(maker.sentence() for _ in range(maker.rng.randint(2, 5)))   # 새로 쓴 앞말
    outro = " ".join(maker.sentence() for _ in range(maker.rng.randint(1, 5)))   # 새로 쓴 뒷말
    return f"{maker.heading()}\n\n{intro}\n\n{excerpt}\n\n{outro}\n"


# 4) 제목서식 : 제목 · 소제목을 새로 쓰고, 글머리표 · 줄바꿈 · 띄어쓰기 · 표 모양 · 어미를 바꿈 (절반은 자모 분리 NFD)
def derive_restyle(blocks:list, maker:TextMaker) -> str:
    changed:list = []
    for kind, value in blocks:
        if kind == "title":
            changed.append((kind, f"[참고] {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.nouns)} 정리본"))
        elif kind == "heading":
            changed.append((kind, f"□ {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.verbs)}"))
        elif kind == "para":
            restyled = value.replace("하였다.", "함").replace("한다.", "함").replace("했습니다.", "함").replace("합니다.", "함")
            pieces:list = []
            for word in restyled.split(" "):
                pieces.append(word)
                pieces.append("" if maker.rng.random() < 0.3 else " ")   # 띄어쓰기 10곳 중 3곳을 붙임
            changed.append((kind, "- " + "".join(pieces).strip().replace(". ", "\n- ")))
        else:
            changed.append((kind, value))
    text = render(changed, table_style="tab")
    if maker.rng.random() < 0.5:
        text = unicodedata.normalize("NFD", text)
    return text


DERIVE_FUNCS = {"표수정": derive_table_edit, "문단삭제": derive_paragraph_delete, "발췌": derive_excerpt, "제목서식": derive_restyle}


#------------------------------------------------------------------
# 무관 문서 : 양식이 있으면 양식 + 짧은 본문(600 ~ 2,500자), 없으면 본문만(800 ~ 8,000자)
#------------------------------------------------------------------
def make_unrelated(maker:TextMaker, form:dict = None) -> str:
    blocks:list = [("title", f"# {maker.rng.choice(maker.nouns)} {maker.rng.choice(maker.verbs)} 안내")]
    target_length = maker.rng.randint(800, 8000)
    if form is not None:
        target_length = maker.rng.randint(600, 2500)
        org = maker.org_name()
        for line in form["head"]:
            blocks.append(("form", line.format(org=org)))
    body_length = 0
    while body_length < target_length:
        paragraph = maker.paragraph()
        body_length += len(paragraph)
        blocks.append(("para", paragraph))
    if maker.rng.random() < 0.5:
        blocks.append(("table", maker.table(row_count=maker.rng.randint(3, 8))))
    if form is not None:
        for line in form["tail"]:
            blocks.append(("form", line.format(org=org)))
    return render(blocks)


#------------------------------------------------------------------
# 묶음 하나를 메모리에 만든다. (measure 도구 · 시험이 파일 없이도 씀)
# -in : split:str = 'tune' | 'eval'
# -out: documents:list = [{name, kind(original|derived|unrelated), variant, source, form, text}]
#------------------------------------------------------------------
def build_split(split:str) -> list:
    assert split in WORDS, f'split is wrong: {split}'
    documents:list = []
    forms = FORMS[split]

    # 1) 원본 · 파생
    for number in range(1, ORIGINAL_COUNT + 1):
        name = f"원본_{number:02d}"
        maker = TextMaker(split=split, rng=random.Random(f"{split}:{name}"))
        form = forms[number % len(forms)] if number <= FORM_ORIGINAL_COUNT else None
        blocks = make_original(split=split, maker=maker, form=form)
        documents.append({"name": name, "kind": "original", "variant": "", "source": name, "form": form is not None,
                          "text": render(blocks)})
        for variant in VARIANTS:
            variant_maker = TextMaker(split=split, rng=random.Random(f"{split}:{name}:{variant}"))
            documents.append({"name": f"{name}_{variant}", "kind": "derived", "variant": variant, "source": name,
                              "form": form is not None, "text": DERIVE_FUNCS[variant](blocks, variant_maker)})

    # 2) 무관 (앞 30건은 양식 공유)
    for number in range(1, UNRELATED_COUNT + 1):
        name = f"무관_{number:03d}"
        maker = TextMaker(split=split, rng=random.Random(f"{split}:{name}"))
        form = forms[number % len(forms)] if number <= FORM_UNRELATED_COUNT else None
        documents.append({"name": name, "kind": "unrelated", "variant": "양식공유" if form else "일반", "source": "",
                          "form": form is not None, "text": make_unrelated(maker=maker, form=form)})
    return documents


#------------------------------------------------------------------
# 양식 문구 목록 (운영자가 '우리 기관 양식'을 등록했을 때를 흉내 냄)
#------------------------------------------------------------------
def form_phrases(split:str) -> list:
    phrases:list = []
    for form in FORMS[split]:
        for line in form["head"] + form["tail"]:
            for piece in line.split("{org}"):   # 빈칸 앞뒤를 따로
                if piece.strip():
                    phrases.append(piece.strip())
    return phrases


#------------------------------------------------------------------
# 파일로 쓴다.
#------------------------------------------------------------------
def write_split(split:str, out_dir:str) -> dict:
    folder_of_kind = {"original": "originals", "derived": "derived", "unrelated": "unrelated"}
    split_dir = os.path.join(out_dir, split)
    manifest:dict = {"split": split, "files": []}
    for document in build_split(split):
        relative_path = os.path.join(folder_of_kind[document["kind"]], document["name"] + ".txt")
        full_path = os.path.join(split_dir, relative_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        data = document["text"].encode("utf-8")
        with open(full_path, "wb") as text_file:
            text_file.write(data)
        manifest["files"].append({"path": relative_path, "kind": document["kind"], "variant": document["variant"],
                                  "source": document["source"], "form": document["form"], "chars": len(document["text"]),
                                  "sha256": hashlib.sha256(data).hexdigest()})
    # 양식 문구 : JSON 문자열은 YAML 문자열로도 그대로 읽힌다
    with open(os.path.join(split_dir, "boilerplate.yaml"), "w", encoding="utf-8") as yaml_file:
        yaml_file.write("PHRASES:\n")
        for phrase in form_phrases(split):
            yaml_file.write(f"  - {json.dumps(phrase, ensure_ascii=False)}\n")
    with open(os.path.join(split_dir, "manifest.json"), "w", encoding="utf-8") as manifest_file:
        json.dump(manifest, manifest_file, ensure_ascii=False, indent=1)
    return manifest


def main():
    parser = argparse.ArgumentParser(description="MD-027 원본 지문 평가셋 만들기 (합성 글)")
    parser.add_argument("--split", default="both", choices=["tune", "eval", "both"])
    parser.add_argument("--out", default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    splits = ["tune", "eval"] if args.split == "both" else [args.split]
    for split in splits:
        manifest = write_split(split=split, out_dir=args.out)
        print(f"*{split}: 파일 {len(manifest['files'])}개 → {os.path.join(args.out, split)}")


if __name__ == "__main__":
    main()
