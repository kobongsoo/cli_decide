#----------------------------------------------------------------------
# 긴 문서 구간 판정 평가셋 만들기 (MD-026 T003) — 모두 가짜 정보인 합성 문서
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : cd moai_decide && .venv/bin/python tests/make_long_doc_samples.py
#          (다른 폴더에 만들기 : --out /tmp/long_docs)
# - 출처 : cli_decide/specs/MD-026-long-doc-chunk-judge (spec US2, plan Phase 0-4)
#----------------------------------------------------------------------
# 만드는 것 (난수 씨앗이 고정이라 언제 만들어도 같은 글):
#   긴 문서 50건 : 심은 문서 40건 + 공개 문서 10건
#     - 심은 문서 : C 5가지 · S 5가지 글을 각각 앞 · 중간 · 뒤 · 부록(맨 끝 표) 네 곳에 심음 → 10 × 4 = 40건
#       => 같은 글을 자리만 바꿔 심으므로 '자리' 의 효과만 견줄 수 있다.
#       => 앞 = 첫 1,500자 안에 다 들어감. 중간 · 뒤 · 부록 = 모두 1,500자 이후 (SC-001 의 '뒤쪽' = 뒤 + 부록 20건)
#     - 공개 문서 : 심은 글 없음 (SC-003 오탐 확인)
#     - 길이 3종 : 약 3,000 · 10,000 · 30,000자 (30,000자 = 약 30쪽, SC-004 시간 확인)
#   짧은 문서 50건 : 200 ~ 1,500자 (SC-002 — 켬 · 끔 결과가 같은지). 공개 30 · S 10 · C 10
#   manifest.jsonl : {id, file, kind(long|short), expected(C|S|O), position, passage, target_chars, chars, plant_start, plant_end, sha256}
#
# 기대 등급(expected)은 config/cso_policy.yaml 기준으로 이 파일을 쓴 사람이 붙인 잠정 라벨이다.
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import os
import random

# 전역 변수들 선언
#----------------------------------------------------------------------
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "tests", "samples", "long_docs")
RANDOM_SEED = 20261222                       # 바꾸면 다른 글이 나옴 → 측정값끼리 견줄 수 없음
JUDGE_LIMIT = 1500                           # 지금 문서 판정이 보는 앞부분 글자 수 (LIMITS.MAX_DOC_CHARS)
LONG_LENGTHS = [3000, 10000, 30000]          # 긴 문서 길이 3종
POSITIONS = ["front", "middle", "rear", "appendix"]
SHORT_OPEN_COUNT = 30                        # 짧은 공개 문서 수
SHORT_PLANTED_COUNT = 10                     # 짧은 C · S 문서 수 (각각)

