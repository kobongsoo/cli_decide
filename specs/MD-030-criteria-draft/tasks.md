# Tasks: MD-030 기관 규정 · 세부기준 문서 → 오버레이 YAML 자동 초안

- **기준 커밋**: c66c19b (cli_decide) · **백로그 ID**: MD-030 · **작성일**: 2026-12-23
- **입력**: `spec.md`(US1~US4), `plan.md`
- 형식: `- [ ] T번호 [P] [US] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 경로는 `moai_decide/` 기준.
- 원칙: 각 Phase에서 **테스트 작업을 구현보다 먼저** 하고, 실패를 확인한 뒤 구현한다.
- **MVP(1단계 PoC, 3~4MD)**: Phase 1~4 (US1 초안 생성 + US2 정확도 측정). US3 승인 명령은 MVP 직후, US4(API)는 2단계 — SC-001 · 002 충족과 실제 기관 규정 2~3종 확보가 착수 조건.
- **의존**: Phase 2 → 3 → 4 순서. Phase 0 리서치(T001~T004) 결과에 따라 T010 · T014의 방식이 정해짐.

## 진행 상황 (2026-12-23)
- T001~T025 · T027~T030 끝 (시험 · 실측 · 문서). T026(2단계 API 계획서)은 하지 않음 — 착수는 사용자 결정.
- T014 는 계획의 bge-m3 임베딩 대신 "모델이 묶음 이름 제안 → 행마다 숫자 고르기"로 바꿈 (임베딩 서버가 이 컴퓨터에 없음). 모델이 없으면 n-gram 유사도.
- T004 정답 139행은 Claude 가 PDF 그림을 읽어 적음 — 사람 검수 전(잠정). 묶음 정답은 만들지 않음.

## Phase 1: Setup
- [x] T001 서울시 PDF 표 블록 형식 · 쪽 넘김 · 머리행 반복 확인, hwp/hwpx 조문형 1건 조 · 항 경계 확인 → plan Phase 0 결과 기록 — specs/MD-030-criteria-draft/plan.md
- [x] T002 [P] 추출 모델 비교(Qwen3.5-4B 기본 LoRA 없이 vs VLM 8085, 후보 30행: JSON 성공률 · 호 정답 · 시간) 및 호 배정 방식(JSON vs logits 다지선다) 비교 → 기본값 결정 — specs/MD-030-criteria-draft/plan.md
- [x] T003 [P] `CRITERIA_DRAFT` 절 추가(`[bong][2026-12-xx] MD-030` 주석, 예시 주소는 사설) — config/settings.yaml
- [x] T004 [P] 행 단위 정답 표본 100행+(근거 호 · 묶음, 검수자 · 검수일 기록) + seoul.yaml 예시 → 원문 행 대응표 — tests/samples/criteria_draft/seoul_rows_gold.jsonl
- [x] T005 [P] 합성 소형 샘플(표 1쪽 · 조문 1쪽, 원문 PDF 아님)과 모의 파서 · 모의 LLM fixture — tests/test_criteria_draft.py

## Phase 2: Foundational (모든 스토리의 선행)
- [x] T006 테스트: `load_agency_dir` 가 `*.draft.yaml` 을 오류 없이 건너뜀, 기존 seoul.yaml 적재 불변 (FR-008, SC-006) — tests/test_agency_criteria.py
- [x] T007 `load_agency_dir` 에서 `.draft.yaml` · `.draft.yml` 건너뜀 (한 곳) — src/policy/agency_criteria.py
- [x] T008 [P] 테스트: 블록 → 후보(표 행 · 조항) 분할, 원문 위치(page · block · text_sha256 · quote ≤80자), 머리행 반복 제거 (FR-001 · 002) — tests/test_criteria_draft.py
- [x] T009 [P] 테스트: 호 번호 규칙("제9조 제1항 제6호" · "6호" · "5·6호" · 숫자 없음) (FR-003) — tests/test_criteria_draft.py
- [x] T010 후보 분할 · 원문 위치 — src/policy/criteria_draft/segment.py
- [x] T011 호 배정(규칙 → LLM, `is_private_host` 검사, JSON 스키마 검사 · 1회 재시도 · 실패 시 unassigned) — src/policy/criteria_draft/assign.py

## Phase 3: US1 — 규정 1종 → 초안 YAML (P1) 🎯 MVP
- [x] T012 [US1] 테스트: 같은 호 묶기가 호당 `MAX_CHOICES-1` 이하, 묶인 원래 행 모두 검토표에 남음, DEFAULT_GRADE 는 원문 근거 있을 때만 (FR-004 · 005 · 007) — tests/test_criteria_draft.py
- [x] T013 [US1] 테스트: 초안이 임시 `{기관}.yaml` 복사본으로 `load_agency_file` 통과, 승인본 덮어쓰지 않음(`-2`), 키 규칙 위반 거부 (FR-006, US1 시나리오 5) — tests/test_criteria_draft.py
- [x] T014 [US1] 묶기(bge-m3 임베딩 군집, 없으면 n-gram 유사도) · 이름 · 설명 짓기 — src/policy/criteria_draft/group.py
- [x] T015 [US1] YAML · 검토표 쓰기, 머리 주석(원문 sha256 · 판 · 도구 판 · 모델 · 승인 전), 로더 검사 — src/policy/criteria_draft/writer.py
- [x] T016 [US1] CLI(`--agency --name --source --source-version --resume --dry-run`, 종료 코드 0/2/3/4, `validate_source_path` · `is_output_dir_allowed`) — tools/criteria_draft.py
- [x] T017 [US1] 실기: 서울시 PDF → `seoul_draft.draft.yaml` · 검토표, 시간 측정(SC-005) — data/criteria_draft/

## Phase 4: US2 — 추출 정확도 측정 (P1) 🎯 MVP
- [x] T018 [US2] 테스트: 채점(호 배정 정확도 · 예시 재현율 · 근거 없는 항목 · 원문 위치 유효율) 작은 고정 예제 (FR-010) — tests/test_criteria_draft.py
- [x] T019 [US2] 오프라인 채점 도구 — tools/criteria_draft_eval.py
- [x] T020 [US2] 채점 실행(SC-001 · 002 · 003) — data/criteria_draft/eval/
- [x] T021 [US2] 초안 승인본으로 시험 서버(9116) `agency_criteria_eval.py --tag draft` vs 손작업본 `--tag on` 비교, C/S/O 41/41 동일 확인 (SC-004) — tools/agency_criteria_eval.py(그대로)
- [x] T022 [US2] 평가보고서(조건 · 수치 · 잠정 여부 · 한계 · 다음 단계) — ../doc/규정초안생성_평가보고서_2026MMDD.md

## Phase 5: US3 — 담당자 검토 · 승인 (P2)
- [x] T023 [US3] 테스트: `--approve` 가 검토표 drop · 수정 반영, 다시 검사, 승인본 있으면 거부 + `_v2` 제안, 머리 주석에 승인 일시 · 초안 지문 (FR-009) — tests/test_criteria_draft.py
- [x] T024 [US3] `--approve` 구현 — tools/criteria_draft.py · src/policy/criteria_draft/writer.py
- [x] T025 [US3] 실기: `.draft.yaml` 만 있는 상태 `/policy/reload` → 기관 목록 불변, 승인 뒤 reload → 적재 · `agency_criteria:<키>` 지문 등록 (SC-006) — 시험 서버 9116

## Phase 6: US4 — 서버 API (P3, 2단계 · 이번 범위 밖)
- [ ] T026 [US4] 2단계 계획서 작성(착수 조건: SC-001 · 002 충족 + 실제 기관 규정 2~3종 재측정) — specs/MD-030-criteria-draft/plan-v2.md

## Phase 7: Polish
- [x] T027 [P] README에 초안 파일 · 승인 방법 절 — config/agency_criteria/README.md
- [x] T028 [P] 사용설명서(설치 · 실행 · 검토표 보는 법 · 승인 · 문제 해결) — ../doc/규정초안생성_사용설명서_2026MMDD.md
- [x] T029 회귀: 기존 단위 테스트 전체 통과(`tests/test_agency_criteria.py` · `tests/test_unit.py`), 판정 경로 결과 불변 — tests/
- [x] T030 `.gitignore` 에 `data/criteria_draft/` 확인(원문 인용 · 검토표가 저장소에 들어가지 않게) — ../.gitignore
