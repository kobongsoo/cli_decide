#----------------------------------------------------------------------
# 새 문서 범주 찾기 합성 표본 (MD-035) — 새 범주 4종 × 15건 + 흩어진 30건 = 90건
# - 설치 : 없음
# - 실행 : cd moai_decide
#          만들기 => .venv/bin/python tests/make_discovery_samples.py --out <폴더>
#          재기   => .venv/bin/python tests/make_discovery_samples.py --out <폴더> --evaluate http://127.0.0.1:9138 [--thresholds 0.65,0.7]
# - 출처 : specs/MD-035-category-discovery/spec.md (SC-001 · SC-002)
#----------------------------------------------------------------------
# 모두 지어낸 글이다. 범주마다 문장 묶음에서 골라 쓰므로 같은 범주라도 문장 · 길이 · 순서가 다르다.
#----------------------------------------------------------------------

import argparse
import json
import os
import random
import sys
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

RANDOM_SEED = 20261228
DOCS_PER_CATEGORY = 15
PLACES = ["가온시", "나래군", "다솜구", "라온읍", "마루동", "바론시", "새솔군", "아라구"]
ITEMS = ["감시 카메라", "무선 중계기", "수중 펌프", "비상 발전기", "환기 장치", "배수 밸브", "승강기 제어반", "보행 신호기"]

# 범주 : 이름 → {첫 줄들, 문장들 (이 가운데 5~7개를 골라 순서대로)}
CATEGORIES = {
    "시험평가 결과서": {
        "titles": ["{item} 성능 시험 결과", "{item} 운용시험 평가 결과 보고", "시험평가 결과서 — {item}"],
        "sentences": ["시험 대상은 {place}에 설치할 {item} 시제품 {n}대이다.", "시험은 {month}월 {day}일부터 닷새 동안 실내 시험장과 야외에서 진행하였다.",
                      "연속 가동 {n}시간 동안 고장은 {m}회였고 모두 현장에서 조치하였다.", "저온 영하 {n}도와 고온 {m}5도 환경에서 요구 성능을 만족하였다.",
                      "방수 시험에서 덮개 틈으로 물이 스며들어 보완 뒤 다시 시험하였다.", "측정 항목 {n}개 가운데 {m}개가 기준에 미달하여 조건부 적합으로 판정하였다.",
                      "시험평가단은 부품을 바꾼 뒤 재시험할 것을 권고한다.", "시험 자료와 계측기 교정 기록은 붙임으로 둔다.", "종합 판정은 적합이며 양산 전 확인 시험을 한 번 더 한다."]},
    "출장 복명서": {
        "titles": ["출장 복명서", "{place} 출장 결과 보고", "국내 출장 복명"],
        "sentences": ["{month}월 {day}일부터 이틀 동안 {place}에 출장을 다녀와 다음과 같이 복명합니다.", "출장 목적은 {item} 도입 사례를 듣고 현장을 둘러보는 것이었습니다.",
                      "첫날 오후에는 담당 부서와 면담하고 운영 현황을 들었습니다.", "둘째 날에는 {item} 설치 장소 {m}곳을 방문하였습니다.", "교통은 기차와 시내버스를 이용하였고 숙박은 1박 하였습니다.",
                      "여비는 규정에 따라 정산하며 영수증 {m}장을 붙입니다.", "현지 직원들은 초기 교육이 가장 중요하다고 조언하였습니다.", "우리 기관도 내년에 견학 과정을 마련하면 좋겠습니다.", "출장 중 특이 사항은 없었습니다."]},
    "민원 처리 결과 통지": {
        "titles": ["민원 처리 결과 안내", "신청하신 민원의 처리 결과를 알려 드립니다", "민원 회신 — {place}"],
        "sentences": ["안녕하십니까. 귀하께서 {month}월 {day}일에 신청하신 민원에 답변드립니다.", "민원 내용은 {place} 골목의 {item} 소음으로 불편하다는 것으로 이해하였습니다.",
                      "담당자가 현장을 확인한 결과 {item} 고정 장치가 느슨해진 것을 찾았습니다.", "해당 부분은 {day}일까지 정비를 마칠 예정입니다.", "법령에 따라 바로 처리하기 어려운 부분은 관계 부서와 협의하겠습니다.",
                      "답변에 만족하지 못하시면 {m}0일 안에 이의를 신청하실 수 있습니다.", "추가로 궁금한 점은 민원실로 연락해 주시면 친절히 안내해 드리겠습니다.", "불편을 드려 죄송하며 소중한 의견에 감사드립니다."]},
    "장비 점검 일지": {
        "titles": ["{item} 일일 점검 일지", "장비 점검표 ({month}월 {day}일)", "정기 점검 기록 — {item}"],
        "sentences": ["점검 시각 09:{n} / 점검 장비 {item} {m}호기", "전원 상태 정상, 표시등 정상, 이상 소음 없음", "윤활유 양 {n}퍼센트, 다음 교체 예정 {month}월", "진동 값 {m}.{m} 밀리미터로 기준 안",
                      "필터 오염 있음 → 청소 완료", "볼트 조임 상태 확인, {m}번 볼트 다시 조임", "누유 흔적 없음, 배관 연결부 양호", "비상 정지 단추 동작 확인함", "다음 점검 때 벨트 마모를 다시 볼 것"]},
}
SCATTERED = ["김치찌개를 맛있게 끓이는 순서와 불 조절", "주말 산책로에서 만난 들꽃 이야기", "중고 자전거 바퀴를 바꾸는 방법", "도서관 책 읽기 모임 {month}월 감상문", "아이와 함께 만드는 종이 비행기",
             "작은 화분에서 상추 기르기", "겨울철 고양이 돌보기 요령", "동네 합창단 단원 모집", "처음 배우는 바둑 규칙", "집에서 하는 허리 운동", "오래된 사진을 정리하는 법", "별자리 이름의 유래",
             "손뜨개 목도리 무늬 고르기", "여름 배추 농사 경험담", "기타 줄 맞추는 법", "바닷가 여행 짐 꾸리기", "커피콩 볶는 정도와 맛", "아침 명상 십 분 안내", "옛날 우표 모으기", "동네 빵집 새 메뉴 소개",
             "수영 호흡 익히기", "연극 관람 뒤 느낀 점", "스마트폰 사진 구도 잡기", "가계부 쓰는 요령", "전통 매듭 만들기", "눈 오는 날 운전 요령", "어린이 과학 실험 비누 거품", "캠핑 불 피우기", "수채화 물감 고르기", "마라톤 첫 완주 기록"]
