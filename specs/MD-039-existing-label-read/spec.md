# Feature Specification: 파일 내장 기존 라벨 읽기 + 판정 불일치 검토

- **Feature ID**: MD-039 · **폴더**: `specs/MD-039-existing-label-read/`
- **작성일**: 2026-12-28 · **상태**: 구현 끝(2026-12-28), 실제 고객 라벨 확인 남음
- **기준 커밋**: cli_decide `7e79abc` (맥북 로컬, 2026-12-28 확인)
- **백로그 ID**: MD-039
- **선행**: MD-002(라벨 기록 · 서명) · MD-003(트리아지 · 검토 흐름)
- **입력(백로그 원문 요약)**: 분류할 때 파일에 이미 붙은 등급 표시(MS Purview `MSIP_Label_*`, PDF XMP, hwpx 메타, 이전 Moai 속성, DRM 헤더 등급)를 읽어 결과에 `existing_labels` 로 내고, 판정과 다르면 검토로 돌린다. 근거: Seclore ARMOR(Purview · DAC 기존 라벨 표시 · 낡은 라벨 갱신), Kriptos × Trellix(라벨이 통제 기준). 4~5MD.
- **검토 반영(2026-12-28)**: 개발 권장.
  - 1단계는 **Office 사용자 속성(`MSIP_Label_*`, `Moai*`)만** 읽는다. PDF XMP · hwpx 메타 · DRM 헤더는 고객 형식 확인 뒤 2단계.
  - 라벨 이름 ↔ 등급 매핑은 설정 파일로 둔다(고객마다 라벨 이름이 다름).
  - 불일치면 `review_reason = label_mismatch` 로 MD-003 검토 목록에 올린다. 판정 등급 · 확률은 바꾸지 않는다.

> 이 문서의 파일 이름 · 라벨 이름 · 확률은 설명용이며 실측이 아니다.

## 1. 한눈에 보기

```
지금     Purview 로 '일반' 라벨이 붙은 계약서.docx 를 분류 → S 판정
         → 파일에 붙어 있던 '일반' 라벨과 다르다는 사실은 아무도 모름 (writer.py 는 MSIP 속성을 보존만 함)
적용 후  같은 파일 → S 판정 + existing_labels: [{source: msip, name: "일반", grade: O, relation: lower}]
         → review_reason = label_mismatch, '기존 라벨: 일반(O) → 판정 S, 검토 필요' 로 검토 목록에 올라감
```

**쉬운 말로**: 파일에 이미 붙어 있는 보안 라벨을 읽어 새 판정과 견주고, 다르면 사람이 한 번 보게 한다. 낡은 라벨(과소 라벨)을 찾고, 반대로 사람이 높게 붙인 라벨보다 판정이 낮으면 모델이 놓친 것일 수 있으니 먼저 보게 한다.

## 2. User Scenarios & Testing

### User Story 1 - 기존 MS 보안 라벨을 읽어 결과에 보이기 (Priority: P1) 🎯 MVP

보안 담당자가 Purview 라벨이 붙은 Office 문서를 분류하면, 결과에 그 라벨(이름 · 라벨 ID · 붙인 방식 · 붙인 날짜)과 설정에 따라 바꾼 등급(C/S/O)이 함께 나온다.

**Why this priority**: 읽지 못하면 비교도 검토도 할 수 없다. 읽기만으로도 "이 문서에 무슨 라벨이 붙어 있었는지"를 판정 근거 옆에서 볼 수 있어 단독 가치가 있다.

**Independent Test**: MSIP 속성을 넣은 시험용 docx · xlsx · pptx 를 `/classify` 에 보내 `result.existing_labels` 를 확인한다. 기능을 끄면 응답에 칸 자체가 없어야 한다.

**Acceptance Scenarios**:

1. **Given** `MSIP_Label_<라벨ID>_Enabled=true`, `_Name=일반`, `_Method=Standard`, `_SetDate=…` 가 들어 있는 계약서.docx 와 매핑 `일반 → O`, **When** `/classify` 로 분류하면, **Then** `existing_labels` 에 `{source: "msip", label_id, name: "일반", method: "Standard", set_at, grade: "O"}` 한 건이 나온다.
2. **Given** 매핑에 없는 라벨 이름 `프로젝트-알파`, **When** 분류하면, **Then** 그 라벨은 `grade: null`, `relation: "unmapped"` 로 나오고 판정 · 검토에는 영향이 없다.
3. **Given** `Enabled=false` 인 MSIP 라벨(지워진 라벨 흔적), **When** 분류하면, **Then** 그 라벨은 목록에서 빠진다.
4. **Given** 라벨이 없는 docx 나 hwp · txt, **When** 분류하면, **Then** `existing_labels` 는 빈 목록이며 지금과 같은 판정이 나온다.
5. **Given** 설정 `EXISTING_LABEL.ENABLED: false`, **When** 분류하면, **Then** 응답에 `existing_labels` 칸 자체가 없다(지금 응답과 같은 칸 구성).

