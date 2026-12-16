# Tasks: MD-011 압축파일·이메일 재귀 분류

**MVP**: Phase 1~4(US1·US2)

## Phase 1: Setup
- [ ] T001 `CONTAINER` 설정 섹션 추가 — moai_decide/config/settings.yaml
- [ ] T002 [P] extract-msg 의존성 추가 — moai_decide/requirements.txt
- [ ] T003 [P] 픽스처 만들기: 정상 zip·중첩 zip·압축 폭탄 축소판·zip slip·암호 zip·eml·msg — moai_decide/tests/samples/container/

## Phase 2: Foundational
- [ ] T004 테스트 먼저 작성: 안전 해제(경로 탈출 거부, 총량·압축비·개수·깊이 상한) — moai_decide/tests/test_container.py
- [ ] T005 container_loader 구현: 감지·안전 해제 — moai_decide/src/loader/container_loader.py
- [ ] T006 작업 폴더 내부 경로 허용 — moai_decide/src/server/security.py

## Phase 3: User Story 1 — zip (P1) 🎯 MVP
- [ ] T007 [US1] 테스트 먼저 작성: O/S/C 섞인 zip의 승계, partial 표시 — moai_decide/tests/test_container.py
- [ ] T008 [US1] _classify_container()와 재귀 호출, 최고 등급 승계, 근거 — moai_decide/src/server/app.py
- [ ] T009 [US1] 스키마 children·partial — moai_decide/src/server/schemas.py

## Phase 4: User Story 2 — 이메일 (P1)
- [ ] T010 [US2] eml·msg 파싱(본문 → document 텍스트, 첨부 → 재귀) — moai_decide/src/loader/container_loader.py
- [ ] T011 [US2] 테스트: 본문 O·첨부 S → S — moai_decide/tests/test_container.py

## Phase 5: User Story 3 — 7z (P2)
- [ ] T012 [US3] py7zr 추가와 7z 해제(같은 방어 규칙) — moai_decide/src/loader/container_loader.py, moai_decide/requirements.txt

## Phase 6: Polish
- [ ] T013 design.md 입력 형식 표와 사용설명서 갱신(rar 제외 사유 포함) — doc/design.md
