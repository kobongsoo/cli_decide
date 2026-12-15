#----------------------------------------------------------------------
# moai_decide 동영상 분류 E2E 테스트 (Phase 3)
# - 설치 : requests (pip install requests)
# - 실행 : /usr/bin/python3 tests/video_e2e_test.py
# - 출처 : moai_decide design.md Phase 3 (3-8 동영상 E2E 테스트)
#----------------------------------------------------------------------
# 테스트 항목:
#   1) 서버 상태 확인
#   2) 동영상 분류 요청 (로컬 mp4 파일)
#   3) 응답 검증 (label/code/confidence/probs/rationale/processing)
#   4) 처리 통계 검증 (frames_analyzed, audio_transcribed)
#----------------------------------------------------------------------
# 주의: 이 테스트는 워커 subprocess(venv Python) + VLM + LLM을 모두 사용한다.
#      최초 실행 시 whisper 모델 로딩으로 수 분 걸릴 수 있다.
#----------------------------------------------------------------------

import os
import sys
import glob
import json
import requests

# 서버 URL
SERVER_URL = "http://localhost:9100"


#------------------------------------------------------------------
# 테스트용 동영상 경로 목록을 반환한다.
# -out: videos:list = [(이름, 경로), ...]
#------------------------------------------------------------------
def get_test_videos():
    """테스트 동영상 경로를 반환한다."""
    # [bong][2026-12-15] 폴더를 opencode/cli_decide 에서 project/moai_decide 로 옮김
    base = glob.glob("/Volumes/*/project/moai_decide/moai_decide")[0]
    videos_dir = os.path.join(base, "tests/samples/videos")

    videos = []
    if not os.path.isdir(videos_dir):
        return videos

    for fname in sorted(os.listdir(videos_dir)):
        if fname.endswith('.mp4'):
            videos.append((fname, os.path.join(videos_dir, fname)))

    return videos


#------------------------------------------------------------------
# 동영상 분류 E2E 테스트.
# -out: passed:int = 통과한 테스트 수
# -out: failed:int = 실패한 테스트 수
#------------------------------------------------------------------
def test_video_classification():
    """동영상 분류 E2E 테스트."""
    print("=" * 80)
    print("moai_decide 동영상 분류 E2E 테스트 (Phase 3)")
    print("=" * 80)
    print()

    passed = 0
    failed = 0

    # 1) 서버 상태 확인
    try:
        r = requests.get(f"{SERVER_URL}/health", timeout=5)
        if r.status_code != 200:
            print("[error] 서버가 준비되지 않았습니다.")
            return 0, 1
        print("*서버 상태: OK")
        passed += 1
    except Exception as e:
        print(f"[error] 서버 연결 실패: {e}")
        return 0, 1

    # 2) 테스트 동영상 목록
    test_videos = get_test_videos()
    if not test_videos:
        print("[error] 테스트 동영상이 없습니다.")
        print("  tests/samples/videos/ 에 mp4 파일을 넣어주세요.")
        return 0, 1

    print(f"*테스트 동영상: {len(test_videos)}개")
    for name, path in test_videos:
        print(f"  - {name} ({os.path.getsize(path)} bytes)")
    print()

    # 3) 각 동영상 분류 테스트
    for video_name, video_path in test_videos:
        print("-" * 60)
        print(f"[테스트] {video_name}")
        print("-" * 60)

        # 요청 본문
        request_body = {
            "source_type": "video",
            "path": video_path,
            "options": {
                "max_frames": 12,
                "max_audio_sec": 1200,
            },
        }

        try:
            # POST /classify 요청
            # 동영상 분류는 time-consuming (STT + VLM) → 타임아웃 크게
            r = requests.post(
                f"{SERVER_URL}/classify",
                json=request_body,
                timeout=600,  # 10분 (whisper 모델 로딩 포함)
            )
        except requests.exceptions.Timeout:
            print(f"[error] 요청 타임아웃 (600초)")
            failed += 1
            continue
        except Exception as e:
            print(f"[error] 요청 실패: {e}")
            failed += 1
            continue

        # 응답 파싱
        if r.status_code != 200:
            print(f"[error] HTTP {r.status_code}: {r.text[:300]}")
            failed += 1
            continue

        response = r.json()

        # 응답 출력
        print(f"*status: {response.get('status')}")
        print(f"*elapsed_ms: {response.get('elapsed_ms')}")

        if response.get("status") == "error":
            error_info = response.get("error", {})
            print(f"*error: {error_info.get('code')}: {error_info.get('message')}")
            if error_info.get("detail"):
                print(f"  detail: {error_info.get('detail')[:200]}")
            failed += 1
            continue

        # 성공 응답 검증
        result = response.get("result", {})
        label = result.get("label", "")
        code = result.get("code", "")
        confidence = result.get("confidence", 0.0)
        probs = result.get("probs", {})
        rationale = result.get("rationale", {})
        processing = result.get("processing", {})

        print(f"*label: {label}")
        print(f"*code: {code}")
        print(f"*confidence: {confidence:.4f}")
        print(f"*probs: {json.dumps(probs, ensure_ascii=False)}")
        print(f"*rationale.primary_reason: {rationale.get('primary_reason', '')}")
        print(f"*rationale.detail: {rationale.get('detail', '')[:200]}")
        print(f"*processing.frames_analyzed: {processing.get('frames_analyzed', 0)}")
        print(f"*processing.audio_transcribed: {processing.get('audio_transcribed', False)}")
        print()

        # 검증: label 이 유효한 값인지
        valid_labels = ["critical", "secure", "open"]
        if label not in valid_labels:
            print(f"[error] 유효하지 않은 label: {label}")
            failed += 1
            continue

        # 검증: code 가 유효한 값인지
        valid_codes = ["C", "S", "O"]
        if code not in valid_codes:
            print(f"[error] 유효하지 않은 code: {code}")
            failed += 1
            continue

        # 검증: confidence 가 0~1 범위인지
        if confidence < 0 or confidence > 1:
            print(f"[error] confidence 범위 오류: {confidence}")
            failed += 1
            continue

        # 검증: probs 합이 1에 가까운지
        probs_sum = sum(probs.values()) if probs else 0
        if probs and abs(probs_sum - 1.0) > 0.01:
            print(f"[warn] probs 합이 1이 아님: {probs_sum:.4f}")
            # 실패로 처리하지는 않음 (warn)

        # 검증: frames_analyzed 가 0보다 큰지 (장면이 추출되어야 함)
        frames = processing.get("frames_analyzed", 0)
        if frames <= 0:
            print(f"[error] frames_analyzed가 0 (장면 추출 실패?)")
            failed += 1
            continue

        print(f"*통과 ✓")
        passed += 1
        print()

    # 4) 결과 요약
    print("=" * 80)
    print(f"테스트 결과: 통과 {passed}개, 실패 {failed}개 (총 {passed + failed}개)")
    print("=" * 80)

    return passed, failed


#------------------------------------------------------------------
# 엔트리 포인트
#------------------------------------------------------------------
if __name__ == "__main__":
    passed, failed = test_video_classification()
    if failed > 0:
        sys.exit(1)
    sys.exit(0)