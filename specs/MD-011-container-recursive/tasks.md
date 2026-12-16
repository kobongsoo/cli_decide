# Tasks: MD-011 압축파일·이메일 재귀 분류

**MVP**: Phase 1~4(US1·US2) · **공수** 6~7MD

## Phase 1: Setup
- [x] T001 `CONTAINER` 설정 섹션 추가 — moai_decide/config/settings.yaml
- [x] T002 [P] extract-msg·tnefparse 의존성 추가 — moai_decide/requirements.txt (2026-12-16: extract-msg(GPL) → olefile + 자체 msg 모듈로 바꿈)
- [x] T003 [P] 픽스처 만들기: 정상 zip·중첩 zip·압축 폭탄 축소판·zip slip·암호 zip·일부 암호 zip·중복 항목 zip·확장자만 바꾼 docx(.zip)·eml(인라인 로고·캡처·반복 첨부·첨부 메일)·msg·winmail.dat, zip 형식 문서 18건(docx·xlsx·pptx·hwpx·odt·FCStd 각 3) — moai_decide/tests/samples/container/

## Phase 2: Foundational
- [x] T004 테스트 먼저 작성: 안전 해제(경로 탈출 거부, 총량·압축비·개수·깊이 상한), **zip 형식 문서 표지 판별(SC-003)** — moai_decide/tests/test_container.py
- [x] T005 container_loader 구현: 감지(문서 표지 제외)·안전 해제 — moai_decide/src/loader/container_loader.py
- [x] T006 작업 폴더 내부 경로 허용 — moai_decide/src/server/security.py

## Phase 3: User Story 1 — zip (P1) 🎯 MVP
- [x] T007 [US1] 테스트 먼저 작성: O/S/C 섞인 zip의 승계, partial 표시, noisy-OR 확률, 중복 1회 분류, 하위 검토 올리기 — moai_decide/tests/test_container.py
- [x] T008 [US1] _classify_container()와 재귀 호출, 최고 등급 승계, noisy-OR 합치기(COMBINE_MIN_P), sha256 중복 제거, 근거 — moai_decide/src/server/app.py
- [x] T009 [US1] 스키마 children(sha256·probs·review_status·dedup_of·skipped)·partial·probs_combined — moai_decide/src/server/schemas.py
- [x] T009a [US1] MD-003 연동: 하위 needs_review 올리기, container_partial·container_encrypted 사유(SC-004) — moai_decide/src/server/triage.py
- [x] T009b [US1] MD-002 연동: 컨테이너는 겉 파일만 라벨 기록, SYNC_MAX_ITEMS 초과 시 비동기 안내(MD-001) — moai_decide/src/label/writer.py, moai_decide/src/server/app.py

## Phase 4: User Story 2 — 이메일 (P1)
- [x] T010 [US2] eml·msg 파싱(본문 → document 텍스트, 첨부 → 재귀, 인라인 이미지 크기 거르기, TNEF 풀기, 첨부 메일 깊이 1) — moai_decide/src/loader/container_loader.py
- [x] T011 [US2] 테스트: 본문 O·첨부 S → S, 인라인 로고 건너뜀, winmail.dat 첨부 분류, 반복 첨부 1회(SC-005) — moai_decide/tests/test_container.py
- [ ] T011a [US2] 실제 사내 메일 샘플(Outlook·웹메일 각 5건) 확인 — 결과는 doc/에 건수만 기록

## Phase 5: User Story 3 — 7z (P2)
- [x] T012 [US3] py7zr 추가와 7z 해제(같은 방어 규칙) — moai_decide/src/loader/container_loader.py, moai_decide/requirements.txt

## Phase 6: Polish
- [x] T013 design.md 입력 형식 표와 사용설명서 갱신(rar 제외 사유, zip 형식 문서 판별, 겉 확률 합치기, 암호 기본 needs_review) — doc/design.md

## 구현 메모 (2026-12-16)
- T003 : 저장소에 시험 파일을 두지 않음 — 단위 시험은 시험 안에서 임시 폴더에 만들고, 실서버용은 `tests/make_container_samples.py` 가 `/Volumes/데이터/dataset/컨테이너/` 에 만듦. msg 는 처음엔 가짜 객체로 시험했으나, 2026-12-16 `tests/msg_builder.py`(공개 사양대로 OLE 직접 쓰기)로 실제 .msg 파일 시험으로 바꿈 (표본 16~21).
- T006 : 작업 폴더를 `ALLOWED_LOCAL_DIRS` 에 넣지 않음 (바깥 요청이 다른 요청의 푼 파일을 읽지 못하게). 대신 `is_path_inside_dir` 로 하위 경로가 이 요청의 작업 폴더 안인지 확인, `is_safe_archive_member` 로 zip slip 이름 거부.
- T008 : 합치기 함수는 `src/server/container_merge.py` (새 파일)로 뺌. 결과 DB 에 `container_json` 열 추가(`GET /results/{id}` 에 children 이 나오게).
- T009b : 하위 항목은 결과 저장소에 따로 저장하지 않으므로 라벨 대상이 아님. `label/writer.py` 는 컨테이너 사본 기록을 명시적으로 거절.
- T011a : 미완료 — 실제 사내 메일 샘플 없음.
- 시험 : `tests/test_container.py` 51개, 전체 407 OK (skipped 6) (2026-12-16 msg 자체 모듈로 바꾼 뒤). 문서 : `doc/압축메일분류_사용설명서_20261216.md`, `doc/압축메일분류_평가보고서_20261216.md`.