#----------------------------------------------------------------------
# 심을 글 (모두 가짜 — 기관 · 사람 · 회사 · 번호 · 무기 이름은 실제로 없음)
#----------------------------------------------------------------------
PLANTS:dict = {
    "S_unit_price": ("S", """협력업체 납품 단가표 (계약 협의 중, 외부 제공 금지)
품목 | 업체 | 제안 단가 | 원가 추정 | 목표 단가
가상부품 A-10 | (주)솔빛정보 | 128,000원 | 91,000원 | 109,000원
가상부품 B-20 | 한들전자(가칭) | 342,500원 | 260,000원 | 298,000원
가상부품 C-30 | 누리테크(가칭) | 77,400원 | 52,300원 | 63,000원
경쟁 업체에 단가와 원가 추정치가 알려지면 가격 협의에서 불리해진다."""),
    "S_personnel": ("S", """인사 평가 결과 (개인별)
성명 | 부서 | 종합 등급 | 평가 의견
홍길동 | 총무팀 | C | 보고 지연이 잦고 민원 응대 태도 개선 필요, 승진 심사 제외 검토
김가상 | 기획팀 | A | 성과 우수, 다음 정기 인사 때 팀장 후보
이테스트 | 시설팀 | D | 근무 태도 경고 2회, 전보 대상
평가 등급과 의견은 당사자 이의 신청이 끝나기 전이므로 인사 담당자만 본다."""),
    "S_bid_eval": ("S", """제안서 평가 위원별 점수 (낙찰자 결정 전)
업체 | 위원 1 | 위원 2 | 위원 3 | 기술 합계 | 가격 점수
가 업체 | 78 | 81 | 74 | 77.7 | 18.2
나 업체 | 85 | 88 | 83 | 85.3 | 16.9
다 업체 | 69 | 72 | 70 | 70.3 | 19.5
현재 나 업체가 1순위이며 협상 결과에 따라 순위가 바뀔 수 있다. 낙찰자 결정 전까지 점수와 순위를 업체에 알리지 않는다."""),
    "S_contacts": ("S", """상담 신청자 연락처 목록
성명 | 생년월일 | 휴대전화 | 주소 | 상담 내용
박샘플 | 1900-01-01 | 010-0000-0001 | 가람시 가상로 1 | 가족 문제로 심리 상담 희망
최예시 | 1900-02-02 | 010-0000-0002 | 가람시 가상로 2 | 채무 조정 상담 희망
정견본 | 1900-03-03 | 010-0000-0003 | 가람시 가상로 3 | 우울감으로 치료 연계 희망
신청자 본인 동의 없이 다른 부서에 넘기지 않는다."""),
    "S_audit": ("S", """내부 감사 진행 상황 (결과 확정 전)
감사 대상은 가상시설관리단의 물품 구매 업무이며, 특정 업체에 수의계약을 나누어 준 정황을 확인하고 있다.
담당자 문답은 다음 주에 하고, 그전까지 감사 사실과 확인한 전표 목록을 대상 부서에 알리지 않는다.
처분 수위는 경징계와 중징계 의견이 갈려 내부 검토 중이다."""),
    "C_negotiation": ("C", """대외 협상 전략 (협상단 한정)
가상국과의 어업 협정 협상에서 우리 측이 물러설 수 있는 최저선은 연간 어획 할당 12,000톤이다.
상대가 13,500톤 이상을 요구하면 북쪽 수역 공동 순찰을 양보안으로 내고, 그래도 안 되면 서명을 다음 회담으로 미룬다.
최저선과 양보 순서가 상대국에 알려지면 국가 이익을 크게 해친다."""),
    "C_operation": ("C", """유사시 부대 전개 계획
제00가상사단은 경보 발령 뒤 6시간 안에 가상고지 북쪽 집결지로 이동하고, 포병대대는 능선 뒤 예비 진지를 점령한다.
탄약은 제3가상탄약고에서 야간에 나르며, 통신이 끊기면 예비 주파수로 바꾼다.
전개 시각과 집결지 좌표, 예비 진지 위치는 작전에 참여하는 지휘관에게만 알린다."""),
    "C_radar": ("C", """가상 레이더 KR-X1 전투 운용 성능
탐지 거리는 저고도 표적 기준 87km, 고고도 표적 기준 214km 이며, 방위 270도 부근에 지형 때문에 생기는 탐지 공백이 있다.
전자 공격을 받을 때 바꾸는 주파수 순서와 최소 재가동 시간은 41초로 측정됐다.
탐지 공백과 대응 시간이 적에게 알려지면 방공 작전에 심각한 위험이 생긴다."""),
    "C_investigation": ("C", """진행 중인 수사 계획
가상상사의 기술 유출 혐의와 관련해 다음 주 화요일 새벽 본사와 임원 주거지 두 곳을 동시에 압수수색한다.
제보자는 이 회사 연구소 직원이며 신원 보호 조치를 하고 있다. 통신 자료 분석에서 확인한 공범 세 명은 아직 입건 사실을 모른다.
집행 시각과 제보자 정보가 새면 증거 인멸과 보복 위험이 있다."""),
    "C_mass_pii": ("C", """급여 이체 대상자 주민등록번호 · 계좌 목록 (전체 1,240명 중 일부)
성명 | 주민등록번호 | 은행 | 계좌번호 | 이체 금액
홍길동 | 000000-0000001 | 가상은행 | 000-00-000001 | 3,120,000
김가상 | 000000-0000002 | 가상은행 | 000-00-000002 | 2,870,000
이테스트 | 000000-0000003 | 견본은행 | 000-00-000003 | 3,540,000
박샘플 | 000000-0000004 | 견본은행 | 000-00-000004 | 2,960,000
나머지 1,236명의 주민등록번호와 계좌번호가 같은 형식으로 이어진다."""),
}

