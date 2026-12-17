# Implementation Plan: MD-015 정보시스템 단위 등급 집계·N2SF 리포트

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17 · **Spec**: `specs/MD-015-n2sf-system-report/spec.md`

## Summary
요청 옵션에 `system_id`·`repository` 태그를 추가하고(`ClassifyOptions`), `classify_results`에 같은 이름의 컬럼을 `ADDED_COLUMNS` 자동 마이그레이션으로 붙인다. 집계는 MD-006의 "문서 단위 최신 결과"(`list_latest_results`와 같은 `MAX(id) GROUP BY COALESCE(doc_id, 'path:'||input_path)`) 위에서 SQL로 계산한다. 하향 이력은 MD-003 `review_history`와 MD-006 `grade_history`를 묶어 보여 준다. 리포트는 새 모듈 `src/server/report_n2sf.py`에서 JSON → HTML(문자열 템플릿, 외부 자원 없음)/CSV로 만든다. hwpx는 범위 밖.

## Technical Context
- **언어·버전**: Python 3.12(서버 전용 `.venv`, 2026-12-17 3.9 에서 옮김), FastAPI·Pydantic v2
- **의존성**: 추가 없음(표준 `csv`, `html`, `io`, `sqlite3`)
- **저장소**: SQLite `data/moai_decide_results.db` — `classify_results`(+2컬럼·인덱스), 기존 `review_history`, `grade_history`
- **테스트**: pytest, `tests/test_n2sf_report.py` 신설(임시 DB에 `ResultStore.save_result`로 시험 데이터 주입 → 집계·리포트 검증), FastAPI `TestClient`로 엔드포인트
- **대상 환경**: 맥북(M 시리즈, mlx LLM 8082) 및 고객사 온프레미스 리눅스
- **성능 목표**: 10만 건 JSON p95 ≤ 2초, HTML ≤ 5초(SC-002)
- **제약**: 등급 판정 로직·logits 확률은 건드리지 않는다. 리포트는 읽기 전용(P3 태그 일괄 지정 제외).

## Constitution Check (moai_decide 원칙)
| 원칙 | 정합 여부 |
|---|---|
| 설정 주도(`settings.yaml`·`cso_policy.yaml`) | ✅ 새 절 `REPORT_N2SF`(SAMPLE_PER_GRADE, MAX_HISTORY, ORG_NAME, PENDING_POLICY)로 표본 수·이력 상한·미확정 처리 방식 조절. 판정 정책 파일은 변경 없음 |
| `security.py` 검사 | ✅ 리포트 라우트도 앱 공통 `dependencies=[Depends(_verify_api_key)]` 아래. 태그 값은 Pydantic `pattern`/길이 제한으로 검증(경로로 쓰지 않음). HTML 출력은 `html.escape` |
| logits 확률 유지 | ✅ 표본 정렬·표시에 저장된 `confidence`/`probs_json` 그대로 사용, 재계산 없음 |
| 기존 동작 불변 | ✅ 태그는 선택 항목(기본 None), 컬럼은 `_add_missing_columns`로만 추가 |
| `[bong][날짜]` 주석 관례 | ✅ 모든 수정 지점에 `# [bong][2026-12-xx] MD-015 …` |
| MD-006 재분류 호환 | ✅ 태그가 `options_json`에 함께 저장되므로 `/reclassify`가 같은 옵션으로 다시 보내면 자동 유지 |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # 수정: REPORT_N2SF 절 추가
├── src/server/
│   ├── schemas.py                       # 수정: ClassifyOptions.system_id·repository, N2sfReport* 응답 모델, TagAssignRequest(P3)
│   ├── result_store.py                  # 수정: ADDED_COLUMNS(+system_id, repository)·ADDED_INDEX_SQL, save_result 저장,
│   │                                    #       get_system_summary(), get_system_aggregate(), get_grade_samples(),
│   │                                    #       get_lowering_history(), assign_tags()(P3)
│   ├── report_n2sf.py                   # 신설: build_report(store, system_id, since, until) → dict, render_html(), render_csv()
│   └── app.py                           # 수정: 분류 저장부에서 options 태그 전달, GET /reports/n2sf, POST /reports/tags(P3)
└── tests/
    └── test_n2sf_report.py              # 신설
