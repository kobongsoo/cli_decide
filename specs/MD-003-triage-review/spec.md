# Feature Specification: 확률 기반 트리아지와 검토·승인 API

- **Feature ID**: MD-003 · **폴더**: `specs/MD-003-triage-review/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-003(근거: 우정사업본부의 미분류 차단·상향 즉시·하향 사유+승인, Docu AI 판정 상태, Purview 권고 라벨·수동 라벨 미덮어쓰기)
- **검토 반영**: `settings.yaml`의 `CLASSIFIER.THRESHOLD`는 현재 주석 처리돼 쓰이지 않고, 응답에 probs·confidence가 이미 있다. **관리 UI 없이 API만** 만든다(10~12MD → **5~6MD**). 임계값은 평가셋으로 보정한다.
- **검토 반영(2026-12-16, 2차)**: 오분류 위험은 방향이 다르다. **과잉 분류(실제 S·O를 C로)**는 불편할 뿐 유출이 없고, **과소 분류(실제 C를 S·O로)**가 유출 위험이다. 그래서 "C 판정은 무조건 검토"를 기본에서 빼고(`ALWAYS_REVIEW_GRADES: []`, 기관 규정이 요구할 때만 켬), **판정 등급보다 높은 등급의 확률(상향 위험)**이 문턱을 넘으면 검토한다. 확신 높은 C가 수천 건이어도 검토 목록을 채우지 않게 하고, 정작 놓치면 위험한 문서만 사람에게 보낸다. 자동 확정분은 **표본 점검**(기본 5%)으로 품질을 감시한다.

## User Scenarios & Testing

### User Story 1 — 위험한 판정만 "검토 필요"로 (Priority: P1)
분류 결과에 `review_status`가 붙는다. **판정보다 높은 등급일 가능성(상향 위험)이 문턱 이상**이거나, 확신이 낮으면 `needs_review`, 그 밖에는 `auto_confirmed`. 확신 높은 C 판정은 틀려도 안전한 쪽(과잉 분류)이므로 자동 확정한다.

**판정 규칙(위에서부터 먼저 걸리는 것)**:
1. 오류 결과 → 트리아지 안 함
2. 판정 등급이 `ALWAYS_REVIEW_GRADES` 안 → `needs_review` / `always_review_grade` (기본 빈 목록)
3. 판정 S·O인데 P(C) ≥ `C_RISK_THRESHOLD` → `needs_review` / `underclass_risk_c`
4. 판정 O인데 P(S)+P(C) ≥ `S_RISK_THRESHOLD` → `needs_review` / `underclass_risk_s`
5. 판정 등급이 `LOW_CONFIDENCE_SKIP_GRADES`(기본 [C]) 밖이고, 최고 확률 < `AUTO_CONFIRM_THRESHOLD` 또는 1·2위 차 < `MIN_MARGIN` → `needs_review` / `low_confidence`·`low_margin`
6. 그 밖 → `auto_confirmed`. 다만 `SAMPLE_RATE` 비율로 무작위 선택되면 `needs_review` / `sample_audit` (US4)

**예시**(문턱 0.9, margin 0.2, C 위험 0.10, S 위험 0.20):

| 문서 | 확률 | 결과 | 이유 |
|---|---|---|---|
| 회의록 | O 0.97 | auto_confirmed | 확신 높음, 상향 위험 낮음 |
| 작전계획 | C 0.95 | auto_confirmed | 틀려도 과잉 분류(안전한 쪽) |
| 견적서 | S 0.80 / C 0.15 | needs_review | C일 가능성 0.15 ≥ 0.10 |
| 공지문 | O 0.70 / S 0.25 | needs_review | S 이상일 가능성 0.30 ≥ 0.20 |
| 설계도 | C 0.55 / S 0.40 | auto_confirmed | C끼리 애매함은 과잉 쪽이라 검토 안 함(C는 LOW_CONFIDENCE_SKIP) |

**Why this priority**: 오분류 위험을 운영에서 관리하는 최소 장치이며 N2SF 보안성 검토 증빙이 된다.

**Independent Test**: 확률이 0.97·0.62인 두 결과를 만들어 상태가 각각 auto_confirmed·needs_review인지 확인한다.

**Acceptance Scenarios**:
1. **Given** `TRIAGE.AUTO_CONFIRM_THRESHOLD: 0.9`, **When** S 판정 confidence 0.62(P(C) 0.05) 결과가 나오면, **Then** `review_status:"needs_review"`, `review_reason:"low_confidence"`.
2. **Given** S 판정에서 2위 등급과의 확률 차(margin)가 `MIN_MARGIN` 미만이면, **When** 판정하면, **Then** confidence가 높아도 needs_review(`low_margin`).
3. **Given** 판정 C, confidence 0.95, 기본 설정(`ALWAYS_REVIEW_GRADES: []`), **When** 판정하면, **Then** `auto_confirmed`.
4. **Given** 판정 S 0.80, P(C) 0.15, `C_RISK_THRESHOLD: 0.1`, **When** 판정하면, **Then** confidence가 문턱 아래든 위든 `needs_review`, `review_reason:"underclass_risk_c"`.
5. **Given** 판정 O 0.70, P(S) 0.25, `S_RISK_THRESHOLD: 0.2`, **When** 판정하면, **Then** `needs_review`, `underclass_risk_s`.
6. **Given** 기관 규정으로 `ALWAYS_REVIEW_GRADES: [C]`를 켜면, **When** C 0.95가 나오면, **Then** `needs_review`, `always_review_grade`.

### User Story 2 — 담당자가 확인·변경 (Priority: P1)
담당자가 `POST /results/{request_id}/review`로 승인, 상향, 하향을 기록한다. 하향은 사유와 승인자가 필수이고, 상향은 즉시 반영된다.

**Acceptance Scenarios**:
1. **Given** S 판정, **When** reviewer가 C로 상향하면, **Then** 최종 등급 C, `review_status:"reviewed"`, 이력 1건.
2. **Given** S 판정, **When** O로 하향을 사유 없이 요청하면, **Then** 400.
3. **Given** S→O 하향 요청(사유 있음), **When** `TRIAGE.DOWNGRADE_NEEDS_APPROVAL: true`이면, **Then** `pending_approval` 상태가 되고 승인자 `POST …/approve` 뒤에 반영된다.

### User Story 3 — 사람이 정한 등급 보호 (Priority: P2)
같은 문서를 다시 자동 분류해도(MD-006 재분류 포함) 사람이 확정한 등급(`manual_override`)은 덮어쓰지 않고, 새 자동 판정은 "참고"로만 남긴다.

### User Story 4 — 자동 확정분 표본 점검 (Priority: P2)
자동 확정 대상 가운데 `SAMPLE_RATE`(기본 0.05) 비율을 무작위로 골라 검토 목록에 올린다. 등급별 비율(`SAMPLE_RATES: {C: 0.05, S: 0.05, O: 0.02}`)도 줄 수 있다.

**Why this priority**: 자동 확정분을 전부 보지 않으면서 AI 품질 저하(모델·정책 변경 뒤)를 감시하고, N2SF 검토 증빙(자동 확정 정확도 실측)을 남긴다.

**Acceptance Scenarios**:
1. **Given** `SAMPLE_RATE: 0.05`, **When** 자동 확정 대상 1,000건을 처리하면, **Then** 약 50건(±통계 오차)이 `needs_review`/`sample_audit`이 된다.
2. **Given** 같은 request_id, **When** 다시 판정하면, **Then** 표본 선택 결과가 같다(request_id 해시로 결정 — 재현 가능).
3. **Given** 표본 검토 결과, **When** `GET /triage/stats`를 호출하면, **Then** 표본의 실제 오분류율(등급별)과 검토 대기 수(사유별)가 나온다.

### Edge Cases
- 오류 결과(status=error)는 트리아지 대상이 아니다.
- 사람 손이 모자라 검토 대기가 쌓여도 `auto_confirmed`로 넘기지 않는다. 대기 중 문서는 **판정 등급과 상향 위험 등급 가운데 높은 쪽(잠정 등급)**으로 다룬다(`provisional_grade`). 예: S 0.80 / C 0.15로 검토 대기면 잠정 C. 안전한 쪽으로 묶어 두고 사람이 확정하면 풀린다.
- 표본 점검(`sample_audit`)은 SC-001의 검토 비율 계산에서 따로 센다.
- reviewer 신원은 1단계에서 요청 헤더(`X-Reviewer`)로 받는다(인증 연동은 MD-001 연동 계약에 따름).

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 결과마다 review_status(auto_confirmed | needs_review | reviewed | pending_approval)와 review_reason(always_review_grade | underclass_risk_c | underclass_risk_s | low_confidence | low_margin | sample_audit | inferred_business_raise | low_resolution_preview | marking_not_supported | container_partial | container_encrypted)을 US1 규칙 순서대로 계산해야 한다. 상향 위험은 MD-005 업무 상속을 반영한 **최종 등급 기준**으로 계산하고, AI 추정 업무로 등급이 올라간 결과는 `inferred_business_raise`(MD-005 US3)로 검토한다. DWG 내장 미리보기(저해상도)로 판정한 결과는 `low_resolution_preview`(MD-008 US4)로 검토한다. CAD 표시 신호가 가리키는 등급(`marking_grade`)보다 최종 등급이 낮으면 `marking_not_supported`(MD-010)로 검토한다. 압축·메일 컨테이너(MD-011)는 하위 항목 중 하나라도 검토 필요면 컨테이너도 검토하고, 일부를 못 봤으면(partial) `container_partial`, 암호 항목이 있으면 `container_encrypted`로 검토한다. 컨테이너의 상향 위험은 하위 확률을 noisy-OR로 합친 값으로 계산한다.
- **FR-002**: 시스템은 문턱·여유·상향 위험 문턱(`C_RISK_THRESHOLD`, `S_RISK_THRESHOLD`)·확신 검사 면제 등급(`LOW_CONFIDENCE_SKIP_GRADES`)·항상 검토 등급(기본 빈 목록)·표본 비율을 `TRIAGE` 설정으로 받아야 한다.
- **FR-002a**: 시스템은 needs_review 결과에 `provisional_grade`(판정 등급과 상향 위험 등급 중 높은 쪽)를 붙여야 한다.
- **FR-002b**: 시스템은 표본 선택을 request_id 해시로 결정해 재현 가능하게 하고, `GET /triage/stats`로 사유별 대기 수·표본 오분류율을 제공해야 한다.
- **FR-003**: 시스템은 `POST /results/{id}/review`(action: confirm|change, new_grade, reason, reviewer)와 `POST /results/{id}/approve`를 제공해야 한다.
- **FR-004**: 시스템은 하향 변경에 사유를 강제하고, 설정에 따라 승인 단계를 요구해야 한다.
- **FR-005**: 시스템은 모든 검토 행위를 이력 테이블에 남겨야 한다(이전·이후 등급, 사유, 사람, 시각).
- **FR-006**: 시스템은 `GET /results?review_status=needs_review`로 검토 대기 목록을 제공해야 한다.
- **FR-007**: 시스템은 manual_override 결과를 자동 판정으로 덮어쓰지 않아야 한다.

### Key Entities
- **ReviewState**(classify_results 컬럼): review_status, review_reason, provisional_grade, final_grade, manual_override, reviewer, reviewed_at
- **ReviewHistory**: id, request_id, action, from_grade, to_grade, reason, actor, created_at

### Success Criteria
- **SC-001**: 세부호수 평가셋·CAD 평가셋에서 needs_review 비율(표본 점검 제외) ≤ 25%이면서, auto_confirmed 집합의 오분류율 ≤ 2%가 되는 문턱을 찾는다.
- **SC-001a**: 같은 평가셋에서 **실제 C 문서가 S·O로 자동 확정되는 비율(과소 분류 놓침) ≤ 1%**. 이 기준이 SC-001보다 우선한다.
- **SC-001b**: 확신 높은 C 판정(≥ 0.9)은 기본 설정에서 검토 목록에 올라가지 않는다(표본 제외).
- **SC-002**: 하향 사유 누락 요청 100% 거부.

## Assumptions
- 검토 화면은 문서중앙화 UI 또는 후속 관리 UI가 이 API를 호출한다.
- 일부 기관 규정은 대외비를 사람이 확정하도록 요구할 수 있다. 그때는 `ALWAYS_REVIEW_GRADES: [C]`를 켠다(검토량 증가를 고객에게 미리 알림).