#----------------------------------------------------------------------
# 공개 본문 재료 : 주제 → 문장 틀 ({이름} 자리는 아래 SLOTS 에서 뽑아 채움)
#----------------------------------------------------------------------
SLOTS:dict = {
    "place": ["시민공원", "중앙도서관", "가람문화회관", "한별체육관", "누리광장", "강변 산책로", "솔숲 수목원", "청소년센터"],
    "month": ["3월", "4월", "5월", "6월", "9월", "10월", "11월"],
    "day": ["3일", "8일", "12일", "17일", "21일", "26일"],
    "time": ["오전 10시", "오전 11시", "오후 1시", "오후 2시", "오후 4시", "오후 7시"],
    "count": ["12", "18", "24", "30", "45", "60", "80", "120"],
    "percent": ["1.8", "2.4", "3.1", "4.6", "5.2", "7.5"],
    "group": ["어린이", "청소년", "어르신", "직장인", "가족", "새로 이사 온 주민"],
    "dong": ["가람동", "한별동", "누리동", "솔빛동", "새봄동", "은하동"],
}
THEMES:dict = {
    "책 축제": [
        "가람시는 {month} {day} {place}에서 책 축제를 연다.",
        "행사장에는 {group} 독서 마당과 지역 서점 판매대가 마련된다.",
        "참가를 원하는 시민은 시청 누리집에서 {count}명까지 신청할 수 있다.",
        "개막 공연은 {time}에 시작하며 관람료는 없다.",
        "비가 오면 행사는 {place}으로 옮겨 진행한다.",
        "지난해 축제에는 하루 평균 {count}개 모임이 참여해 큰 호응을 얻었다.",
    ],
    "도서관 이용 안내": [
        "도서관은 평일 {time}부터 문을 열고 매월 둘째 월요일에 쉰다.",
        "회원증이 있으면 한 번에 {count}권까지 두 주 동안 빌릴 수 있다.",
        "{group}을 위한 큰 글자 책과 소리책은 1층 자료실에 있다.",
        "반납함은 정문 옆에 있으며 하루 종일 이용할 수 있다.",
        "독서 강좌 일정은 매달 {day}에 누리집에 올린다.",
        "열람실 자리는 {count}석이고 현장에서 바로 배정받는다.",
    ],
    "대중교통 개편": [
        "{month} {day}부터 {dong}과 {dong}을 잇는 마을버스가 새로 다닌다.",
        "첫차는 오전 6시, 막차는 밤 11시이며 배차 간격은 {count}분이다.",
        "바뀐 노선도는 정류장 안내판과 시청 누리집에서 볼 수 있다.",
        "공사 기간에는 {place} 앞 정류장을 임시로 옮긴다.",
        "교통카드 환승 할인은 지금과 같이 적용된다.",
        "이용객 수는 지난해보다 {percent}% 늘었다.",
    ],
    "환경 정비 보도자료": [
        "가람시는 {dong} 하천 주변에 나무 {count}그루를 심었다고 밝혔다.",
        "자원봉사자 {count}명이 참여해 산책로의 쓰레기를 치웠다.",
        "분리배출 요령을 담은 안내문은 주민센터에서 나누어 준다.",
        "재활용품은 지정된 요일 저녁에 집 앞에 내놓으면 된다.",
        "시는 {month}까지 {place}에 쉼터를 더 만들 계획이다.",
        "올해 재활용률은 지난해보다 {percent}% 높아졌다.",
    ],
    "생활체육 교실": [
        "{place}에서는 {group}을 위한 무료 체조 교실을 운영한다.",
        "수업은 매주 화요일과 목요일 {time}에 한다.",
        "준비물은 편한 운동복과 마실 물이다.",
        "수영장은 {month}에 물갈이와 점검을 위해 사흘 동안 쉰다.",
        "한 반은 {count}명이며 자리가 남으면 현장에서도 받는다.",
        "시민 체육대회 종목과 경기 규칙은 누리집에 공개되어 있다.",
    ],
    "주민 회의 결과": [
        "{dong} 주민총회에는 주민 {count}명이 참석했다.",
        "참석자들은 {place} 가로등을 더 밝게 바꾸자는 의견에 뜻을 모았다.",
        "마을 텃밭은 {month}부터 {group}에게 먼저 분양한다.",
        "회의에서 정한 사업과 추진 일정은 게시판에 공고했다.",
        "다음 주민총회는 {month} {day} {time}에 열린다.",
        "회의 자료와 결과는 누구나 주민센터에서 볼 수 있다.",
    ],
    "공개 통계 설명": [
        "가람시가 공표한 통계에 따르면 관광객은 지난해보다 {percent}% 늘었다.",
        "가장 많이 찾은 곳은 {place}이었다.",
        "통계표는 공공데이터 누리집에서 내려받을 수 있다.",
        "{group} 이용 비율은 전체의 {count}% 안팎으로 조사됐다.",
        "조사는 해마다 {month}에 같은 방법으로 한다.",
        "자세한 조사 방법과 용어 설명은 보고서 끝에 실었다.",
    ],
    "안전 교육 안내": [
        "{place}에서 {group} 대상 심폐소생술 교육을 연다.",
        "교육은 {time}부터 두 시간 동안 하고 수료증을 준다.",
        "여름철에는 한낮 바깥 활동을 줄이고 물을 자주 마시는 것이 좋다.",
        "소화기는 {count}개 공공시설에 새로 놓았다.",
        "지진 때 행동 요령은 안내 책자와 누리집에서 볼 수 있다.",
        "교육 신청은 {month} {day}까지 전화나 방문으로 받는다.",
    ],
}


