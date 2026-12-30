# Implementation Plan: 미분류 문서 군집에서 새 문서 범주 발견 · 자동 명명 → 탐지기 초안 제안

- **Feature ID**: MD-035 · **스펙**: [spec.md](spec.md)
- **작성일**: 2026-12-28 · **상태**: Draft
- **기준 커밋**: `7e79abc` (cli_decide, 맥북 로컬)
- **백로그 ID**: MD-035

## Summary

택소노미 판정에서 `unassigned`(해당 없음 · 1위 확률 문턱 미만)로 남은 문서만 결과 DB에서 골라, MD-013이 저장해 둔 임베딩으로 기존 `build_clusters`를 돌려 묶는다. 묶음마다 대표 3건의 글을 원본에서 다시 뽑아 로컬 LLM(MD-030 `LocalModel`)에 보내 이름 · 설명 · 키워드 · 제외 조건 초안을 받고, 담당자가 고르면 MD-021 `DetectorStore.register` → `run_test`로 draft 탐지기와 사전 시험 결과를 만든다. 결과 DB · custom 분류체계 파일은 읽기만 하며, 승인은 기존 `/detectors/{id}/approve`를 사람이 부른다.

## Technical Context

- **언어 · 버전**: Python 3.12 (moai_decide 서버, FastAPI)
- **재사용 모듈**
  - `src/server/cluster.py` — `build_clusters(vectors, threshold, min_size)`, `merge_cluster_settings`, `ClusterService.embedder()` · `store()`
  - `src/server/cluster_store.py` — `ClusterStore.load_vectors(request_ids, model)`, `read_result_rows`, `document_key`
  - `src/server/result_store.py` — `classify_results.taxonomy_json`(택소노미 결과: `unassigned` · `prob` · `taxonomy`)
  - `src/classifier/taxonomy_classifier.py` — `NONE_ID`, `MIN_PROB` 판정 규칙
  - `src/server/detectors.py` — `DetectorStore.register` · `run_test` · `max_detectors`, 경고 코드
  - `src/policy/criteria_draft/llm.py` — `LocalModel`(사설 주소만 · 프록시 무시 · 리다이렉트 금지), `parse_json_list`
  - `src/server/security.py` — `validate_source_path`, `is_private_host`
  - `src/server/app.py` — `_extract_text_for_detector(path)`(글 추출), `_resolve_actor`, 라우트 등록 위치(6792행 부근)
- **새 의존성**: 없음
- **저장소**: `data/cluster.db`에 표 2개 추가(`discovery_runs`, `discovery_proposals`). 글은 저장하지 않는다.
- **테스트**: pytest (`tests/test_category_discovery.py`), 가짜 서버 `tests/fake_embed_server.py` · `tests/fake_llm_server.py` 재사용, 합성 표본 생성 `tests/make_discovery_samples.py`
- **대상 환경**: macOS(MLX) · 리눅스(vLLM, MD-019) 모두 — LLM은 OpenAI 호환 `/v1/chat/completions`만 씀
- **성능 목표**: 1,000건 대상, 묶음 10개 이하에서 5분 이내(LLM 호출 = 묶음 수 × 1회)
- **제약**: 완전 로컬, 자동 승인 없음, 결과 DB 쓰기 없음, 기본 꺼짐

## Constitution Check

| 원칙 | 이 기능 | 결과 |
|---|---|---|
| settings.yaml · cso_policy.yaml 설정 주도 | `DISCOVERY` 절 하나 추가(ENABLED false 기본, 문턱 · 대표 수 · 글자 수 · LLM 주소). cso_policy.yaml은 건드리지 않음 | 통과 |
| security.py로 검사 | 대표 원본 경로는 `validate_source_path`, LLM 주소는 `is_embed_url_allowed`(사설 주소만) | 통과 |
| logits 확률 유지 | 등급 판정 경로를 바꾸지 않음. 탐지기 사전 시험은 기존 logits 다지선다(`taxonomy_classifier`)를 그대로 씀. 이름 짓기는 생성(JSON)이지만 판정에 쓰지 않음 | 통과 |
| 사람이 정한 등급 · 승인 우선 | draft 등록까지만, 승인은 기존 API를 사람이 | 통과 |
| 주석 `[bong][날짜]` | 새 파일 머리말 · 고친 줄에 `[bong][2026-12-xx] MD-035` | 통과 |
| 공개 저장소 규칙 | 카드 · 색인에 고객 이름 · 사내 주소 금지 | 통과 |

