# Tasks: 워드 애드인 접속 키 없애기

- **Feature ID**: MD-048 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-30 · **상태**: 구현함, 진짜 Word · 도메인 확인 남음 (23/27) · **기준 커밋**: cli_decide `c8dfd33` · **백로그 ID**: 없음
- **MVP**: T001 ~ T016. 키 입력 없이 등급 확인 · 확정이 되고 출입증이 다른 API 를 열지 못한다.

경로는 `moai_decide/` 기준. 스토리마다 시험이 구현보다 앞에 온다. 주석은 `[bong][날짜] MD-048 …`.

## Phase 1: Setup
- [ ] T001 실측: 진짜 윈도우 Word 에서 manifest 작업창 주소의 `#enroll=…` 이 작업창까지 그대로 오는지, 저장소가 Word 를 껐다 켜도 남는지. 결과를 plan R3 에 적음 — **남음: 진짜 Word 에서 `?enroll=` 주소로 열리고, 껐다 켜도 출입증이 남는지**
- [x] T002 [P] `ADDIN.AUTH` 절 (기본 `METHODS: []`) — config/settings.yaml

## Phase 2: Foundational
- [x] T003 [P] 설정 검사 시험: 모르는 방법, `auto` 인데 네트워크 없음, `windows` 인데 비밀값 없음, `API_KEY` 없음 → 애드인만 꺼지고 서버는 뜸 — tests/test_addin_auth.py
- [x] T004 `validate_addin_auth_settings()` — src/server/security.py
- [x] T005 [P] 저장소 시험: 지문만 저장, 기한 · 대수, 동시 등록 20건에 대수 10 이면 정확히 10 — tests/test_addin_auth.py
- [x] T006 `AddinAuthStore` 와 표 2개 — src/server/addin_auth.py

## Phase 3: User Story 1 — 키 없이 쓰기 (P1) 🎯 MVP
- [x] T007 [P] [US1] 등록 시험: 성공, 기한 끝, 대수 초과, 네트워크 밖, 끝낸 코드, 대기 → 승인 — tests/test_addin_auth.py
- [x] T008 [P] [US1] **경로 시험**: 앱의 모든 경로를 훑어 토큰으로 되는 것이 허용 목록과 정확히 같은지 (새 API 가 생겨도 걸리게) — tests/test_addin_auth.py
- [x] T009 [P] [US1] 꺼짐 회귀: `METHODS: []` 면 기존 `tests/test_addin.py` 그대로 통과, `/addin/enroll` 404 — tests/test_addin_auth.py
- [x] T010 [P] [US1] 작업창 시험: 처음 열기 → 등록 → 저장, 다시 열기, 대기 · 거부 안내 (주소에서 코드 지우기는 하지 않기로 함, plan R3) — tests/addin/
- [x] T011 [US1] `POST /addin/enroll` · `GET /addin/session` — src/server/addin_api.py, src/server/schemas.py
- [x] T012 [US1] 전역 검사에 토큰 가지 (허용 목록 네 경로만) — src/server/app.py, src/server/addin_auth.py
- [x] T013 [US1] 확정 기록에 `auth_method` · `verified_user` · `device_id`, 옛 DB 에 칸 더하기 — src/server/addin_store.py
- [x] T014 [US1] 작업창 첫 화면 순서와 안내 글 — addin/word/taskpane.js, addin/word/taskpane.html
- [x] T015 [US1] 배포 묶음 도구: 코드 만들기 · 목록 · 끝내기, manifest + 설치 파일 폴더 — tools/make_addin_package.py
- [ ] T016 [US1] 진짜 Word 에서 quickstart 1 ~ 5 확인 — **남음: 진짜 Word 확인. 브라우저 + 가짜 Word 로는 됨**

**Checkpoint**: 여기까지로 MVP.

## Phase 4: User Story 2 — PC 하나만 막기 (P2)
- [x] T017 [P] [US2] 막기 시험: 다음 요청부터 거부, 다른 PC 그대로, 코드 함께 끝내기, 목록에 토큰 · 지문 없음 — tests/test_addin_auth.py
- [x] T018 [US2] `/addin/devices` 목록 · 승인 · 막기 — src/server/addin_api.py
- [x] T019 [US2] 기한 갱신과 마지막 사용 시각 (한 시간에 한 번만 쓰기) — src/server/addin_auth.py

## Phase 5: User Story 3 — 윈도우 로그인 (P3)
- [ ] T020 [US3] 실측: 도메인 PC 의 Word 작업창이 앞단 서버의 로그인 요구에 창 없이 답하는지 (짧은 이름 · 점이 든 이름). **안 되면 여기서 멈추고 결과만 적음** — **남음: 도메인 PC 필요**
- [x] T021 [P] [US3] 시험: 비밀값 없음 · 틀림 · 계정 여러 개 · `X-Forwarded-For` 섞임이면 거부 — tests/test_addin_auth.py
- [x] T022 [US3] 앞단 서버 확인과 `verified_user` 기록 — src/server/addin_auth.py
- [x] T023 [US3] 작업창 `credentials` 바꾸기 (windows 일 때만) — addin/word/taskpane.js
- [ ] T024 [US3] 앞단 서버 설정 예시 (IIS) 를 설치 안내에 더함 — specs/MD-048-addin-keyless-auth/ — **남음: 앞단 서버를 직접 돌려 보고 적기**

## Phase 6: Polish
- [x] T025 [P] 누출 점검: DB · 로그 · 응답에서 코드와 토큰 0건, p95 측정 — tests/test_addin_auth.py
- [x] T026 전체 시험, 평가 보고서 — specs/MD-048-addin-keyless-auth/
- [x] T027 사용설명서(관리자용), MD-046 설치 안내 · 카드 고치기

## 의존 관계
- T001 → T010 · T014 · T015. T004 · T006 → T011 → T012 → T014 → T016
- US2 는 T012 뒤. US3 은 T020 결과가 좋을 때만.

## 합계
- 작업 27개 (MVP 16개)
- 예상 공수: 사람 개발자 기준 약 8MD (MVP 5MD · US2 1MD · US3 1.5MD · Polish 0.5MD). 어림값이며 도메인 시험 환경 준비는 뺐다
