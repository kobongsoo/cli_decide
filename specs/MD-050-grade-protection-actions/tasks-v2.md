# Tasks: 등급별 보호 조치 자동 연결

- **Feature ID**: MD-050 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-31 · **판**: v2 · **기준 커밋**: cli_decide `aaa3eaf` · **백로그 ID**: MD-048
- **v2 바뀐 점**: PoC 데모 로컬 암호화(Phase 5c, T027~T031) 추가. 문서중앙화 API(US4)는 다음 단계. 스펙: [spec-v2.md](spec-v2.md) · 계획: [plan-v2.md](plan-v2.md)
- **상태**: US1 · US2 · US3 · US5 끝(2026-12-31). US4(T022)는 문서중앙화 API 규격 확인 뒤. T019 는 `dry_run.py` · `dispatcher.py` 에 넣었고, T021 은 재분류가 같은 저장 함수를 지나 고칠 것이 없었다(보고서 4절)
- **MVP**: Phase 1 ~ 4 (US1 조치 전송 + US2 사전 시험)

## Phase 1: Setup

- [x] T001 사람 확정 처리(MD-003)가 끝나는 곳과 재분류(MD-006) 저장 경로가 `_classify_and_save` 를 거치는지 확인 — `moai_decide/src/server/app.py`, `moai_decide/src/server/reclassify.py`
- [x] T002 [P] 예시 규칙표(모두 주석) — `moai_decide/config/grade_actions.yaml`
- [x] T003 [P] `GRADE_ACTIONS` 절(ENABLED: false · ACTIONS_FILE · ALLOW_HOSTS · WORKERS · LIST_LIMIT · RETRIES) — `moai_decide/config/settings.yaml`

## Phase 2: Foundational

- [x] T004 [P] 시험 먼저: 규칙표 형식 검사 · command 거부 · 허용 밖 호스트 거부 · 지문 — `moai_decide/tests/test_grade_actions.py`
- [x] T005 규칙 읽기 · 검사 · match · conflict(strictest) (`[bong][2026-12-31] MD-050`) — `moai_decide/src/server/actions/rules.py`
- [x] T006 ActionStore(action_log · dry_runs · reapply_plans) — `moai_decide/src/server/actions/store.py`

## Phase 3: User Story 1 — 판정 뒤 규칙대로 조치 요청 (P1) 🎯 MVP

- [x] T007 [P] [US1] 시험 먼저: S · C 만 전송 · 서명 확인 · O 는 없음 · 꺼짐이면 동작 같음 — `moai_decide/tests/test_grade_actions.py`
- [x] T008 [P] [US1] 시험 먼저: 500 세 번 뒤 200 → 성공 한 번(SC-003) · 같은 조치 키 두 번 안 보냄 — `moai_decide/tests/test_grade_actions.py`
- [x] T009 [P] [US1] 시험 먼저: 사람 확인 대기 → wait, 확정 뒤 확정 등급으로 전송 · 본문에 근거 · 경로 없음 — `moai_decide/tests/test_grade_actions.py`
- [x] T010 [US1] 웹훅 어댑터(callback.sign_body · send_callback 재사용) — `moai_decide/src/server/actions/webhook.py`
- [x] T011 [US1] dispatcher(on_result_saved · on_review_confirmed, 뒤 스레드) — `moai_decide/src/server/actions/dispatcher.py`
- [x] T012 [US1] `_classify_and_save` 끝 · 사람 확정 끝에서 dispatcher 호출, 시작 때 규칙 검사 — `moai_decide/src/server/app.py`
- [x] T013 [US1] `GET /actions/rules` · `GET /actions/log` — `moai_decide/src/server/actions_api.py`, `moai_decide/src/server/schemas.py`

## Phase 4: User Story 2 — 사전 시험 (P1) 🎯 MVP

