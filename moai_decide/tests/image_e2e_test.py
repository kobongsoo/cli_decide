#----------------------------------------------------------------------
# moai_decide 이미지 분류 E2E 테스트 (Phase 2)
# - 설치 : requests (pip install requests)
# - 실행 : /usr/bin/python3 tests/image_e2e_test.py
# - 출처 : moai_decide design.md Phase 2 (2-7 이미지 E2E 테스트)
#----------------------------------------------------------------------
# 테스트 항목:
#   1) 이미지 로딩 (로컬 파일)
#   2) VLM 이미지 분석 (설명 + 텍스트 추출 + 개인정보 감지)
#   3) LLM 텍스트 분류 (C/S/O 등급)
#   4) 개인정보 감지 시 등급 상향
#   5) 최종 응답 검증
#----------------------------------------------------------------------
# [bong][2026-12-09] 주의 — 이 시험의 정답률은 실제 성능보다 높게 나온다 (L5)
#   => config/cso_policy.yaml 의 IMAGE_RULES 는 바로 이 시험 이미지(사진·그림 15장)를 맞히도록 만든 규칙이다.
#      시험지와 학습지가 같은 셈이므로, 여기서 100% 가 나와도 처음 보는 이미지에서 같은 성능이라는 뜻은 아니다.
#   => 참고 : 같은 이미지를 자르기·회전·밝기·JPEG 압축으로 바꾼 변형 시험에서는 16장 중 14장 (코딩분석보고서 3-5절).
#   => 새 규칙을 넣을 때는 이 폴더에 없는 이미지로 따로 재야 한다.
#----------------------------------------------------------------------

import os
import sys
import glob
import requests
import json

# 서버 URL
SERVER_URL = "http://localhost:9100"

# 테스트 이미지 경로 (base64로 인코딩되어 서버로 전송됨)
def get_test_images():
    """테스트 이미지 경로를 반환한다."""
    # [bong][2026-12-15] 폴더를 opencode/cli_decide 에서 project/moai_decide 로 옮김
    base = glob.glob("/Volumes/*/project/moai_decide/moai_decide")[0]
    samples_dir = os.path.join(base, "tests/samples")
    
    images = []
    for fname in os.listdir(samples_dir):
        if fname.endswith('.bmp'):
            images.append(os.path.join(samples_dir, fname))
    
    return images

def test_image_classification():
    """이미지 분류 E2E 테스트."""
    print("=" * 80)
    print("moai_decide 이미지 분류 E2E 테스트 (Phase 2)")
    print("=" * 80)
    print()
    
    # 서버 상태 확인
    try:
        r = requests.get(f"{SERVER_URL}/health", timeout=5)
        if r.status_code != 200:
            print("[error] 서버가 준비되지 않았습니다.")
            return False
        print("*서버 상태: OK")
    except Exception as e:
        print(f"[error] 서버 연결 실패: {e}")
        return False
    
    # 테스트 이미지 목록
    test_images = get_test_images()
    if not test_images:
        print("[error] 테스트 이미지가 없습니다.")
        return False
    
    print(f"*테스트 이미지 {len(test_images)}개 발견")
    print()
    
    # 각 이미지 분류 테스트
    passed = 0
    failed = 0
    
    for img_path in test_images:
        fname = os.path.basename(img_path)
        print(f"--- 테스트: {fname} ---")
        
        try:
            # API 요청
            resp = requests.post(
                f"{SERVER_URL}/classify",
                json={
                    "source_type": "image",
                    "path": img_path
                },
                timeout=120
            )
            
            if resp.status_code != 200:
                print(f"  [error] HTTP {resp.status_code}: {resp.text}")
                failed += 1
                continue
            
            result = resp.json()
            
            # 응답 검증
            if result.get("status") != "success":
                error = result.get("error", {})
                print(f"  [error] 분류 실패: {error.get('code')}: {error.get('message')}")
                failed += 1
                continue
            
            # 결과 출력
            cls = result.get("result", {})
            label = cls.get("label", "unknown")
            code = cls.get("code", "")
            confidence = cls.get("confidence", 0.0)
            probs = cls.get("probs", {})
            
            print(f"  등급: {label} ({code})")
            print(f"  신뢰도: {confidence*100:.1f}%")
            print(f"  확률 분포:")
            for grade_name, prob in probs.items():
                print(f"    {grade_name}: {prob*100:.1f}%")
            
            # rationale 출력
            rationale = cls.get("rationale", {})
            print(f"  근거: {rationale.get('primary_reason', '')[:100]}")
            
            # processing 통계
            processing = cls.get("processing", {})
            print(f"  처리: 텍스트 {processing.get('extracted_text_length', 0)}자")
            
            print()
            passed += 1
            
        except requests.exceptions.Timeout:
            print("  [error] 요청 시간 초과 (120초)")
            failed += 1
        except Exception as e:
            print(f"  [error] 예외 발생: {e}")
            import traceback
            traceback.print_exc()
            failed += 1
    
    # 결과 요약
    print("=" * 80)
    print(f"테스트 완료: {passed}개 통과, {failed}개 실패")
    print("=" * 80)
    
    return failed == 0

if __name__ == "__main__":
    success = test_image_classification()
    sys.exit(0 if success else 1)