# Implementation Plan: MD-013 유사 문서 군집 + 대표 확정 등급 전파

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-013 · **스펙**: `spec.md`

## Summary
(0) 분류 때 판정 글의 임베딩을 사내 임베딩 서버로 만들어 별도 DB 에 저장(선택, 기본 끔). (1) `src/server/cluster.py` 가 고른 결과 묶음의 벡터로 '유사도 문턱 + 대표 중심' 군집을 만들고, (2) `confirm` 이 구성원마다 max(확정, 내용 판정)을 계산해 **기존 MD-003 검토 · 승인 함수**로 반영한다(상향 바로, 하향 승인 대기, 사람 결정은 보존). 확률 · code 는 그대로.
- 공수: 임베딩 저장 1.5MD, 군집 1.5MD, 확정 · 전파 1.5MD, 평가셋 · 측정 1MD, 되돌리기 0.5MD → **6MD** (백로그 8~10MD 에서 HDBSCAN · 자동 태깅을 2단계로).

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2, sqlite3, requests(있음), numpy(Phase 0 확인 — torch 의존성으로 들어와 있을 가능성. 없으면 순수 파이썬 코사인으로 시작)
- **재사용**:
  - `src/server/app.py` — `POST /results/{id}/review` · `/approve` 의 내부 함수(검증: `triage.validate_review_action` · `validate_approve_action`), `GET /triage/stats`, 문서 분류 `_classify_document`(임베딩 저장 끼울 자리: 판정 글이 정해진 뒤)
  - `src/server/triage.py` — `higher_grade` · `REVIEW_REASONS_BY_RISK`(+ `cluster_propagated`) · `is_sampled` · `sample_rate_for`
  - `src/server/result_store.py` — `classify_results`(final_grade · review_status · manual_override 칸, MD-003), `review_history`, batch_id · system_id 로 결과 고르기
  - `src/classifier/backends.py` — OpenAI 호환 서버 호출 · 점검 방식(임베딩 클라이언트도 같은 형태로)
  - MD-022 `src/classifier/image_fewshot.py` — 벡터 캐시 · 코사인 top-k 구현 방식 참고(이미지용이라 코드 재사용은 하지 않음)