## Project Structure

```text
moai_decide/
├── config/settings.yaml                  # [고침] DISCOVERY 절 추가 (기본 꺼짐)
├── src/server/
│   ├── category_discovery.py             # [새] 대상 고르기 · 묶기 · 대표 고르기 · 이름 짓기 · 등록 연결 (DiscoveryService)
│   ├── discovery_store.py                # [새] data/cluster.db 의 discovery_runs · discovery_proposals 표
│   ├── schemas.py                        # [고침] DiscoveryRunRequest · ProposalRegisterRequest · ProposalFeedbackRequest
│   └── app.py                            # [고침] DiscoveryService 만들기 · register_discovery_routes 호출 (cluster 라우트 옆)
├── tests/
│   ├── make_discovery_samples.py         # [새] 합성 표본: 새 범주 3종 × 15건 + 흩어진 30건 (라벨 포함)
│   ├── test_category_discovery.py        # [새] 단위 · API 테스트 (가짜 임베딩 · 가짜 LLM)
│   └── fake_llm_server.py                # [재사용] 이름 짓기 JSON 응답 모드가 없으면 옵션만 더함
└── ../doc/
    ├── 범주발견_사용설명서_2026MMDD.md   # [새]
    └── 범주발견_평가보고서_2026MMDD.md   # [새] SC-001~004 측정
```

## Phase 0 Research

| # | 결정 | 근거 | 대안(버림) |
|---|---|---|---|
| 1 | 대상 = `taxonomy_json.unassigned == true` 또는 `prob < DISCOVERY.LOW_PROB` | 택소노미 판정이 이미 이 두 조건으로 '해당 없음'을 정함(`taxonomy_classifier.py` 262행) | C/S/O 판정 확률로 고르기 — 등급 확신과 범주 확신은 다름 |
| 2 | 군집은 `cluster.build_clusters` 재사용, 별도 표에 저장 | MD-013에서 문턱 0.70을 합성 300건으로 잼(`specs/MD-013-similar-doc-clusters/유사문서군집_평가보고서_20261222.md`). 같은 알고리즘이면 재측정 범위가 작음. 등급 전파용 `clusters` 표와 섞지 않아야 확정 · 되돌리기 흐름이 오염되지 않음 | HDBSCAN 등 새 알고리즘 — 의존성 추가 · 재측정 필요 |
| 3 | 대표 = 묶음 중심(평균 벡터)과 내적이 큰 순 3건 | 가장 전형적인 문서가 이름 짓기에 유리 | 무작위 — 이름이 흔들림 |
| 4 | 이름 짓기는 `LocalModel` 한 번 호출, JSON 한 객체(`name, description, keywords, exclude`) | MD-030에서 같은 서버 · 같은 JSON 파싱을 이미 씀. 사설 주소 검사 내장 | 키워드 빈도(TF-IDF)만으로 이름 — 설명을 못 만듦. 2단계에서 LLM 실패 시 대체로만 |
| 5 | 등록은 `DetectorStore.register(sample_path=대표1 원본)` + `run_test(negative_paths=다른 묶음 대표)` | MD-021 API가 이미 예시 1건 + 음성 시험 구조 | 탐지기 파일에 직접 쓰기 — 지문 · 잠금 규칙 위반 |
| 6 | 글은 DB에 안 남김, 대표는 요청 ID · 파일 이름만 | `cluster_store.py` 원칙("글은 저장하지 않는다")과 같게 | 대표 발췌 저장 — C 문서 글이 새 표로 샘 |

## Phase 1 Design

### data-model (`data/cluster.db`)

```text
discovery_runs(run_id TEXT PK, criteria_json TEXT, taxonomy TEXT, target_count INT, missing_embedding INT,
               threshold REAL, low_prob REAL, model TEXT, actor TEXT, started_at TEXT, finished_at TEXT, status TEXT)
discovery_proposals(proposal_id TEXT PK, run_id TEXT, size INT, member_ids_json TEXT, representative_ids_json TEXT,
                    name TEXT, description TEXT, keywords_json TEXT, exclude_json TEXT, grade_counts_json TEXT,
                    suggested_grade TEXT, warnings_json TEXT, detector_id TEXT, feedback TEXT, feedback_by TEXT, updated_at TEXT)
```

### API 계약 (모두 `DISCOVERY.ENABLED` false면 503)

