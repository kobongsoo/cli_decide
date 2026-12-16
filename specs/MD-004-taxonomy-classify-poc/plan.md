# Implementation Plan: MD-004 택소노미 자동 분류 PoC — 엠파워 문서분류체계 기준

- **Spec**: `specs/MD-004-taxonomy-classify-poc/spec.md` · **기준 커밋**: cli_decide `ea75986` · MpowerClassify `62f923a`

## Summary
`src/policy/taxonomy_loader.py`가 엠파워 `DOC_CLASSIFICATION` 내보내기 JSON(또는 1차 단층 YAML)을 트리로 읽고, `src/policy/taxonomy_describe.py`가 경로·유의어 사전·자식 제목으로 노드 설명을 만든다. `src/classifier/taxonomy_classifier.py`는 `item_estimator.py`와 같은 방식(VLM 8085 첫 토큰 logits)으로 **최상위부터 단계마다** 자식 보기 A~J를 묻고 내려간다. `tools/taxonomy_eval.py`는 MpowerClassify 업무분류 정답지 500건으로 규칙 단독·VLM 단독·규칙+VLM 성적을 비교한다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**: PyYAML, 기존 `src/classifier/logits.py`(_post, score, label_variants, loaded_model, TOP_LOGPROBS 11), 평가 스크립트만 openpyxl(xlsx 읽기, 개발 의존)
- **Storage**: result_store `taxonomy_json` 컬럼 추가
- **Testing**: unittest(가짜 VLM 응답) — 업종 예시 8종 중 `itsec`(3단 31노드)·`commerce`(2단·자식 없는 최상위)·`public`(부모째 폐지 갈래)을 픽스처로 복사(가짜 데이터라 공개 저장소에 둬도 됨)
- **실데이터**: 실제 분류체계·정답지는 MpowerClassify 폴더에서 **경로로만** 읽는다. cli_decide 저장소에 복사·커밋하지 않는다(공개 GitHub `kobongsoo/cli_decide`로 나가므로). 평가 보고서에는 dc_id·수치만 적는다.
- **Constraints**: 한 단계 보기 10개(최상위는 NONE 포함) — mlx TOP_LOGPROBS 11 한도 안. 실제 분류체계 최대 자식 7, 최상위 7+NONE = 8.

## Constitution Check
- [x] 설정 주도: settings `TAXONOMY`(ENABLED, SETS{name: 경로}, SYNONYMS_DIR, INDUSTRY, PERMUTATIONS_BY_LEVEL, MIN_PROB, STOP_PROB, SECOND_MIN_PROB, MAX_CHOICES, MODE=always|fallback, TIMEOUT_SEC)
- [x] logits 확률 유지: 단계별 확률 분포를 그대로 응답·저장
- [x] 기존 cso_policy.yaml 구조는 바꾸지 않는다
- [x] 고객 실데이터 비공개: 경로 설정·보고서 dc_id 표기

## Project Structure
```
moai_decide/src/policy/taxonomy_loader.py          # (신규) load_export_json(), load_yaml(), 트리·검증·폐지 처리
moai_decide/src/policy/taxonomy_describe.py        # (신규) describe_nodes(): 경로·유의어·자식 제목, descriptions.yaml 덮어쓰기
moai_decide/src/classifier/taxonomy_classifier.py  # (신규) TaxonomyClassifier.classify(text, file_name): 단계별 판정
moai_decide/src/server/schemas.py                  # ClassifyOptions.taxonomy·rule_candidates, ClassifyResult.taxonomy_result
moai_decide/src/server/app.py                      # 문서·CAD 경로에서 호출, 시작 시 택소노미 미리 로드, GET /taxonomies/{name}
moai_decide/src/server/result_store.py             # taxonomy_json
moai_decide/tools/taxonomy_eval.py                 # (신규) 정답지 xlsx 채점, 세 줄 비교표, 혼동표
moai_decide/tests/test_taxonomy.py                 # (신규)
moai_decide/tests/samples/taxonomy/                # 업종 예시 JSON 3종 복사(가짜 데이터)
```

