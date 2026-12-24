# Implementation Plan: MD-020 경량 1차 판정기 캐스케이드 (1단계 그림자 모드)

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-020 · **스펙**: `spec.md`

## Summary
MD-013 이 저장하는 임베딩 위에 다항 로지스틱 회귀 한 층을 얹는다. 학습은 별도 도구에서 numpy 로 하고, 서버는 표준 라이브러리만으로 내적 세 번을 계산한다. 1단계는 결과의 처리 정보에 기록만 한다. 공수: 자료 확인 · 학습 도구 1.5MD, 그림자 연결 1MD, 측정 · 문서 0.5MD → **3MD** (자료 모으는 기간은 별도).

## Technical Context
- **언어**: Python 3.12. 서버 새 패키지 없음, `requirements-dev.txt` 에 numpy
- **지금 코드 (`f1c8c2d` 확인)**
  - `src/server/cluster.py` `store_embedding(request_id, text)` — 켜져 있을 때 임베딩을 만들어 저장하고 참 · 거짓만 돌려줌. 벡터를 돌려주게 나눠야 두 번 만들지 않음
  - `src/server/app.py` `_classify_document` — LLM 판정 **뒤에** `store_embedding(text=doc_text)` 를 부름. 그림자 모드에는 이 자리가 맞음. 2단계에서는 판정 앞으로 옮겨야 함
  - `src/server/cluster_store.py` `doc_embeddings(request_id, model, dim, vector, created_at)` · `load_vectors(request_ids, model)` — 학습 자료의 벡터
  - `src/classifier/text_embedder.py` — 사내 주소만, 크기 1 로 맞춘 float32, 3번 실패하면 30초 쉼
  - `config/settings.yaml` `CLUSTER.EMBED_ENABLED: false`
  - `src/server/triage.py` `is_sampled` · `probs_by_code` — 그대로 씀
  - `src/server/result_store.py` `classify_results` — `probs_json` · `code` · `final_grade` · `manual_override` · `content_sha256` · `doc_id` · `policy_components_json`
- **지금 자료**: `data/moai_decide_results.db` 의 성공한 문서 결과 115건(C 22 · S 63 · O 30), `data/cluster.db` 없음, 검토 이력 0건. 시험으로 만든 결과가 섞여 있어 학습에 쓰기 어렵다
- **알려진 LLM 치우침**: 합성 평가에서 공개 문서를 올려 잡는 일이 있다(`report/` 비교분석: O 53건 중 18건). 판정기도 이를 배운다

## Constitution Check
| 원칙 | 정합 |
|---|---|
| settings.yaml 이 설정을 주도 | ✅ `CASCADE` 절, 기본 꺼짐, 모드는 `shadow` 만 |
| security.py 검사 | ✅ 새 입력 경로 없음. 임베딩 주소 검사 그대로 |
| logits 확률 유지 | ✅ LLM 확률 · 등급 그대로. 판정기 확률은 따로 적음 |
| 정책 · 모델 기록(MD-006) | ✅ 판정기 지문을 그림자 기록에. 등급에 영향이 없으므로 정책 판에는 넣지 않음 |
| 원문 미보관 | ✅ 숫자만 저장 |
| 주석 `[bong][날짜]` | ✅ `# [bong][YYYY-MM-DD] MD-020 …` |

## Project Structure
```
moai_decide/
├── config/settings.yaml                  # 고침: CASCADE 절
├── requirements-dev.txt                  # 고침: numpy (학습 도구만)
├── src/
│   ├── classifier/fast_classifier.py     # 새로: 판정기 읽기 · 계산 (표준 라이브러리)
│   └── server/
│       ├── cluster.py                    # 고침: 임베딩 만들기와 저장 나누기
│       ├── app.py                        # 고침: 그림자 기록 · 통계
│       └── schemas.py                    # 고침: processing.cascade
├── tools/
│   ├── fast_head_data.py                 # 새로: 자료 확인
│   └── fast_head_train.py                # 새로: 학습 · 측정
├── models/fast_head/                     # 새로: 판정기 파일 (git 에 올릴지는 자료 출처를 보고 정함)
└── tests/test_fast_classifier.py         # 새로
doc/경량판정기_사용설명서_YYYYMMDD.md · 경량판정기_그림자평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. **자료 계획**: 등급별 최소 수(추천: 학습 등급마다 500 · 측정 등급마다 150)와 모을 곳. 채우지 못하면 여기서 멈춘다.
2. **임베딩 시간**: 지금 임베딩 서버와 CPU 전용 환경에서 1,500자 한 건의 시간. CPU 에서 LLM 판정(약 0.4초, 짧은 글 p95 기준)보다 느리면 이 길의 이득은 LLM 서버 부하 감소뿐이다.
3. **판정기 모양**: 로지스틱 회귀와 가장 가까운 이웃(k=5)을 같은 자료로 견준다. 차이가 작으면 앞의 것.

## Phase 1: Design

### 판정기 파일 (`models/fast_head/<판>.json`)
```json
{"version": 1, "embed_model": "bge-m3", "dim": 1024,
 "labels": ["C", "S", "O"], "weights": [[…], […], […]], "bias": [0.1, 0.0, -0.1], "temperature": 1.3,
 "trained": {"count": {"C": 500, "S": 500, "O": 500}, "human_labeled": 120, "policy_version": "sha256:…", "at": "…"},
 "eval": {"count": {…}, "missed_c_at": {"0.95": 0}, "coverage_at": {"0.95": 0.41}}}
