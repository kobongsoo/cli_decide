# Implementation Plan: MD-003 트리아지와 검토 API

- **Spec**: `specs/MD-003-triage-review/spec.md` · **기준 커밋**: `ea75986`

## Summary
`src/server/triage.py`에 판정 규칙을 두고 `_classify_and_save`에서 저장 직전에 review 필드를 계산한다. result_store에 컬럼과 이력 테이블을 추가하고, 검토·승인 엔드포인트를 연다. 문턱은 보정 스크립트로 정한다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**: 기존 FastAPI·sqlite3
- **Storage**: classify_results 컬럼 추가, review_history 테이블 신설
- **Testing**: unittest `tests/test_triage.py` + 보정 스크립트 `tools/triage_calibrate.py`(평가셋 결과 CSV → 문턱별 검토 비율·오분류율)

## Constitution Check
- [x] 설정 주도: `TRIAGE`(ENABLED, AUTO_CONFIRM_THRESHOLD, MIN_MARGIN, C_RISK_THRESHOLD, S_RISK_THRESHOLD, LOW_CONFIDENCE_SKIP_GRADES, ALWAYS_REVIEW_GRADES, SAMPLE_RATE, SAMPLE_RATES, DOWNGRADE_NEEDS_APPROVAL)
- [x] logits 확률 유지: 트리아지는 probs를 읽기만
- [x] 주석 처리된 `CLASSIFIER.THRESHOLD`는 정리(TRIAGE로 이동했다는 주석)

## Project Structure
```
moai_decide/src/server/triage.py         # (신규) decide_review_status(), provisional_grade(), is_sampled(), validate_review_action()
moai_decide/src/server/app.py            # 저장 전 트리아지, POST /results/{id}/review, /approve, GET /results 필터, GET /triage/stats
moai_decide/src/server/result_store.py   # 컬럼·review_history·update_review()
moai_decide/src/server/schemas.py        # ReviewRequest, ReviewResponse, ClassifyResult.review_status
moai_decide/config/settings.yaml         # TRIAGE
moai_decide/tools/triage_calibrate.py    # (신규) 문턱 보정
moai_decide/tests/test_triage.py         # (신규)
```

## Phase 0: Research
- **결정 1**: 확신 기준 = max prob과 margin(1위-2위) 둘 다. **근거**: 3지선다에서 0.55/0.40 같은 경계 사례를 잡는다.
- **결정 2**: 등급 순서 C > S > O로 상향·하향 판정(기존 경계 규칙과 같음).
- **결정 3 (2차 검토)**: 검토 기준을 **판정 등급이 아니라 과소 분류 위험**으로 한다. P(판정보다 높은 등급)이 문턱(C 0.10, S 0.20 — 보정 대상)을 넘으면 검토. **근거**: C를 S·O로 놓치는 것만 유출로 이어지고, C 과잉 판정은 불편에 그친다. `ALWAYS_REVIEW_GRADES: [C]`는 확신 높은 C 수천 건으로 검토 목록을 채워 정작 위험한 문서를 묻는다. **대안**: C 전수 검토 → 기관 규정이 요구할 때만 설정으로 켬.
- **결정 4**: 확신·margin 검사는 최고 등급 C에는 적용하지 않는다(`LOW_CONFIDENCE_SKIP_GRADES: [C]`). C 0.55 / S 0.40은 틀려도 과잉 분류 쪽이다.
- **결정 5**: 자동 확정분은 표본 점검(기본 5%). 선택은 `sha256(request_id)`의 앞 8자리 / 2^32 < rate로 결정해 재현 가능하게 한다(난수 상태 없음).
- **결정 6**: 검토 대기 문서는 `provisional_grade`(판정·상향 위험 등급 중 높은 쪽)로 다뤄 대기가 쌓여도 안전한 쪽으로 묶는다.

## Phase 1: Design
- **API**
```
POST /results/{request_id}/review
{ "action":"change", "new_grade":"O", "reason":"공표된 보도자료", "reviewer":"kim" }
→ 200 { "review_status":"pending_approval", "final_grade":"S", "history_id":12 }
POST /results/{request_id}/approve { "approver":"lee", "approve":true }
```
- **quickstart**: TRIAGE 켜기 → 문서 분류 → 응답의 review_status 확인 → review·approve 호출 → `GET /results?review_status=needs_review`

## Complexity Tracking
해당 없음.

## 위험과 대책
- 문턱이 너무 보수적이면 검토 폭증 → 보정 스크립트로 SC-001 기준 선택, 초기값 0.9/0.2.
- 상향 위험 문턱을 너무 높이면 C 놓침 증가 → 보정 스크립트가 C_RISK_THRESHOLD별로 **과소 분류 놓침률(SC-001a)과 검토 비율**을 함께 표로 내고, 놓침률 ≤ 1%를 먼저 만족하는 값 가운데 검토 비율이 가장 낮은 것을 고른다.
- 모델 확률이 과신(over-confident)하면 P(C)가 작게 나와 상향 위험 규칙이 안 걸림 → 표본 점검의 실제 놓침률을 `GET /triage/stats`로 보고, 놓침이 보이면 문턱을 낮추거나 확률 보정(temperature scaling)을 검토.