---

### User Story 2 - 기존 라벨과 판정이 다르면 검토로 보내기 (Priority: P1) 🎯 MVP

기존 라벨의 등급과 최종 등급이 다르면 검토 목록에 `label_mismatch` 사유로 올라가, 담당자가 웹 화면(MD-037) 검토 탭에서 "기존 라벨: 일반(O) → 판정 S" 문구를 보고 확정한다.

**Why this priority**: 라벨을 읽는 이유는 불일치를 사람이 보게 하는 것이다. US1 과 함께 MVP.

**Independent Test**: US1 시험 파일 중 매핑 등급 ≠ 판정 등급인 파일을 분류해 `review_status=needs_review`, `review_reason=label_mismatch` 와 `provisional_grade` 를 확인한다.

**Acceptance Scenarios**:

1. **Given** 기존 라벨 `일반(O)`, 판정 `S`(확률 0.93, 다른 사유 없음), **When** 분류하면, **Then** `review_reason = label_mismatch`, `existing_labels[0].relation = "lower"`, 판정 등급 · 확률 · `final_grade` 는 S 그대로다.
2. **Given** 기존 라벨 `대외비(C)`, 판정 `O`, **When** 분류하면, **Then** `relation = "higher"`, `provisional_grade = C`(기존 라벨과 최종 등급 중 높은 쪽), `review_reason = label_mismatch` 다. 최종 등급은 자동으로 올리지 않는다.
3. **Given** 기존 라벨 등급 = 판정 등급, **When** 분류하면, **Then** `relation = "same"` 이고 검토 사유는 지금 규칙 그대로다.
4. **Given** 판정이 `underclass_risk_c` 같은 더 위험한 사유에도 걸림, **When** 분류하면, **Then** 사유는 위험 순서(REVIEW_REASONS_BY_RISK)에서 앞선 쪽 하나로 정해지고, `existing_labels` 는 그대로 응답에 남는다.
5. **Given** 같은 문서를 사람이 이미 확정함(`manual_override_kept`), **When** 다시 분류하면, **Then** 사람 확정이 우선하고 라벨 불일치로 검토에 다시 올리지 않는다.
6. **Given** `TRIAGE.REVIEW_LABEL_MISMATCH: false`, **When** 분류하면, **Then** `existing_labels` 는 응답에 보이지만 검토 사유로는 쓰지 않는다.

---

### User Story 3 - 이전 Moai 라벨 읽기와 서명 확인 (Priority: P2)

moai_decide 가 예전에 만든 사본(MD-002, `Moai*` 속성)이나 보조 꼬리표(ADS · 사이드카)를 다시 분류할 때, 이전 등급과 서명이 맞는지 함께 보여 준다. 정책 판이 바뀌어 등급이 달라졌으면 검토로 보낸다.

**Why this priority**: 이노테나 고객의 기존 투자(이전 판정)와 새 판정의 차이를 잡는 기능이지만, 외부 라벨(MSIP)보다 사례가 적다.

**Independent Test**: `write_copy` 로 만든 S 등급 사본과 서명을 고친 사본을 분류해 `source: "moai"`, `signature: valid|invalid` 를 확인한다.

**Acceptance Scenarios**:

1. **Given** MD-002 로 만든 `보고서.S.xxxx.docx`(서명 유효), **When** 분류하면, **Then** `existing_labels` 에 `{source: "moai", grade: "S", policy_version, decided_at, signature: "valid"}` 가 나온다.
2. **Given** `MoaiGrade` 를 O 로 손으로 고쳐 서명이 깨진 사본, **When** 분류하면, **Then** `signature: "invalid"` 이며 그 라벨은 등급 비교에 쓰지 않고 `relation: "untrusted"` 로 보인다.
3. **Given** 이전 Moai 등급 S(정책 판 v3), 새 판정 C(정책 판 v4), **When** 분류하면, **Then** `relation = "lower"`, `label_mismatch` 로 검토에 오르고 두 정책 판이 함께 보인다.
4. **Given** 사이드카 `보고서.hwp.moai-label.json` 만 있는 hwp, **When** 분류하면, **Then** `source: "moai_tag"` 로 읽힌다(설정 `READ_MOAI_TAG: true` 일 때).

