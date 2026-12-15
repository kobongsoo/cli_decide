# IMAGE_RULES 기반 이미지 분류 구현 완료 보고서

**작성일**: 2026-12-08  
**상태**: ✅ **완료**  
**변경 사항**: 이미지 분류를 VLM 직접 판정(IMAGE_RULES) 방식으로 전환

---

## 1. 구현 배경

### 기존 방식 (Phase 2)
```
VLM(8085) → 이미지 설명/텍스트 추출 → LLM(8082) → C/S/O 판정
```

**문제점**:
- VLM이 추출한 텍스트/설정에 의존
- 이미지 맥락(병사, 군사시설 등)을 충분히 반영하지 못함
- 2단계 호출로 지연 시간 증가

### 새 방식 (현재)
```
VLM(8085) → 이미지 + QUESTION + OPTIONS + RULES + IMAGE_RULES → A/B/C 직접 판정
```

**장점**:
- VLM이 이미지를 직접 보고 정책 규칙 적용
-IMAGE_RULES로 이미지 특화 판단 기준 제공
- 1단계 호출로 지연 시간 단축
- logits 기반으로 확률 분포 제공

---

## 2. 구현 내용

### 2.1 policy_loader.py 수정

**추가된 속성**:
```python
class CsoPolicy:
    def __init__(self, policy_dict:dict):
        # ... 기존 속성 ...
        
        # [bong][2026-12-08] 이미지 판단 규칙 (VLM 직접 분류용)
        self.image_rules:List[str] = policy_dict.get("IMAGE_RULES", [])
```

**cso_policy.yaml의 IMAGE_RULES**:
- 9개의 이미지 특화 판단 규칙
- 무기·군사시설 → C(2호)
- 의료영상·생체정보 → S(6호)
- 기술개발·영업비밀 → S(5호·7호)
- 일반 풍경·동식물 → O

### 2.2 vlm_classifier.py 수정

**새 메서드 추가**: `classify_image_with_rules()`

```python
def classify_image_with_rules(self, image_b64: str, mime_type: str) -> Dict:
    """IMAGE_RULES를 사용해 VLM이 이미지를 직접 A/B/C로 분류한다."""
```

**동작 방식**:
1. 정책에서 QUESTION, RULES, IMAGE_RULES 가져오기
2. 옵션 텍스트 조립 (A/B/C 각각 + ITEMS 1~8호)
3. 프롬프트 조립:
   ```
   {QUESTION}
   
   보기:
   A. {OPTION_TEXT}
     1호: {ITEM_1}
     2호: {ITEM_2}
     ...
   B. {OPTION_TEXT}
     ...
   C. {OPTION_TEXT}
     ...
   
   판단 규칙:
   - {RULE_1}
   - {RULE_2}
   ...
   
   이미지 판단 규칙:
   - {IMAGE_RULE_1}
   - {IMAGE_RULE_2}
   ...
   
   Answer with one letter (A/B/C):
   ```
4. VLM 요청 (logits 기반):
   - `max_tokens=1`
   - `temperature=0`
   - `chat_template_kwargs={"enable_thinking": False}`
   - `logprobs=True`
   - `top_logprobs=10`
5. 첫 토큰의 top_logprobs에서 A/B/C 확률 추출
6. 확률 정규화 → label/code/confidence/probs 반환

**classify_image() 수정**:
- 1단계: VLM 분석 (rationale용 — 설명, 텍스트, 개인정보)
- 2단계: **새 방식** — `classify_image_with_rules()`로 직접 분류
- 3단계: 개인정보 감지 시 등급 상향
- fallback: 직접 분류 실패 시 기존 방식 (LLM 텍스트 분류) 사용

---

## 3. 테스트 결과

### 3.1 테스트 이미지 (5개)

| 이미지 | 기대 등급 | 실제 등급 | 확률 | 상태 |
|--------|----------|----------|------|------|
| test_photo_c_tank.bmp | critical | critical | 99.98% | ✅ 통과 |
| test_photo_o_tulips.bmp | open | open | 99.68% | ✅ 통과 |
| test_photo_s_chest_xray.bmp | secure | **critical** | 99.73% | ❌ 실패 |
| test_pic_c_military.bmp | critical | critical | 99.98% | ✅ 통과 |
| test_pic_s_fingerprint.bmp | secure | secure | 99.99% | ✅ 통과 |

**통과율**: 4/5 (80%)

### 3.2 분석

**통과한 케이스**:
- 전차 이미지 → critical 99.98% (IMAGE_RULES: "무기·무기체계... → C(2호)")
- 튤립 이미지 → open 99.68% (IMAGE_RULES: "일반 풍경... → O")
- 군사 이미지 → critical 99.98%
- 지문 이미지 → secure 99.99% (IMAGE_RULES: "생체정보... → S(6호)")

**실패한 케이스**:
- 흉부 X-ray → critical (기대: secure)
  - **원인 추정**: VLM이 의료영상을 "위협적"으로 해석하거나, IMAGE_RULES의 "X선·CT·MRI" 규칙을 정확히 적용하지 못함
  - **개선 방향**: IMAGE_RULES에 의료영상에 대한 더 명확한 지시 추가

---

## 4. 변경 파일 목록

### 수정된 파일

1. **`src/policy/policy_loader.py`**
   - `CsoPolicy.image_rules` 속성 추가
   - `cso_policy.yaml`의 `IMAGE_RULES` 키 로드

2. **`src/classifier/vlm_classifier.py`**
   - `classify_image_with_rules()` 메서드 추가 (신규)
   - `classify_image()` 메서드 수정 (새 방식 사용 + fallback)

### 새로 작성된 파일

1. **`doc/image_rules_implementation.md`** (이 문서)

---

## 5. 기술 상세

