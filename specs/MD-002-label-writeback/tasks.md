# Tasks: MD-002 등급 라벨 내보내기와 사본 기록

**선행**: MD-001(콜백 포함 부분) · **MVP**: Phase 1~3(US1) + Phase 4(US4 해시 조회)

## Phase 1: Setup
- [x] T001 `LABEL` 설정 섹션(TAG_MODE·ADS_STREAM_NAME 포함) — moai_decide/config/settings.yaml

## Phase 2: Foundational
- [x] T002 시험 먼저: 묶음 스키마, 서명·검증, 변조 검출, 키 교체, content_sha256 불일치 검출 — moai_decide/tests/test_label.py
- [x] T003 bundle.py(정렬 JSON 서명, key_id, content_sha256) — moai_decide/src/label/bundle.py
- [x] T003a result_store에 content_sha256 컬럼·색인 추가(기존 DB 자동 ALTER), find_by_hash() — moai_decide/src/server/result_store.py

## Phase 3: User Story 1 — 라벨 묶음 (P1) 🎯 MVP
- [x] T004 [US1] `GET /label/{request_id}`, `POST /label/verify` — moai_decide/src/server/app.py
- [x] T005 [P] [US1] 스키마 LabelBundle — moai_decide/src/server/schemas.py
- [x] T006 [US1] MD-001 콜백 본문에 라벨 포함 — moai_decide/src/server/callback.py

## Phase 4: User Story 4 — 해시로 다시 찾기 (P1)
- [x] T007 [US4] 시험 먼저: 해시 조회 성공, 내용 바뀐 파일 404 "재분류 필요", 같은 해시 여러 doc_id 목록 — moai_decide/tests/test_label.py
- [x] T008 [US4] `GET /label/by-hash/{sha256}` — moai_decide/src/server/app.py

## Phase 5: User Story 2 — 사본 기록 (P2)
- [x] T009 [US2] 시험 먼저: docx·xlsx·pptx·pdf 사본 속성, 원본 해시 불변 — moai_decide/tests/test_label.py
- [x] T010 [US2] writer.py(Office custom.xml, PDF XMP) — moai_decide/src/label/writer.py
- [x] T011 [US2] `POST /label/apply`(출력 폴더 허용 검사, 형식별로 사본·꼬리표 분기) — moai_decide/src/server/app.py

## Phase 6: User Story 3 — 보조 꼬리표 ADS·사이드카 (P2)
- [x] T012 [US3] 시험 먼저: 방식 선택(auto·ads·sidecar·off, 가짜 OS·파일시스템 판정), 사이드카 쓰기·읽기, ADS 쓰기·읽기·본문 해시 불변(윈도우 전용 skipUnless), ADS 실패 시 사이드카 대체, 경로 verify의 content_mismatch — moai_decide/tests/test_label.py
- [x] T013 [US3] tag.py(choose_tag_mode, write_ads/read_ads, write_sidecar, read_tag) — moai_decide/src/label/tag.py
- [x] T014 [US3] `POST /label/verify`에 파일 경로 입력 추가(ADS → 사이드카 순 읽기, DB 비교 stale) — moai_decide/src/server/app.py
- [ ] T015 [US3] 윈도우 수동 생존 시험(결과를 연동 문서 표로) — doc/등급라벨_ADS생존시험_202612xx.md
  - 대상: hwp·dwg·docx 각 3건에 ADS 기록 후
  - 저장: 한글 / AutoCAD / Word에서 열고 **일반 저장**, **다른 이름으로 저장**
  - 이동: 탐색기 복사·이동·이름 바꾸기, robocopy, FAT32·exFAT USB, zip 압축·해제, 메일 첨부, 웹 업로드·다운로드, SMB(윈도우 공유·리눅스 Samba NAS)
  - 연동: 문서중앙화(엠파워) 업로드 → 다운로드
  - 보안: 사내 백신·EDR·DLP가 경고·차단·삭제하는지
  - 손상: 기록한 파일을 한글·AutoCAD에서 열어 오류 없는지(SC-004)

## Phase 7: Polish
- [x] T016 연동 문서(라벨 필드 표·서명 검증 예제·꼬리표 방식과 생존 경로 표·해시 조회 예제·ADS 스트림 이름 공개) — doc/등급라벨_사용설명서_202612xx.md
- [x] T017 [P] 반출 정책 안내(꼬리표 없는 hwp·dwg는 해시 조회) — doc/등급라벨_사용설명서_202612xx.md