```
`temperature` 는 확률이 지나치게 확신하지 않게 학습용 일부로 맞춘다. 위 숫자는 모양을 보이는 예시다.

### 함수 계약
```python
FastClassifier.load(path, embed_model)->(FastClassifier | None, str)     # 모델 이름 · 차원이 다르면 None 과 까닭
classifier.predict(vector:array)->dict      # {'code','probs','would_confirm','elapsed_ms'}
#  would_confirm = 최고 등급이 C 가 아님 · 최고 확률 ≥ CONFIRM_THRESHOLD · P(C) < C_BLOCK_THRESHOLD
```
내적은 `math.sumprod` 를 쓴다(MD-013 과 같은 방식).

### 정답 고르기
1. `manual_override = 1` → `final_grade` 를 1.0 으로.
2. 그 밖 → `probs_json`(내용 판정 확률). `final_grade` 는 규칙 상향이 섞이므로 쓰지 않는다.
3. 같은 `content_sha256` 또는 `doc_id` 는 한 묶음으로 두고 묶음째 나눈다.

### 그림자 기록 · 통계
```json
"processing": {"cascade": {"mode": "shadow", "head": "a91c…", "code": "O", "probs": {"C": 0.01, "S": 0.03, "O": 0.96},
                           "would_confirm": true, "embed_ms": 38, "head_ms": 2, "skipped": ""}}
```
```
GET /triage/stats → "cascade": {"head": "a91c…", "seen": n, "would_confirm": n, "llm_c_in_confirm": n,
                                "human_checked": n, "human_c_in_confirm": n}
```
판정기 판마다 따로 센다. `llm_c_in_confirm` 이 하나라도 있으면 문서 ID 를 볼 수 있어야 한다.

### 설정
```yaml
# [bong][YYYY-MM-DD] MD-020 경량 1차 판정기 (기본 끔). 임베딩 서버 설정은 CLUSTER 절을 함께 씀
CASCADE:
  ENABLED: false
  MODE: "shadow"               # 1단계는 shadow 만. 다른 값이면 서버가 시작하지 않음
  HEAD_PATH: ""                # models/fast_head/<판>.json
  CONFIRM_THRESHOLD: 0.95
  C_BLOCK_THRESHOLD: 0.02
```
`CLUSTER.EMBED_ENABLED` 가 꺼져 있어도 그림자 모드는 임베딩을 만들지만 저장하지는 않는다.

### quickstart
```bash
cd moai_decide
.venv/bin/python -m unittest tests.test_fast_classifier tests.test_cluster tests.test_triage
.venv/bin/python tools/fast_head_data.py                      # 쓸 수 있는 자료 수 · 모자란 수
.venv/bin/python tools/fast_head_train.py --out models/fast_head/
```

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 로지스틱 회귀 한 층 | 자료가 적을 때 덜 외우고, 서버에 새 패키지가 없음 | MLP · onnxruntime — 자료가 늘면 검토 |
| 학습만 numpy | 서버 반입 검토를 늘리지 않음 | scikit-learn |
| 그림자 모드 | C 를 O 로 확정하면 사고. 먼저 센다 | 바로 캐스케이드 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 자료를 못 모아 진행이 안 됨 | US1 만으로 끝낼 수 있게 나눔. 모자라면 '보류'로 보고 |
| 같은 양식 문서로 정확도가 부풀음 | 묶음째 나누기, 출처별로 따로 재기 |
| LLM 의 치우침을 그대로 배움 | 사람 정답 대비를 따로 적고, 2단계 조건은 사람 정답으로만 |
| 임베딩 때문에 분류가 느려짐 | 시간을 결과에 남기고, 연달아 실패하면 쉬는 기존 규칙을 따름 |