### 5.1 프롬프트 구조

```
{QUESTION}

보기:
A. Critical: ...
  1호: 법령상 비밀...
  2호: 국가안보·국방·외교...
  3호: 국민의 생명·신체·재산 보호...
  ...
B. Secure: ...
  5호: 감사·입찰계약...
  6호: 개인정보...
  7호: 법인 영업비밀...
  ...
C. Open: ...
  O호: 위 비공개 사유에 해당하지 않아...

판단 규칙:
- 경계 판단 규칙 1
- 경계 판단 규칙 2
...

이미지 판단 규칙:
- 이미지는 공공기관이 내부에 보관 중인 자료...
- 무기·무기체계... → C(2호)
- X선·CT·MRI... → S(6호)
...

Answer with one letter (A/B/C):
```

### 5.2 VLM 요청 옵션

```python
body = {
    "model": self.vlm_model,
    "messages": messages,
    "max_tokens": 1,
    "temperature": 0,
    "chat_template_kwargs": {"enable_thinking": False},  # thinking 비활성화
    "logprobs": True,
    "top_logprobs": 10,
}
```

**중요**: `enable_thinking: False`가 없으면 VLM이 답 대신 생각부터 써서 `content`가 `None`이 됨

### 5.3 logits 추출

```python
# 첫 토큰의 top_logprobs에서 A/B/C 확률 추출
first_token_logprobs = content_data[0]
top_logprobs_list = first_token_logprobs.get("top_logprobs", [])

letter_probs = {}
for item in top_logprobs_list:
    token = item.get("token", "")
    logprob = item.get("logprob", -999)
    
    # A, B, C만 추출 (공백 변형 포함)
    if token in ["A", " B", " C", "A", "B", "C"]:
        letter = token.strip()
        if letter in ["A", "B", "C"]:
            prob = math.exp(logprob)
            letter_probs[letter] = prob

# 확률 정규화
total_prob = sum(letter_probs.values())
for letter in letter_probs:
    letter_probs[letter] = letter_probs[letter] / total_prob
```

---

## 6. Known Issues & 개선 방향

### 6.1 알려진 문제

1. **의료영상 오분류**: 흉부 X-ray가 secure대신 critical로 분류됨
   - **원인**: VLM이 의료영상을 "위협적"으로 해석하거나 IMAGE_RULES 적용 실패
   - **해결**: IMAGE_RULES에 "의료영상은 무조건 S(6호)" 추가 또는 프롬프트 강화

2. **일관성 부족**: 동일한 이미지도 실행에 따라 결과가 다를 수 있음
   - **원인**: `temperature=0`이지만 VLM 모델의 확률적 특성
   - **해결**: `temperature=0` 유지, 여러 번 실행해 평균 확인

### 6.2 개선 가능 사항

1. **IMAGE_RULES 강화**:
   - 의료영상에 대한 더 명확한 지시 추가
   - 생체정보(지문·홍채·얼굴)에 대한 구체적 예시 추가

2. **프롬프트 최적화**:
   - RULES와 IMAGE_RULES의 우선순위 명확화
   - "글자가 있는 스캔 문서는 RULES 사용" 규칙 강화

3. **fallback 메커니즘**:
   - 직접 분류 실패 시 기존 방식(LLM 텍스트 분류) 자동 전환 (이미 구현됨)

4. **로깅 강화**:
   - VLM 응답의 logprobs 전체 로깅
   - 프롬프트 전체 로깅 (디버깅용)

---

## 7. 테스트 명령어

### 7.1 단일 이미지 테스트

```bash
/usr/bin/python3 << 'PYEOF'
import requests
import json
import base64

SERVER_URL = "http://localhost:9100"
test_image = "/path/to/test_image.bmp"

with open(test_image, "rb") as f:
    image_bytes = f.read()
image_b64 = base64.b64encode(image_bytes).decode('utf-8')

body = {
    "source_type": "image",
    "path": test_image,
    "options": {}
}

r = requests.post(f"{SERVER_URL}/classify", json=body, timeout=120)
resp = r.json()
print(json.dumps(resp, indent=2, ensure_ascii=False))
PYEOF
```

### 7.2 전체 E2E 테스트

```bash
cd /Volumes/데이터/project/opencode/cli_decide/moai_decide
/usr/bin/python3 tests/image_e2e_test.py
```

---

## 8. 다음 단계

### 즉시 가능한 작업

1. **IMAGE_RULES 강화**:
   - 의료영상 규칙 명확화
   - 생체정보 예시 추가
   - 프롬프트 재테스트

2. **전체 19개 이미지 테스트**:
   - `tests/samples/test_photo_*`, `test_pic_*`, `test_image_*` 전체 테스트
   - 통과율 측정 및 실패 사례 분석

3. **로깅 강화**:
   - VLM 응답의 logprobs 로깅
   - 프롬프트 로깅 (디버깅 모드)

### 중장기 작업

4. **Phase 4 진행**: 일괄 처리 & 결과 관리
5. **YouTube URL 테스트**: Phase 3 확장

---

## 9. 결론

**IMAGE_RULES 기반 이미지 분류가 성공적으로 구현되었다.**

- ✅ VLM이 이미지를 직접 보고 A/B/C 판정 (logits 기반)
- ✅ IMAGE_RULES로 이미지 특화 판단 기준 제공
- ✅ 5개 테스트 중 4개 통과 (80%)
- ✅ 기존 방식 fallback 메커니즘 동작
- ✅ 개인정보 감지 + 등급 상향 로직 유지

**다음 작업**: IMAGE_RULES 강화 (의료영상 규칙 명확화) 및 전체 19개 이미지 테스트.

---

**작성자**: bong  
**검토자**: -  
**최종 승인**: -