| 메서드 · 경로 | 입력 | 출력 |
|---|---|---|
| `POST /discovery/runs` | `{since?, until?, batch_id?, system_id?, taxonomy, threshold?, backfill?:false}` (조건 하나 이상) | `{run_id, target_count, missing_embedding, proposals:[…], leftover_count, warnings}` |
| `GET /discovery/runs/{run_id}` | — | 위와 같음 + 피드백 · detector_id |
| `POST /discovery/proposals/{id}/register` | `{name?, description?, keywords?, default_grade?, reviewer?}` (비면 초안 값) | `{detector_id, status:"draft", test:{positive, negatives, confused_with, warnings}}` |
| `POST /discovery/proposals/{id}/feedback` | `{verdict:"useful"|"wrong_name"|"mixed", reviewer?}` | `{ok:true}` |

경고 코드: `FEW_SAMPLES`, `NAMING_FAILED`, `DUPLICATE_NAME`, `MISSING_EMBEDDING`, `HAS_C_MEMBERS`, (등록 시 MD-021 경고 그대로) `OVER_LIMIT` 등.

### settings.yaml 추가 절

```yaml
DISCOVERY:
  ENABLED: false                 # [bong][2026-12-xx] MD-035 미분류 범주 발견 (기본 꺼짐)
  LOW_PROB: null                 # null 이면 TAXONOMY.MIN_PROB (0.35)
  SIM_THRESHOLD: 0.65            # null 이면 CLUSTER.SIM_THRESHOLD (0.70). 2026-12-28 측정 뒤 0.65 로 정함
  MIN_SIZE: null                 # null 이면 CLUSTER.MIN_SIZE (5)
  REPRESENTATIVES: 3
  MAX_CHARS_PER_DOC: 1200        # 대표 1건당 LLM 에 줄 앞부분 글자 수
  MAX_PROPOSALS: 10
  LLM_BASE_URL: "http://127.0.0.1:8085"   # 이 컴퓨터 · 사설망만 (예시 값)
  LLM_MODEL: ""
  EXCLUDE_C_FROM_NAMING: true    # C 문서는 대표(이름 짓기)에서 뺌 — NEEDS CLARIFICATION 3 답에 따라
```

### quickstart (검증 절차)

1. `python tests/make_discovery_samples.py --out /tmp/dsc` → 합성 75건 생성
2. 서버를 `CLUSTER.EMBED_ENABLED: true`, `DISCOVERY.ENABLED: true`, 가짜 LLM 주소로 띄움
3. 75건을 `options.taxonomy="custom"`으로 일괄 분류 → 대부분 `unassigned`
4. `POST /discovery/runs {"batch_id":"…","taxonomy":"custom"}` → 제안 3개 안팎, 이름이 범주를 가리킴
5. 제안 하나 `register` → `GET /detectors/{id}` 상태 draft, `config/taxonomies/custom.yaml` 지문 그대로
6. 결과 DB 등급 · 검토 상태 전후 비교 0건 변경

## Complexity Tracking

| 늘어난 것 | 이유 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 표 2개 추가(cluster.db) | 제안 · 피드백 · 등록 연결을 다시 보기 위해 | 응답만 주고 저장 안 함 — 등록 단계에서 대표 · 구성원을 다시 계산해야 하고 피드백(US3)을 못 남김 |
| 원본 재추출 | 글을 저장하지 않는 원칙 | 글 저장 — 보안 원칙 위반 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 이름이 엉뚱함 · 묶음이 섞임 | 자동 승인 없음, MD-021 사전 시험 경고, US3 피드백 · 순도 측정 |
| C 문서 글이 이름 짓기에 쓰임 | 로컬 LLM만 · `EXCLUDE_C_FROM_NAMING` 기본 true, 응답에 발췌 없음 |
| 임베딩 없는 기간의 문서 | `missing_embedding` 수 표시, `backfill` 옵션(원본 재추출 + 임베딩) |
| 탐지기 한도 9개 | 등록 시 `OVER_LIMIT` 경고 그대로 전달, 2단 묶음은 MD-021 2단계 |
| 고객 표본이 없음 | 합성 표본으로 기능만 확인, 품질 목표(SC-005)는 표본 확보 뒤 |
| 처리 시간(LLM 호출) | 묶음 수 상한 `MAX_PROPOSALS`, 대표 3건 · 글자 수 상한 |
