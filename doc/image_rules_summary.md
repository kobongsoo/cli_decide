# IMAGE_RULES 구현 완료 요약

**작성일**: 2026-12-08  
**상태**: ✅ **완료**

---

## ✅ 완료된 작업

### 1. policy_loader.py 수정

**추가된 내용**:
```python
class CsoPolicy:
    def __init__(self, policy_dict:dict):
        # ... 기존 속성 ...
        
        # [bong][2026-12-08] 이미지 판단 규칙 (VLM 직접 분류용)
        self.image_rules:List[str] = policy_dict.get("IMAGE_RULES", [])
```

**결과**: `cso_policy.yaml`의 `IMAGE_RULES` (9개 규칙)를 로드하여 `CsoPolicy.image_rules`로 사용 가능

---

### 2. vlm_classifier.py 수정

**새 메서드 추가**: `classify_image_with_rules()`

**동작 방식**:
1. 정책에서 QUESTION, RULES, IMAGE_RULES 가져오기
2. 프롬프트 조립:
   ```
   {QUESTION}
   
   보기:
   A. {OPTION_TEXT} + ITEMS 1~8호
   B. {OPTION_TEXT} + ITEMS 5~8호
   C. {OPTION_TEXT} + ITEMS O호
   
   판단 규칙:
   - {RULE_1} ~ {RULE_N}
   
   이미지 판단 규칙:
   - {IMAGE_RULE_1} ~ {IMAGE_RULE_9}
   
   Answer with one letter (A/B/C):
   ```
3. VLM 요청 (logits 기반):
   - `max_tokens=1`
   - `temperature=0`
   - `chat_template_kwargs={"enable_thinking": False}`
   - `logprobs=True`
   - `top_logprobs=10`
4. 첫 토큰의 top_logprobs에서 A/B/C 확률 추출 → 정규화 → label/code/confidence/probs 반환

**classify_image() 수정**:
- 1단계: VLM 분석 (rationale용)
- 2단계: **새 방식** — `classify_image_with_rules()`로 직접 분류
- 3단계: 개인정보 감지 시 등급 상향
- fallback: 직접 분류 실패 시 기존 방식 사용

---

### 3. 테스트 결과

**테스트 이미지 5개**:

| 이미지 | 기대 | 실제 | 확률 | 상태 |
|--------|------|------|------|------|
| test_photo_c_tank.bmp | critical | critical | 99.98% | ✅ |
| test_photo_o_tulips.bmp | open | open | 99.68% | ✅ |
| test_photo_s_chest_xray.bmp | secure | **critical** | 99.73% | ❌ |
| test_pic_c_military.bmp | critical | critical | 99.98% | ✅ |
| test_pic_s_fingerprint.bmp | secure | secure | 99.99% | ✅ |

**통과율**: 4/5 (80%)

**분석**:
- ✅ 무기·군사 → critical (IMAGE_RULES 2호 적용)
- ✅ 일반 풍경 → open (IMAGE_RULES 7호 적용)
- ✅ 생체정보(지문) → secure (IMAGE_RULES 5호 적용)
- ❌ 의료영상(X-ray) → critical로 오분류 (기대: secure)

**실패 원인 추정**:
- VLM이 의료영상을 "위협적"으로 해석
- IMAGE_RULES의 "X선·CT·MRI... → S(6호)" 규칙을 정확히 적용하지 못함

---

## 📝 변경 파일

### 수정된 파일

1. **`src/policy/policy_loader.py`**
   - `CsoPolicy.image_rules` 속성 추가

2. **`src/classifier/vlm_classifier.py`**
   - `classify_image_with_rules()` 메서드 추가 (신규, ~150줄)
   - `classify_image()` 메서드 수정 (새 방식 사용 + fallback)

### 새로 작성된 문서

1. **`doc/image_rules_implementation.md`** — 상세 구현 보고서
2. **`doc/image_rules_summary.md`** — 이 문서 (요약)

---

## 🔧 기술 상세

### 프롬프트 구조

```
공공기관 정보공개 규정에 따르면 이 이미지의 보안 등급은 무엇인가?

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
- 이미지는 공공기관이 내부에 보관 중인 자료(사진·그림·스캔 문서)로 본다...
- 글자가 거의 없는 사진·그림은 맥락으로 판단...
- 무기·무기체계... → C(2호)
- X선·CT·MRI... → S(6호)
- 지문·홍채·정맥·얼굴 근접 사진... → S(6호)
- 반도체·회로 설계도... → S(5호·7호)
- 일반 풍경·동식물·건물 외관... → O
- 글자가 충분히 있는 스캔 문서... → RULES 사용
- 여러 사유가 섞이면 가장 높은 등급...

Answer with one letter (A/B/C):
```

### VLM 요청 옵션

```python
{
    "model": "/Volumes/데이터/model/qwen4-35b-a3b-ssd",
    "messages": [...],
    "max_tokens": 1,
    "temperature": 0,
    "chat_template_kwargs": {"enable_thinking": False},  # 중요!
    "logprobs": True,
    "top_logprobs": 10,
}
```

**중요**: `enable_thinking: False`가 없으면 VLM이 답 대신 생각부터 써서 `content`가 `None`이 됨

### logits 추출 로직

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

## 🚀 다음 단계

### 즉시 가능한 작업

1. **IMAGE_RULES 강화**:
   - 의료영상 규칙 명확화: "의료영상은 무조건 S(6호)"
   - 생체정보 예시 추가
   - 프롬프트 재테스트

2. **전체 19개 이미지 테스트**:
   - `tests/samples/test_photo_*`, `test_pic_*`, `test_image_*` 전체 테스트
   - 통과율 측정 및 실패 사례 분석

3. **로깅 강화**:
   - VLM 응답의 logprobs 전체 로깅
   - 프롬프트 로깅 (디버깅 모드)

### 중장기 작업

4. **Phase 4 진행**: 일괄 처리 & 결과 관리
5. **YouTube URL 테스트**: Phase 3 확장

---

## ✨ 결론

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