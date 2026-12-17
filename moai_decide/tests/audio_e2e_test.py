#----------------------------------------------------------------------
# MD-017 음성 판정 실서버 E2E 시험 (T015 · T018 · T021 · T024)
# - 설치 : 없음 (표준 라이브러리 urllib 만 씀)
# - 실행 : 1) /usr/bin/python3 tests/make_audio_samples.py          (시험 녹음 만들기, 한 번만)
#          2) /usr/bin/python3 tests/audio_e2e_test.py [--groups speech,formats] [--skip-late]
# - 출처 : specs/MD-017-audio-classify/spec.md SC-002 · SC-003 · SC-004 · SC-005 · SC-006 · SC-008
# - 주의 : 1) 9100 서버(MD-017 코드) + LLM 8082 + 음성 워커(STT whisper)를 모두 쓴다.
#          2) 결과는 서버의 결과 DB 에도 저장된다 (다른 e2e 시험과 같음).
#          3) 기대 등급은 Claude 가 만든 잠정 정답이다 (manifest.json 의 note).
#          4) 결과 JSON 은 시험 녹음 폴더의 result_<시각>.json 에 남긴다 (평가 보고서 재료).
#----------------------------------------------------------------------

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

SERVER_URL = "http://localhost:9100"
DEFAULT_SAMPLE_DIR = "/Volumes/데이터/dataset/음성/e2e"
REQUEST_TIMEOUT_SEC = 3600          # 38분 녹음도 동기로 받으므로 넉넉히
SC003_TOLERANCE_SEC = 30            # 결정 구간 시각 허용 오차 (초)
GRADE_RANK = {"O": 0, "S": 1, "C": 2}