- **저장소**: 새 파일 `data/cluster.db` — `doc_embeddings`, `cluster_builds`, `clusters`, `cluster_members`, `cluster_confirms`. 결과 DB 는 기존 칸만 씀(전파는 기존 review 경로).
- **테스트**: pytest — `tests/test_cluster.py`(새), `tests/test_triage.py` 회귀. 가짜 임베딩 서버(`tests/fake_embed_server.py`, 글 낱말 해시로 벡터).
- **성능 목표**: build 1만 건 60초(SC-004), 분류 때 임베딩 저장 추가 지연 p95 200ms(사내 서버 기준, 끔이면 0).

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml · 정책 파일 설정 주도 | ✅ 새 `CLUSTER` 절(EMBED_ENABLED=false), 문턱 · 표본 비율 모두 설정 |
| security.py 검사 | ✅ 임베딩 서버 주소는 loopback · 사설망만, 요청 값(batch_id 등)은 기존 결과 조회 검사 그대로 |
| logits 확률 유지 | ✅ code · probs · confidence 불변, final_grade 만 기존 검토 경로로 |
| 사람 승인(MD-003) | ✅ 하향은 승인 대기, 사람 결정 보존, 군집별 표본 점검, 되돌리기 |
| 원문 미보관 | ✅ 벡터만 저장, 글 없음 |
| 정책 지문(MD-006) | ✅ 전파는 판정이 아니라 검토 결정이라 policy_version 은 그대로, 이력에 build_id 기록 |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-22] MD-013 …` |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # CLUSTER 절, TRIAGE 사유 순서
├── src/
│   ├── classifier/text_embedder.py      # 새: 사내 임베딩 서버 클라이언트(/v1/embeddings) · 점검
│   └── server/
│       ├── cluster_store.py             # 새: cluster.db 테이블 · 벡터 저장 · 조회
│       ├── cluster.py                   # 새: build_clusters(문턱 + 대표 중심) · 대표 후보 · confirm 계산 · revert
│       ├── app.py                       # 분류 때 임베딩 저장, /clusters* API
│       ├── schemas.py                   # 군집 API 모델, grade_source 설명에 cluster, 결과 cluster 칸
│       └── triage.py                    # cluster_propagated
├── tests/
│   ├── test_cluster.py                  # 새
│   ├── fake_embed_server.py             # 새
│   └── make_cluster_samples.py          # 새: 양식 묶음 5종 × 40 + 잡다한 100 (가짜 정보)
└── tools/measure_cluster.py             # SC-001~004
doc/
├── 유사문서군집_사용설명서_YYYYMMDD.md
└── 유사문서군집_평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. 임베딩 서버: 사내 bge-m3 계열 서버 주소 · 차원 · 1건 시간, 1,500자 입력 제한(토큰 8k 이내 확인).
2. numpy 유무, 없으면 순수 파이썬 코사인 · 1만 건 시간.
3. 군집 방법: (a) 유사도 ≥ 문턱 그래프의 연결 요소 — 사슬처럼 이어져 다른 양식이 섞일 위험, (b) 대표 중심(가장 많은 이웃을 가진 문서를 대표로, 대표와 ≥ 문턱인 것만) — 추천. 합성 평가셋으로 순도 비교.
4. review · approve 내부 함수를 군집 전파에서 부를 때 한 건씩 트랜잭션 vs 묶음 — 실패 시 부분 반영 처리.
5. 문턱 후보(0.80 · 0.85 · 0.90)별 순도 · 군집 크기.

### 조사 결과 (2026-12-22)
1. 임베딩 서버 : 설정으로 주소만 받음. 실서버의 차원 · 건당 시간은 아직 재지 않음(T016).
2. numpy 는 .venv 에 없음 → 순수 파이썬. 1,024차원 내적 1번 3.4µs(`math.sumprod`) → 모든 쌍(5천만) 약 170초로 목표 미달.
   → 벡터를 무작위로 돌려 부호 1,024비트로 줄이고 XOR + `bit_count`(쌍당 약 0.05µs)로 후보를 거른 뒤, **대표와의 유사도만 정확한 내적**으로 확인. 만든 벡터 1만 건 4.4초(문턱 0.85), 최악 자료 29초.
   → 이웃 수(대표를 고르는 순서)는 어림값. 군집에 넣을지는 늘 정확한 값. 문턱에 걸친 문서를 드물게 놓칠 수 있음.
3. 군집 방법 : (b) 대표 중심. 대표가 모두 정해진 뒤 문서마다 가장 가까운 대표로 다시 붙이고, MIN_SIZE 아래로 줄면 풂.
4. 반영 : `app._commit_review` 를 한 건씩. 할 일을 `cluster_propagations` 에 먼저 적어 도중에 멈춰도 revert 가능. 한 건이 막히면 충돌로 적고 계속.
   `ResultStore.update_review` 에 선택 항목(검토 사유 · 등급 출처 등, 사람 결정 확인)을 더함 — 기존 검토의 동작은 그대로.
5. 문턱 후보별 실제 순도 : T016 에서. 가짜 임베딩 값은 근거로 쓰지 않음.

### 스펙에서 바꾼 것 · 정한 것
- 등급도 상태도 그대로인 구성원에는 `cluster_propagated` 를 적지 않음 : 이력 없이 결과를 바꾸게 되고(FR-009), 스펙 예시(이력 40줄)와도 맞지 않음. 소속은 `GET /clusters/{id}` 로 봄.
- 전파한 결과는 `manual_override=0`(사람이 그 문서를 본 것이 아님), 대표만 1.
- 잠정 등급이 제안보다 높거나 사유가 낮은 확신이 아닌 검토 대기는 풀지 않음(`held`) — 경고를 지우는 것은 사실상 하향이라서.
- 전파의 하향은 `DOWNGRADE_NEEDS_APPROVAL=false` 여도 승인 대기. 되돌리기의 하향은 그 설정을 따름(US3).
- `cluster_propagations` 표 추가, 이미 확정한 군집은 되돌리기 전까지 다시 확정할 수 없음(409).

## Phase 1: Design
### data-model (`data/cluster.db`)
```sql
CREATE TABLE doc_embeddings (request_id TEXT PRIMARY KEY, model TEXT, dim INTEGER, vector BLOB, created_at TEXT);
CREATE TABLE cluster_builds (build_id TEXT PRIMARY KEY, criteria_json TEXT, threshold REAL, cluster_count INTEGER, unembedded INTEGER, created_at TEXT);
CREATE TABLE clusters (cluster_id TEXT PRIMARY KEY, build_id TEXT, center_request_id TEXT, size INTEGER, grades_json TEXT);
CREATE TABLE cluster_members (cluster_id TEXT, request_id TEXT, similarity REAL, PRIMARY KEY (cluster_id, request_id));
CREATE TABLE cluster_confirms (confirm_id TEXT PRIMARY KEY, cluster_id TEXT, grade TEXT, reviewer TEXT,
  representative_ids TEXT, raised INTEGER, kept INTEGER, pending_downgrade INTEGER, conflicts INTEGER, reverted_at TEXT, created_at TEXT);
