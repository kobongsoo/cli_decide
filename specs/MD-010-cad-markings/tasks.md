# Tasks: MD-010 CAD 표시 신호 구조화

**MVP**: 전체(US1 단일)

## Phase 1: Setup
- [ ] T001 `CAD_MARKING_KEYWORDS` 초기 사전을 정책 파일에 추가 — moai_decide/config/cso_policy.yaml
- [ ] T002 policy_loader에 cad_marking_keywords 속성 추가 — moai_decide/src/policy/policy_loader.py

## Phase 2: Foundational
- [ ] T003 테스트 먼저 작성: 시험 DXF 3건 markings, 단어 경계 오탐 방지, 기본 레이어 무시 — moai_decide/tests/test_cad_markings.py

## Phase 3: User Story 1 — 표시 신호 (P1) 🎯 MVP
- [ ] T004 [US1] extract_xrefs(), extract_markings() 구현 — moai_decide/src/cad/cad_worker.py
- [ ] T005 [US1] build_llm_text에 [표시 신호] 절을 앞쪽에 넣고 줄 수 제한 — moai_decide/src/cad/cad_worker.py
- [ ] T006 [US1] 키워드 전달(--marking-keywords) — moai_decide/src/cad/cad_extractor.py
- [ ] T007 [US1] rationale에 markings 요약 추가 — moai_decide/src/cad/cad_classifier.py
- [ ] T008 [US1] 회귀 확인: tests/test_cad.py 실행, 공개 43건 오탐 확인

## Phase 4: Polish
- [ ] T009 CAD 사용설명서에 표시 신호 절 추가 — doc/CAD분류_사용설명서_20261215.md
