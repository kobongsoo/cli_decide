# Implementation Plan: MD-012 기록물 등록부 공개구분 점검 모드

- **Feature ID**: MD-012 · **Spec**: `specs/MD-012-registry-audit/spec.md`
- **작성일**: 2026-12-17 · **상태**: Draft
- **기준 커밋**: cli_decide `7fe02d4`

## Summary
등록부 CSV를 읽어 행마다 기대 등급(설정 대응표)을 만들고, 기존 분류 경로 `_classify_and_save()`(또는 `ResultStore.find_by_hash()` 재사용 결과)의 판정 등급 · 확률 · 세부 호수 추정(`ItemEstimator` → `rationale.estimated_item`)과 비교해 불일치 유형을 매긴다. 결과는 `audits` · `audit_items` 테이블에 따로 저장하고 `classify_results` 의 등급 · 검토 상태는 건드리지 않는다. 리포트는 `src/server/audit_report.py` 가 CSV/HTML로 만든다. 1차 판은 동기 API(`LIMITS.MAX_BATCH_SIZE` 행 이하)로 한다.

## Technical Context
- **언어 · 버전**: Python 3.12(서버 전용 `.venv`, 2026-12-17 3.9 에서 옮김), FastAPI(`src/server/app.py`), Pydantic v2 스키마(`src/server/schemas.py`)
- **의존성**: 표준 `csv` · `io` · `html` 만 사용(새 패키지 없음). CP949 처리는 `encoding` 시도 순서로 해결
- **저장소**: SQLite `data/moai_decide_results.db` — `result_store.py` 에 `audits` · `audit_items` 테이블 추가(자동 생성 · 마이그레이션 관례 그대로)
- **판정 재사용**: `_classify_and_save(request, batch_id=audit_id, content_sha256=…, history_cause="audit")`, `ResultStore.find_by_hash(content_sha256)`, 정책 지문 비교는 `policy_version` 컬럼(MD-006)
- **테스트**: pytest — `tests/test_audit.py`(판정 호출은 가짜 함수로 바꿔 끼움, LLM · VLM 서버 없이 실행), 표본 등록부 `tests/samples/audit/registry_sample.csv`
- **대상 환경**: macOS(M 시리즈) 로컬 서버, LLM 8082 · VLM 8085
- **성능 목표**: SC-003 — 새 판정은 판정 시간 합 + 10% 이내, 재사용 100행 5초 이내
- **제약**: 등급 변경 금지(FR-004), 입력 경로는 `validate_source_path()` 통과 필수(FR-005), 한 번 행 수 ≤ `AUDIT.MAX_ROWS`(기본 = `LIMITS.MAX_BATCH_SIZE` 100)

## Constitution Check
| 원칙 | 이 설계 |
|---|---|
| 설정 주도(settings.yaml · cso_policy.yaml) | 공개구분 표기 정규화 · 호수→등급 대응 · 행 상한 · 재사용 기본값을 `settings.yaml` 새 `AUDIT` 절에 둔다. 호수 범위는 `ItemEstimator.GRADE_ITEMS` · `cso_policy.yaml` 의 critical/secure items 와 같은 값을 쓴다. `AUDIT.ENABLED: false` 면 엔드포인트가 503 ✅ |
| security.py 검사 | 행마다 `validate_source_path(path, settings)` — 실패 행은 "판정 불가(경로 거부)". 리포트 저장 경로를 받으면 `is_output_dir_allowed()` ✅ |
| logits 확률 유지 | 판정 확률(`probs`) · 추정 호수 확률(`estimated_items`)을 그대로 audit_items 에 저장하고 리포트에 표시, 별도 임계 판정은 설정값(`AUDIT.MIN_GRADE_PROB`)으로만 ✅ |
| 판정 결과 불변 | 점검은 읽기 · 새 판정만. `review_status` · `manual_override` · 최종 등급을 쓰는 함수 호출 없음 — SC-002 로 시험 ✅ |
| `[bong][2026-12-17]` 주석 관례 | 새 함수 · 설정 · 컬럼마다 `# [bong][2026-12-17] MD-012 …` 주석 ✅ |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # [수정] AUDIT 절 추가 (ENABLED, MAX_ROWS, REUSE_EXISTING, ENCODINGS, DISCLOSURE_MAP, ITEM_TO_GRADE, MIN_GRADE_PROB)
├── src/server/
│   ├── audit.py                         # [신규] 등록부 읽기 · 정규화 · 기대 등급 · 비교(compare_row) · 점검 실행(run_audit)
│   ├── audit_report.py                  # [신규] CSV · HTML 리포트 (유형별 건수, 호수 분포, 행별 근거)
│   ├── schemas.py                       # [수정] AuditRequest · AuditItem · AuditResponse
│   ├── result_store.py                  # [수정] audits · audit_items 테이블, save_audit · get_audit · list_audit_items
│   └── app.py                           # [수정] POST /audit/batch, GET /audit/{audit_id}, GET /audit/{audit_id}/report?format=csv|html
└── tests/
    ├── test_audit.py                    # [신규] 정규화 · 대응 · 비교 · 불변 · 재사용 · 리포트 합계
    └── samples/audit/registry_sample.csv # [신규] 표본 등록부 (UTF-8 · CP949 각 1개)
