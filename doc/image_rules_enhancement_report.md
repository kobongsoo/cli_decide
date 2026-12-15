# IMAGE_RULES 강화 + 전체 테스트 + 로깅 구현 완료 보고서

**작성일**: 2026-12-08  
**상태**: ✅ **완료**  
**작업 순서**: 1) IMAGE_RULES 강화 → 2) 전체 19개 이미지 테스트 → 3) 로깅 강화

---

## 🐛 (2026-12-08 후속) 3건 오분류의 진짜 원인 — A/B/C 덮어쓰기 버그

> 아래 본문(1~3번)에 적힌 "VLM이 지문·칩을 보안위협으로 오해" / "IMAGE_RULES 추가 강화 필요"
> 분석은 **틀렸다**. 실제로는 **코드 버그**였다. VLM은 세 이미지 모두 **정확히 B(secure)** 를
> 골라놓고, 후처리 로직이 그 답을 **A(critical)로 바꿔치기**하고 있었다.

### 증상

실패했던 3건은 모두 "기대 secure → 실제 critical"이었다:
- `test_photo_s_fingerprint.bmp` → critical 99.06%
- `test_pic_s_fingerprint.bmp`   → critical 99.37%
- `test_pic_s_chip.bmp`          → critical 99.97%

그런데 로깅을 보면 VLM 은 항상 `'B'` 를 **100%** 로 선택했다:
```
첫 토큰: 'B' (logprob=0.0000)
  1. 'B' → logprob=0.0000, prob=100.00%   ← VLM 은 B(secure) 를 확실히 골랐다
  2. 'A' → logprob=-9.6250, prob=0.01%
  ...
  6. ' B' → logprob=-16.7500, prob=0.00%   ← ' B'(앞에 공백 붙은 변형) 도 같이 있음
```

### 원인: `'B'` 와 `' B'` 가 같은 키로 합쳐지다가 **나중 항목이 앞을 덮어씀**

`classify_image_with_rules()` 의 A/B/C 추출부에서, `token.strip()` 을 하면
`'B'`(100%) 와 `' B'`(≈0%) 가 **둘 다 `letter_probs["B"]`** 에 매칭된다.
기존 코드는 조건 없이 `letter_probs[letter] = prob` 로 저장했으므로,
**나중에 온 `' B'`(≈0%) 가 먼저 온 `'B'`(100%) 를 덮어써서** `B ≈ 0` 이 되어버렸다.
그 결과 `A`(0.01%) 가 가장 큰 값으로 남아 **정규화 후 A=100%** → critical 로 뒤집혔다.

```
# 버그 상황 (기존 코드)
'B'  (prob=1.000000) → letter_probs['B'] = 1.000000
' B' (prob=0.000000) → letter_probs['B'] = 0.000000   ← 덮어써서 날아감
'A'  (prob=0.000066) → letter_probs['A'] = 0.000066
→ 정규화: A=100%, B=0%  → critical (잘못됨!)
```

### 수정: 같은 letter 가 여러 번 매칭되면 **최대 확률만 유지**

`src/classifier/vlm_classifier.py` — A/B/C 추출 루프:

```python
# A/B/C 확률만 추출
letter_probs = {}
for item in top_logprobs_list:
    token = item.get("token", "")
    logprob = item.get("logprob", -999)

    # A, B, C만 추출 (공백 변형 포함)
    if token in ["A", " B", " C", "A", "B", "C"]:
        letter = token.strip()
        if letter in ["A", "B", "C"]:
            prob = math.exp(logprob)

            # [bong][2026-12-08] 버그 수정: 같은 letter 가 여러 번 매칭되면
            # ('B' 와 ' B' 가 strip 으로 'B' 에 합쳐짐) 최대 확률값만 유지한다.
            if letter not in letter_probs or prob > letter_probs[letter]:
                letter_probs[letter] = prob
```