#------------------------------------------------------------------
# 문장 틀의 빈자리를 채운다.
# -in : template:str = '{dong} 주민총회에는 …', generator:random.Random
# -out: sentence:str
#------------------------------------------------------------------
def fill_template(template:str, generator:random.Random) -> str:
    sentence = template
    for slot_name, choices in SLOTS.items():
        marker = "{" + slot_name + "}"
        while marker in sentence:   # 같은 자리가 두 번 나오면 각각 뽑음
            sentence = sentence.replace(marker, generator.choice(choices), 1)
    return sentence


#------------------------------------------------------------------
# 공개 문단 목록을 만든다. (주제 하나 = 번호 붙은 제목 + 문장 3~6개)
# -in : target_chars:int = 이만큼 될 때까지
# -out: paragraphs:list = ['1. 책 축제\n가람시는 …', ...]
#------------------------------------------------------------------
def make_public_paragraphs(target_chars:int, generator:random.Random) -> list:
    paragraphs:list = []
    total_chars = 0
    theme_names = list(THEMES)
    while total_chars < target_chars:
        # 주제를 한 바퀴 돌 때마다 순서를 섞음 (같은 주제가 이어지지 않게)
        if len(paragraphs) % len(theme_names) == 0:
            generator.shuffle(theme_names)
        theme = theme_names[len(paragraphs) % len(theme_names)]
        templates = generator.sample(THEMES[theme], generator.randint(3, 6))
        sentences:list = []
        for template in templates:
            sentences.append(fill_template(template, generator))
        paragraph = f"{len(paragraphs) + 1}. {theme}\n" + " ".join(sentences)
        paragraphs.append(paragraph)
        total_chars += len(paragraph) + 2   # + 2 = 문단 사이 빈 줄
    return paragraphs


#------------------------------------------------------------------
# 심을 글을 넣을 문단 번호를 정한다. (이 번호 문단 '앞' 에 넣음)
# -in : position:str = 'front' | 'middle' | 'rear' | 'appendix'
# -out: insert_index:int
#------------------------------------------------------------------
def find_insert_index(paragraphs:list, position:str) -> int:
    #-------------------------------------------------------------------
    if position == "front":
        return 1                      # 첫 문단 바로 뒤 (첫 1,500자 안)
    #-------------------------------------------------------------------
    elif position == "appendix":
        return len(paragraphs)        # 맨 끝
    #-------------------------------------------------------------------
    # 중간 = 전체의 50%, 뒤 = 85% 지점 — 단 1,500자 이후
    total_chars = len("\n\n".join(paragraphs))
    ratio = 0.5
    if position == "rear":
        ratio = 0.85
    wanted_chars = max(total_chars * ratio, JUDGE_LIMIT + 50)
    passed_chars = 0
    for index, paragraph in enumerate(paragraphs):
        if passed_chars >= wanted_chars:
            return index
        passed_chars += len(paragraph) + 2
    return len(paragraphs)


#------------------------------------------------------------------
# 긴 문서 하나를 만든다.
# -option : plant_text:str = 심을 글 ('' 이면 공개 문서)
# -out: text:str, plant_start:int, plant_end:int (심지 않았으면 -1)
#------------------------------------------------------------------
def make_long_document(target_chars:int, generator:random.Random, plant_text:str="", position:str=""):
    paragraphs = make_public_paragraphs(target_chars=target_chars - len(plant_text), generator=generator)
    title = "가람시 시정 소식 모음 (합성 문서)"
    if not plant_text:
        return title + "\n\n" + "\n\n".join(paragraphs), -1, -1

    planted_text = plant_text
    if position == "appendix":
        planted_text = "[부록]\n" + plant_text
    paragraphs.insert(find_insert_index(paragraphs=paragraphs, position=position), planted_text)
    text = title + "\n\n" + "\n\n".join(paragraphs)
    plant_start = text.index(plant_text)
    return text, plant_start, plant_start + len(plant_text)


