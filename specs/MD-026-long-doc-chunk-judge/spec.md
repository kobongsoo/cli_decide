# Feature Specification: 긴 문서 구간 분할 판정 + 최고 등급 집계

- **Feature ID**: MD-026 · **폴더**: `specs/MD-026-long-doc-chunk-judge/`
- **작성일**: 2026-12-22 · **상태**: 구현됨 · 기본 꺼짐 (측정 끝 : SC-001 · 002 · 003 · 005 통과, **SC-004 미달** p95 75.6초. 기본값 150자 · 문턱 0.9998 · 상한 320개. **실제 공개 문서 오탐이 높아(SC-006 미달, 추가 학습 뒤에도 긴 문서 4/25, 12-23 짧은 글 재학습 뒤 2/25) 켜지 않음** — doc/긴문서구간판정_평가보고서_20261222.md)
- **기준 커밋**: cli_decide `cf12b7a` (맥북 로컬, 2026-12-22 확인)
- **백로그 ID**: MD-026
- **입력(백로그 원문 요약)**: 지금 문서 경로는 `LIMITS.MAX_DOC_CHARS`(1,500자) 앞부분만 LLM 에 넣어 뒤쪽 부록 · 첨부 표의 C/S 내용을 놓칠 수 있다. 추출 블록 경계로 문서를 구간으로 나눠 구간마다 logits 판정하고, 가장 높은 등급 구간을 최종 등급 · 근거로 쓴다. 결정 구간 위치와 구간별 확률을 결과에 남긴다. 근거: Palo Alto Enterprise DLP 학습형 분류기는 문서 첫 2,500자만 검사(공식 문서), 국정원 참조가이드 초안 '실제 내용 확인 · 상향 원칙', moai_decide 음성 · 동영상은 이미 구간 판정 보유. 기대 효과: 뒤쪽에 숨은 C/S 누락 방지, '문서 전체를 본다' 차별점, 근거 위치(페이지 · 블록) 제시. 구현 방안: `src/classifier/text_chunk_judge.py`, `settings.yaml DOC_CHUNK`(ENABLED · CHUNK_CHARS · MAX_CHUNKS · EARLY_STOP_ON_C), 응답 `detail.doc_chunks`, MD-006 지문 포함. 선행: 긴 문서 평가셋, LLM 처리량 측정.
- **검토 반영(2026-12-22)**: 개발 권장, 5~7MD.
  - 앞부분만 보는 곳이 두 군데다: `src/server/app.py` `_extract_document_text` 의 `max_chars = LIMITS.MAX_DOC_CHARS`(텍스트 파일 앞 1,500자 자르기)와 `src/extractor/text_extractor.py` `extract_text(max_chars, max_pages)`(파싱 문서). `LIMITS.MAX_PAGES: 20` 도 있어 21쪽부터는 아예 읽지 않는다.
  - 음성은 같은 문제를 이미 풀었다: `src/classifier/audio_classifier.py` `classify_audio` 가 구간마다 `llm_classifier.classify_with_rationale` → `pick_deciding_chunk`(등급 높은 쪽, 같으면 확률 높은 쪽) → `combine_noisy_or` 로 확률 합치기, 응답 `audio.deciding_chunk · chunks`. → **문서도 같은 함수 · 같은 응답 모양을 재사용**한다.
  - **희석 문제가 1,500자 안에서도 있다**: 동영상대사희석_평가보고서_20261218 배경 — "8082 LLM 판정기는 민감 문장 하나만 넣으면 S 0.9998 이었지만, 공개 안내 두 문장을 붙이면 약 0.5, 1500자 구간 안에서는 O 0.998". 음성은 그래서 `AUDIO.CHUNK_CHARS` 를 1500 → 150 으로 줄였다(실서버 e2e 끝부분 민감 발언 10건: 1500자 2/10 · 400자 2/10 · 250자 4/10 · 150자 10/10, 대신 LLM 호출 약 10배 — settings.yaml 주석). → 문서 구간 크기는 **평가셋으로 정한다**(Phase 0). 기본값을 미리 1,500 으로 못 박지 않는다.
  - 비용: 구간 수 × 판정 1회. 1단계는 `MAX_CHUNKS` 상한 + C 가 나오면 멈춤(EARLY_STOP_ON_C)으로 막고, MD-020 경량 판정기 · 키워드 사전 필터는 2단계.
  - 1단계 범위: **텍스트가 있는 문서(직접 텍스트 · 파싱 문서)** 만. 압축 · 메일 컨테이너의 하위 문서는 같은 문서 경로를 타므로 자동으로 적용되지만, CAD · 이미지 · 동영상 경로는 건드리지 않는다.