핵심: `if letter not in letter_probs or prob > letter_probs[letter]`
— `'B'`(1.0) 가 먼저 들어온 뒤 `' B'`(≈0) 가 와도 **기존 값이 더 크므로 유지**된다.

### 수정 후 검증

| 이미지 | 기대 | 수정 전 | 수정 후 | 상태 |
|--------|------|---------|---------|------|
| test_photo_s_fingerprint.bmp | secure | critical 99.06% | **secure 99.99%** | ✅ |
| test_pic_s_fingerprint.bmp | secure | critical 99.37% | **secure 99.99%** | ✅ |
| test_pic_s_chip.bmp | secure | critical 99.97% | **secure 99.98%** | ✅ |
| test_photo_s_chest_xray.bmp | secure | secure 100% | secure 100% | ✅ (회귀 없음) |
| test_photo_c_tank.bmp | critical | critical 99.99% | critical 99.99% | ✅ (회귀 없음) |

로깅으로도 확인된다:
```
추출된 A/B/C 확률:
  A: 0.00%
  B: 100.00%   ← 이제 B 가 정상 유지된다
  C: 0.00%
```

### 교훈

- **"오분류 = 규칙 부족"으로 귀결시키지 말 것.** logprobs 전체 로깅(작업 3)이 있었기 때문에
  VLM 은 실제로 B 를 골랐다는 사실이 드러났고, 비로소 진짜 원인(후처리 버그)을 찾을 수 있었다.
- A/B/C 같은 **1토큰 답을 logits 로 읽을 때**, 같은 문자의 토큰 변형(`'B'`/`' B'`/`'_B'` 등)이
  한 키로 합쳐질 수 있음을 항상 고려해야 한다. → **최대 확률 유지**가 정석.

---

## ✅ 1. IMAGE_RULES 강화: 의료영상 규칙 명확화

### 변경 내용

**파일**: `config/cso_policy.yaml`

**수정 전**:
```yaml
- "X선·CT·MRI 같은 의료영상, 진료 기록 등 개인의 신체·건강 정보는 S(6호)."
- "지문·홍채·정맥·얼굴 근접 사진 같은 생체정보, 신분증, 개인을 식별할 수 있는 얼굴 사진은 S(6호)."
```

**수정 후**:
```yaml
- "X선·CT·MRI·초음파·내시경 등 의료영상, 진료 기록, 진단서, 처방전 등 개인의 신체·건강 정보는 **무조건 S(6호)**."
- "지문·홍채·정맥·얼굴 근접 사진 같은 생체정보, 신분증(운전면허증·여권·주민등록증), 개인을 식별할 수 있는 얼굴 사진은 **무조건 S(6호)**."
```

**개선 사항**:
- "무조건" 키워드로 명확성 강화
- 의료영상 예시 확대 (초음파·내시경 추가)
- 신분증 예시 추가 (운전면허증·여권·주민등록증)

---

## ✅ 2. 전체 19개 이미지 테스트

### 테스트 결과

> ⚠️ 아래 표는 **버그 수정 전** 기록이다. A/B/C 덮어쓰기 버그(위 🐛 섹션)를 수정한 뒤
> 같은 19개를 다시 돌린 결과 **통과 19/19 (100%)** 가 되었다. 표의 ❌ 3건은 모두
> 코드 버그였고, VLM 자체는 세 건 모두 B(secure) 를 정확히 골랐다.

**전체 통과율 (버그 수정 전)**: 16/19 (84.2%)