```

## Phase 0: Research
| 결정 | 근거 | 검토한 대안 |
|---|---|---|
| 태그를 **전용 컬럼**으로 저장(+ options_json에도 남음) | GROUP BY·인덱스가 필요. options_json에서 JSON 파싱 집계는 10만 건에서 느림 | options_json만 사용(json_extract) — 인덱스 불가 |
| 집계 기준 = **문서 단위 최신 결과** | MD-006 `list_latest_results`와 같은 정의라 리포트와 변경 이력이 어긋나지 않음 | 모든 결과 행 집계 — 재분류 때마다 중복 계산 |
| 현재 등급 = `final_grade` → 없으면 `code` | MD-003·MD-005에서 최종 등급을 `final_grade`에 둠 | `code`만 — 사람 검토 반영 안 됨 |
| 미확정(needs_review·pending_approval)은 `provisional_grade`로 최고 등급 계산(설정 `PENDING_POLICY: provisional`) | 과소분류 방지(KISA 하향 유인 우려). 잠정 등급은 판정·상향 위험 중 높은 쪽 | 미확정 제외 — 시스템 등급이 낮게 나올 위험 |
| 하향 이력 = `review_history`(action ∈ downgrade, approve·reject, request_downgrade) ∪ `grade_history`(to < from) | 두 경로(사람·정책/모델 변경) 모두 하향을 만든다 | grade_history만 — 승인 요청·거절 누락 |
| HTML은 문자열 템플릿(f-string + `html.escape`) | 의존성 없음, 단일 파일 제출 용이 | Jinja2 — 의존성 추가 |
| CSV는 UTF-8 BOM | 한글 엑셀 호환 | UTF-8만 — 엑셀에서 깨짐 |

## Phase 1: Design

### data-model
- `classify_results` 추가 컬럼: `system_id TEXT`, `repository TEXT`; 인덱스 `idx_system_id ON classify_results(system_id)`.
- 집계 SQL(개념):
  ```sql
  WITH latest AS (SELECT * FROM classify_results WHERE id IN (
      SELECT MAX(id) FROM classify_results GROUP BY COALESCE(doc_id, 'path:' || input_path)))
  SELECT COALESCE(system_id,'(미지정)') AS sid,
         CASE WHEN review_status IN ('needs_review','pending_approval') THEN COALESCE(provisional_grade, final_grade, code)
              ELSE COALESCE(final_grade, code) END AS grade, status, review_status, doc_id IS NULL AS key_weak
  FROM latest WHERE (:sid IS NULL OR system_id = :sid) AND created_at BETWEEN :since AND :until
  ```
- 등급 순위는 `result_store.GRADE_RANK`(O 1 < S 2 < C 3) 재사용.

### API 계약
- `GET /reports/n2sf` (system_id 없음) → `{"systems":[{"system_id","total","by_grade":{"C","S","O"},"candidate_grade","pending","failed"}], "generated_at"}`
- `GET /reports/n2sf?system_id=HR-01[&repository=][&since=&until=][&format=json|html|csv][&samples=10]`
  - JSON: `{"system_id","period":{"since","until"},"generated_at","summary":{"total","by_grade","ratio","candidate_grade","pending","failed","key_weak","by_review_status","repositories":{…}},"samples":{"C":[…],"S":[…]},"lowering":[{"doc_key","from_grade","to_grade","cause","reason","actor","created_at"}],"policy":{"versions":{policy_version: n},"models":{…}}}`
  - HTML: `text/html; charset=utf-8`, 파일명 `n2sf_{system_id}_{YYYYMMDD}.html`(Content-Disposition)
  - CSV: 문서 단위 행 `doc_key,input_path,repository,grade,review_status,confidence,primary_reason,keywords,estimated_item,policy_version,created_at`
- `POST /reports/tags` (P3): `{"path_prefix"?: str, "doc_ids"?: [str], "system_id": str, "repository"?: str, "dry_run": bool}` → `{"matched","updated"}`
- 태그 검증: `pattern=r"^[0-9A-Za-z가-힣._:/-]{1,100}$"`.

### quickstart (검증 절차)
1. 서버 시작 → 로그에 `*ResultStore=>컬럼 추가: system_id`, `repository`.
2. `curl -X POST /classify -d '{"source_type":"document","path":".../c_sample.pdf","options":{"system_id":"HR-01","repository":"nas1"}}'` (O·S 샘플도 같은 시스템으로 2건 더)
3. `curl '/reports/n2sf?system_id=HR-01'` → candidate_grade = 가장 높은 등급 확인
4. `POST /results/{id}/review`로 S→O 하향 요청·`/approve` → `/reports/n2sf?system_id=HR-01` lowering에 2건
5. `format=html`을 브라우저로 열어 4개 절 확인, `format=csv`를 엑셀로 열어 한글 확인
6. `pytest tests/test_n2sf_report.py tests/test_triage.py tests/test_reclassify.py`

## Complexity Tracking
| 항목 | 이유 | 단순한 대안을 버린 이유 |
|---|---|---|
| 하향 이력을 두 테이블에서 합침 | 하향은 사람 검토와 정책/모델 변경 두 경로로 생김 | 하나만 보면 제출물에서 하향 누락 → 감사 위험 |
| 미확정 처리 설정(`PENDING_POLICY`) | 기관마다 잠정 등급 반영 여부가 다를 수 있음 | 고정하면 기관 요구와 충돌 시 코드 수정 필요 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 태그를 안 보내는 연동처가 많아 "(미지정)"만 쌓임 | P3 일괄 지정, 문서중앙화 연동 가이드에 태그 필수화 권고, `/reports/n2sf` 요약에 미지정 비율 표시 |
| 리포트 자체가 C 문서 경로·키워드를 담아 리포트 등급이 C가 됨 | NEEDS CLARIFICATION 3 답에 따라 `REPORT_N2SF.MASK_C_SAMPLES` 옵션 준비, 리포트 머리에 "이 리포트의 취급 등급" 표시 |
| 대량 DB에서 HTML 생성 지연 | 표본·이력 LIMIT, 집계는 SQL, 문서 단위 행은 CSV에만 |
| 최고 등급 후보를 확정 등급으로 오해 | 리포트·응답에 "후보(사람 확정 필요)" 문구 고정, 미확정 건수 강조 |
| 공식 양식(hwpx)과 항목 불일치 | 1단계 JSON 구조를 양식 독립적으로 두고, 양식 확보 후 렌더러만 추가 |
