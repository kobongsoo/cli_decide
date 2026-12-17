# Implementation Plan: MD-007 문서 ID 기준 등급 조회 API

- **Feature ID**: MD-007 · **Spec**: `specs/MD-007-grades-lookup-api/spec.md`
- **작성일**: 2026-12-17 · **상태**: Draft
- **기준 커밋**: 7fe02d4 (cli_decide, 코드는 `moai_decide/` 아래)

## Summary
`GET /grades?doc_ids=a,b,c`(긴 목록은 `POST /grades/lookup` 본문)를 추가해 문서 ID마다 최신 분류 결과의 유효 등급·정책 버전·판정 시각·검토 상태와 외부 AI 전송 허용 여부를 돌려준다. 데이터는 이미 있는 `classify_results`(doc_id·final_grade·manual_override·review_status·policy_version)를 `idx_doc_id`로 읽기만 한다. 허용 규칙은 `settings.yaml`의 새 `GRADES_API` 섹션으로 설정한다. moaiplatform 인덱서 반영과 외부 AI 프록시는 계약 문서(`doc/MD-007_등급조회_연동계약.md`)만 만든다. 공수 2MD.

## Technical Context
- **언어·버전**: Python 3.12(서버 전용 `.venv`, 2026-12-17 3.9 에서 옮김), FastAPI + pydantic(기존 `src/server/app.py`, `schemas.py`)
- **의존성**: 새 패키지 없음 (sqlite3 표준 라이브러리)
- **저장소**: SQLite `data/moai_decide_results.db`, 테이블 `classify_results` (스키마 변경 없음, 기존 `idx_doc_id` 사용)
- **테스트**: pytest, `tests/test_grades_api.py` 신설 — 임시 DB에 `ResultStore.save_result`로 행을 넣고 FastAPI `TestClient`로 호출 (기존 `tests/test_triage.py`·`test_async_jobs.py` 방식)
- **대상 환경**: macOS(mlx) 개발 서버, 고객사 온프레미스 리눅스
- **성능 목표**: doc_id 100건 p95 ≤ 200ms (쿼리 1회, `IN (...)` + 문서별 MAX(id))
- **제약**: LLM·VLM 호출 없음(조회 전용), API 키 검사는 기존 전역 `_verify_api_key` 의존성 그대로, 응답 등급 필드는 MD-001 콜백(`callback.build_payload`)의 `result.code`·`policy_version`과 같은 의미