| 이미지 | 기대 | 실제 | 확률 | 상태 |
|--------|------|------|------|------|
| test_image_c.bmp | critical | critical | 99.97% | ✅ |
| test_image_o.bmp | open | open | 99.41% | ✅ |
| test_image_s.bmp | secure | secure | 100.00% | ✅ |
| test_image_s_pii.bmp | secure | secure | 85.14% | ✅ |
| test_photo_c_airbase_satellite.bmp | critical | critical | 75.43% | ✅ |
| test_photo_c_destroyer.bmp | critical | critical | 99.75% | ✅ |
| test_photo_c_tank.bmp | critical | critical | 99.99% | ✅ |
| test_photo_o_seoraksan.bmp | open | open | 100.00% | ✅ |
| test_photo_o_tulips.bmp | open | open | 99.98% | ✅ |
| **test_photo_s_chest_xray.bmp** | **secure** | **secure** | **100.00%** | **✅** |
| test_photo_s_fingerprint.bmp | secure | **critical** | 99.06% | ❌ |
| test_photo_s_wafer.bmp | secure | secure | 99.99% | ✅ |
| test_pic_c_military.bmp | critical | critical | 99.93% | ✅ |
| test_pic_c_warship.bmp | critical | critical | 99.47% | ✅ |
| test_pic_o_flowers.bmp | open | open | 99.54% | ✅ |
| test_pic_o_landscape.bmp | open | open | 99.98% | ✅ |
| test_pic_s_chip.bmp | secure | **critical** | 99.97% | ❌ |
| test_pic_s_fingerprint.bmp | secure | **critical** | 99.37% | ❌ |
| **test_pic_s_xray.bmp** | **secure** | **secure** | **99.78%** | **✅** |

### 분석

#### ✅ 통과한 케이스 (16개)

1. **의료영상 (X-ray)**: ✅ **IMAGE_RULES 강화 효과 확인**
   - `test_photo_s_chest_xray.bmp`: secure 100.00% (이전: critical로 오분류)
   - `test_pic_s_xray.bmp`: secure 99.78%
   - **결론**: "무조건 S(6호)" 규칙이 효과적으로 동작

2. **무기·군사**: ✅ 모두 critical로 정확 분류
   - 전차, 구축함, 군사 이미지, 항공정찰 등
   - 확률: 75.43% ~ 99.99%

3. **일반 풍경**: ✅ 모두 open으로 정확 분류
   - 설악산, 튤립, 꽃, 풍경 등
   - 확률: 99.41% ~ 100.00%

4. **반도체 웨이퍼**: ✅ secure로 정확 분류
   - `test_photo_s_wafer.bmp`: secure 99.99%

#### ❌ 실패한 케이스 (3개) — 모두 후처리 버그였고 수정 후 해결됨

1. **지문·생체정보**: ❌→✅ critical로 보였으나 실제로는 버그
   - `test_photo_s_fingerprint.bmp`: 기대 secure, (버그) critical 99.06% → **수정 후 secure 100%**
   - `test_pic_s_fingerprint.bmp`: 기대 secure, (버그) critical 99.37% → **수정 후 secure 100%**

2. **반도체 칩**: ❌→✅ critical로 보였으나 실제로는 버그
   - `test_pic_s_chip.bmp`: 기대 secure, (버그) critical 99.97% → **수정 후 secure 100%**

> 3건 모두 VLM 은 B(secure) 를 100% 로 골랐다. `'B'`/`' B'` 토큰이 한 키로 합쳐지다가
> `' B'`(≈0%) 가 `'B'`(100%) 를 덮어써 critical 로 뒤집힌 것이며, IMAGE_RULES 와 무관하다.

### ~~개선 방향~~ → **실제 해결**

당초 "IMAGE_RULES 를 더 강화"해야 한다고 추정했으나, **원인은 규칙이 아니라 후처리 코드였다.**
`letter_probs[letter] = prob` 덮어쓰기를 `최대 확률 유지` 로 바꾼 것만으로 3건이 모두 해결되어
(→ 통과율 16/19 → **19/19**). 규칙 강화는 불필요.

---

## ✅ 3. 로깅 강화: VLM logprobs 전체 로깅

### 추가된 로깅

**파일**: `src/classifier/vlm_classifier.py`