---

### User Story 4 - 불일치 목록만 모아 보기 (Priority: P3)

담당자가 검토 목록에서 `label_mismatch` 사유와 방향(higher/lower)으로 걸러 "사람이 높게 붙였는데 판정이 낮은 문서"부터 본다.

**Why this priority**: 결과 조회(GET /results)와 웹 검토 탭에 이미 사유 필터가 있어 문구 · 필터 값만 더하면 된다. 없어도 US1 · US2 는 쓸 수 있다.

**Independent Test**: 불일치 파일 3건(higher 1, lower 2)을 분류한 뒤 GET /results?review_reason=label_mismatch 와 웹 검토 탭 문구를 확인한다.

**Acceptance Scenarios**:

1. **Given** 위 3건, **When** 검토 목록을 열면, **Then** `higher` 건이 `lower` 건보다 위에 나오고 "기존 라벨 대외비(C)보다 판정이 낮음" 문구가 보인다.

### Edge Cases

- **암호화 · DRM 걸린 Office**(zip 이 아님): 속성을 읽지 않고 `existing_labels = []`, `existing_labels_note = "protected"` 로 둔다. 판정 흐름(지금 동작)은 바꾸지 않는다.
- **custom.xml 이 깨졌거나 아주 큼**(상한 초과): 읽기를 건너뛰고 경고만 남긴다. 분류는 계속한다.
- **MSIP 라벨이 여러 개**(테넌트가 다른 라벨, 하위 라벨): 모두 목록에 넣고, 비교에는 매핑된 것 중 **가장 높은 등급** 하나를 쓴다.
- **라벨 ID 는 같은데 이름이 바뀜**: 매핑은 라벨 ID 를 이름보다 먼저 본다.
- **URL 로 받은 파일**: 1단계는 로컬 경로 입력만 읽는다(내려받은 임시 파일은 판정 뒤 지워지고 MD-002 본문 해시도 로컬만 저장하는 지금 규칙과 맞춤). URL 은 `existing_labels_note = "url_input"`.
- **압축 · 메일 안 항목**(MD-011): 1단계는 겉 파일만. 하위 항목 라벨은 2단계.
- **라벨 속성 값에 사람 이름 · 메일이 들어간 경우**(`_ActionId`, 일부 테넌트의 사용자 정의 값): 응답 · 저장에는 정해진 칸(라벨 ID · 이름 · 방식 · 날짜)만 넣고 그 밖의 값은 버린다.
- **사람이 이미 확정한 문서**: 사람 확정이 우선(US2-5).

## 3. Requirements

### Functional Requirements

