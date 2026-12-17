#----------------------------------------------------------------------
# 짧은 텍스트 판정 실서버 e2e 시험 (MD-014) — 서버 · LLM 8082 가 켜져 있어야 함 (unittest 자동 탐색 대상 아님)
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : cd moai_decide && .venv/bin/python tests/text_api_e2e_test.py --url http://127.0.0.1:9113 --api-key <키> \
#            --files-dir <SECURITY.ALLOWED_LOCAL_DIRS 안 폴더> --server-log <서버 로그> --db <서버 결과 DB>
# - 출처 : specs/MD-014-text-classify-api (US1 · US2 · US3 독립 시험, SC-005 · SC-006 · SC-007, tasks T015 · T035)
#----------------------------------------------------------------------
# 확인하는 것 :
#   1) US1 : 대외비 문장 → C, 공지 문장 → O, 확률 합 1(±0.01), 서버 처리 1초 이내, 키 없으면 401
#   2) SC-005 : 평가셋 문장을 txt 파일로 만들어 /classify(document) 로도 판정 → 등급 100% 같은지
#              (문서 경로는 MIN_DOC_CHARS 20자 미만을 거부하므로 20자 미만 문항은 제외하고 셈)
#   3) SC-006 : 모든 응답의 span 으로 원문을 잘랐을 때 키워드와 같은지
#   4) US1-4 · US2-3 : 1,500자 넘는 글 → truncated, 뒤쪽 키워드 in_judged_part=false
#   5) US3 : 반복 → cached=true · 50ms 이내, /policy/reload 뒤 미적중
#   6) SC-007 : 텍스트 API 로만 보낸 고유 표지 문장이 서버 로그 · 결과 DB 에 없는지
#----------------------------------------------------------------------

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid


#------------------------------------------------------------------
# JSON 요청 공통 (POST 면 body, GET 이면 None)
# -out: (http_status:int, body:dict, round_trip_ms:float)
#------------------------------------------------------------------
def call(url:str, path:str, api_key:str, body=None, method:str="POST"):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url.rstrip("/") + path, data=data, headers=headers, method=method)
    start_time = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            status = response.status
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            payload = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            payload = {}
    return status, payload, (time.perf_counter() - start_time) * 1000.0


