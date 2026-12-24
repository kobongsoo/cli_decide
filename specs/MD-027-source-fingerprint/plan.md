# Implementation Plan: MD-027 기밀 원본 지문 등록 + 파생 문서 등급 상속

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-027 · **스펙**: `spec.md`

## Phase 0 결과 (2026-12-22 구현 때 정함 — 아래 본문과 다르면 이 절이 맞음)

측정값은 `doc/원본지문_평가보고서_20261222.md`. 조각 크기와 문턱은 tune 묶음으로만 정하고 eval 묶음으로 쟀다.

| 항목 | 계획 | 구현 | 까닭 |
|---|---|---|---|
| 지문 방식 | MinHash 128 + LSH 32×4 | **해시 표본 스케치**(조각 해시 중 4로 나눠떨어지는 것만 보관) + 메모리 색인 전수 조회 | LSH 는 발췌본 0/10, 전체 27/40 만 찾음(Jaccard 가 낮아 후보에서 빠짐). 스케치는 40/40, 오차 평균 0.012, 조회 p95 15.5ms |
| 해시 | hashlib | 비밀값을 섞은 blake2b 48비트. `HASH_KEY`(환경변수)는 DB 밖에 둠 | 짧은 조각은 추측해 넣어 맞혀 볼 수 있음 |
| 정규화 | NFC · 공백 압축 | NFKC · 소문자 · 글자와 숫자만 남김 | 제목 · 서식 변경본 포함률 약 0.51 → 0.83 (5글자, tune) |
| 조각 크기 | 5글자 | **7글자** | 문턱 0.3 에서 무관 문서 오탐 5글자 20건 · 6글자 7건 · 7글자 0건 (양식 제외 전 / tune 정확 계산) |
| 문턱 | 0.3 | 0.3 그대로 | 낱말 30% 를 바꿔도 잡음 |
| 저장 위치 | 결과 DB 또는 별도 | 별도 `data/fingerprints.db` (600, secure_delete) | 백업 · 지우기를 따로 |
| 등급 순서 | 조사 | 업무 기본등급 → 탐지기 → 이미지 예시 → **원본 지문** → 문서유형 힌트 → 트리아지 | 모두 상향만이라 최종 등급은 순서와 무관하고, 마지막으로 올린 것이 `grade_source` |

- 설정 : `NUM_PERM` · `LSH_BANDS` 는 없음. `HASH_KEY` · `SAMPLE_MODULUS` · `MAX_PAGES` 를 더함.
- DB : `fingerprint_bands` 표 없음. `signature` 대신 `sketch`(48비트 해시를 8바이트 정수로 나열), 비밀값 확인용 `fingerprint_meta` 표를 더함.
- 시험 : pytest 가 아니라 unittest. 트리아지 · 정책 지문 시험도 `tests/test_fingerprint.py` 에 모음.

## Summary
표준 라이브러리만으로 문자 5-gram shingle → MinHash(128) → LSH 밴드를 만드는 `src/policy/fingerprint.py` 와, 지문 · 이력을 SQLite 에 두는 `src/server/fingerprint_store.py` 를 만든다. 관리 API 는 탐지기(MD-021)와 같은 '등록 → 승인 → 사용 · 끄기 · 이력' 모양이다. 문서 분류 때 전체 글로 조회해 포함률이 문턱 이상이면 **최종 등급만** 원본 등급 이상으로 올리고(`grade_source: fingerprint`), 트리아지 검토 목록에 보낸다. 기본 꺼짐.
- 공수: 지문 계산 1MD, 저장 · API 1.5MD, 분류 연결 1MD, 평가셋 · 측정 1.5MD → **5MD** (+ MD-026 의 전체 글 추출이 없으면 0.5MD).

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2, sqlite3 · hashlib (새 패키지 없음)
- **재사용**:
  - `src/server/detectors.py` — `DetectorStore`(SQLite 테이블 · 상태 · 이력 · 잠금), `judge_warnings` 방식의 경고 코드, API 구성(app.py 4166~4241행 `/detectors*`). → 같은 모양의 `FingerprintStore`.
  - `src/server/result_store.py` — `detectors` · `detector_history` 테이블을 만든 방식(같은 DB 파일 또는 `FINGERPRINT.DB_PATH` 별도 파일 — Phase 0 결정, 추천: 별도 파일).
  - `src/server/triage.py` — `REVIEW_REASONS_BY_RISK` · `higher_grade` · `REVIEW_DETECTOR_RAISE` 처리 → `fingerprint_raise` 사유 · `REVIEW_FINGERPRINT_RAISE` 설정.
  - `src/server/app.py` — `_classify_document` 의 업무 기본등급 · 탐지기 상향이 `final_grade` · `grade_source` 를 정하는 자리(같은 우선순위 규칙에 fingerprint 를 끼움), `_g_policy_registry`.
  - `src/extractor/text_extractor.py` — 전체 글 추출(MD-026 `keep_spans=True` 또는 `max_chars=0`).
  - `src/server/schemas.py` — `grade_source` 설명에 fingerprint 추가, 새 `fingerprint` 칸, 관리 API 모델.
