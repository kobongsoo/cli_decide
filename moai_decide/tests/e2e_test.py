#----------------------------------------------------------------------
# moai_decide E2E 테스트 스크립트
# - 설치 : pip install requests
# - 실행 : python3 tests/e2e_test.py
# - 조건 : LLM 서버(8082) + moai_decide 서버(9100)가 실행 중이어야 함
#----------------------------------------------------------------------
# 테스트 시나리오:
#   1) C 등급 문서 (test_secret.txt) → critical 판정 확인
#   2) S 등급 문서 (test_secure.txt) → secure 판정 확인
#   3) O 등급 문서 (test_open.txt)   → open 판정 확인
#   4) health 엔드포인트 확인
#   5) models 엔드포인트 확인
#----------------------------------------------------------------------

import json
import os  # [bong][2026-12-09] 시험 파일 절대 경로용
import sys
import time
import urllib.request
import urllib.error
from typing import Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# moai_decide 서버 주소
BASE_URL = "http://localhost:9100"

# 테스트 파일 경로
TEST_DIR = "tests/samples"
TEST_SECRET = f"{TEST_DIR}/test_secret.txt"
TEST_SECURE = f"{TEST_DIR}/test_secure.txt"
TEST_OPEN = f"{TEST_DIR}/test_open.txt"

# [bong][2026-12-09] 문서 시험을 등급별 1건 → 3건으로 늘림 (L5)
#   => 1건씩 3건으로는 통계적으로 의미가 없었다. 샘플은 정책 RULES 로 정답이 분명한 것만 골랐고,
#      글 안에 '비공개 대상' 같은 정답 문구를 적지 않았다 (RULES 2번 : 표시 문구가 아니라 내용으로 판단).
DOC_CASES = [
    (TEST_SECRET, "critical"),                                   # 군 작전 계획 · 요격미사일 배치 (2호)
    (f"{TEST_DIR}/docs/doc_c_investigation.txt", "critical"),    # 진행 중 수사 · 압수수색 계획 (4호)
    (f"{TEST_DIR}/docs/doc_c_diplomacy.txt", "critical"),        # 외교 협상 양보 한도 (2호)
    (TEST_SECURE, "secure"),                                     # 진행 중 입찰 평가 (5호)
    (f"{TEST_DIR}/docs/doc_s_personal.txt", "secure"),           # 일반 개인정보 소수 (6호)
    (f"{TEST_DIR}/docs/doc_s_trade_secret.txt", "secure"),       # 법인 영업비밀 (7호)
    (TEST_OPEN, "open"),                                         # 보도자료
    (f"{TEST_DIR}/docs/doc_o_notice.txt", "open"),               # 휴관 안내
    (f"{TEST_DIR}/docs/doc_o_result.txt", "open"),               # 끝난 입찰 결과 공고 (RULES 6번)
]

# LLM 서버 주소 (직접 테스트용)
LLM_BASE_URL = "http://localhost:8082"


