# Feature Specification: 문서 본문 등급 표시 문구 검출 + 표시·판정 불일치 검토

- **Feature ID**: MD-041 · **폴더**: `specs/MD-041-doc-marking-detect/`
- **작성일**: 2026-12-29 · **상태**: 구현 · 측정 끝 (2026-12-29). hwp · 고객 실제 표시 문구 확인 남음
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬, 2026-12-29 확인)
- **백로그 ID**: MD-041
- **선행**: MD-003(트리아지·검토 흐름) · MD-010(CAD 표시 사전·부정어 처리) · MD-039(기존 라벨 불일치 검토 — 같은 "등급 불변, 검토만" 원칙)
- **입력(백로그 원문 요약)**: 지금 표시(마킹) 사전은 CAD에만 있고, 문서 머리말·꼬리말·첫 쪽에 찍힌 '대외비', '비공개(5호)', 'Ⅲ급 비밀' 같은 표시는 읽지 않는다. 문서 본문 표시를 검출해 결과에 남기고, 표시 등급과 내용 판정 등급이 다르면 등급은 바꾸지 않고 검토로 보낸다. 근거: Microsoft Purview PSPF 가이드(머리말·문단·옛 표기 정규식 탐지로 라벨 권고·이관), Corepin 표기 하한(12-24 보고서). 하 · 상 · 3MD.
- **검토 반영(2026-12-29)**: 개발 권장, 3MD.
  - 머리말·꼬리말·첫·끝 블록만 훑는다. 부정어 처리는 `src/cad/cad_markings.py` 로직을 재사용한다.
  - 등급은 바꾸지 않고 검토 사유 `marking_mismatch_over` · `marking_mismatch_under` 만 붙인다(경계 규칙 "표시가 아닌 내용" 유지).
  - 확인한 사실: 표시 사전은 `config/cso_policy.yaml` 의 `CAD_MARKING_KEYWORDS` · `CAD_MARKING_NEGATIONS` · `CAD_MARKING_NEGATION_WINDOW` 와 `src/cad/cad_markings.py` 에만 있다. `src/server/triage.py` 의 `marking_not_supported`(310행)는 `app.py` `_marking_review_grade()` 가 CAD 결과(`processing.cad.markings`)에서 꺼낸 등급만 받는다. `src/extractor/text_extractor.py` 는 파서 블록 중 `header` · `footer` · `page_number` 를 **판정 글에서 뺀다** → 지금은 머리말 표시가 판정에도 보이지 않는다. `legacy` 형식(hwp 등)은 블록이 없어 머리말 구분이 안 된다.

## User Scenarios & Testing

### User Story 1 - 문서 표시 문구를 읽어 결과에 보이기 (Priority: P1) 🎯 MVP

보안 담당자는 문서를 분류할 때, 문서에 이미 찍혀 있는 등급 표시(대외비·비밀·비공개(n호)·취급주의 등)가 무엇이고 어디(머리말·꼬리말·첫 쪽·끝 쪽)에 있었는지를 결과에서 본다.

**Why this priority**: 표시를 읽어야 불일치 검토(US2)를 할 수 있다. 결과에 보이는 것만으로도 수기 표시 자산을 근거로 쓸 수 있다.

**Independent Test**: 머리말에 '대외비'가 있는 docx 하나를 `/classify` 로 보내 `result.processing.text_markings` 에 `{word: 대외비, grade: C, where: header}` 가 있는지 본다. 기능을 끄면 칸이 없다.

**Acceptance Scenarios**:
1. **Given** 머리말에 '대외비'가 찍힌 '2026 하반기 인사계획.docx', **When** 분류하면, **Then** `text_markings` 에 대외비(C, 머리말)가 들어가고 판정 등급은 내용대로 나온다.
2. **Given** 첫 쪽에 '비공개(5호)' 표기가 있는 pdf, **When** 분류하면, **Then** 표시 등급 S와 호수 5가 함께 기록된다.
3. **Given** 머리말에 '대외비 아님' 또는 '대외비 해제', **When** 분류하면, **Then** 긍정 표시로 세지 않고 `negated` 목록에만 남는다.
4. **Given** 본문 한가운데 "대외비 문서 관리 지침에 따라…" 같은 설명 문장만 있는 문서, **When** 분류하면, **Then** 훑는 범위(머리말·꼬리말·첫·끝 블록) 밖이라 표시로 잡지 않는다.

---