#######################################################################################################
# 시험 실행기 : 항목마다 통과 · 실패를 모아 마지막에 표로 보여 줌
#######################################################################################################
class E2eRunner:

    def __init__(self, args):
        self.args = args
        self.results:list = []   # [(이름, 통과 여부, 설명)]

    def check(self, name:str, passed:bool, note:str=""):
        self.results.append((name, bool(passed), note))
        mark = "통과" if passed else "실패"
        print(f"\t[{mark}] {name} {note}")

    def text(self, text:str, **options):
        body = {"text": text}
        body.update(options)
        return call(url=self.args.url, path="/classify/text", api_key=self.args.api_key, body=body)

    #------------------------------------------------------------------
    # 1) US1 독립 시험
    #------------------------------------------------------------------
    def test_us1(self):
        status, _, _ = call(url=self.args.url, path="/classify/text", api_key="", body={"text": "국방 작전계획 대외비"})
        self.check("US1-6 키 없으면 401", status == 401, f"status={status}")

        secret = f"이 자료는 국방 작전계획 대외비 문서입니다. 외부 유출을 금지합니다. ({uuid.uuid4().hex[:6]})"
        status, body, _ = self.text(secret, context="prompt")
        result = body.get("result") or {}
        probs_sum = sum((result.get("probs") or {}).values())
        self.check("US1-1 대외비 문장 → C", status == 200 and result.get("code") == "C",
                   f"code={result.get('code')} probs={result.get('probs')} elapsed_ms={body.get('elapsed_ms')}")
        self.check("US1 확률 합 1(±0.01)", abs(probs_sum - 1.0) <= 0.01, f"sum={probs_sum:.4f}")
        self.check("US1 서버 처리 1초 이내", (body.get("elapsed_ms") or 99999) <= 1000, f"elapsed_ms={body.get('elapsed_ms')}")
        self.check("US1 primary_reason 있음", bool(result.get("primary_reason")))

        notice = f"다음 주 월요일 오전 10시 강당에서 전 직원 안전교육이 있습니다. 많은 참석 바랍니다. ({uuid.uuid4().hex[:6]})"
        status, body, _ = self.text(notice, context="email")
        result = body.get("result") or {}
        self.check("US1 공지 문장 → O", status == 200 and result.get("code") == "O",
                   f"code={result.get('code')} elapsed_ms={body.get('elapsed_ms')}")

    #------------------------------------------------------------------
    # 2) SC-005 문서 경로와 등급 일치 + 3) SC-006 span 일치 (평가셋 전체)
    #------------------------------------------------------------------
    def test_sc005_sc006(self):
        items:list = []
        with open(self.args.set, "r", encoding="utf-8") as eval_file:
            for line in eval_file:
                if line.strip():
                    items.append(json.loads(line))

        compared = 0
        same = 0
        skipped_short = 0
        mismatches:list = []
        span_total = 0
        span_bad = 0
        for item in items:
            # 텍스트 API
            status, body, _ = self.text(item["text"], context=item["context"])
            text_result = body.get("result") or {}
            for span in text_result.get("spans") or []:
                span_total = span_total + 1
                if item["text"][span["start"]:span["end"]] != span["keyword"]:
                    span_bad = span_bad + 1

            # 문서 경로는 20자 미만을 거부 → 제외
            if len(item["text"].strip()) < 20:
                skipped_short = skipped_short + 1
                continue

            file_path = os.path.join(self.args.files_dir, f"md014_{item['id']}.txt")
            with open(file_path, "w", encoding="utf-8") as text_file:
                text_file.write(item["text"])
            doc_status, doc_body, _ = call(url=self.args.url, path="/classify", api_key=self.args.api_key,
                                           body={"source_type": "document", "path": file_path})
            doc_code = (doc_body.get("result") or {}).get("code")
            compared = compared + 1
            if doc_code == text_result.get("code") and doc_code:
                same = same + 1
            else:
                mismatches.append({"id": item["id"], "text_code": text_result.get("code"), "doc_code": doc_code,
                                   "doc_status": doc_status, "doc_error": (doc_body.get("error") or {}).get("code")})
            os.remove(file_path)

        self.check("SC-005 /classify(txt) 와 등급 100% 같음", compared > 0 and same == compared,
                   f"{same}/{compared} 같음, 20자 미만 제외 {skipped_short}, 불일치 {mismatches[:5]}")
        self.check("SC-006 span 으로 자른 원문 = 키워드 (100%)", span_total > 0 and span_bad == 0,
                   f"span {span_total}개 중 불일치 {span_bad}")

    #------------------------------------------------------------------
    # 4) 잘림 · 뒤쪽 키워드
    #------------------------------------------------------------------
    def test_truncation(self):
        long_text = "회의 안내 " + ("가나다라마바사 " * 230) + "끝부분에 계좌 정보"   # 약 1,850자
        status, body, _ = self.text(long_text)
        result = body.get("result") or {}
        tail_spans = [span for span in result.get("spans") or [] if span["keyword"] == "계좌"]   # 뒤쪽 키워드 span
        self.check("US1-4 1,500자 넘으면 앞부분만 (truncated · judged_chars)",
                   status == 200 and result.get("truncated") is True and result.get("judged_chars") == 1500
                   and "앞 1500자만 보고 판정함" in result.get("detail", ""),
                   f"len={len(long_text)} judged={result.get('judged_chars')} elapsed_ms={body.get('elapsed_ms')}")
        self.check("US2-3 잘린 뒤쪽 키워드 in_judged_part=false",
                   len(tail_spans) == 1 and tail_spans[0]["in_judged_part"] is False
                   and long_text[tail_spans[0]["start"]:tail_spans[0]["end"]] == "계좌", f"{tail_spans}")

    #------------------------------------------------------------------
    # 5) 캐시 · reload
    #------------------------------------------------------------------
    def test_cache(self):
        text = f"고객 계좌 목록이 담긴 영업비밀 파일입니다 ({uuid.uuid4().hex[:6]})"
        _, first, _ = self.text(text)
        _, second, _ = self.text("  " + text + "\n")
        self.check("US3-1 반복 → cached=true · 50ms 이내", first.get("cached") is False and second.get("cached") is True
                   and second.get("elapsed_ms", 999) <= 50, f"1차 {first.get('elapsed_ms')}ms, 2차 {second.get('elapsed_ms')}ms")

        reload_status, _, _ = call(url=self.args.url, path="/policy/reload", api_key=self.args.api_key, body={})
        _, third, _ = self.text(text)
        self.check("US3 /policy/reload 뒤 미적중", reload_status == 200 and third.get("cached") is False,
                   f"reload={reload_status} cached={third.get('cached')}")

    #------------------------------------------------------------------
    # 6) SC-007 원문 비노출 : 텍스트 API 로만 보낸 표지 문장
    #------------------------------------------------------------------
    def test_sc007(self):
        marker = f"표지문장{uuid.uuid4().hex[:10]}"
        marker_texts = [f"{marker} 국방 작전계획 대외비", f"{marker} 주민등록번호 계좌 목록", f"{marker} 공지 안내"]
        for marker_text in marker_texts:
            self.text(marker_text, client_ref="e2e-sc007")
        time.sleep(0.5)   # 로그가 파일에 쓰일 시간

        in_log = False
        if self.args.server_log and os.path.exists(self.args.server_log):
            with open(self.args.server_log, "r", encoding="utf-8", errors="replace") as log_file:
                in_log = marker in log_file.read()
        in_db = False
        if self.args.db and os.path.exists(self.args.db):
            with open(self.args.db, "rb") as db_file:
                in_db = marker.encode("utf-8") in db_file.read()
        self.check("SC-007 서버 로그에 원문 없음", self.args.server_log and not in_log, f"log={self.args.server_log}")
        self.check("SC-007 결과 DB 에 원문 없음 (기본 SAVE_RESULTS=false)", self.args.db and not in_db, f"db={self.args.db}")

        status, stats, _ = call(url=self.args.url, path="/classify/text/stats", api_key=self.args.api_key, method="GET")
        self.check("FR-014 /classify/text/stats", status == 200 and stats.get("requests", 0) > 0,
                   f"requests={stats.get('requests')} hit_rate={stats.get('cache_hit_rate')} "
                   f"miss_p95={stats.get('miss_p95_ms')} hit_p95={stats.get('hit_p95_ms')}")


#------------------------------------------------------------------
# 실행 진입점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MD-014 텍스트 판정 e2e")
    parser.add_argument("--url", default="http://127.0.0.1:9100")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--files-dir", required=True, help="SC-005 용 txt 를 잠깐 만들 폴더 (SECURITY.ALLOWED_LOCAL_DIRS 안)")
    parser.add_argument("--server-log", default="", help="서버 표준 출력 로그 파일 (SC-007)")
    parser.add_argument("--db", default="", help="서버 결과 DB 파일 (SC-007)")
    parser.add_argument("--set", default="tests/samples/short_text_eval.jsonl")
    args = parser.parse_args()

    runner = E2eRunner(args)
    print("=" * 80)
    print(f"*MD-014 e2e: {args.url}")
    runner.test_us1()
    runner.test_sc005_sc006()
    runner.test_truncation()
    runner.test_cache()
    runner.test_sc007()

    failed = [result for result in runner.results if not result[1]]
    print("=" * 80)
    print(f"*결과: {len(runner.results) - len(failed)}/{len(runner.results)} 통과")
    for name, _, note in failed:
        print(f"\t실패: {name} {note}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
