# Tasks: 기준 관리 화면 (세부기준 · 보존기간 · 법/지침)

- **Feature ID**: MD-047 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-29 · **상태**: 시작 전 (0/37)
- **기준 커밋**: cli_decide `486a408`
- **백로그 ID**: 없음 (사용자 요청)
- **시험 실행**: `cd moai_decide && .venv/bin/python -m unittest tests.test_criteria_admin -v`

## Phase 1: Setup

- [x] T001 `CRITERIA_ADMIN` 절(ENABLED false · DIR · MANAGERS · MAX_FILE_MB) — moai_decide/config/settings.yaml
- [x] T002 [P] `data/criteria_admin/` 저장소 제외 — .gitignore
- [x] T003 [P] 시험 뼈대: 임시 폴더 설정 · 가짜 모델 · 관리자 2명 · 작은 지어낸 문서 3종 — moai_decide/tests/test_criteria_admin.py

## Phase 2: Foundational (모든 스토리의 바탕)

- [x] T004 옮기기 전 명령줄 결과를 시험 기준으로 저장: 세부기준(가짜 모델) · 기준표 · 지침 — moai_decide/tests/test_criteria_admin.py
- [x] T005 세부기준 초안 · 승인 알맹이를 공용 함수로 옮기고 명령줄은 부르기만 — moai_decide/src/policy/criteria_draft/build.py, moai_decide/tools/criteria_draft.py
- [x] T006 [P] 기준표 초안 · 승인 · 비교 알맹이 옮기기 — moai_decide/src/policy/retention_draft.py, moai_decide/tools/retention_draft.py
- [x] T007 [P] 지침 비교 알맹이 옮기기 — moai_decide/src/policy/policy_diff.py, moai_decide/tools/policy_diff.py
- [x] T008 [P] 종류 추정 시험(표 · 글 줄 · 조문 · 기준표 · 상관없는 문서, 확실하지 않으면 빈 값) — moai_decide/tests/test_criteria_admin.py
- [x] T009 종류 추정 `guess_kind(doc)` → 종류 · 근거 글 — moai_decide/src/policy/criteria_kind.py
- [x] T010 [P] 관리자 키 시험: 지문 비교 · 겹침 거부 · 여러 번 틀리면 막기 · 로그에 키 없음 — moai_decide/tests/test_criteria_admin.py
- [x] T011 관리자 키 확인과 설정 검사, 키 만드는 도구 — moai_decide/src/server/security.py, moai_decide/tools/make_manager_key.py
- [x] T012 SQLite 표와 읽기 · 쓰기(줄 판 번호, 이력은 더하기만) — moai_decide/src/server/criteria_admin_store.py
- [x] T013 [P] 판 · `active.json` 시험: 덮어쓰기 · 지문 다름 · 파일 없음 · 폴더 밖 경로 거부 · 꺼짐이면 설정과 지문 그대로(SC-010) — moai_decide/tests/test_criteria_admin.py
- [x] T014 판 폴더 쓰기, `active.json` 바꾸기, 설정에 덮어쓰기 — moai_decide/src/policy/active_criteria.py
- [x] T015 설정을 처음 읽을 때 덮어쓰기 연결, 시작 로그 — moai_decide/src/server/app.py

**Checkpoint**: 명령줄 결과가 옮기기 전과 같고, 기능을 끈 서버가 지금과 같다.

## Phase 3: User Story 1 - 비공개 세부기준 (P1) 🎯 MVP

**독립 확인**: 지어낸 세부기준 문서를 넣어 두 사람이 승인하면 재시작 없이 `GET /policy/agency-criteria` 가 바뀐다.

- [x] T016 [P] [US1] 수락 시나리오 1~7 시험(가짜 모델) — moai_decide/tests/test_criteria_admin.py
- [x] T017 [P] [US1] 승인 우회 12가지 · 적용 실패 5가지 시험(SC-004 · 005) — moai_decide/tests/test_criteria_admin.py
- [x] T018 [US1] 문서 받기 · 종류 확인 · 초안 일꾼 하나 · 진행 상황 · 취소 · 이어서 · 원본 지우기 — moai_decide/src/server/criteria_admin.py
- [x] T019 [US1] 줄 보기 · 고치기 · 확인할 것 · csv 내려받기 / 올리기 — moai_decide/src/server/criteria_admin.py
- [x] T020 [US1] 달라지는 점, 승인 요청 · 돌려보내기 · 승인 — moai_decide/src/server/criteria_admin.py
- [x] T021 [US1] 적용 함수: 메모리 설정 바꾸기 → 기존 다시 읽기 → 실패하면 되돌리기, 캐시 비우기 — moai_decide/src/server/app.py
- [x] T022 [US1] [기준] 탭: 관리자 키 · 첫 화면 · 종류 확인 · 진행 · 확인/수정 · 승인 — moai_decide/src/web/criteria.js, index.html, app.js, style.css, moai_decide/src/server/web_ui.py