```

## Phase 0: Research
| 결정 | 근거 | 대안 |
|---|---|---|
| 판정은 `_classify_and_save()` 재사용, `batch_id=audit_id` | 배치 · 비동기 · 재분류가 모두 같은 함수로 저장 → 결과 형식 · 정책 지문 · 세부 호수 추정이 자동으로 따라옴 | `/classify/batch` HTTP 내부 호출(중복 직렬화, 오류 처리 이중) |
| 점검 결과는 별도 `audit_items` 테이블 | `classify_results` 에 등록부 값을 넣으면 판정 결과와 섞여 FR-004 위반 위험 · 통계 오염 | `classify_results` 에 audit 컬럼 추가 |
| 공개구분 대응은 설정(DISCLOSURE_MAP · ITEM_TO_GRADE) | 기관마다 표기 · 부분공개 해석이 다름(NEEDS CLARIFICATION 2) | 코드 상수 |
| 불일치 유형 우선순위: 과소 공개구분 의심 > 호수 불일치 > 과대 비공개 의심 > 해석 불가 > 판정 불가 | 정보 유출 위험(과소 분류)이 가장 큼 — MD-003 의 하향 승인 원칙과 같은 방향 | 단순 일치/불일치 |
| 재사용 조건: 같은 `content_sha256` + 같은 `policy_version` + status=success | MD-006 지문으로 "같은 기준의 판정"을 보장 | 경로만 같으면 재사용(내용 변경 놓침) |
| 1차 동기, 상한 100행 | `/classify/batch` 의 `MAX_BATCH_SIZE` 와 같은 운영 감각, 작업 큐(MD-001)는 대량 수요 확인 후 | 처음부터 `job_queue` 사용 |

## Phase 1: Design

### data-model
- `audits(audit_id TEXT PK, registry_name TEXT, total INT, policy_version TEXT, counts_json TEXT, options_json TEXT, created_at TEXT)`
- `audit_items(id INTEGER PK, audit_id TEXT, row_no INT, input_path TEXT, register_no TEXT, title TEXT, disclosure_raw TEXT, disclosure_norm TEXT, register_items TEXT, expected_grade TEXT, request_id TEXT, judged_grade TEXT, judged_prob REAL, estimated_item TEXT, estimated_prob REAL, mismatch_type TEXT, reused INT, reason TEXT)` — 인덱스 `audit_id`
- 불일치 유형 코드: `match` · `under_disclosure`(등록부보다 판정이 높음) · `over_restriction`(판정이 낮음) · `item_mismatch` · `register_unparsed` · `judge_failed`

### API 계약
- `POST /audit/batch` (multipart: `file`=CSV, `registry_name`, `reuse_existing`(기본 `AUDIT.REUSE_EXISTING`), `parallel`(1~10)) 또는 JSON `{rows:[{path, disclosure, items, register_no, title}], …}`
  → `200 {audit_id, total, counts:{match, under_disclosure, …}, reused, elapsed_ms, items:[AuditItem…]}` · `400` 열 누락 · 행 수 초과 · `503` `AUDIT.ENABLED=false`
- `GET /audit/{audit_id}` → 위와 같은 형식(items 는 `limit` 로 자름)
- `GET /audit/{audit_id}/report?format=csv|html` → `text/csv; charset=utf-8-sig` / `text/html`

### settings.yaml (예)
```yaml
# [bong][2026-12-17] MD-012 기록물 등록부 공개구분 점검 (등급은 바꾸지 않음)
AUDIT:
  ENABLED: true
  MAX_ROWS: 100
  REUSE_EXISTING: true
  ENCODINGS: ["utf-8-sig", "cp949"]
  COLUMNS: {path: ["경로", "path"], disclosure: ["공개구분"], items: ["비공개호수", "호수"], register_no: ["등록번호"], title: ["제목"]}
  DISCLOSURE_MAP: {"공개": "public", "부분공개": "partial", "부분 공개": "partial", "비공개": "private"}
  ITEM_TO_GRADE: {"1": "C", "2": "C", "3": "C", "4": "C", "5": "S", "6": "S", "7": "S", "8": "S"}
  PARTIAL_WITHOUT_ITEM: "unparsed"   # 또는 "S"
  MIN_GRADE_PROB: 0.0                # 이 확률 미만 판정은 '참고' 표시만
```

### quickstart (검증 절차)
1. `pytest tests/test_audit.py -q` — 판정 함수 가짜로, 표본 20행의 유형별 건수가 기대값과 같다.
2. 서버를 띄우고 `curl -F file=@tests/samples/audit/registry_sample.csv -F registry_name=sample http://localhost:<port>/audit/batch` → counts 확인.
3. 같은 명령을 다시 실행 → `reused == total`.
4. `GET /audit/{id}/report?format=html` 을 브라우저에서 열어 유형별 표 · 과소 의심 먼저 표시 확인.
5. 실행 전후 `SELECT request_id, label, review_status FROM classify_results` 비교 → 기존 행 변화 0(SC-002).

## Complexity Tracking
| 항목 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 별도 테이블 2개 | 판정 결과 불변 · 점검 재조회 | 응답만 돌려주면 리포트 재생성 · 회의 자료 재출력 불가 |
| CSV 인코딩 · 열 이름 별칭 | 기관 등록부는 CP949 · 열 이름이 제각각 | 단일 형식 강제 시 현장 사용 불가 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 등록부 샘플 미확보로 SC-001 검증 불가 | 공개 판례 · 서울시 공개 목록으로 표본 50행을 먼저 만들고, 고객 샘플 확보 시 재측정 |
| 호수 추정 오류(정답 86%)를 불일치로 과다 보고 | 호수 불일치는 등급 일치 행에서만, coverage 낮으면 "참고 불가", 리포트에 "참고용" 문구(FR-009) |
| 100행 동기 처리 시 요청 시간 초과 | `parallel` 옵션 · 재사용 기본 켬, 대량은 2차에 `job_queue` 로 이전 |
| 등록부 경로가 허용 폴더 밖 | 행 단위 "판정 불가(경로 거부)"로 처리하고 리포트 상단에 건수 표시 |