## Constitution Check (moai_decide 원칙)
| 원칙 | 정합 여부 |
|---|---|
| 설정 주도(settings.yaml·cso_policy.yaml) | ✅ `GRADES_API.ENABLED`·`MAX_IDS`·`AI_ALLOWED_GRADES`·`BLOCK_WHEN_REVIEW_PENDING`를 settings.yaml에 둔다. 등급 정의는 cso_policy.yaml 그대로. |
| security.py 검사 | ✅ 경로 입력이 없으므로 `validate_source_path` 불필요. API 키는 전역 `_verify_api_key`. doc_id 길이·개수 상한으로 남용 방지. |
| logits 확률 유지 | ✅ 판정 경로를 바꾸지 않음. 응답에 `confidence`(저장된 값)만 그대로 싣는다. |
| 사람 확정 우선(MD-003) | ✅ 최신 행의 `final_grade`가 이미 `find_manual_override` 결과를 반영. `manual_override`를 그대로 노출. |
| 과소 분류 방지 | ✅ 검토 대기면 `provisional_grade`(높은 쪽)를 쓰고 AI 전송은 거부. 결과 없음도 거부. |
| `[bong][날짜]` 주석 관례 | ✅ 새 함수·설정에 `# [bong][2026-12-17] MD-007 …` 주석. |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # [수정] GRADES_API 섹션 추가
├── src/server/
│   ├── result_store.py                  # [수정] get_latest_by_doc_ids(doc_ids) 추가 (읽기 전용)
│   ├── grades.py                        # [신규] effective_grade(row), ai_gate(row, settings), build_grade_entry(...)
│   ├── schemas.py                       # [수정] GradeEntry, GradesResponse, GradesLookupRequest
│   └── app.py                           # [수정] GET /grades, POST /grades/lookup
├── tests/test_grades_api.py             # [신규] US1·US2·US3 테스트
└── doc/MD-007_등급조회_연동계약.md       # [신규] 인덱서·AI 프록시 계약 (범위 밖 작업의 기준)
```

## Phase 0 Research
| 결정 | 근거 | 대안 |
|---|---|---|
| 조회는 doc_id별 `MAX(id)` 최신 1건 | `list_latest_results`와 같은 기준(가장 나중에 저장한 결과). 재분류·사람 검토 모두 새 행 또는 최신 행 갱신으로 반영됨 | created_at 기준 → 같은 초 충돌 가능 |
| 유효 등급 = `final_grade` → 없으면 `code` | MD-003에서 final_grade가 '지금 최종 등급', 트리아지 전 결과는 NULL | label 필드 사용 → 표시용 문자열이라 부적합 |
| 검토 대기 시 등급 = max(final, provisional) | provisional_grade는 '판정·상향 위험 중 높은 쪽' — 과소 분류 방지 | final만 → 검토 대기 중 C 위험 문서가 O로 보일 수 있음 |
| GET + POST 둘 다 | GET은 소수 ID·캐시 친화, URL 길이 한계 때문에 대량은 POST | POST만 → 인덱서 디버깅이 불편 |
| 1단계 AI 허용 등급 고정 `["O"]`(설정값) | 백로그 원문 'O만 허용', 기관별 차이는 미확인(NEEDS CLARIFICATION) | 사용자 권한까지 판단 → 소비 측 책임, 범위 초과 |
| 푸시(등급 변경 알림)는 하지 않음 | 1단계 2MD 범위. 사람 검토로 등급이 바뀌면 소비 측이 주기 조회 | 검토 후 콜백 재전송 → MD-001 콜백 의미 변경, 2단계 후보 |

## Phase 1 Design

### Data model (응답 항목 `GradeEntry`)
| 필드 | 형 | 설명 |
|---|---|---|
| doc_id | str | 요청한 문서 ID |
| status | `found`·`not_found`·`error` | 결과 없음 / 최신 결과가 실패 |
| grade | `C`·`S`·`O`·null | 유효 등급 |
| grade_source | str·null | `classify`·`manual`·`business_default`(기존 `grade_source` 컬럼) |
| manual_override | bool | 사람 확정 여부 |
| review_status | str·null | auto_confirmed·needs_review·reviewed·pending_approval |
| confidence | float·null | 저장된 최고 확률 |
| policy_version | str·null | 정책 묶음 지문 (콜백과 같은 값) |
| classified_at | str | 결과 created_at |
| request_id | str·null | 상세 조회용 (`GET /results/{request_id}`) |
| ai_allowed | bool | 외부 AI 전송 허용 |
| ai_reason | str | `grade_o`·`grade_not_o`·`review_pending`·`not_classified`·`classify_failed` |

### API 계약
- `GET /grades?doc_ids=D1,D2,D3` → 200 `{"count":3, "max_ids":500, "items":[GradeEntry…]}` (요청 순서 유지, 중복 제거)
- `POST /grades/lookup` 본문 `{"doc_ids":["D1",…]}` → 같은 응답
- 400: ID 0개·상한 초과·ID 길이 > 256 / 401: API 키 / 503: `GRADES_API.ENABLED=false`
- settings.yaml:
```yaml
# [bong][2026-12-17] MD-007 문서 ID 기준 등급 조회 (RAG·AI 활용 등급 게이트 1단계)
GRADES_API:
  ENABLED: true
  MAX_IDS: 500                     # 한 요청의 최대 문서 ID 수
  AI_ALLOWED_GRADES: ["O"]         # 외부 AI 전송 허용 등급
  BLOCK_WHEN_REVIEW_PENDING: true  # needs_review·pending_approval 이면 허용 등급이어도 거부
```

### Quickstart (검증 절차)
1. `ASYNC.ENABLED: true`로 서버 실행, `POST /classify/async`로 doc_id `T-1`(O 문서)·`T-2`(C 문서) 분류.
2. `curl -H "X-API-Key: …" "http://localhost:8000/grades?doc_ids=T-1,T-2,NOPE"` → T-1 `O/ai_allowed:true`, T-2 `C/false`, NOPE `not_found/false`.
3. `POST /results/{T-1 request_id}/review`로 S로 상향 → 다시 조회해 `S`, `manual_override:true`, `ai_allowed:false`.
4. `pytest tests/test_grades_api.py -q` 통과.

## Complexity Tracking
| 항목 | 이유 |
|---|---|
| 새 모듈 `grades.py` | 유효 등급·AI 허용 규칙을 app.py(3,700줄+)에서 분리해 단위 테스트 가능하게 |
| GET·POST 두 엔드포인트 | URL 길이 한계 회피, 같은 내부 함수 공유라 추가 복잡도 작음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 사람 검토 후 등급 변경이 소비 측에 늦게 반영 | 계약 문서에 '색인·전송 직전 조회' 원칙 명시, 2단계에서 변경 알림 검토 |
| doc_id 없는 결과(경로 입력)는 조회 불가 | 계약 문서에 '등급 게이트 대상은 doc_id 필수' 명시, 응답 `not_found` |
| 대량 조회 시 SQLite 잠금 | 읽기 전용 쿼리 1회, `MAX_IDS` 상한, 분류 워커와 같은 연결 설정 유지 |
| 콜백과 필드 불일치 | US3 테스트로 콜백 본문과 조회 값을 자동 비교 |