#------------------------------------------------------------------
# /classify 호출
# -in : source_type = 'audio' , path = '/Volumes/데이터/.../a.mp3'
# -out: body:dict = 응답 JSON (HTTP 오류여도 본문이 있으면 그대로), elapsed_sec:float
#------------------------------------------------------------------
def classify(source_type:str, path:str):
    payload = json.dumps({"source_type": source_type, "path": path}).encode("utf-8")
    request = urllib.request.Request(f"{SERVER_URL}/classify", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    start_time = time.time()
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as http_error:
        body = json.loads(http_error.read().decode("utf-8") or "{}")
        body["_http_status"] = http_error.code
    return body, time.time() - start_time


#------------------------------------------------------------------
# 응답에서 자주 보는 값만 뽑음
#------------------------------------------------------------------
def summarize(body:dict) -> dict:
    result = body.get("result") or {}
    error = body.get("error") or {}
    processing = result.get("processing") or {}
    audio = processing.get("audio") or {}
    container = result.get("container") or {}
    deciding = audio.get("deciding_chunk") or {}
    return {
        "status": body.get("status"),
        "error_code": error.get("code", ""),
        "error_message": error.get("message", ""),
        "code": result.get("code", ""),
        "confidence": result.get("confidence"),
        "review_status": result.get("review_status"),
        "review_reason": result.get("review_reason"),
        "partial": result.get("partial"),
        "audio_path": bool(audio),
        "duration_sec": audio.get("duration_sec"),
        "transcribed_sec": audio.get("transcribed_sec"),
        "speech_ratio": audio.get("speech_ratio"),
        "chunk_count": audio.get("chunk_count"),
        "deciding_start": deciding.get("start"),
        "deciding_end": deciding.get("end"),
        "deciding_range": deciding.get("range"),
        "stt_sec": audio.get("stt_sec"),
        "no_speech": audio.get("no_speech"),
        "deciding_child": container.get("deciding_child"),
        "primary_reason": ((result.get("rationale") or {}).get("primary_reason") or "")[:160],
    }


#######################################################################################################
# 무리별 판정 규칙 — (통과 여부, 설명)
#######################################################################################################
def check_item(item:dict, summary:dict, text_summary:dict):
    group = item["group"]
    succeeded = summary["status"] == "success"

    #-------------------------------------------------------------------
    if group == "reject":
        ok = summary["error_code"] == item["expect_error"] and ".mp3" in summary["error_message"]
        return ok, f"오류 {summary['error_code']}"

    if not succeeded:
        return False, f"실패 {summary['error_code']} {summary['error_message'][:80]}"

    #-------------------------------------------------------------------
    if group == "no_speech":   # SC-004 : O + no_speech 검토, 자동 확정 0
        ok = summary["code"] == "O" and summary["review_reason"] == "no_speech"
        return ok, f"{summary['code']} {summary['review_status']}/{summary['review_reason']}"

    #-------------------------------------------------------------------
    if group in ["formats", "formats_noext", "video_audio_only"]:   # SC-008 : 음성 경로로 성공
        ok = summary["audio_path"]
        if item.get("expect_no_speech"):
            note = f"(합성 잡음) {summary['code']} {summary['review_reason']}"
        else:
            note = f"{summary['code']} (기대 {item['expect_code']})"
        return ok, note

    #-------------------------------------------------------------------
    if group == "speech":   # US1 · SC-002 : 기대 등급, 글 파일 판정과 일치
        same_as_text = text_summary.get("code") == summary["code"]
        ok = summary["code"] == item["expect_code"]
        return ok, f"음성 {summary['code']} · 글 {text_summary.get('code')} (기대 {item['expect_code']}) 일치={same_as_text}"

    #-------------------------------------------------------------------
    if group == "container":   # SC-006 : 승계 · partial=false · 결정 항목 = 음성 첨부
        deciding = summary["deciding_child"] or ""
        ok = summary["code"] == item["expect_code"] and summary["partial"] is False and deciding.endswith(item["expect_deciding"])
        return ok, f"{summary['code']} partial={summary['partial']} 결정={deciding}"

    #-------------------------------------------------------------------
    if group == "late":   # US2 · SC-003 : 최종 S 이상, 결정 구간이 발언 위치를 담고 ±30초
        grade_ok = GRADE_RANK.get(summary["code"], -1) >= GRADE_RANK["S"]
        start = summary["deciding_start"]
        end = summary["deciding_end"]
        contains = False
        start_close = False
        if start is not None and end is not None:
            contains = start - SC003_TOLERANCE_SEC <= item["sensitive_start_sec"] <= end + SC003_TOLERANCE_SEC
            start_close = abs(start - item["sensitive_start_sec"]) <= SC003_TOLERANCE_SEC
        summary["sc003_contains"] = contains
        summary["sc003_start_within_30s"] = start_close
        return grade_ok and contains, (f"{summary['code']} (기대 {item['expect_code']}) 구간 {summary['deciding_range']} · "
                                       f"발언 {item['sensitive_start_sec']:.0f}초 · 담음={contains} · 시작±30초={start_close}")

    return False, "알 수 없는 무리"


#######################################################################################################
# 시작
#######################################################################################################
def main():
    parser = argparse.ArgumentParser(description="MD-017 음성 실서버 e2e")
    parser.add_argument("--samples", default=DEFAULT_SAMPLE_DIR)
    parser.add_argument("--groups", default="", help="쉼표로 고른 무리만 (speech,formats,formats_noext,video_audio_only,reject,no_speech,container,late)")
    parser.add_argument("--skip-late", action="store_true", help="긴 녹음(late) 빼기")
    args = parser.parse_args()

    # 1) 서버 확인
    with urllib.request.urlopen(f"{SERVER_URL}/health", timeout=10) as response:
        print(f"*서버 : {response.read().decode('utf-8')[:120]}")

    # 2) 시험 목록
    with open(os.path.join(args.samples, "manifest.json"), encoding="utf-8") as manifest_file:
        items = json.load(manifest_file)["items"]
    selected_groups:list = []
    if args.groups:
        selected_groups = args.groups.split(",")

    records:list = []
    passed = 0
    failed = 0
    for item in items:
        if selected_groups and item["group"] not in selected_groups:
            continue
        if args.skip_late and item["group"] == "late":
            continue

        # 3) 음성(또는 메일 · zip) 판정 + speech 무리는 같은 대사 글 파일도 판정
        body, elapsed_sec = classify(source_type=item["source_type"], path=item["path"])
        summary = summarize(body)
        text_summary:dict = {}
        if item.get("text_path"):
            text_body, _ = classify(source_type="document", path=item["text_path"])
            text_summary = summarize(text_body)

        ok, note = check_item(item=item, summary=summary, text_summary=text_summary)
        if ok:
            passed = passed + 1
        else:
            failed = failed + 1
        sec_per_min = None
        if summary.get("duration_sec"):
            sec_per_min = round(elapsed_sec / (summary["duration_sec"] / 60.0), 2)
        mark = "통과" if ok else "실패"
        print(f"[{mark}] {item['group']:<16} {os.path.basename(item['path']):<28} {elapsed_sec:6.1f}초  {note}")
        records.append({"item": item, "ok": ok, "note": note, "elapsed_sec": round(elapsed_sec, 2),
                        "sec_per_audio_min": sec_per_min, "summary": summary, "text_summary": text_summary})

    # 4) 무리별 요약 · SC-002 일치율 · SC-003
    print("=" * 80)
    groups:dict = {}
    for record in records:
        group_stat = groups.setdefault(record["item"]["group"], [0, 0])
        group_stat[0] = group_stat[0] + (1 if record["ok"] else 0)
        group_stat[1] = group_stat[1] + 1
    for group, (group_passed, group_total) in groups.items():
        print(f"*{group:<16} {group_passed}/{group_total}")
    speech_records = [record for record in records if record["item"]["group"] == "speech"]
    if speech_records:
        same = 0
        for record in speech_records:
            if record["summary"]["code"] == record["text_summary"].get("code"):
                same = same + 1
        print(f"*SC-002 음성 · 글 등급 일치 : {same}/{len(speech_records)}")
    late_records = [record for record in records if record["item"]["group"] == "late"]
    if late_records:
        contains = 0
        start_close = 0
        for record in late_records:
            if record["summary"].get("sc003_contains"):
                contains = contains + 1
            if record["summary"].get("sc003_start_within_30s"):
                start_close = start_close + 1
        print(f"*SC-003 결정 구간이 발언 담음 : {contains}/{len(late_records)} · 구간 시작 ±30초 : {start_close}/{len(late_records)}")
        for record in late_records:
            print(f"\t{os.path.basename(record['item']['path'])} : 녹음 1분당 {record['sec_per_audio_min']}초")
    print(f"*전체 : 통과 {passed} · 실패 {failed}")

    result_path = os.path.join(args.samples, f"result_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(result_path, "w", encoding="utf-8") as result_file:
        json.dump(records, result_file, ensure_ascii=False, indent=1)
    print(f"*결과 : {result_path}")
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