## Phase 0: Research
- **결정 1**: VLM(8085) 제로샷. **근거**: LLM 8082는 C/S/O LoRA가 붙어 다른 보기에 편향. item_estimator가 같은 서버로 확률 추정 실적(세부 호수 정답 86%).
- **결정 2 (2차)**: 입력은 엠파워 `DOC_CLASSIFICATION` 내보내기 JSON. **근거**: 문서중앙화의 실제 분류 키(dc_id)라 MD-001·002와 바로 이어지고, MpowerClassify가 같은 형식으로 업종 예시 8종·실제 체계·정답지를 이미 갖췄다. **대안**: 자체 YAML(1차) → 고객마다 옮겨 적어야 함, 단층 시험용으로만 남김.
- **결정 3 (2차)**: 계층은 **단계별 판정(top-down)**. **근거**: 한 부모의 자식이 실제 7, 예시 최대 6이라 보기 10개 안에 든다. 후보 축소 임베딩 없이 3단을 다룬다. **대안**: 잎 21~25개를 한 번에 → 보기 한도 초과, 임베딩 후보 축소 필요(2단계로). **비용**: 단계 수만큼 호출 → 섞기는 최상위만 2회.
- **결정 4 (2차)**: 노드 설명 자동 생성 = `경로` + 유의어 사전 별칭(title 완전 일치·끝말 일치, 최대 6개) + 중간 노드면 자식 제목 목록. 유의어 사전은 MpowerClassify `doc_synonyms.core.yaml`과 `INDUSTRY` 업종 파일을 **읽기만** 한다(형식: tails·aliases).
- **결정 5 (2차)**: 멈춤 규칙 — 단계 1위 확률 < `STOP_PROB`(초기 0.5)이면 부모에서 멈춤. 정답지의 중간 노드 정답 9건과 "애매하면 덜 구체적으로" 원칙에 맞춘다. unassigned는 최상위 NONE 보기 1위 또는 최상위 1위 < `MIN_PROB`(초기 0.35).
- **결정 6 (2차)**: `status: 0` 노드는 보기에서 뺀다. 부모째 폐지된 갈래의 사용 중 자식은 MpowerClassify 로더(`doc_rules`·`docrulegen`)의 처리를 확인해 같게 맞춘다. 확인 전 기본안 = 폐지된 부모 자리로 끌어올림.
- **결정 7 (2차)**: 평가는 정답지의 `파일명 + 첫 줄 + 앞부분 발췌(≤300자)`로 1차 측정. 규칙 엔진도 제목·앞 400자 위주라 비교 조건이 비슷하다. 원문 폴더를 확보하면 `--docs-root`로 2차 측정.
- **결정 8**: 순서 섞기 평균(permutation averaging)으로 위치 편향 완화.
- **결정 9**: 규칙 엔진과의 정식 점수 융합, 잎 수백 개 체계의 임베딩 후보 축소(LLM-SelectP 방식)는 2단계. PoC는 `MODE=fallback`(규칙 후보가 있으면 VLM 생략)으로 보완 효과만 잰다.

## Phase 1: Design
- **단계별 보기 프롬프트 예시**(가짜 예시 `finance` 기준)
```
질문: 이 문서는 아래 업무분류 중 어디에 속하는가? 알파벳 하나로 답하라.
문서: [파일명] … [첫 줄] … [앞부분] …
A. 통화/정책 — 하위: 통화신용정책, 정책방향, 경제전망 / 별칭: 통화정책방향, 금리결정문 …
B. 감독/인가 — 하위: 인가절차, 감독규정, 검사결과보고 / 별칭: …
…
F. 해당 없음 — 위 어느 분류에도 속하지 않는 문서
```
- **응답 예시**: `"taxonomy_result":{"taxonomy":"empower","dc_id":"DC_002_003","path":["DC_002","DC_002_003"],"prob":0.74,"levels":[{"parent":null,"probs":{"DC_002":0.91,…,"NONE":0.02},"chosen":"DC_002","permutations":2},{"parent":"DC_002","probs":{"DC_002_003":0.81,…},"chosen":"DC_002_003","permutations":1}],"second":{"dc_id":"DC_002_002","prob":0.12},"stopped_at_level":null,"unassigned":false}`
- **평가 보고서 표**: 규칙 단독 / VLM 단독 / 규칙+VLM × (최상위 적중, 잎 top-1, top-2, 경로 적중, 판정 기준 정밀도, unassigned 재현율·오버림, 문서당 지연), dc_id별 적중·혼동표(이름 없이 id)
- **quickstart**: settings `TAXONOMY.SETS.empower` 경로 지정 → 서버 재시작 → `GET /taxonomies/empower`로 생성된 설명 확인 → curl 분류(taxonomy 옵션) → `python tools/taxonomy_eval.py --export <실제 JSON> --xlsx <정답지> --synonyms <사전 폴더> --out doc/택소노미PoC_평가보고서_202612xx.md`

## Complexity Tracking
해당 없음.

## 위험과 대책
- 노드 설명 부실 시 정확도 저하 → 혼동표에서 자주 헷갈리는 dc_id 쌍을 뽑아 descriptions.yaml 보강 후보로 보고서에 적는다.
- 단계 판정의 오류 누적(최상위를 틀리면 잎도 틀림) → 최상위 적중률을 따로 재고(SC-001), 최상위 1·2위가 근접하면 2위 갈래도 한 단계 내려가 비교하는 "빔 2"를 2단계 후보로 남긴다.
- 정답 분포 쏠림(상위 2개 분류 약 58%) → dc_id별 매크로 평균을 함께 보고해 착시를 막는다.
- 발췌 300자 평가가 원문보다 유리·불리할 수 있음 → 원문 확보 시 2차 측정, 보고서에 조건 명시.
- 실데이터 유출 → 실제 JSON·xlsx는 경로로만, 시험 픽스처는 가짜 예시만, 보고서는 id·수치만.
