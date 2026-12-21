# Tasks: MD-024 업무 노드 보존기간 · 처리 권고 출력

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **백로그 ID**: MD-024
- **구현**: 2026-12-21 (worktree, main ca9280b 기준) — T001~T018 · T020 · T021 끝, 시험 756 → 786 통과. 12-21 T019 실서버 확인 · T022 기상청 기준표 시범 끝. 남은 것 : 처리(이관 · 폐기) 규칙 확인, 단위과제 코드가 있는 실제 고객 기준표
- **MVP**: Phase 1~3(US1) — 보존 규칙 적재 + 응답 `retention`. US1만으로 독립 검증 가능(SC-001 · SC-002 · SC-004).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.
- **의존**: Phase 2(T004~T006) → 모든 스토리. US2 · US3 는 US1 뒤(서로는 병렬 가능).

## Phase 1: Setup
- [x] T001 `RETENTION` 절(ENABLED=false · FILE · TAXONOMY · ALLOWED_PERIODS · DISPOSITIONS), `AUDIT.COLUMNS.retention` 별칭 — moai_decide/config/settings.yaml
- [x] T002 [P] 예시 규칙 파일(머리 주석에 '권고만') — moai_decide/config/retention_rules.yaml
- [x] T003 [P] 등록부 샘플 20행(일치 15 · 불일치 3 · 빈 값 2, 표기 변형 포함) — moai_decide/tests/samples/retention/registry_retention.csv

## Phase 2: Foundational
- [x] T004 시험 먼저: 지금 `resolve_business` 결과를 기존 시험으로 고정(추가 시험 없이 `test_business_grades.py` 통과 확인) — moai_decide/tests/test_business_grades.py
- [x] T005 찾기 공용 함수 `lookup(...)` 떼어 내기(code > dc_id 조상 > folder 가장 긴 접두) — moai_decide/src/policy/rule_lookup.py · business_grades.py
- [x] T006 시험 먼저: 규칙 로드(허용 목록 밖 줄 무시 · 경고, 깨진 파일은 기능만 끔), 표기 정규화("10 년" · "10Y" → "10년") — moai_decide/tests/test_retention_rules.py

## Phase 3: User Story 1 — 응답에 보존기간 (P1) 🎯 MVP
- [x] T007 [US1] `load_retention_rules` · `normalize_period` · `resolve_retention(keys, taxonomy)` — moai_decide/src/policy/retention_rules.py
- [x] T008 [US1] 시험 먼저: code · dc_id 상속 · folder · 규칙 없음 · AI 추정만(null + note) 다섯 경우(FR-002~004) — moai_decide/tests/test_retention_rules.py
- [x] T009 [US1] 응답 모델 `retention` · `retention_note` — moai_decide/src/server/schemas.py
- [x] T010 [US1] 시작 적재 · 문서 · CAD · 컨테이너 하위 항목 응답에 붙이기(업무 정보 물려받기) — moai_decide/src/server/app.py
- [x] T011 [US1] 시험 먼저: 기능 켬/끔 `label` · `probabilities` · `grade_source` 동일(FR-005, SC-002, 분류기 가짜) — moai_decide/tests/test_retention_rules.py
- [x] T012 [P] [US1] 지연 측정(SC-004) — moai_decide/tests/test_retention_rules.py

## Phase 4: User Story 2 — 등록부 보존기간 점검 (P2)
- [x] T013 [US2] 시험 먼저: 샘플 20행 retention_check 건수, 열 없음 not_checked, 기존 `type` 집계 불변(FR-006 · 007, SC-003) — moai_decide/tests/test_retention_rules.py (AuditTest · PolicyTest — test_audit.py 는 그대로 통과)
- [x] T014 [US2] 보존기간 열 읽기 · 비교 · 요약 — moai_decide/src/server/registry_audit.py
- [x] T015 [US2] 점검 행 모델 칸 · 저장 — moai_decide/src/server/audit_api.py(AuditRowIn — 점검 행 모델은 schemas.py 가 아니라 여기) · audit_store.py
- [x] T016 [US2] CSV · HTML 리포트 보존기간 열 · 집계('권고' 표기) — moai_decide/src/server/audit_report.py