- **포함률 추정**: 원본 서명 S_a, 새 문서 서명 S_b 로 Jaccard J 추정 → 포함률 C(b⊂a) ≈ J·(|a|+|b|)/((1+J)·|b|) (shingle 수 |a| · |b| 는 저장). Phase 0 에서 정확 계산(작은 표본)과 비교해 오차 확인.
- **테스트**: pytest — `tests/test_fingerprint.py`(새), `tests/test_triage.py` · `tests/test_policy_version.py` · `tests/test_detectors.py` 회귀. 파생본 평가셋 생성 `tests/make_fingerprint_samples.py`.
- **성능 목표**: 지문 1,000개 · 문서 3만 자에서 조회 p95 50ms(SC-003).

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml · 정책 파일 설정 주도 | ✅ 새 `FINGERPRINT` 절(ENABLED=false), 공통 문구는 별도 YAML |
| security.py 검사 | ✅ 등록 경로는 `/classify` 와 같은 경로 검사 · 다운로드 상한 사용, request_id 등록은 기존 결과만 |
| logits 확률 유지 | ✅ `code` · `probs` · `confidence` 그대로, 최종 등급(final_grade)만 상향 |
| 정책 지문(MD-006) | ✅ active 지문 목록 지문 등록 — 등록 · 끄기 뒤 재분류 대상 구분 |
| 원문 미보관 | ✅ 해시 숫자만 저장(SC-004 시험) |
| 사람 승인(MD-003) | ✅ 등록은 pending → 다른 사람 승인 뒤 사용, 상향 결과는 검토 목록 |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-22] MD-027 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml                     # FINGERPRINT 절, TRIAGE.REVIEW_FINGERPRINT_RAISE
│   └── fingerprint_boilerplate.yaml      # 새: 공통 문구(공문 머리 · 표준 조항) 예시
├── src/
│   ├── policy/fingerprint.py             # 새: normalize · shingles · minhash · lsh_keys · estimate(jaccard, containment)
│   └── server/
│       ├── fingerprint_store.py          # 새: FingerprintStore (등록 · 승인 · 끄기 · 지우기 · 이력 · LSH 조회)
│       ├── app.py                        # /fingerprints* API, _classify_document 에 조회 · 상향, 정책 지문 등록
│       ├── schemas.py                    # fingerprint 칸, 관리 API 모델, grade_source 설명
│       └── triage.py                     # fingerprint_raise
├── tests/
│   ├── test_fingerprint.py               # 새
│   └── make_fingerprint_samples.py       # 새: 원본 10 × 변형 4 + 무관 100(양식 공유 30)
└── tools/measure_fingerprint.py          # SC-001~003 측정
doc/
├── 원본지문_사용설명서_YYYYMMDD.md
└── 원본지문_평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. 정규화 규칙(NFC · 공백 압축 · 머리글 제거)과 shingle 크기(4 · 5 · 6자)별 변형 4종 · 양식 공유 문서의 포함률 분포(작은 표본, 정확 계산).
2. MinHash 128 · LSH 밴드 구성(예: 32×4)에서 포함률 0.3 문서가 후보에 들어올 확률 — 놓침이 크면 밴드 조정 또는 '후보 없을 때 전수 비교(지문 수가 적을 때)'.
3. 저장 위치(결과 DB 와 같은 파일 vs 별도) · 백업 정책.
4. 업무 기본등급 · 탐지기 · 이미지 예시 상향과의 우선순위 — 지금 `grade_source` 를 정하는 순서 확인.