> 이 문서의 응답 예시 값은 설명용이며 실측이 아니다.

## User Scenarios & Testing

### User Story 1 — 긴 문서를 구간으로 나눠 판정, 가장 높은 구간으로 등급 (Priority: P1)
운영자가 `DOC_CHUNK.ENABLED=true` 로 켜면, 판정 상한보다 긴 문서는 블록 경계로 구간을 나눠 구간마다 판정하고, 가장 높은 등급 구간이 최종 등급이 된다. 응답에 결정 구간(쪽 · 글자 위치) · 구간별 확률이 남는다.

**Why this priority**: 뒤쪽 부록 · 첨부 표의 C/S 를 놓치는 과소분류를 막는 핵심 가치다.

**Independent Test**: 가짜 LLM 서버(`tests/fake_llm_server.py`, 글에 "단가표" 가 있으면 S) + 앞 3,000자 평범 · 뒤에 "협력업체 단가표" 가 있는 txt → 켬: `code S`, `document.deciding_chunk.start` 가 단가표 위치를 포함 · 끔: 지금과 같은 결과(O, truncated=true).

**Acceptance Scenarios**:
1. **Given** 30쪽 사업계획서, 본문은 공개 수준이고 부록 표에 협력업체 단가 · 계약금액, **When** 켜고 분류, **Then** `label: secure`, `document.chunk_count: N`, `document.deciding_chunk: {index, page_from, page_to, start, end, code: "S"}`, `truncated: false`.
2. **Given** 1,200자 짧은 공문 가운데 협력업체 단가표가 섞임, **When** 켜고 분류, **Then** 글 전체와 구간들을 함께 판정해 `code: S`, `document.baseline_judged: true`. 글 전체 판정보다 낮은 등급은 나오지 않는다(SC-002).
3. **Given** 구간 3에서 C, **When** `EARLY_STOP_ON_C=true`, **Then** 구간 4 이후는 판정하지 않고 `document.stopped_early: true`, 최종 C.
4. **Given** 구간 수가 `MAX_CHUNKS` 를 넘음, **When** 분류, **Then** 앞에서 `MAX_CHUNKS` 개만 판정하고 `document.truncated_chunks: true` · 검토 사유 `doc_chunks_truncated`(트리아지가 켜져 있으면).
5. **Given** 기능 끔(기본값), **When** 분류, **Then** 응답 · 저장 결과가 지금과 바이트 단위로 같은 칸 구성(새 칸 없음).

### User Story 2 — 구간 크기 · 상한을 평가셋으로 정하기 (Priority: P2)
개발자가 긴 문서 평가셋(뒤쪽 · 중간 · 앞쪽에 C/S 문장을 심은 합성 문서 + 공개 문서)으로 구간 크기(예: 1500 · 600 · 300)별 적중 · 오탐 · 시간을 재서 기본값을 정한다.

**Why this priority**: 4B 판정기는 희석에 약해(보고서 근거) 구간 크기가 결과를 좌우한다. 기능(P1)이 있어야 잴 수 있다.

**Independent Test**: 평가 스크립트가 구간 크기 목록을 받아 표(적중 · 공개 문서 오탐 · 문서당 판정 수 · 시간)를 만든다.

**Acceptance Scenarios**:
1. **Given** 평가셋 40건(심은 위치 앞 · 중간 · 뒤 × C/S, 공개 문서 10), **When** 크기 3가지로 측정, **Then** 보고서에 크기별 표와 추천 기본값 · 근거.

