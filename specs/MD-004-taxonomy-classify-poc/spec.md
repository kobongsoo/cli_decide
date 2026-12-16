# Feature Specification: 고객사 분류체계(택소노미) 자동 분류 PoC — 엠파워 문서분류체계 기준

- **Feature ID**: MD-004 · **폴더**: `specs/MD-004-taxonomy-classify-poc/`
- **작성일**: 2026-12-16 · **상태**: Draft (2차 — 입력·평가 기준 변경)
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a` · MpowerClassify `62f923a`
- **입력**: 백로그 MD-004 "고객사 분류체계 자동 분류 — 후보 축소 + logits 다지선다"(근거: LLM-SelectP(COLING 2025) 후보 40개→LLM 판정 94.3%, Box Shield 라벨 정의 프롬프트 분류, Purview 사용자 학습 분류기는 영어만, 국내 BRM·단위과제 자동분류 상용품 미확인)
- **검토 반영(1차)**: LoRA는 C/S/O 전용이라 택소노미는 **제로샷 경로**가 필요하다. 후보 축소용 임베딩(Phase 5)은 미구현(`use_embedding` 무시)이다. 판정은 세부 호수 추정기(`item_estimator.py`)와 같은 **VLM(8085) 첫 토큰 logits** 방식을 재사용한다.
- **검토 반영(2차, 2026-12-16)**: 직접 만든 예시(`sample_dept.yaml` 8노드·시험 문서 40건) 대신 **MpowerClassify 프로젝트의 자원을 쓴다.**
  1. **입력 형식** = 엠파워 `DOC_CLASSIFICATION` 테이블 내보내기 JSON(`doc_classification_export.json`: dc_id·parent_dc_id·title·status·path). 문서중앙화가 실제로 쓰는 분류 키(`dc_id`)라 MD-001 콜백·MD-002 라벨에 그대로 실린다. 이것으로 1차의 "고객 분류체계 샘플을 받을 수 있나" 질문이 풀렸다.
  2. **판정 방식** = 단층 10개 제한 대신 **위에서 아래로 단계별 판정**. 실제 분류체계(28노드·3단)와 업종 예시 8종 모두 한 부모의 자식이 7개 이하라, 단계마다 보기 A~J(10개) 안에 들어간다. 임베딩 후보 축소 없이 계층 판정이 된다.
  3. **노드 설명** = 내보내기에는 title만 있으므로 **전체 경로 + MpowerClassify 유의어 사전 + 업무분류 규칙의 제목어**로 자동 생성하고, 고객이 쓴 설명 YAML이 있으면 덮어쓴다.
  4. **평가** = MpowerClassify 업무분류 **사람 재검 정답지 500건**으로 한다. 현행 규칙 엔진 성적(같은 정답지)과 바로 비교된다.
  5. **역할** = 규칙 엔진은 정밀도는 높고(약 93%) 재현율이 낮다(무판정 약 29%). VLM 판정은 **규칙이 못 정한 문서의 2차 판정**으로도 쓸 수 있게 한다(MpowerClassify의 임베딩 전파 정확도 약 32% 자리).
  작업량은 계층 판정·설명 생성·정답지 채점이 늘어 **5~7MD → 7~9MD**.

## 데이터 위치와 취급 (고객 실데이터)

| 자원 | 위치 | 비고 |
|---|---|---|
| 실제 분류체계 | `MpowerClassify/resources/policy/doc_classification_export.json` | 고객 실데이터. **cli_decide 저장소(공개 GitHub 포함)에 복사·인용하지 않는다** |
| 정답지 | `MpowerClassify/resources/golden_dataset/업무분류-평가셋-500-20260918-사람재검-01.xlsx` | 고객 실데이터. 같은 취급 |
| 업종 예시 분류체계 8종 | `MpowerClassify/resources/policy/samples/doc_classification_export.*.json` | 가짜 데이터. 단위 시험 픽스처로 복사 가능 |
| 유의어 사전 | `MpowerClassify/resources/policy/synonyms/doc_synonyms.*.yaml` | 노드 설명 생성용 |
| 원문 문서 | (미확보) 정답지의 `ref_상대경로`가 가리키는 분류함 폴더 | 이 PC에 없음. 1차 평가는 정답지 안의 첫 줄·앞부분 발췌(300자)·파일명으로 한다 |

경로는 설정(`TAXONOMY.EXPORT_PATH`, 평가 스크립트 인자)으로만 받고, 평가 보고서에는 노드 이름 대신 dc_id와 수치만 적는다.

**실제 분류체계 요약(수치만)**: 노드 28개(모두 사용 중), 최상위 7 · 2단 18 · 3단 3, 잎 21, 한 부모의 자식 최대 7.
**정답지 요약(수치만)**: 500건 = 정답있음 347 · 분류대상아님 120 · 체계에없음 32 · 판단불가 1. 정답1이 잎인 경우 339, 중간 노드 9. 정답2(두 번째 정답) 82건. 정답 분류 종류 17개(상위 2개 분류가 약 58%로 쏠림).
**현행 규칙 엔진(정답지의 `ref_현행엔진`)**: 정답 있는 348건 중 적중 230(66%), 무판정 102(29%), 오답 16 → 판정한 것 기준 정밀도 약 93%.

## User Scenarios & Testing

### User Story 1 — 엠파워 분류체계 파일 하나로 문서 분류 (Priority: P1)
도입 담당자가 엠파워에서 내려받은 `doc_classification_export.json`을 넣고 `/classify`에 `taxonomy` 이름을 주면, 문서가 위에서 아래로 단계별 판정되어 dc_id 하나(와 문턱을 넘는 2위)로 분류되고, 단계별 확률과 근거가 나온다.

**Why this priority**: C/S/O 외 분류 수요(업무분류·문서중앙화 분류체계)를 검증하는 최소 제품이다. 한국어·온프레미스·확률 제공이 차별점이고, 문서중앙화의 실제 분류 키를 그대로 쓴다.

**Independent Test**: 업종 예시 `itsec`(31노드·3단) 분류체계로 서버를 띄우고 문서 1건을 분류하면 `taxonomy_result.path`가 최상위→잎 순서로 나오고 단계별 확률 합이 1이다.

**Acceptance Scenarios**:
1. **Given** `TAXONOMY.SETS.empower = <export 경로>`, **When** `{"source_type":"document","path":…, "options":{"taxonomy":"empower"}}`로 분류하면, **Then** 응답 `taxonomy_result`에 dc_id·전체 경로·단계별 확률 분포·최종 확률(단계 확률의 곱)·근거가 있다.
2. **Given** taxonomy 옵션 없이 요청하면, **Then** 기존 C/S/O 결과만 나온다(회귀 없음).
3. **Given** `status: 0`인 분류, **When** 판정하면, **Then** 보기에 넣지 않는다. 부모가 폐지됐는데 자식이 사용 중이면(예시 `public`의 한 갈래) 기본안은 자식을 폐지된 부모의 자리(그 부모의 형제 단계)로 올려 보기에 넣는 것이다. MpowerClassify 로더의 실제 처리를 확인해 같게 맞춘다(plan 결정 6).
4. **Given** 어떤 단계에서 자식이 11개 이상이면, **When** 로드하면, **Then** "한 단계 보기 10개 초과" 오류로 그 택소노미를 거부한다(PoC 상한, 2단계에서 후보 축소로 푼다).
5. **Given** 어떤 단계의 1위 확률이 `STOP_PROB` 미만이면, **When** 판정하면, **Then** 거기서 멈추고 부모(중간) 노드를 결과로 낸다(`stopped_at_level`). 정답지의 중간 노드 정답 9건이 이 경우다.
6. **Given** 최상위 단계에서 `NONE` 보기(어느 분류에도 해당 없음)의 확률이 1위이거나 최상위 1위 확률이 `MIN_PROB` 미만이면, **Then** `unassigned`를 낸다.

### User Story 2 — 노드 설명 자동 생성과 고객 설명 덮어쓰기 (Priority: P1)
내보내기에는 title만 있으므로, 보기 글에 쓸 노드 설명을 자동으로 만든다: ① 전체 경로(`상위 > 하위`), ② 유의어 사전에서 title·끝말로 찾은 별칭(최대 N개), ③ 자식 노드 제목 목록(중간 노드일 때). 고객이 `<name>.descriptions.yaml`(dc_id → 설명·예시)을 주면 그 노드는 그것을 쓴다.

**Why this priority**: 제목만으로는 "정책방향"·"검사결과보고" 같은 짧은 이름의 뜻이 모호해 정확도가 떨어진다(1차 Assumptions). 사람이 28~31개 설명을 다 쓰지 않아도 PoC가 돌게 한다.

**Acceptance Scenarios**:
1. **Given** 설명 YAML 없이 로드하면, **When** `GET /taxonomies/{name}`(또는 평가 스크립트 `--dump-prompts`)으로 보면, **Then** 모든 사용 중 노드에 경로·별칭·자식 목록으로 된 설명이 있다.
2. **Given** 설명 YAML에 dc_id 하나를 적으면, **Then** 그 노드만 고객 설명으로 바뀐다.
3. **Given** 유의어 사전이 없으면, **Then** 경로·자식 목록만으로 설명을 만들고 경고를 남긴다.

### User Story 3 — 정답지 500건으로 평가하고 규칙 엔진과 비교 (Priority: P1)
평가 스크립트가 정답지 xlsx를 읽어, 각 행의 파일명·첫 줄·앞부분 발췌로 VLM 판정을 하고 정답과 비교한다. 같은 표에 현행 규칙 엔진(`ref_현행엔진`) 성적과 **둘을 합친 성적(규칙이 무판정이면 VLM)**을 낸다.

**Why this priority**: 실제 고객 분류체계와 사람 정답으로 PoC 성공 여부를 정하고, "규칙 보완 2차 판정" 역할의 가치를 숫자로 본다.

**Acceptance Scenarios**:
1. **Given** 정답지와 실제 분류체계, **When** `tools/taxonomy_eval.py --xlsx … --export …`를 돌리면, **Then** 정답있음 347건의 잎 top-1·top-2 적중률, 최상위 단계 적중률, 분류대상아님·체계에없음 152건의 unassigned 재현율, 문서당 지연, dc_id별 혼동표가 나온다.
2. **Given** 같은 실행, **Then** 규칙 단독 · VLM 단독 · 규칙+VLM(무판정 보완) 세 줄 비교표가 나온다.
3. **Given** 원문 문서 폴더(`--docs-root`)를 주면, **Then** 발췌 대신 원문에서 추출한 글로 다시 평가한다(2차 평가).

### User Story 4 — C/S/O와 동시에 받기 (Priority: P2)
같은 요청에서 C/S/O 등급과 택소노미 노드를 함께 받는다(추출 1회, 판정은 C/S/O 1회 + 단계 수만큼).

### Edge Cases
- 정답이 둘인 문서(정답2 82건): 1위가 정답1 또는 정답2면 top-1 적중으로 센다(MpowerClassify 채점과 같게).
- 정답이 중간 노드인 문서: 결과가 그 노드에서 멈추거나 그 노드의 자손이면 "경로 적중"으로 따로 센다(엄격 적중과 함께 보고).
- 자식 없는 최상위(부모 자체가 잎): 그 단계에서 끝난다.
- 제목에 `/`가 든 분류(`영업/제안`): 경로 구분자는 ` > `만 쓴다.
- 이미지·CAD 입력은 PoC에서 텍스트 추출이 가능한 경우만(문서·CAD 글) 지원.
- 엑셀·파워포인트처럼 첫 줄이 제목이 아닌 형식은 첫 줄을 제목으로 강조하지 않는다(MpowerClassify title 신호와 같은 규칙).

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 엠파워 `DOC_CLASSIFICATION` 내보내기 JSON을 로드해야 한다: `node_count`·`nodes[{dc_id, parent_dc_id, order_num, title, status, path_ids, path_titles, path}]`. node_count 불일치·dc_id 중복·부모 없음·순환은 로드 오류. 기존 1차 YAML 형식(NAME·QUESTION·NODES)도 단층 택소노미용으로 계속 받는다.
- **FR-002**: 시스템은 노드 설명을 경로·유의어 사전(`TAXONOMY.SYNONYMS_DIR`, 업종 목록)·자식 제목으로 자동 생성하고, `<name>.descriptions.yaml`이 있으면 dc_id 단위로 덮어써야 한다.
- **FR-003**: 시스템은 최상위부터 단계마다 자식(사용 중)을 A~J 보기로 만들어 VLM(8085)에 첫 토큰 logits로 묻고, 노드별 확률을 정규화해야 한다(`logits.score`·`label_variants` 재사용). 최상위 단계에는 `NONE` 보기를 하나 더 둔다(보기 합계 10개 이하).
- **FR-004**: 시스템은 단계별 1위로 내려가고, 1위 확률이 `STOP_PROB` 미만이면 그 부모에서 멈춰야 한다. 최종 확률 = 지나온 단계 1위 확률의 곱.
- **FR-005**: 시스템은 보기 순서를 섞어 여러 번 묻고 평균해 위치 편향을 줄여야 한다. 지연을 줄이려고 섞기 횟수를 단계별로 정한다(`PERMUTATIONS_BY_LEVEL`, 기본 최상위 2·그 아래 1).
- **FR-006**: 시스템은 `ClassifyOptions.taxonomy`가 있을 때만 택소노미 판정을 하고, 결과를 `ClassifyResult.taxonomy_result`(taxonomy, dc_id, path, prob, levels[{parent, probs, chosen, permutations}], second?, stopped_at_level, rationale)에 넣어야 한다.
- **FR-007**: 시스템은 결과를 result_store에 저장해야 한다(`taxonomy_json` 컬럼).
- **FR-008**: 시스템은 한 단계 보기 수 상한(10, NONE 포함)을 로드할 때 검사해야 한다.
- **FR-009**: 시스템은 `options.rule_candidates`(외부 규칙 엔진 결과 dc_id 목록)를 받으면 결과에 함께 싣고, `TAXONOMY.MODE=fallback`이면 규칙 후보가 있을 때 VLM을 건너뛴다(규칙 보완 2차 판정). 기본 `MODE=always`.
- **FR-010**: 평가 스크립트는 정답지 xlsx(`평가셋` 시트: 파일명·첫 줄·앞부분 발췌·정답1_dc_id·정답2_dc_id·판정·ref_현행엔진)를 읽어 US3의 지표를 내야 한다. 보고서에는 노드 이름을 쓰지 않는다(dc_id·수치만).

### Key Entities
- **Taxonomy**: name, source(export|yaml), nodes{dc_id → title, parent, children, active, path, description}, max_choices_per_level
- **TaxonomyResult**: taxonomy, dc_id, path, prob, second{dc_id, prob}?, levels[], stopped_at_level, unassigned, rationale
- **EvalRow**(평가 전용): no, file_name, first_line, excerpt, gold1, gold2, verdict(정답있음|분류대상아님|체계에없음|판단불가), rule_pred

### Success Criteria
목표값은 PoC 판단용 **가정값**이며, 첫 실측 뒤 평가 보고서에서 다시 정한다.
- **SC-001**: 정답있음 347건에서 **최상위 단계 적중률 ≥ 90%**, 잎 top-1(정답1·정답2 어느 쪽이든) ≥ 75%, top-2 ≥ 88%.
- **SC-002**: **규칙+VLM(무판정 보완)** 적중률이 규칙 단독(66%)보다 **15%p 이상 높다**(≥ 81%), 이때 오답 증가로 판정 기준 정밀도는 85% 이상을 지킨다.
- **SC-003**: 분류대상아님·체계에없음 152건 가운데 unassigned 재현율 ≥ 60%, 정답있음 문서를 unassigned로 잘못 버리는 비율 ≤ 10%.
- **SC-004**: 순서 섞기 평균으로 최상위 단계의 위치 편향(같은 문서의 순서별 1위 불일치) ≤ 10%.
- **SC-005**: 문서당 추가 지연 ≤ 5초(3단 기준, 단계 수만큼 호출하므로 1차의 3초에서 조정).
- **SC-006**: 업종 예시 8종 모두 로드·설명 생성·단계 판정이 오류 없이 돈다(형식 견고성).

## Assumptions
- 엠파워 내보내기 형식은 MpowerClassify `samples/README.md`의 칸 설명과 같다. 형식이 바뀌면 로더만 고친다.
- 1차 평가는 원문 대신 정답지의 발췌(최대 300자)·첫 줄·파일명으로 한다. MpowerClassify 규칙 엔진도 제목·앞 400자 위주로 판정하므로 비교 조건이 크게 다르지 않다. 원문 폴더를 확보하면 2차 평가로 다시 잰다.
- 정답 분포가 상위 2개 분류에 약 58% 쏠려 있어, 보고서에 dc_id별(매크로) 적중률을 함께 낸다.
- moai_decide는 MpowerClassify 코드를 가져오지 않는다(제품·기술 구성 분리). 형식·사전·정답지 같은 **데이터**만 쓴다. 규칙 엔진 후보와의 정식 결합(점수 융합)은 2단계.

[NEEDS CLARIFICATION: 정답지 원문 문서(분류함 폴더)를 이 PC로 옮길 수 있나? — 2차 평가(원문 추출 글)에 필요]