### User Story 2 - 표시와 판정이 다르면 검토 목록으로 (Priority: P1) 🎯 MVP

보안 담당자는 "표시는 대외비인데 내용은 O"(과대 표시) 문서와 "표시는 없거나 낮은데 내용이 C"(과소 표시) 문서를 근거와 함께 검토 목록에서 받는다.

**Why this priority**: 이 기능의 핵심 효과. 등급은 바꾸지 않으므로 위험이 작다.

**Independent Test**: 표시 C · 내용 O 문서와 표시 O(또는 없음) · 내용 C 문서를 분류해 각각 `review_reason` 이 `marking_mismatch_over` · `marking_mismatch_under` 인지 본다.

**Acceptance Scenarios**:
1. **Given** 머리말 '대외비'(C) · 내용 판정 O, **When** 저장 직전 트리아지, **Then** 등급 O 그대로, `review_status=needs_review`, `review_reason=marking_mismatch_over`, 잠정 등급은 C.
2. **Given** 표시 '공개'(O로 정한 경우) 또는 표시 S · 내용 판정 C, **When** 트리아지, **Then** 등급 C 그대로, `review_reason=marking_mismatch_under`.
3. **Given** 표시 등급 = 판정 등급, **When** 트리아지, **Then** 이 사유로 검토에 보내지 않는다.
4. **Given** `TRIAGE.REVIEW_MARKING_MISMATCH: false`, **When** 불일치 문서, **Then** 결과에 표시만 보이고 검토로 보내지 않는다.

---

### User Story 3 - 기관마다 표시 사전 바꾸기 (Priority: P2)

운영자는 `cso_policy.yaml` 에서 문서 표시 낱말·등급·검토 여부와 옛 표기(예: '취급주의', 'FOUO')를 기관에 맞게 고친다.

**Why this priority**: 기관마다 표기가 달라 사전을 코드에 고정하면 쓸 수 없다. 기본 사전만으로 MVP는 돈다.

**Independent Test**: `DOC_MARKING_KEYWORDS` 에 `{word: 사내한정, grade: S}` 를 더하고 서버를 다시 켠 뒤, 그 낱말이 있는 문서에서 S 표시가 잡히는지 본다. 빈 목록 `[]` 이면 표시 검출이 꺼진다.

**Acceptance Scenarios**:
1. **Given** 새 낱말 추가, **When** 재시작 후 분류, **Then** 새 낱말이 잡히고 cso_policy 지문이 바뀐다(MD-006 재분류 대상).
2. **Given** `review: false` 낱말, **When** 불일치여도, **Then** 결과에만 보이고 검토로 보내지 않는다.

---

### User Story 4 - 불일치 모아 보기 (Priority: P3)

보안 담당자는 기간·저장소별 표시 불일치 건수를 대기 목록 필터로 본다.

**Why this priority**: 기존 결과 목록 필터(`GET /results` 의 `review_reason`)와 `/triage/stats` 로 대부분 된다. 별도 화면은 나중.

**Independent Test**: `GET /results?review_status=needs_review&review_reason=marking_mismatch_over` 로 해당 문서만 나오고, `/triage/stats` 에 두 사유 건수가 따로 보이는지 본다.