## Phase 1: Design
### data-model (SQLite, `data/fingerprints.db`)
```sql
CREATE TABLE fingerprints (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, grade TEXT NOT NULL, reason TEXT,
  status TEXT NOT NULL,              -- pending_approval | active | disabled
  signature BLOB NOT NULL,           -- 128 x uint32 (해시 숫자만)
  shingle_count INTEGER NOT NULL, source_sha256 TEXT, source_kind TEXT,  -- text | ocr
  registered_by TEXT, approved_by TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE fingerprint_bands (band INTEGER, key TEXT, fp_id TEXT);   -- LSH 조회
CREATE TABLE fingerprint_history (id INTEGER PRIMARY KEY AUTOINCREMENT, fp_id TEXT, action TEXT, actor TEXT, reason TEXT, at TEXT);
```
### API 계약
```
POST   /fingerprints                 {path | request_id, name, grade: C|S, reason, registered_by} → {id, status, shingle_count, source_kind}
POST   /fingerprints/{id}/approve    {approver}
POST   /fingerprints/{id}/test       {paths:[…]} | {sample: N}   → [{path, containment, jaccard, over}], warnings
POST   /fingerprints/{id}/disable    {actor, reason}
DELETE /fingerprints/{id}            {actor, reason}   # 서명 · 밴드 삭제, 이력은 남김
GET    /fingerprints                 ?status=
GET    /fingerprints/{id}/history
```
### 분류 응답 (상향했을 때)
```json
"final_grade": "C", "grade_source": "fingerprint",
"fingerprint": {"id": "fp_7c1e", "name": "2027 사업계획 원본", "grade": "C", "containment": 0.71, "jaccard": 0.48, "others": []},
"review_status": "needs_review", "review_reason": "fingerprint_raise"
```
### 설정
```yaml
# [bong][2026-12-22] MD-027 기밀 원본 지문 (기본 끔)
FINGERPRINT:
  ENABLED: false
  DB_PATH: "data/fingerprints.db"
  SHINGLE_CHARS: 5
  NUM_PERM: 128
  LSH_BANDS: 32
  MATCH_CONTAINMENT: 0.3
  MIN_CHARS: 300
  BOILERPLATE_FILE: "config/fingerprint_boilerplate.yaml"
  REQUIRE_SEPARATE_APPROVER: true
```
### quickstart
1. `pytest tests/test_fingerprint.py tests/test_triage.py tests/test_policy_version.py tests/test_detectors.py`
2. `python tests/make_fingerprint_samples.py` → 원본 10 · 파생 40 · 무관 100
3. 서버에서 원본 10건 등록 · 승인 → 파생 40 · 무관 100 분류 → `python tools/measure_fingerprint.py` (SC-001 · SC-002 · SC-003)
4. `sqlite3 data/fingerprints.db .dump | grep -c '[가-힣]'` 이 이름 · 사유 칸 말고 0(SC-004)

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 표준 라이브러리 MinHash | 새 의존성 · 반입 검토 없음, 규모 수천 건 | datasketch(MIT) — 2단계 |
| 포함률로 판정 | 발췌본은 Jaccard 가 낮음 | Jaccard 문턱 |
| 최종 등급만 상향 | logits 확률 유지 원칙, 검토로 사람 확인 | 확률을 원본 등급으로 덮기 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 공통 양식 오탐 | 공통 문구 제외 · MIN_CHARS · 등록 전 /test 경고 · 상향 결과 전부 검토 |
| 지문 등록 남용(아무 문서나 C) | 승인자 분리 · 이력 · policy_version 변경으로 감사 |
| 긴 문서 앞부분만 추출돼 지문이 부실 | 전체 글 추출(MD-026 공용) 사용, 등록 응답에 shingle 수 표시 |
| OCR 오차로 놓침 | source_kind 표시, OCR 원본은 문턱을 따로(2단계) |