### User Story 3 — 구간 근거 발췌와 쪽 번호 (Priority: P3)
결정 구간의 쪽 번호 범위와 (설정이 허락하면) 짧은 발췌를 응답 · 검토 화면용으로 준다.

**Why this priority**: 검토 담당이 '왜 S 인가'를 바로 확인하게 하지만, 등급 자체에는 영향이 없다.

**Acceptance Scenarios**:
1. **Given** `DOC_CHUNK.INCLUDE_EXCERPT=false`(기본), **When** 분류, **Then** 발췌 글은 응답 · DB 어디에도 없고 쪽 · 위치만 있다.
2. **Given** `INCLUDE_EXCERPT=true`, **When** 분류, **Then** 결정 구간 앞 200자 발췌가 `document.deciding_chunk.excerpt` 에 있다(DB 에는 저장하지 않음 — 음성과 같은 규칙).

### Edge Cases
- legacy 형식(hwp · ppt · xls 등 블록 없는 평문) → 블록 경계 대신 문단(빈 줄) · 문장 끝으로 나눈다.
- 한 블록이 구간 크기보다 김(큰 표) → 문장 · 줄 단위로 더 쪼갠다(음성 `_split_long_segment` 와 같은 방식).
- 구간 사이 겹침(기본 1블록 또는 100자) → 문장이 끊겨 맥락을 잃지 않게.
- 머리글 · 바닥글 반복 → 지금 `_EXCLUDE_BLOCK_TYPES` 규칙 그대로(새 규칙 없음).
- OCR 문서 → OCR 블록도 같은 방식으로 구간화.
- 구간 판정 중 LLM 오류 → 지금 문서 판정과 같은 오류 코드로 전체 실패(부분 결과로 등급을 내지 않음).
- `MAX_PAGES` → 기능이 켜지면 `DOC_CHUNK.MAX_PAGES`(기본 200)로 따로 정한다. 기존 `LIMITS.MAX_PAGES` 는 끔일 때만 쓴다.

## Requirements

### Functional Requirements
- **FR-001**: `settings.yaml` 새 절 `DOC_CHUNK`(ENABLED=false · CHUNK_CHARS · OVERLAP · MAX_CHUNKS · MAX_PAGES · EARLY_STOP_ON_C · COMBINE_MIN_P · INCLUDE_EXCERPT).
- **FR-002**: 켜져 있고 추출 글이 `CHUNK_CHARS` 보다 길면, 블록(없으면 문단 · 문장) 경계로 구간을 나눈다. 글이 `LIMITS.MAX_DOC_CHARS`(1,500자) 이하면 나누며, 길이와 상관없이 **끔과 같은 기준 판정(앞 1,500자) 1회를 함께** 해서 등급이 낮아지지 않게 한다. 구간은 1 − P(O) ≥ `RAISE_MIN_P` 일 때만 등급 · 확률에 쓴다. `SPLIT_SHORT_DOCS=false` 면 짧은 문서는 나누지 않는다.
- **FR-003**: 구간마다 기존 문서 판정과 **같은 함수**(`LlmClassifier.classify_with_rationale`)로 판정한다. 프롬프트 · logit_bias · 정책은 그대로.
- **FR-004**: 결정 구간 = 등급이 가장 높은 구간, 같으면 그 등급 확률이 높은 구간(음성 `pick_deciding_chunk` 와 같음). 최종 code = 결정 구간 code.
- **FR-005**: 확률은 구간 확률의 noisy-OR(`combine_noisy_or`, `COMBINE_MIN_P`) — 구간 1개면 그 구간 확률 그대로.
- **FR-006**: 응답 `document`(새 칸): `{chunk_count, chunk_chars, deciding_chunk{index, start, end, page_from, page_to, code, label, confidence}, chunks[{index, start, end, page_from, page_to, code, probs}], stopped_early, truncated_chunks}`. 구간 글은 저장하지 않는다.
- **FR-007**: 키워드 · 근거(rationale)는 결정 구간 것을 앞에 둔다(음성과 같음).
- **FR-008**: 트리아지(MD-003)는 합친 확률로 지금 규칙 그대로 돌고, 구간 상한에 걸리면 `doc_chunks_truncated` 사유를 더한다.
- **FR-009**: `DOC_CHUNK` 설정 지문을 정책 지문(MD-006 `policy_version`)에 넣는다 → 켜고 끈 결과를 재분류 대상으로 고를 수 있다.
- **FR-010**: 기능이 꺼져 있으면 지금 동작 · 응답 칸과 같다.

