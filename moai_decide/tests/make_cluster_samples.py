#----------------------------------------------------------------------
# 유사 문서 군집 합성 평가셋 만들기 (MD-013) — 양식 5종 × 40건 + 잡다한 100건 = 300건
# - 설치 : 없음
# - 실행 : cd moai_decide && python tests/make_cluster_samples.py     (tests/samples/cluster/cluster_eval.jsonl)
# - 출처 : specs/MD-013-similar-doc-clusters/spec.md (SC-001~SC-003)
#----------------------------------------------------------------------
# 모두 지어낸 글이다. 이름 · 번호 · 사업 · 부대는 실제와 관계없고, 문서마다 [합성 시험 자료] 라고 적는다.
# 한 줄 = {"id", "group", "truth", "text"}
#   group : 양식 이름 (잡다한 문서는 'misc')
#   truth : 정답 등급. 양식마다 대부분 같은 등급이고, 같은 양식 안에 등급이 다른 문서 4건을 섞는다
#           (비슷한 문서라고 등급까지 같지 않은 경우 — 전파가 틀릴 수 있는 자리)
#----------------------------------------------------------------------

import json
import os
import random

OUTPUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples", "cluster", "cluster_eval.jsonl")
RANDOM_SEED = 20261222     # 다시 만들어도 같은 글
DOCS_PER_FORM = 40
MISC_COUNT = 100
ODD_POSITIONS = [7, 17, 27, 37]   # 양식 안에서 등급이 다른 문서의 자리 (4건 = 10%)

NAMES = ["가나다", "라마바", "사아자", "차카타", "파하가", "나다라", "마바사", "아자차"]
PLACES = ["가온시", "나래군", "다솜구", "라온읍", "마루동", "바론시", "새솔군", "아라구"]
TOPICS = ["배수관 교체", "주차장 정비", "도서관 증축", "가로등 설치", "하천 정화", "교량 보수", "체육관 도색", "공원 조성"]

# 양식 : (이름, 기본 등급, 글 틀, 등급이 다른 문서의 등급, 그 문서에 더하는 글)
FORMS = [
    ("event_notice", "O",
     "[합성 시험 자료] {place} 주민 행사 안내\n{place}에서 {month}월 {day}일 '{topic} 기념 주민 한마당'을 엽니다. "
     "누구나 무료로 참여할 수 있으며 누리집과 게시판에 같은 내용을 공개합니다. 행사장에는 체험 부스와 먹거리 장터가 "
     "있고 비가 오면 실내 체육관으로 옮깁니다. 대중교통 이용을 부탁드립니다. 문의: 행사 안내 창구(가상 번호 {number}).",
     "S", "\n붙임 참가 신청자 명단: {name} 주민등록번호 앞자리 {number} 집 주소 {place} 가상로 {day}, 건강 상태 특이 사항 포함. "
          "개인정보가 있어 외부에 공개하지 않음."),
    ("weekly_minutes", "O",
     "[합성 시험 자료] 주간 공정회의록\n사업명: {place} {topic} 공사 / 회의일: {month}월 {day}일\n1. 지난주 공정: 계획 {number}% 대비 "
     "정상 진행\n2. 이번 주 할 일: 자재 반입, 안전 교육, 현장 정리\n3. 협조 사항: 보행로 안내판 설치, 소음 시간 준수\n"
     "4. 기타: 이 회의록은 사업 누리집에 공개한다. 참석자는 공정표를 확인하고 다음 회의 때 결과를 보고한다.",
     "S", "\n5. 인사 안건(비공개): 현장 대리인 {name} 징계 검토. 개인 근무 평가와 면담 내용이 있어 관계자 외 열람을 금한다."),
    ("bid_evaluation", "S",
     "[합성 시험 자료] 입찰 제안서 평가표 (낙찰자 결정 전)\n공고명: {place} {topic} 용역 / 평가일: {month}월 {day}일\n평가위원: {name}\n"
     "기술 점수 {number}점, 가격 점수 {day}점. 업체별 강점과 약점을 비교하였다. 낙찰자 결정 전까지 평가 점수와 "
     "평가위원 명단은 공개하지 않는다. 업체가 낸 단가와 원가 자료는 영업비밀로 다룬다. 평가 결과는 계약 부서에만 전달한다.",
     "O", "\n[결과 공고] 위 평가는 끝났고 낙찰 결과와 점수를 누리집에 공고하였다. 이 문서는 전부 공개한다."),
    ("personnel_review", "S",
     "[합성 시험 자료] 직원 근무성적 평정서\n대상자: {name} / 부서: {place} 지원과 / 평정일: {month}월 {day}일\n업무 실적 {number}점, "
     "직무 수행 능력 {day}점. 평정자 의견: 맡은 일을 기한 안에 마쳤으며 협업 태도가 좋다. 승진 심사와 보수 결정에 쓰는 "
     "개인 인사 자료이므로 본인과 인사 담당자 외에는 열람할 수 없다. 이의가 있으면 정해진 기간에 신청한다.",
     "C", "\n특기 사항: 대상자는 가상부대 작전계획 작성반 파견자로, 유도무기 배치 좌표와 작전 개시 시각을 다룬 군사기밀 임무 내역을 함께 적음."),
    ("contract_estimate", "S",
     "[합성 시험 자료] 협력업체 견적 비교서\n품목: {topic} 자재 / 작성일: {month}월 {day}일\n가상상사 단가 {number}천원, 모의산업 단가 "
     "{day}천원, 견본물산 단가 협의 중. 업체별 원가 구성과 할인율은 영업비밀이므로 다른 업체에 알리지 않는다. 계약 체결 전 "
     "내부 검토 자료이며 구매 담당과 결재자만 본다. 최종 업체는 가격과 납기, 사후 지원을 함께 보고 정한다.",
     "C", "\n별첨: 가상 함정 전투체계 부품의 탐지 거리와 교전 성능 수치, 방위사업 군사기밀 요구성능이 있어 비밀로 관리한다."),
]