### Edge Cases
- 머리말이 모든 쪽에 반복되는 문서 → 같은 낱말은 한 번만 센다(블록 위치는 첫 번째).
- hwp(legacy, 블록 없음) → 글 앞 `HEAD_CHARS` · 뒤 `TAIL_CHARS` 글자만 훑고 `where=head|tail` 로 적는다.
- 스캔 PDF(OCR 블록) → 같은 규칙. OCR 오타로 못 잡는 것은 허용(결과에 없을 뿐, 등급 영향 없음).
- 서로 다른 표시가 여러 개('대외비' + '공개') → 가장 높은 표시 등급으로 비교, 목록에는 모두 남김.
- '비밀번호', '비밀유지계약' 같은 합성어 → 단어 경계 규칙(`keyword_pattern`)과 예외 낱말로 거름.
- CAD 문서 → 이 기능을 적용하지 않음(MD-010 그대로).
- 압축·메일 하위 항목(MD-011) → 하위 문서마다 적용, 겉 파일 트리아지는 하위 사유를 따름(기존 규칙).
- 텍스트 직접 입력(`text_content`)·짧은 글 API(MD-014) → 1단계는 적용하지 않음.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 문서 파싱 블록 중 `header` · `footer` 블록과 첫 `FIRST_BLOCKS` 개 · 끝 `LAST_BLOCKS` 개 본문 블록에서 등급 표시 낱말을 찾아야 한다.
- **FR-002**: 블록이 없는 형식(legacy)은 글 앞·뒤 정한 글자 수에서 찾아야 한다.
- **FR-003**: 표시 낱말·등급·검토 여부·부정어·창 크기는 `cso_policy.yaml` 의 `DOC_MARKING_KEYWORDS` · `DOC_MARKING_NEGATIONS` · `DOC_MARKING_NEGATION_WINDOW` 에서 읽어야 하며, 키가 없으면 내장 기본 사전을, 빈 목록이면 기능을 꺼야 한다.
- **FR-004**: 부정어 처리·긴 낱말 우선·단어 경계 규칙은 CAD 표시와 같아야 한다(같은 코드 재사용).
- **FR-005**: '비공개(n호)' 형식은 호수 n(1~8)을 함께 기록해야 한다.
- **FR-006**: 결과의 `processing.text_markings` 에 `{marking_grade, review_grade, found:[{word, grade, item_no, where, block_index}], negated:[…]}` 를 넣어야 한다. 표시가 없으면 칸을 비운다(null).
- **FR-007**: 표시 검출은 판정 등급·확률(logits)을 바꾸지 않아야 한다.
- **FR-008**: 트리아지는 `review_grade` > 최종 등급이면 `marking_mismatch_over`, `review_grade` < 최종 등급이면 `marking_mismatch_under` 로 검토로 보내야 한다. `over` 일 때 잠정 등급은 높은 쪽이다. 끄기 설정은 `TRIAGE.REVIEW_MARKING_MISMATCH`.
- **FR-009**: 표시가 하나도 없는 문서는 `under` 대상이 아니다(표시 없음은 불일치로 보지 않음). [NEEDS CLARIFICATION 1 참고]
- **FR-010**: 검토 사유 우선순위는 기존 규칙 사이에 고정 자리를 가져야 한다(CAD `marking_not_supported` 바로 다음).
- **FR-011**: `DOC_MARKING.ENABLED` 가 false(기본)면 결과·트리아지·triage 지문이 지금과 같아야 한다.

### Key Entities
- **TextMarking**: word, grade(C|S|O), item_no(1~8|null), where(header|footer|first|last|head|tail), block_index
- **TextMarkings**: marking_grade(긍정 표시 최고 등급), review_grade(review=true 표시 최고 등급), found[], negated[]

## Success Criteria
- **SC-001**: 합성 평가셋(표시 있는 문서 40건, docx·hwpx·pdf·hwp 섞음)에서 표시 검출 재현율 95% 이상.
- **SC-002**: 표시 없는 문서 40건(본문에 '대외비 관리 지침' 같은 설명 문장 포함)에서 오검출 2건 이하.
- **SC-003**: 불일치 20건 중 19건 이상이 맞는 사유(`over`/`under`)로 검토 목록에 오른다.
- **SC-004**: 문서당 추가 처리 시간 중앙값 20ms 이하(모델 호출 없음).
- **SC-005**: 기능을 끈 상태에서 기존 `tests/test_triage.py` · `tests/test_cad_markings.py` 전부 통과, 기존 결과와 등급 차이 0건.

## Assumptions
- 파서(Struct-DocParse)는 docx·hwpx·pdf에서 `header`·`footer` 블록 유형을 준다(`src/extractor/doc_parser.py` 주석 기준). 실제로 구분 못 하는 형식은 첫·끝 블록 규칙으로 대신한다.
- 실제 고객 문서 대신 합성 문서로 먼저 잰다.
- 표시 등급 대응(대외비→C 등)은 CAD 기본 사전과 같게 시작하고, 기관이 고친다.

## NEEDS CLARIFICATION
1. [NEEDS CLARIFICATION: 표시가 전혀 없는데 내용이 C인 문서도 `marking_mismatch_under` 로 보낼까요? 보내면 C 문서 대부분이 검토로 가 검토량이 크게 늘 수 있습니다. 기본안은 "표시가 있을 때만 비교"입니다.]
2. [NEEDS CLARIFICATION: '비공개(5호)'처럼 공개구분 호수를 C/S 중 어느 등급으로 볼까요? 기본안은 1~3호 C, 4~8호 S이며 기관 오버레이(MD-016)로 고치게 합니다.]