## Phase 4: User Story 4 - 이력과 되돌리기 (P1) 🎯 MVP

- [x] T023 [P] [US4] 수락 시나리오 1~5 시험, 되돌린 뒤 · 재시작 뒤 지문 같음(SC-006) — moai_decide/tests/test_criteria_admin.py
- [x] T024 [US4] 판 목록 · 되돌리기 · 쓰지 않기 · 설정 파일 값으로, 옛 기준으로 판정한 건수 — moai_decide/src/server/criteria_admin.py
- [x] T025 [US4] 이력 화면 — moai_decide/src/web/criteria.js

**Checkpoint**: 여기까지로 MVP. 세부기준을 넣고 · 승인하고 · 되돌릴 수 있다.

## Phase 5: User Story 2 - 기록관리기준표 (P1)

- [x] T026 [P] [US2] 수락 시나리오 1~6 시험: 쓸 수 있는 줄 0 · 채우기 · 겹치는 업무 · 이어받기(이름이나 기간이 다르면 안 함) — moai_decide/tests/test_criteria_admin.py
- [x] T027 [US2] 채우기 3가지(원칙 · 업무 코드 표 · 지난 판), 채운 방법 남기기 — moai_decide/src/policy/retention_draft.py
- [x] T028 [US2] 기준표 초안 · 줄 고치기 · 판 비교 · 적용을 작업 관리에 붙이기 — moai_decide/src/server/criteria_admin.py, moai_decide/src/server/app.py
- [x] T029 [US2] 기준표 화면: 비어 있는 것 알림 · 한꺼번에 채우기 · 800줄 나눠 보이기 · 짧아진 줄 먼저 — moai_decide/src/web/criteria.js

## Phase 6: User Story 3 - 법 · 지침 비교 (P2)

- [x] T030 [P] [US3] 수락 시나리오 1~6 시험, `cso_policy.yaml` 지문 그대로 — moai_decide/tests/test_criteria_admin.py
- [x] T031 [US3] 비교 실행 · 결정 저장 · 두 판 비교 · 변경 요청서 — moai_decide/src/server/criteria_admin.py
- [x] T032 [US3] 비교 화면과 "판정 기준을 바꾸지 않습니다" 표시 — moai_decide/src/web/criteria.js

## Phase 7: Polish

- [x] T033 공개 문서 17개로 종류 추정, 4개로 명령줄 ↔ 화면 같음 측정(SC-001 · 002) — moai_decide/tools/measure_criteria_admin.py
- [x] T034 실제 모델 서버로 적용 앞뒤 20건 등급 · 확률 비교, 833줄 시간, 2022 → 2025 이어받기, 파일 지문(SC-003 · 007 · 008 · 009) — moai_decide/tools/measure_criteria_admin.py
- [x] T035 전체 회귀 시험과 브라우저로 세 종류 끝까지 해 보기(키보드만 · 밖으로 나가는 요청 0건 포함)
- [x] T036 평가보고서 · 사용설명서(화면 그림 포함) — 기준관리화면_평가보고서_YYYYMMDD.md, 기준관리화면_사용설명서_YYYYMMDD.md
- [x] T037 카드 · 색인을 구현한 이름에 맞게 고치기 — specs/wiki/MD-047-criteria-admin-ui.md, specs/index.md

사람이 해야 하는 것: SC-011(담당자 3명), 고객 문서에 업무 코드가 실려 오는지 확인.

## 의존 관계

- T001 → T004~T015 → US1(T016~T022) → US4(T023~T025) → US2(T026~T029) · US3(T030~T032) → T033~T037
- T004 는 T005~T007 보다 반드시 먼저 (옮기기 전 결과를 남겨야 함)
- US2 와 US3 은 서로 독립이지만 `criteria_admin.py` · `criteria.js` 를 함께 고치므로 차례로 하는 편이 낫다

## 합계

- 작업 37개 (MVP = T001~T025, 25개)
- 예상 공수: 사람 개발자 기준 약 11MD (MVP 7MD · US2 2MD · US3 1MD · 측정과 문서 1MD). 어림값
