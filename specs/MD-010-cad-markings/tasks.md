# Tasks: MD-010 CAD 표시 신호 구조화

**MVP**: 전체(US1·US2) · MD-009 US0과 같은 조립 함수(build_llm_text)를 쓰므로 둘 중 먼저 하는 쪽이 조립 틀을 만든다

## Phase 1: Setup
- [x] T001 `CAD_MARKING_KEYWORDS`(word·grade·review)·`CAD_MARKING_NEGATIONS`·`CAD_MARKING_NEGATION_WINDOW` 초기값을 정책 파일에, `CAD.TEXT_BUDGET`(markings 300·titleblock 600)을 settings에 — moai_decide/config/cso_policy.yaml, moai_decide/config/settings.yaml
- [x] T002 policy_loader에 cad_marking_keywords·negations 속성 추가(옛 문자열 목록 형식도 읽고 grade 기본값 C) — moai_decide/src/policy/policy_loader.py

## Phase 2: Foundational
- [x] T003 테스트 먼저 작성: 시험 DXF 3건 markings, 단어 경계 오탐 방지, 기본 레이어 무시, 부정 표현 40문(SC-003), 긍정·부정 충돌, marking_grade, 판정 글 조립 순서·몫·잘림 방지(SC-005) — moai_decide/tests/test_cad_markings.py

## Phase 3: User Story 1 — 표시 신호 (P1) 🎯 MVP
- [x] T004 [US1] extract_xrefs(), extract_markings() 구현 — moai_decide/src/cad/cad_worker.py
- [x] T005 [US1] build_llm_text 조립: [표시 신호] → [표제란 영역 글](MD-009 US0 자리) → [도면 글], 절별 몫·남은 몫 넘기기, 부정 표시 표기 — moai_decide/src/cad/cad_worker.py
- [x] T005a [US2] 부정어 창 검사·negated 분류·marking_grade 계산 — moai_decide/src/cad/cad_worker.py (대조 함수는 새 모듈 moai_decide/src/cad/cad_markings.py)
- [x] T006 [US1] 키워드 전달(--marking-keywords) — moai_decide/src/cad/cad_extractor.py
- [x] T007 [US1] rationale에 markings 요약(충돌 표시 포함) 추가 — moai_decide/src/cad/cad_classifier.py
- [x] T007a [US1] marking_grade > 최종 등급이면 MD-003 `marking_not_supported`(키워드 review=false 제외), statistics 집계 — moai_decide/src/server/triage.py, moai_decide/src/server/app.py
- [x] T008 [US1] 회귀 확인: tests/test_cad.py 실행, 공개 43건 오탐 확인, 표시만 있는 일반 부품 5건·표시 일치 C 5건(SC-004)

## Phase 4: Polish
- [x] T009 CAD 사용설명서에 표시 신호 절 추가 — doc/CAD분류_사용설명서_20261215.md