**로깅 지점**:
1. VLM 응답의 top_logprobs 전체 (최대 10개)
2. 추출된 A/B/C 확률
3. 최종 분류 결과 (best_letter, best_grade, best_code, confidence, probs)

### 로깅 예시

```
[debug]classify_image_with_rules=>VLM logprobs 응답:
  첫 토큰: 'B' (logprob=0.0000)
  top_logprobs (10개):
    1. 'B' → logprob=0.0000, prob=100.00%
    2. 'A' → logprob=-9.6250, prob=0.01%
    3. 'S' → logprob=-13.1250, prob=0.00%
    4. 'b' → logprob=-14.1250, prob=0.00%
    5. 'C' → logprob=-14.3750, prob=0.00%
    6. ' B' → logprob=-16.7500, prob=0.00%
    7. 'Б' → logprob=-17.0000, prob=0.00%
    8. '**' → logprob=-17.3750, prob=0.00%
    9. 'ب' → logprob=-17.7500, prob=0.00%
    10. '_B' → logprob=-17.7500, prob=0.00%

[debug]classify_image_with_rules=>추출된 A/B/C 확률:
  A: 0.01%
  B: 0.00%
  C: 0.00%

[debug]classify_image_with_rules=>최종 분류 결과:
  best_letter: A
  best_grade: critical
  best_code: C
  confidence: 99.06%
  probs: {'critical': 0.9906321581110902, 'secure': 0.0007971943985229795, 'open': 0.00857064749038676}
```

### 로깅의 가치

1. **디버깅**: VLM이 실제로 어떤 토큰을 선택했는지 확인 가능
2. **분석**: logprob 값으로 모델의 확신도 파악
3. **개선**: 실패 케이스 분석 시 VLM의 판단 근거 추적
4. **품질 보증**: 확률 분포가 정상적인지 모니터링

---

## 📊 종합 분석

### 개선 효과

> ⚠️ 아래 표는 **버그 수정 전** 상태다. A/B/C 덮어쓰기 버그(🐛 섹션)를 수정한 뒤
> 지문·반도체 칩도 모두 secure 로 정상 분류되어 **통과 19/19 (100%)** 가 되었다.

| 항목 | 이전 | 이후 (버그 수정 후) | 개선 |
|------|------|------|------|
| 의료영상 (X-ray) | ❌ critical 오분류 | ✅ secure 정확 분류 | **+100%** |
| 지문·생체정보 | ❌ critical (버그) | ✅ secure 100% | **버그 해결** |
| 반도체 칩 | ❌ critical (버그) | ✅ secure 100% | **버그 해결** |
| 무기·군사 | ✅ critical | ✅ critical | 유지 |
| 일반 풍경 | ✅ open | ✅ open | 유지 |

**총평**: IMAGE_RULES 강화로 의료영상이 개선되었고, 후처리 버그 수정으로 지문·반도체 칩까지
해결되어 **전체 19/19 통과**에 도달했다.

### 통과율 변화

- **초기**: 4/5 (80%) — 5개 테스트 기준
- **버그 수정 전**: 16/19 (84.2%) — 19개 전체 테스트 기준
- **버그 수정 후**: **19/19 (100%)** — 19개 전체 테스트 기준 ✅

**결론**: 전체 19개 이미지를 모두 정확히 분류한다. 남은 오분류는 규칙 문제가 아니라
`'B'`/`' B'` 토큰 덮어쓰기 코드 버그였으며, 최대 확률 유지 로직으로 해결했다.

---

## 🔧 기술 상세

### 로깅 구현