SCATTERED_TAILS = ["처음 해 보는 사람도 천천히 따라 하면 어렵지 않다.", "무엇보다 서두르지 않는 것이 중요하다.", "지난 {month}월에 해 보니 생각보다 재미있었다.", "준비물은 집에 있는 것으로 충분하다.",
                   "다음에는 친구들과 함께 해 볼 생각이다.", "실패해도 괜찮으니 여러 번 해 보길 권한다."]


#------------------------------------------------------------------
# 글 틀의 빈칸 채우기
#------------------------------------------------------------------
def fill(template:str, generator:random.Random) -> str:
    return template.format(place=generator.choice(PLACES), item=generator.choice(ITEMS), month=generator.randint(1, 12), day=generator.randint(1, 28),
                           n=generator.randint(10, 48), m=generator.randint(1, 9))


#------------------------------------------------------------------
# 표본 글 만들기
# -out: records:list = [{'name': '…txt', 'category': '출장 복명서' | '', 'text'}]
#------------------------------------------------------------------
def make_records(per_category:int=DOCS_PER_CATEGORY) -> list:
    generator = random.Random(RANDOM_SEED)
    records:list = []
    for category_number, (category, parts) in enumerate(CATEGORIES.items(), 1):
        for number in range(per_category):
            sentence_count = generator.randint(5, 7)
            positions = sorted(generator.sample(range(len(parts["sentences"])), sentence_count))
            lines = [fill(generator.choice(parts["titles"]), generator)]
            lines += [fill(parts["sentences"][position], generator) for position in positions]
            records.append({"name": f"문서{category_number}_{number:03d}.txt", "category": category, "text": "\n".join(lines)})
    for number, title in enumerate(SCATTERED):
        tails = generator.sample(SCATTERED_TAILS, 4)
        text = "\n".join([fill(title, generator)] + [fill(tail, generator) for tail in tails])
        records.append({"name": f"문서9_{number:03d}.txt", "category": "", "text": text})
    generator.shuffle(records)
    return records