- **FR-001**: 시스템은 분류할 로컬 Office 파일(.docx · .xlsx · .pptx)의 사용자 정의 속성(docProps/custom.xml)을 원본을 바꾸지 않고 읽어야 한다.
- **FR-002**: 시스템은 `MSIP_Label_<라벨ID>_*` 속성을 라벨 ID 별로 묶어 `Enabled` 가 참인 라벨만 `{source: msip, label_id, name, method, set_at}` 로 정리해야 한다.
- **FR-003**: 시스템은 설정의 매핑(라벨 ID 우선, 다음 라벨 이름)으로 각 라벨의 등급(C/S/O)을 정해야 하며, 매핑이 없으면 등급을 null 로 두고 `relation = "unmapped"` 로 표시해야 한다.
- **FR-004**: 시스템은 `relation` 을 최종 등급과 견줘 `higher`(기존 라벨이 더 높음) · `lower` · `same` · `unmapped` · `untrusted` 중 하나로 정해야 한다.
- **FR-005**: 시스템은 매핑된 라벨 중 가장 높은 등급이 최종 등급과 다르면 검토 사유 `label_mismatch` 를 줄 수 있어야 하며, 판정 등급 · 확률 · `final_grade` · 로짓 확률(probs)은 바꾸지 않아야 한다.
- **FR-006**: 기존 라벨 등급이 최종 등급보다 높으면 `provisional_grade` 는 둘 중 높은 등급이어야 한다.
- **FR-007**: `label_mismatch` 는 위험 순서에서 표시 근거 사유(marking_not_supported) 바로 뒤, 확률 기반 약한 사유(low_confidence 등)보다 앞에 놓여야 한다.
- **FR-008**: 사람 확정 유지(manual_override_kept)가 있으면 라벨 불일치로 검토 상태를 바꾸지 않아야 한다.
- **FR-009**: 시스템은 `Moai*` 속성(MD-002 사본)과 보조 꼬리표를 읽어 서명을 확인하고, 서명이 틀리면 등급 비교에 쓰지 않아야 한다(US3).
- **FR-010**: 기능이 꺼져 있으면 응답에 `existing_labels` 칸이 없어야 하고, 켜져 있으면 결과 저장(result_store)과 비동기 콜백 결과에도 같은 값이 들어가야 한다.
- **FR-011**: 응답 · 저장에는 정해진 칸만 넣고 라벨 속성의 그 밖의 값(사용자 ID 등)은 넣지 않아야 한다.
- **FR-012**: 읽기 실패(깨진 zip · 큰 custom.xml · 암호화)는 분류를 막지 않아야 하며 이유를 `existing_labels_note` 로 남겨야 한다.
- **FR-013**: 웹 검토 탭(MD-037)은 `label_mismatch` 를 "기존 라벨 <이름>(<등급>) ↔ 판정 <등급>" 문구로 보여야 한다.

### Key Entities

- **ExistingLabel**: `source`(msip · moai · moai_tag) · `label_id` · `name` · `method` · `set_at` · `grade`(C/S/O 또는 null) · `relation` · `signature`(moai 만: valid · invalid · unknown_key) · `policy_version`(moai 만).
- **LabelMap(설정)**: 라벨 ID → 등급, 라벨 이름 → 등급. 고객이 채운다.

## 4. Success Criteria

- **SC-001**: MSIP 속성을 넣은 시험 파일 30건(docx · xlsx · pptx 각 10, 매핑 있음 · 없음 · Enabled=false 섞음)에서 라벨 ID · 이름 · 등급을 **30/30** 맞게 읽는다.
- **SC-002**: 불일치 시험 20건(higher 10, lower 10)이 모두 `label_mismatch`(또는 더 위험한 앞 사유)로 검토에 오르고, 일치 10건은 라벨 때문에 검토로 가지 않는다(오탐 0).
- **SC-003**: 기능을 끄면 기존 회귀 시험(tests/test_label.py · test_triage 계열 · e2e_test.py)의 응답이 지금과 같다(칸 · 트리아지 지문 변화 없음).
- **SC-004**: 라벨 읽기에 더해지는 시간이 파일당 **중앙 20ms 이하**(로컬 10MB 이하 Office).
- **SC-005**: 서명을 고친 Moai 사본 10건이 모두 `signature: invalid` 로 표시되고 등급 비교에 쓰이지 않는다.

## 5. Assumptions

- 고객 Purview 라벨은 파일 속성에 `MSIP_Label_<GUID>_*` 형식으로 남는다(MIP SDK 가 쓰는 기본 형식). 2023년 이후 Office 는 라벨을 docMetadata/LabelInfo.xml 에도 쓰는데, 1단계는 custom.xml 을 읽고 LabelInfo.xml 은 있으면 함께 읽는다.
- 라벨 이름 ↔ 등급 매핑은 고객이 정하고, 이노테나가 공공 기본 예시(대외비 → C 등)를 설정 예로만 둔다.
- 판정 등급을 기존 라벨로 자동으로 올리거나 내리지 않는다(MD-016 · MD-023 과 같은 '검토 신호만' 원칙).
- 원본 파일은 읽기만 한다(MD-002 원칙).

[NEEDS CLARIFICATION: 첫 고객사의 Purview 라벨 목록(라벨 ID · 이름)과 각 라벨을 C/S/O 중 무엇으로 볼지 — 매핑 기본 예시를 무엇으로 둘지]
[NEEDS CLARIFICATION: 기존 라벨이 판정보다 높을 때(relation=higher) 잠정 등급만 올리는 지금 설계로 충분한지, 기관 규정상 최종 등급까지 기존 라벨로 올려야 하는지]
[NEEDS CLARIFICATION: 이노테나 DRM 제품이 남기는 등급 헤더를 2단계에 넣을지 — 형식 문서를 받을 수 있는지]