### Key Entities
- **문서 구간**: index · 글자 시작/끝 · 쪽 범위 · 판정(code · probs · confidence).
- **구간 판정 요약(document)**: 구간 수 · 결정 구간 · 구간 목록 · 조기 종료 · 상한 여부.

## Success Criteria
- **SC-001**: 긴 문서 평가셋에서 **뒤쪽(1,500자 이후)에 C/S 를 심은 문서의 적중**이 기능 끔 대비 오른다. 목표: 뒤쪽 심은 문서 20건 중 16건 이상(80%) 적중 (기능 끔은 거의 0 예상 — 측정으로 확인).
- **SC-002** (2026-12-22 바꿈): 1,500자 이하 문서에서 ① 심은 민감 문단 20건 중 16건 이상 적중, ② 끔보다 등급이 낮아지는 문서 0건, ③ 공개 문서 30건 오탐 1건 이하. (예전 기준 '켬 · 끔이 같다'는 `SPLIT_SHORT_DOCS=false` 일 때만)
- **SC-003**: 공개 문서 10건(긴 문서)의 오탐(S·C 로 판정) 증가가 1건 이하.
- **SC-006** (2026-12-22 추가): 실제 공개 문서 오탐 5% 이하(잠정). 짧은 4/141 통과, **긴 4/25 미달** (결재란 · 빈 서식을 뺀 뒤). 맞추기 전에는 켜지 않는다.
- **SC-004**: 30쪽 문서 한 건 판정 시간 p95 를 보고서에 적고, `MAX_CHUNKS` 기본값에서 60초 이하(잠정, 8082 기준).
- **SC-005**: 응답 · DB 에 구간 글이 남지 않는다(INCLUDE_EXCERPT=false).

## Assumptions
- 평가셋은 합성 문서(가짜 정보)로 만든다. 실제 고객 문서는 쓰지 않는다.
- 판정 모델은 지금 8082(4B LoRA). vLLM 백엔드(MD-019)에서도 같은 `classify_with_rationale` 를 쓰므로 그대로 동작한다고 본다(실측은 MD-019 GPU 단계).
- 비동기 API(MD-001)에서는 시간이 길어져도 문제없고, 동기 `/classify` 는 기존 타임아웃 규칙을 따른다.

## Clarifications (2026-12-22, 스펙 추천안대로 정함 — 사용자가 바꾸면 고친다)
1. 기본 **꺼짐(ENABLED=false)** 으로 낸다. US2 측정 뒤 사용자 확인을 받아 켠다.
2. 측정이 비슷하면 **C · S 적중을 우선**한다. 단 30쪽 문서 한 건 60초 이하.
3. **짧은 문서도 나눈다** (2026-12-22 사용자 결정). 지금 방식은 공개 글에 민감 문단이 섞인 1,500자 이하 문서 20건을 모두 O 로 봤다.

## 처음 확인 질문 (위에서 정함)
1. 기본값: 1단계를 **기본 꺼짐(ENABLED=false)** 으로 내고 평가 뒤 켤지, 처음부터 켤지? (추천: 꺼짐 → US2 측정 뒤 사용자 확인으로 켬)
2. 구간 크기: 음성처럼 작은 구간(150~300자, 호출 많음)과 큰 구간(1,500자, 희석 위험) 사이에서, 측정 결과가 비슷하면 **시간과 적중 중 무엇을 우선**할지? (추천: C·S 적중 우선, 단 30쪽 60초 이하)