#------------------------------------------------------------------
# 묶음 순도 · 범주가 제안 하나로 나온 비율 (SC-001)
# -in : proposals:list = [{'member_ids', 'name', …}], category_by_id:dict = {요청 ID: 범주 이름 | ''}
#------------------------------------------------------------------
def score_proposals(proposals:list, category_by_id:dict) -> dict:
    rows:list = []
    pieces:Counter = Counter()          # 범주마다 몇 개의 제안으로 나뉘었나
    for proposal in proposals:
        counts = Counter(category_by_id.get(request_id, "") for request_id in proposal["member_ids"])
        category, top_count = counts.most_common(1)[0]
        if category:
            pieces[category] += 1
        rows.append({"category": category, "name": proposal["name"], "size": proposal["size"], "purity": round(top_count / proposal["size"], 3),
                     "warnings": proposal["warnings"]})
    purities = sorted(row["purity"] for row in rows)
    categories = sorted({category for category in category_by_id.values() if category})
    single_count = sum(1 for category in categories if pieces[category] == 1)
    return {"rows": rows, "purity_median": purities[len(purities) // 2] if purities else None, "categories": len(categories),
            "found": sum(1 for category in categories if pieces[category] >= 1), "found_as_one": single_count, "pieces": dict(pieces)}


def post_json(url:str, body:dict) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.load(response)


#------------------------------------------------------------------
# 진짜 서버로 재기 : 90건 분류(3건씩 동시) → 문턱마다 범주 찾기 → 점수
#------------------------------------------------------------------
def evaluate(server:str, out_dir:str, records:list, thresholds:list) -> dict:
    system_id = "discovery-eval"

    def classify(record:dict) -> tuple:
        body = {"source_type": "document", "path": os.path.join(out_dir, record["name"]), "options": {"taxonomy": "custom", "system_id": system_id}}
        response = post_json(f"{server}/classify", body)
        result = response.get("result") or {}
        return response["request_id"], record["category"], bool((result.get("taxonomy_result") or {}).get("unassigned")), result.get("code")

    with ThreadPoolExecutor(max_workers=3) as executor:
        judged = list(executor.map(classify, records))
    category_by_id = {request_id: category for request_id, category, _unassigned, _code in judged}
    report:dict = {"documents": len(judged), "unassigned": sum(1 for row in judged if row[2]), "grades": dict(Counter(row[3] for row in judged)), "runs": []}
    for threshold in thresholds:
        run = post_json(f"{server}/discovery/runs", {"taxonomy": "custom", "system_id": system_id, "threshold": threshold, "reviewer": "평가"})
        report["runs"].append({"threshold": threshold, "run_id": run["run_id"], "target_count": run["target_count"], "missing_embedding": run["missing_embedding"],
                               "leftover": run["leftover_count"], "elapsed_ms": run["elapsed_ms"], **score_proposals(run["proposals"], category_by_id)})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MD-035 합성 표본 만들기 · 재기")
    parser.add_argument("--out", required=True, help="표본을 만들 폴더")
    parser.add_argument("--evaluate", default="", help="재 볼 서버 주소 (비면 만들기만)")
    parser.add_argument("--thresholds", default="0.7", help="쉼표로 나눈 유사도 문턱")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    sample_records = make_records()
    for sample_record in sample_records:
        with open(os.path.join(args.out, sample_record["name"]), "w", encoding="utf-8") as text_file:
            text_file.write(sample_record["text"])
    print(f"*표본 {len(sample_records)}건 => {args.out}", file=sys.stderr)
    if args.evaluate:
        threshold_values = [float(value) for value in args.thresholds.split(",")]
        print(json.dumps(evaluate(server=args.evaluate, out_dir=os.path.realpath(args.out), records=sample_records, thresholds=threshold_values), ensure_ascii=False, indent=1))