## Phase 5: User Story 3 — 조회 · 다시 읽기 · 지문 (P3)
- [x] T017 [US3] 시험 먼저: 규칙 파일 수정 → reload → `/policy/version` 지문 변경, `GET /policy/retention` 건수 · 경고(FR-008) — moai_decide/tests/test_policy_version.py(새 시험 함수) 또는 test_retention_rules.py
- [x] T018 [US3] `register_file(name="retention_rules")`, `GET /policy/retention`, reload 확장 — moai_decide/src/server/app.py

## Phase 6: Polish
- [x] T019 quickstart 1~5 실서버 확인 — ../doc/보존기간권고_사용설명서_20261221.md — **12-21 실서버 확인**: 8082(mlx_vlm + LoRA) · 시험 서버(설정 사본, RETENTION 켬)로 2) 업무 코드 10년 · 이관 3) dc_id 5년 · 폐기, 폴더 최장 접두어 1년 · 폐기, 업무 정보 없음 → null + 안내 4) POST /audit/batch 20행 41초, match 15 · mismatch 3 · register_empty 2 (손 계산과 같음) 5) policy 구성 요소에 retention_rules. dc_id **하위 상속**은 분류체계 설정이 없어 미확인
  - 2026-12-21 : GPU 사용 가능해지면 실행 (맥북 GPU 학습 중이라 8082 · 8085 · moai_decide 서버를 띄우지 않음. 같은 절차를 가짜 LLM 으로 서버 함수를 직접 불러 확인 — 설명서 4장 출력)
- [x] T020 [P] 사용설명서(규칙 작성법 · 권고만 · AI 추정 업무 제외 이유 — 택소노미PoC 6.4) — ../doc/보존기간권고_사용설명서_20261221.md
- [x] T021 [P] design.md 응답 필드 표에 retention 추가 — ../doc/design.md
- [x] T022 고객 기록관리기준표 샘플로 규칙 파일 작성 · 등록부 점검 시범(선행: 샘플 확보) — ../doc/보존기간점검_시범_20261221.md
  - 2026-12-21 (2차) : 공개 기관 기준표로 시범 완료. 기상청 '2022년 기록관리기준표 고시'(누리집 첨부의 웹 보기 화면, 내려받기 없음)에서 단위과제 27/779개를 옮겨 config/retention_rules_kma.yaml 작성(기본 규칙은 그대로 retention_rules.yaml). 기준표에 단위과제 코드 · 처리 열이 없어 BY_FOLDER('/기상청/<단위과제명>/', 가상 폴더)로 넣고 처리는 30년 이상=이관 · 나머지=폐기 원칙으로 붙임(사용자 확인 필요). 보존기간은 모두 허용 값 안이라 뺀 줄 없음. 시범 등록부 tests/samples/retention/kma/registry_retention_kma.csv(20행) 점검 = 일치 14 · 불일치 4 · 빈 값 1 · 규칙 없음 1, 손 계산과 같음. 시험 850 OK. 고객 실제 기준표 · 코드 경로(BY_CODE) · 서버 경로는 남음(T019)
  - 2026-12-21 : 공개 기관 기록관리기준표를 오프라인에서 확인할 수 없어 미완. config/retention_rules.yaml 은 머리(SOURCE)에 '합성, 실제 기관 기준표 아님'을 적은 예시 규칙, 등록부 표본 tests/samples/retention/registry_retention.csv(20행)도 합성. 기관을 고르면 단위과제 코드 · 보존기간 · 처리를 옮기고 SOURCE 에 기관 · 판 · 시행일을 적은 뒤 평가 보고서