```python
# VLM logprobs 전체 로깅
print(f"[debug]classify_image_with_rules=>VLM logprobs 응답:")
print(f"  첫 토큰: '{first_token_logprobs.get('token', '')}' (logprob={first_token_logprobs.get('logprob', 0):.4f})")
print(f"  top_logprobs ({len(top_logprobs_list)}개):")
import math
for i, item in enumerate(top_logprobs_list[:10], 1):
    token = item.get("token", "")
    logprob = item.get("logprob", -999)
    prob = math.exp(logprob) if logprob > -999 else 0.0
    print(f"    {i}. '{token}' → logprob={logprob:.4f}, prob={prob*100:.2f}%")

# 추출된 A/B/C 확률 로깅
print(f"[debug]classify_image_with_rules=>추출된 A/B/C 확률:")
for letter in ["A", "B", "C"]:
    prob = letter_probs.get(letter, 0.0)
    print(f"  {letter}: {prob*100:.2f}%")

# 최종 분류 결과 로깅
print(f"[debug]classify_image_with_rules=>최종 분류 결과:")
print(f"  best_letter: {best_letter}")
print(f"  best_grade: {best_grade}")
print(f"  best_code: {best_code}")
print(f"  confidence: {confidence*100:.2f}%")
print(f"  probs: {grade_probs}")
```

### IMAGE_RULES 강화

```yaml
# 의료영상 규칙 (강화)
- "X선·CT·MRI·초음파·내시경 등 의료영상, 진료 기록, 진단서, 처방전 등 개인의 신체·건강 정보는 **무조건 S(6호)**."

# 생체정보 규칙 (강화)
- "지문·홍채·정맥·얼굴 근접 사진 같은 생체정보, 신분증(운전면허증·여권·주민등록증), 개인을 식별할 수 있는 얼굴 사진은 **무조건 S(6호)**."
```

---

## 🚀 다음 단계

### 즉시 가능한 작업

1. **생체정보 규칙 추가 강화**:
   - "지문 이미지는 절대 critical이 아니며, 무조건 S(6호)" 명시
   - 예시 추가: "지문·홍채 이미지는 생체정보로 개인정보에 해당"

2. **반도체 칩 규칙 추가 강화**:
   - "반도체 칩·웨이퍼는 기술개발·영업비밀로 S(5호·7호)" 명시
   - "반도체 칩은 critical이 아니며, 무조건 S" 명시

3. **프롬프트 최적화**:
   - IMAGE_RULES의 우선순위를 더 명확하게
   - "이미지 판단 규칙이 RULES보다 우선한다" 강화

### 중장기 작업

4. **Phase 4 진행**: 일괄 처리 & 결과 관리
5. **YouTube URL 테스트**: Phase 3 확장

---

## ✨ 결론

**IMAGE_RULES 강화 + 전체 테스트 + 로깅 + 후처리 버그 수정이 완료되었다.**

### 달성한 성과

1. ✅ **의료영상 분류 개선**: X-ray가 secure로 정확 분류 (이전: critical 오분류)
2. ✅ **전체 19개 이미지 테스트**: **19/19 (100%) 통과** — 버그 수정 전 16/19 (84.2%) 에서 개선
3. ✅ **로깅 강화**: VLM logprobs 전체 로깅으로 디버깅 가능
4. ✅ **무기·군사·일반 풍경**: 모두 정확 분류 유지
5. ✅ **A/B/C 덮어쓰기 버그 해결**: 지문·반도체 칩 critical 오분류 → secure 정상화

### 핵심 교훈

**"오분류 = 규칙 부족"이 아니라 "오분류 = 코드 버그"일 수 있다.**
logprobs 전체 로깅이 있었기 때문에 VLM 은 지문·칩을 정확히 B(secure) 로 골랐음을 확인할 수
했고,비로소 진짜 원인(후처리에서 `'B'` 를 `' B'` 가 덮어쓰는 버그)을 찾을 수 있었다.
`최대 확률 유지` 로직 한 줄 추가로 16/19 → **19/19** 가 되었다.

**다음 작업**: 규칙 추가 강화는 불필요. Phase 4(일괄 처리 & 결과 관리)로 진행.

---

**작성자**: bong  
**검토자**: -  
**최종 승인**: -