# Tasks: 망분리용 워드 등급 확인 설치 프로그램

- **Feature ID**: MD-049 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-30 · **상태**: 구현함, 진짜 Word · 서명 남음 (22/31) · **기준 커밋**: cli_decide `c8dfd33` · **백로그 ID**: 없음
- **MVP**: T001 ~ T019. 인터넷 없는 PC 에 조용히 깔리고 등급이 나온다.

> **T004 까지 하고 멈춰서 계속할지 정한다.** Word 를 쓰는 비율, 지원 기간, 서명 인증서 중 하나라도 안 맞으면 진행하지 않는다.

경로는 `moai_decide/` 기준. 스토리마다 시험이 구현보다 앞에 온다. 주석은 `[bong][날짜] MD-049 …`.

## Phase 1: 되는지 확인
- [x] T001 [P] VSTO 지원 기간과 서명 · 믿는 위치 규칙 확인 → 지원 기간은 확인하지 못했고, VSTO 를 쓰지 않기로 해 필요 없어짐 (plan R2)
- [ ] T002 [P] 윈도우 개발 환경: 정품 Word, Visual Studio(Office 개발), WiX, WebView2 SDK — **남음: 정품 Word 가 있는 윈도우**
- [x] T003 가장 작은 확인용 프로그램: 단추 하나 · WebView2 로 서버 화면 열기 · 본문 글자 수 읽기 · 속성 255자 넘기기. MSI 로 PC 전체 설치 — addin/word-native/
- [ ] T004 고객 환경 표: Word 판 · 비트, WebView2 유무, Word 사용 비율, PC 관리 도구, 도메인 여부 → **계속할지 결정** — **남음: 고객 확인**

## Phase 2: Foundational
- [x] T005 [P] 서버 시험: `NATIVE_ENABLED` 꺼짐이면 404, 켜면 화면에 외부 주소 0건 · CSP 에 우리 서버만, 웹 애드인 화면은 그대로 — tests/test_addin.py
- [x] T006 `ADDIN.NATIVE_ENABLED` 와 `/addin/word/native.html` · 연결 파일 내보내기 — config/settings.yaml, src/server/addin_api.py
- [x] T007 [P] 연결 파일 시험: 작업창이 부르는 Word 기능마다 메시지가 맞게 나가고 돌아오는지, `fake_office.js` 와 같은 결과인지 — tests/addin/
- [x] T008 `office_bridge.js` (쓰는 기능만, 판 번호 확인) — addin/word/office_bridge.js

## Phase 3: User Story 1 — 조용히 깔리고 등급이 나옴 (P1) 🎯 MVP
- [x] T009 [P] [US1] 메시지 검사 시험: 다른 출처 · 모르는 메시지 · 틀린 모양 거부 — MoaiWordAddin.Tests
- [x] T010 [P] [US1] 설정 시험: 정책 → 설치 값 순서, https 아니면 거부, 출입증 암호화 왕복 — MoaiWordAddin.Tests
- [x] T011 [US1] `ClientSettings.cs`
- [x] T012 [US1] `WordBridge.cs` 의 본문 · 속성 읽기
- [x] T013 [US1] `GradePane.cs`: 처음 누를 때 만들기, 다른 주소 · 새 창 · 내려받기 막기, WebView2 없음 안내
- [x] T014 [US1] `ThisAddIn.cs` · 리본: 켤 때 접속 없음, 모든 오류를 잡아 Word 를 지킴
- [x] T015 [US1] MD-048 등록 연결 (컴퓨터 이름, 출입증 머리글은 우리 서버 요청에만). MD-048 이 없으면 키 입력으로
- [x] T016 [US1] MSI 하나로 32 · 64비트 Word 등록: `HKLM` 등록, `SERVERURL` · `ENROLLCODE`(숨김). WebView2 는 넣지 않고 없으면 안내 (plan R3 · R8) — installer/build_msi.py
- [ ] T017 [US1] 인터넷 막은 PC 에서 SC-001 앞부분, 나간 접속 0건, WebView2 자료 폴더에 본문이 남지 않는지 — **남음: 인터넷을 실제로 막은 PC. 나간 접속 0건과 본문 0건은 인터넷이 되는 PC 에서 확인함**
- [ ] T018 [US1] 여러 윈도우 계정, 서버 꺼짐, 인증서 틀림, WebView2 없음에서 Word 멈춤 0건 — **남음: 여러 윈도우 계정. 나머지는 확인함**
- [ ] T019 [US1] Word 켜는 시간 전후 10번씩 — **남음: 진짜 Word 필요**

**Checkpoint**: 여기까지로 MVP.

## Phase 4: User Story 2 — 확정이 문서에 남음 (P2)
- [x] T020 [P] [US2] 속성 쓰기 시험: `Moai` 만 바꿈, 255자 · 50개 제한, 다시 읽어 확인, 읽기 전용이면 실패 — MoaiWordAddin.Tests
- [x] T021 [US2] `WordBridge.cs` 의 속성 쓰기, 저장해야 할 문서로 표시
- [ ] T022 [US2] docx 30건 서명 확인과 웹 애드인과 서로 읽기 — tests/test_addin.py 의 라벨 읽기 사용 — **남음: 진짜 Word 로 저장한 docx 30건**

## Phase 5: User Story 3 — 관리 (P3)
- [x] T023 [P] [US3] 덮어 깔기 · 제거 5번 되풀이 점검 (임시 스크립트로 실행, 저장소에는 넣지 않음)
- [x] T024 [US3] MSI 판 올리기, 제거 때 등록 정보 · 파일 정리
- [ ] T025 [US3] [진단 정보] 창 (본문 · 출입증 없음) — **남음: 창은 만들었으나 띄워 보지 못함**
- [ ] T026 [US3] 그룹 정책 틀(ADMX) 과 서버 주소 바꾸기 확인 — **남음: 그룹 정책 값은 확인함. ADMX 파일은 만들지 않음**

## Phase 6: Polish
- [ ] T027 정식 서명과 서명 확인, 파일 지문 목록 — **남음: 서명 인증서**
- [ ] T028 고객 Word 판 · 비트별 SC-001 표 — **남음: 고객 Word 판**
- [x] T029 THIRD_PARTY_LICENSES 에 WebView2 더함 (WiX 는 쓰지 않음). 납품용 배포 조건은 정식 묶음으로 빌드할 때 다시 확인
- [x] T030 평가 보고서 — specs/MD-049-addin-offline-installer/
- [x] T031 관리자용 설치 설명서와 직원용 한 쪽 안내, MD-046 설치 안내 고치기

## 의존 관계
- T001 ~ T004 → 결정 → 나머지. T006 · T008 → T013. T011 ~ T015 → T016 → T017 ~ T019
- MD-048 의 T011 · T012 가 있으면 T015 에서 키 입력이 없어진다.

## 합계
- 작업 31개 (MVP 19개)
- 예상 공수: 사람 개발자 기준 약 16MD (확인 3MD · MVP 8MD · US2 2MD · US3 1.5MD · Polish 1.5MD). 어림값이며 서명 인증서 발급과 고객 PC 시험 일정은 뺐다