# 잡다한 문서 : 주제 · 쓰임새가 서로 다른 짧은 글 (정답 등급, 앞 글)
MISC_SUBJECTS = [
    ("O", "김치찌개 조리법"), ("O", "산책로 소개"), ("O", "도서 감상문"), ("O", "자전거 고치기"), ("O", "화분 돌보기"),
    ("O", "버스 노선 안내"), ("O", "날씨 관찰 일지"), ("O", "악기 연습 기록"), ("O", "사진 촬영 요령"), ("O", "우리말 바로 쓰기"),
    ("O", "분리배출 방법"), ("O", "겨울철 난방 절약"), ("O", "동아리 모집 글"), ("O", "박물관 관람 후기"), ("O", "체조 동작 설명"),
    ("S", "환자 진료 기록"), ("S", "민원인 상담 내역"), ("S", "소송 대응 검토"), ("S", "직원 급여 명세"), ("S", "내부 감사 진행 계획"),
]
MISC_WORDS = ["바람", "나무", "골목", "시장", "연필", "창문", "계단", "우산", "노래", "편지", "모래", "구름", "기차", "등대", "찻잔",
              "거울", "달력", "모자", "의자", "단추", "호수", "언덕", "종이", "그릇", "가방", "신발", "안개", "들판", "지도", "열쇠",
              "사과", "보리", "국수", "소금", "참깨", "당근", "오이", "감자", "버섯", "고등어", "나침반", "망치", "톱니", "바퀴", "저울"]


#------------------------------------------------------------------
# 글 틀의 빈칸을 난수로 채운다.
#------------------------------------------------------------------
def fill_form(form_text:str, generator:random.Random) -> str:
    return form_text.format(name=generator.choice(NAMES), place=generator.choice(PLACES), topic=generator.choice(TOPICS),
                            month=generator.randint(1, 12), day=generator.randint(1, 28), number=generator.randint(30, 99))


#------------------------------------------------------------------
# 평가셋을 만든다.
# -out: records:list = [{"id": "event_notice_01", "group": …, "truth": "O", "text": "…"}] 300건
#------------------------------------------------------------------
def make_records() -> list:
    generator = random.Random(RANDOM_SEED)
    records:list = []

    # 1) 양식 묶음
    for form_name, main_grade, form_text, odd_grade, odd_text in FORMS:
        for number in range(1, DOCS_PER_FORM + 1):
            text = fill_form(form_text=form_text, generator=generator)
            truth = main_grade
            if number in ODD_POSITIONS:
                text = text + fill_form(form_text=odd_text, generator=generator)
                truth = odd_grade
            records.append({"id": f"{form_name}_{number:02d}", "group": form_name, "truth": truth, "text": text})

    # 2) 잡다한 문서 : 낱말을 서로 다르게 뽑아 비슷한 묶음이 생기지 않게
    for number in range(1, MISC_COUNT + 1):
        truth, subject = MISC_SUBJECTS[(number - 1) % len(MISC_SUBJECTS)]
        words = generator.sample(MISC_WORDS, 24)
        closing = "누구나 볼 수 있게 공개한 글이다."
        if truth == "S":
            closing = f"대상자 {generator.choice(NAMES)}의 개인정보가 있어 공개하지 않는다."
        text = (f"[합성 시험 자료] {subject} {number}호\n" + " ".join(words[:12]) + f" 이야기로 시작하는 {subject}. "
                + " ".join(words[12:]) + f" 순서로 정리하였다. {closing}")
        records.append({"id": f"misc_{number:03d}", "group": "misc", "truth": truth, "text": text})
    return records


#------------------------------------------------------------------
# jsonl 로 저장한다.
#------------------------------------------------------------------
def write_records(output_path:str=OUTPUT_PATH) -> int:
    records = make_records()
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as output_file:
        for record in records:
            output_file.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(records)


if __name__ == "__main__":
    record_count = write_records()
    print(f"*평가셋:{record_count}건 → {OUTPUT_PATH}")