#------------------------------------------------------------------
# HTTP POST 요청을 보내고 JSON 응답을 받는다.
# -in : url = 'http://localhost:9100/classify'
# -in : body = dict (JSON으로 직렬화될 본문)
# -out: Tuple[dict, int] = (응답 JSON, HTTP 상태 코드)
#        실패하면 ({}, 오류코드)
#----------------------------------------------------------------------
def post_json(url:str, body:dict) -> Tuple[dict, int]:
    """JSON을 POST로 보내고 응답을 받는다."""
    try:
        request_body = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, request_body, {"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp), resp.status
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8", "replace")[:500]
        return {"error": error_body}, e.code
    except Exception as e:
        return {"error": str(e)}, -1


#------------------------------------------------------------------
# HTTP GET 요청을 보내고 JSON 응답을 받는다.
# -in : url = 'http://localhost:9100/health'
# -out: Tuple[dict, int] = (응답 JSON, HTTP 상태 코드)
#----------------------------------------------------------------------
def get_json(url:str) -> Tuple[dict, int]:
    """GET 요청을 보내고 응답을 받는다."""
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.load(resp), resp.status
    except Exception as e:
        return {"error": str(e)}, -1


#------------------------------------------------------------------
# 텍스트 파일을 읽어서 내용을 반환한다.
# -in : path = 'tests/samples/test_secret.txt'
# -out: str = 파일 내용. 없으면 빈 문자열.
#----------------------------------------------------------------------
def read_file(path:str) -> str:
    """텍스트 파일을 읽는다."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


#------------------------------------------------------------------
# LLM 서버 직접 연결 테스트 (logits 방식)
# -in : text = 분류할 텍스트
# -out: dict = 분류 결과
#----------------------------------------------------------------------
def test_llm_direct(text:str) -> dict:
    """LLM 서버에 직접 요청해서 분류 테스트."""
    # LLM 서버에서 모델 조회
    try:
        with urllib.request.urlopen(LLM_BASE_URL + "/v1/models", timeout=10) as resp:
            models = json.load(resp)["data"]
            model_id = models[0]["id"] if models else ""
    except Exception as e:
        return {"error": f"LLM 서버 연결 실패: {e}"}

    # 간ported first_token, score 모듈 사용
    sys.path.insert(0, ".")
    from src.classifier.logits import first_token, score, label_variants, Vocab, find_vocab, build_bias

    # 정책 로드
    from src.policy.policy_loader import load_policy
    policy, error = load_policy("config/cso_policy.yaml")
    if error != 0:
        return {"error": f"정책 로드 실패: code={error}"}

    # 변형 토큰 생성
    variants = {letter: label_variants(letter, cases=False) for letter in ["A", "B", "C"]}

    # vocab 로드
    vocab = Vocab(find_vocab(model_id))
    bias = build_bias(vocab, variants, 10.0)

    # 메시지 조립
    options_parts = []
    for letter, grade_name in zip(["A", "B", "C"], ["critical", "secure", "open"]):
        option_text = policy.get_option_text(grade_name)
        options_parts.append(f"{letter}. {option_text}")
    options_str = "\n".join(options_parts)

    user_content = (
        f"Question: {policy.question}\n\n"
        f"Options:\n{options_str}\n\n"
        f"Input:\n{text}\n\n"
        f"Answer with one letter (A/B/C):"
    )

    messages = [
        {"role": "system", "content": "You are a strict classifier. Read the question, the options and the input, then answer with exactly one option letter (for example: A). Do not explain."},
        {"role": "user", "content": user_content},
    ]

    # first_token 요청
    try:
        result = first_token(LLM_BASE_URL, model_id, messages, logit_bias=bias)
    except Exception as e:
        return {"error": f"LLM 요청 실패: {e}"}

    # 확률 계산
    scores = score(result.top, variants)

    return {
        "model": model_id,
        "first_token": result.token,
        "probs": scores.probs,
        "best": scores.best(),
        "elapsed_ms": round(result.elapsed * 1000, 2),
    }


#------------------------------------------------------------------
# moai_decide 서버 /classify 엔드포인트 테스트
#----------------------------------------------------------------------
def test_classify(path:str, expected_grade:str) -> bool:
    """POST /classify로 분류 요청을 보낸다."""
    # 테스트 파일 내용 읽기
    text = read_file(path)
    if not text:
        print(f"  ✗ 테스트 파일을 읽을 수 없음: {path}")
        return False

    # 요청 본문 구성
    body = {
        "source_type": "document",
        "path": path,
        "options": {
            "max_pages": 20,
            "use_embedding": False,
        }
    }

    # POST 요청
    resp, status = post_json(BASE_URL + "/classify", body)

    if status != 200:
        print(f"  ✗ HTTP 오류 {status}: {resp.get('error', '')}")
        return False

    # 응답 검증
    if resp.get("status") != "success":
        error = resp.get("error", {})
        print(f"  ✗ 분류 실패: {error.get('code', '')}: {error.get('message', '')}")
        return False

    result = resp.get("result", {})
    actual_grade = result.get("label", "")
    code = result.get("code", "")
    confidence = result.get("confidence", 0.0)
    probs = result.get("probs", {})
    rationale = result.get("rationale", {})

    # 등급 확인
    if actual_grade != expected_grade:
        print(f"  ✗ 등급 불일치: 기대={expected_grade}, 실제={actual_grade}")
        print(f"    probs: {probs}")
        return False

    # 출력
    print(f"  ✓ {expected_grade} 판정 성공")
    print(f"    code={code}, confidence={confidence:.2%}")
    print(f"    probs: {json.dumps(probs, ensure_ascii=False)}")
    print(f"    rationale: {rationale.get('primary_reason', '')}")
    print(f"    elapsed_ms: {resp.get('elapsed_ms', 0)}")

    return True


#------------------------------------------------------------------
# 메인 테스트 함수
#----------------------------------------------------------------------
def main():
    """E2E 테스트 실행."""
    print("=" * 80)
    print("moai_decide E2E 테스트")
    print("=" * 80)

    passed = 0
    failed = 0
    total = 0

    #==============================================================
    # 1. 서버 상태 확인 (GET /health)
    #==============================================================
    print("\n[1] 서버 상태 확인 (GET /health)")
    total += 1
    resp, status = get_json(BASE_URL + "/health")
    if status == 200 and resp.get("status") == "ok":
        print(f"  ✓ 서버 정상: {resp.get('version', '')}")
        passed += 1
    else:
        print(f"  ✗ 서버 응답 없음: status={status}")
        print("  → moai_decide 서버를 먼저 실행하세요: uvicorn src.server.app:app --port 9100")
        failed += 1

    #==============================================================
    # 2. 모델 목록 확인 (GET /models)
    #==============================================================
    print("\n[2] 모델 목록 확인 (GET /models)")
    total += 1
    resp, status = get_json(BASE_URL + "/models")
    if status == 200:
        models = resp.get("models", [])
        print(f"  ✓ 모델 {len(models)}개 로드됨:")
        for m in models:
            print(f"    - {m.get('role', '')}: {m.get('name', '')} (loaded={m.get('loaded', False)})")
        passed += 1
    else:
        print(f"  ✗ 모델 목록 조회 실패: status={status}")
        failed += 1

    #==============================================================
    # 3. LLM 서버 직접 연결 테스트 (logits 분류)
    #==============================================================
    print("\n[3] LLM 서버 직접 연결 테스트")
    total += 1
    test_text = "국가안보와 직결되는 군사기밀 문서입니다. 국방부 내부 작전 계획이 포함되어 있습니다."
    resp = test_llm_direct(test_text)
    if "error" in resp:
        print(f"  ✗ LLM 연결 실패: {resp['error']}")
        print("  → LLM 서버(8082)를 먼저 실행하세요.")
        failed += 1
    else:
        print(f"  ✓ LLM 응답 성공: {resp['model']}")
        print(f"    best={resp['best']}, probs={json.dumps(resp['probs'], ensure_ascii=False)}")
        print(f"    elapsed_ms={resp['elapsed_ms']}")
        passed += 1

    #==============================================================
    # 4. 문서 분류 시험 (등급별 3건, 모두 9건)
    # [bong][2026-12-09] C · S · O 각 1건씩 따로 쓰던 코드를 DOC_CASES 반복으로 바꿈 (L5)
    #==============================================================
    for case_index, (doc_path, expected_grade) in enumerate(DOC_CASES, start=1):
        print(f"\n[4-{case_index}] {expected_grade} 문서 분류 테스트 ({doc_path})")
        total += 1
        if test_classify(os.path.abspath(doc_path), expected_grade):   # 서버가 허용 폴더를 검사하므로 절대 경로로
            passed += 1
        else:
            failed += 1

    #==============================================================
    # 결과 요약
    #==============================================================
    print("\n" + "=" * 80)
    print(f"테스트 결과: {passed}/{total} 통과, {failed} 실패")
    print("=" * 80)

    if failed > 0:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()