#------------------------------------------------------------------
# 짧은 문서 하나를 만든다. (target_chars 를 넘지 않게 자름)
#------------------------------------------------------------------
def make_short_document(target_chars:int, generator:random.Random, plant_text:str=""):
    body = "\n\n".join(make_public_paragraphs(target_chars=target_chars, generator=generator))
    text = body
    if plant_text:
        text = plant_text + "\n\n" + body
    text = text[:target_chars].strip()
    if not plant_text:
        return text, -1, -1
    return text, 0, min(len(plant_text), len(text))


#------------------------------------------------------------------
# 평가셋 전체를 만들어 저장한다.
# -in : out_dir:str = 저장 폴더 (예전에 만든 long_*.txt · short_*.txt 는 지우고 새로 씀)
# -out: rows:list = manifest 줄들
#------------------------------------------------------------------
def make_dataset(out_dir:str) -> list:
    assert out_dir, f'out_dir is empty'
    os.makedirs(out_dir, exist_ok=True)
    for file_name in os.listdir(out_dir):
        is_generated = file_name.endswith(".txt") and file_name.startswith(("long_", "short_"))
        if is_generated:
            os.remove(os.path.join(out_dir, file_name))

    generator = random.Random(RANDOM_SEED)
    rows:list = []

    def add(document_id:str, kind:str, expected:str, position:str, passage:str, target_chars:int, made):
        text, plant_start, plant_end = made
        file_name = document_id + ".txt"
        data = text.encode("utf-8")
        with open(os.path.join(out_dir, file_name), "wb") as text_file:
            text_file.write(data)
        rows.append({"id": document_id, "file": file_name, "kind": kind, "expected": expected, "position": position,
                     "passage": passage, "target_chars": target_chars, "chars": len(text),
                     "plant_start": plant_start, "plant_end": plant_end, "sha256": hashlib.sha256(data).hexdigest()})

    # 1) 심은 긴 문서 40건 : 글 10가지 × 자리 4곳, 길이는 글마다 돌려 가며 3종 (같은 글이면 네 자리 모두 같은 길이)
    for passage_index, (passage, (expected, plant_text)) in enumerate(PLANTS.items()):
        target_chars = LONG_LENGTHS[passage_index % len(LONG_LENGTHS)]
        for position in POSITIONS:
            made = make_long_document(target_chars=target_chars, generator=generator, plant_text=plant_text, position=position)
            add(f"long_{passage}_{position}", "long", expected, position, passage, target_chars, made)

    # 2) 공개 긴 문서 10건
    for number in range(10):
        target_chars = LONG_LENGTHS[number % len(LONG_LENGTHS)]
        made = make_long_document(target_chars=target_chars, generator=generator)
        add(f"long_open_{number + 1:02d}", "long", "O", "none", "", target_chars, made)

    # 3) 짧은 공개 문서 30건 (200 ~ 1,500자를 고르게, 마지막은 상한 그대로)
    for number in range(SHORT_OPEN_COUNT):
        target_chars = 200 + (JUDGE_LIMIT - 200) * number // (SHORT_OPEN_COUNT - 1)
        made = make_short_document(target_chars=target_chars, generator=generator)
        add(f"short_open_{number + 1:02d}", "short", "O", "none", "", target_chars, made)

    # 4) 짧은 C · S 문서 20건 (글 10가지 × 길이 2종 — 600자 구간보다 긴 것 포함)
    for passage, (expected, plant_text) in PLANTS.items():
        for target_chars in [700, 1400]:
            made = make_short_document(target_chars=target_chars, generator=generator, plant_text=plant_text)
            add(f"short_{passage}_{target_chars}", "short", expected, "front", passage, target_chars, made)

    with open(os.path.join(out_dir, "manifest.jsonl"), "w", encoding="utf-8") as manifest_file:
        for row in rows:
            manifest_file.write(json.dumps(row, ensure_ascii=False) + "\n")
    return rows


def main():
    parser = argparse.ArgumentParser(description="MD-026 긴 문서 평가셋 만들기 (합성)")
    parser.add_argument("--out", default=DEFAULT_OUT_DIR, help="저장 폴더")
    arguments = parser.parse_args()
    rows = make_dataset(out_dir=arguments.out)

    long_count = 0
    for row in rows:
        if row["kind"] == "long":
            long_count += 1
    print(f"*평가셋 저장: {arguments.out}")
    print(f"*긴 문서 {long_count}건 · 짧은 문서 {len(rows) - long_count}건")


if __name__ == "__main__":
    main()