```
### API 계약
```
POST /clusters/build      {batch_id? , system_id?, since?, until?, threshold?} → {build_id, clusters:[{id,size,representatives,grades,needs_review}], unembedded, singles}
GET  /clusters            ?build_id=
GET  /clusters/{id}       → 구성원 [{request_id, input_path, code, final_grade, similarity, review_status}]
POST /clusters/{id}/confirm {grade: C|S|O, reviewer, representative_ids:[…]} → {raised, kept, pending_downgrade, conflicts:[…], sampled:[…]}
POST /clusters/{id}/revert  {reviewer, reason}
```
### 전파 규칙 (구성원 한 건)
```
proposed = max(confirm.grade, 내용 판정 code)
if manual_override → 건드리지 않음 (conflict_manual 로 보고, proposed 와 다를 때만)
elif proposed > final_grade → review(action=change, grade=proposed, reason=cluster_propagated)   # 바로 반영
elif proposed < final_grade → review → DOWNGRADE_NEEDS_APPROVAL 규칙으로 pending_approval
else → kept (review_reason 만 cluster_propagated 로 확인 표시)
그 뒤 sample_rate 로 표본 → needs_review
```
### 설정
```yaml
# [bong][2026-12-22] MD-013 유사 문서 군집 (기본 끔)
CLUSTER:
  EMBED_ENABLED: false
  EMBED_URL: "http://127.0.0.1:8090/v1"     # 예시. 실제 주소는 로컬 설정에서
  EMBED_MODEL: "bge-m3"
  DB_PATH: "data/cluster.db"
  SIM_THRESHOLD: 0.85
  MIN_SIZE: 5
  MIN_REPRESENTATIVES: 3
  SAMPLE_RATE: 0.05
  MAX_DOCS_PER_BUILD: 20000
  BLOCK_GRADES: ["C"]                         # 이 등급으로는 전파하지 않음 (NEEDS CLARIFICATION 3, 추천)
```
### quickstart
1. `pytest tests/test_cluster.py tests/test_triage.py`
2. 가짜 임베딩 서버 + `python tests/make_cluster_samples.py` → 300건 분류(EMBED_ENABLED=true)
3. `POST /clusters/build {batch_id}` → 군집 5개 근처 · 순도(SC-003)
4. 군집마다 대표 3건 정답 등급으로 confirm → `python tools/measure_cluster.py` (검토 절감 SC-001 · 오류 SC-002)
5. EMBED_ENABLED=false 로 같은 묶음 분류 시간 · 결과 비교(SC-005)

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 대표 중심 + 문턱 군집 | 의존성 없음, 설명 쉬움('대표와 유사도 0.91') | HDBSCAN — 2단계 |
| 기존 review · approve 함수로 반영 | 등급 변경 경로 하나, 하향 승인 · 이력 규칙 재사용 | 결과 DB 직접 갱신 |
| 임베딩 별도 DB | 결과 DB 스키마 · 크기 영향 없음, 끄면 지움 쉬움 | classify_results 에 벡터 칸 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 비슷한 양식이지만 등급이 다른 문서(예: 같은 회의록 양식, 한 건만 인사 안건) | max 규칙으로 내용 판정이 높으면 유지, 표본 점검, C 전파 막기(BLOCK_GRADES) |
| 앞 1,500자만 임베딩 → 뒤쪽 차이 못 봄 | 설명서에 한계 명시, MD-026 뒤 결정 구간 글 임베딩 검토 |
| 임베딩 벡터에서 내용 추정 위험 | 별도 DB · 기본 끔 · 지우기 명령(2단계에 보관 기간) |
| 군집이 커서 잘못된 대표 확정이 한꺼번에 퍼짐 | revert(P2), confirm 응답에 반영 수 미리보기(dry_run 옵션) |