- [x] T014 [P] [US2] 시험 먼저: 500건 건수 · 겹침 · 규칙 없는 C/S 일치, 전송 0(SC-002) — `moai_decide/tests/test_grade_actions.py`
- [x] T015 [US2] 사전 시험(결과 저장소 최신 결과 × 규칙표) · md 리포트 — `moai_decide/src/server/actions/dry_run.py`
- [x] T016 [US2] `POST /actions/dry-run` — `moai_decide/src/server/actions_api.py`
- [x] T017 [US2] 측정 SC-001 · SC-002 · SC-004 — `moai_decide/tools/measure_grade_actions.py`

## Phase 5: User Story 3 — 바뀐 부분만 다시 적용 (P2)

- [x] T018 [P] [US3] 시험 먼저: v1 → v2 계획이 바뀐 문서만(SC-005) · 하향 문서는 사람 확인 · 사전 시험 지문 불일치면 거부 — `moai_decide/tests/test_grade_actions.py`
- [x] T019 [US3] 다시 적용 계획 · 실행(job_queue 낮은 우선순위) — `moai_decide/src/server/actions/reapply.py`
- [x] T020 [US3] `POST /actions/reapply/plan` · `POST /actions/reapply` · `GET /actions/runs/{id}` — `moai_decide/src/server/actions_api.py`
- [x] T021 [US3] 재분류(MD-006) 끝난 문서를 다시 적용 후보로 표시 — `moai_decide/src/server/reclassify.py`

## Phase 5c: User Story 5 — PoC 데모 로컬 암호화 (P2, v2 추가)

- [x] T027 [P] [US5] 시험 먼저: S · C 만 사본 · 원본 sha256 · 수정시각 그대로 · 복호화하면 원본과 같음 · 로컬 경로 없는 문서는 skipped · 꺼짐이면 규칙 거부(SC-006) — `moai_decide/tests/test_grade_actions.py`
- [x] T028 [P] [US5] 시험 먼저: 키 없으면 데모만 꺼짐 · 키 값이 로그 · 응답에 없음(SC-007) — `moai_decide/tests/test_grade_actions.py`
- [x] T029 [US5] local_encrypt 어댑터(AESGCM, 머리 AAD, OUTPUT_DIR 검사) — `moai_decide/src/server/actions/local_encrypt.py`
- [x] T030 [US5] `GRADE_ACTIONS.LOCAL_ENCRYPT` 절 · 규칙 검사에 local_encrypt 추가 — `moai_decide/config/settings.yaml`, `moai_decide/src/server/actions/rules.py`
- [x] T031 [US5] 데모 복호화 도구 · PoC 시연 순서 문서 — `moai_decide/tools/demo_decrypt.py`, `specs/MD-050-grade-protection-actions/등급보호조치_사용설명서_20261231.md`

## Phase 6: User Story 4 — 문서중앙화 API 직접 적용 (P3, 다음 단계)

- [ ] T022 [US4] 문서중앙화 암호화 · 권한 API 규격 확인 후 어댑터 — `moai_decide/src/server/actions/dms_mpower.py`

## Phase 7: Polish

- [x] T023 [P] 사용 설명서(규칙표 쓰는 법 · 받는 쪽 계약) — `specs/MD-050-grade-protection-actions/등급보호조치_사용설명서_20261231.md`
- [x] T024 [P] 평가 보고서 — `specs/MD-050-grade-protection-actions/등급보호조치_평가보고서_20261231.md`
- [x] T025 색인 한 줄 · 번호 MD-051 로 올리기 · 카드 확인 — `specs/index.md`, `specs/wiki/MD-050-grade-protection-actions.md`
- [x] T026 spec.md 머리말 상태 갱신 — `specs/MD-050-grade-protection-actions/spec.md`

## 의존 관계

- T001~T003 → T004~T006 → US1(T007~T013) → US2(T014~T017) → US5 데모(T027~T031) → US3(T018~T021). US4 는 문서중앙화 API 규격 확인 뒤.
- PoC 시연에 필요한 최소 범위: US1 + US2 + US5.
- T012 는 T011 뒤. T016 은 T015 뒤. T019 는 T015(사전 시험 ID) 뒤.

## 합계

- 작업 31개 (MVP 17개 + PoC 데모 5개). 예상 공수: MVP 4MD, 데모 1MD, US3 2MD, Polish 1MD — 약 8MD(US4 별도).
