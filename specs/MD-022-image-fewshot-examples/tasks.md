# Tasks: MD-022 고객 이미지 유형 few-shot 등록 (1단계 — 사진)

- 기준 커밋: `9cbfe52` · 입력: `spec.md`, `plan.md`
- **진행(12-18, 브랜치 `md022-image-fewshot`)**: GPU 없이 되는 작업(가짜 임베더 thumb8 · 가짜 VLM) 끝. `[x]` 끝 · `[~]` 코드 끝 · 실모델/실서버 남음 · `[ ]` GPU 사용 가능해지면 실행. 설명서 `doc/이미지유형예시_사용설명서_20261218.md`. 계획과 다른 점: 캐시는 `.npz` 대신 JSON(`data/image_examples_cache.json`, 기본 .venv 에 numpy 없음), 시험은 pytest 대신 unittest(.venv 에 pytest 없음), 시험 전용 `MODEL: thumb8` 추가. 사용자 결정 2 · 3 · 5(research.md 8절)는 열림.
- 형식: `- [ ] T번호 [P] [US#] 설명 — 파일 경로` (경로는 `moai_decide/` 기준, [P] = 다른 파일이라 병렬 가능). 테스트를 구현보다 먼저 쓰고 실패를 확인한다.
- **MVP 범위**: Phase 1~3 (US1) — 가짜 임베딩 시험 + 시험 예시 폴더로 힌트 적용을 독립 검증.

## Phase 1 — Setup (선행 조건 포함)

- [ ] T001 임베딩 모델 후보(SigLIP 계열 · DINOv2) 가중치 라이선스 · 오프라인 반입 가능 여부 · 맥 MPS 속도 확인, 결정 기록 — specs/MD-022-image-fewshot-examples/research.md  ← **선행: 불가면 plan Phase 0 대안으로 수정**
  - 남은 것: **MPS · CPU 속도 실측 — GPU 사용 가능해지면 실행** (research.md 6절)
  - 진행(12-18): 라이선스 · 오프라인 반입 조사 끝 → research.md. 1순위 DINOv2-B/14(Apache-2.0), 비교 SigLIP2-B/16(Apache-2.0), DINOv3(군사 금지 조항) · Apple(연구 전용) 제외, LAION 비권장. **MPS · CPU 속도는 GPU 사용 가능해지면 측정** (research.md 6절). plan 변경(open_clip → transformers, DINOv2 1순위) 12-18 사용자 승인 → plan · tasks 반영.
- [x] T002 [P] `requirements-fewshot.txt`(torch · transformers · safetensors 판 고정, 리눅스는 CPU 휠 인덱스 주석) — requirements-fewshot.txt
  - 12-18 : 파일만 작성(torch 2.7.1 · 2.7.1+cpu · transformers 4.53.2 · safetensors 0.5.3, **잠정 판 — T002a 반입 때 확정**). .venv 에 설치하지 않음(끔 경로는 import 안 함). pip 해석 확인
- [ ] T002a 모델 반입 — **GPU 사용 가능해지면 실행**: DINOv2-B/14 · SigLIP2-B/16(이미지 인코더만 추출)을 HF 커밋 해시 고정으로 받아 safetensors · SHA256SUMS · LICENSE · 모델 카드 사본을 `models/<이름>/` 에 정리, 반입 절차 기록(research.md 4절) — models/ (git 제외), specs/MD-022-image-fewshot-examples/research.md
- [x] T003 [P] `FEWSHOT` 섹션(기본 끔, `MODEL: dinov2|siglip2` · `MODEL_PATH` · `DEVICE: auto` 포함), [bong][날짜] MD-022 주석 — config/settings.yaml
- [x] T004 [P] 예시 폴더 규칙 README · 합성 시험 이미지(양성 5 · 음성 3 · 무관 2) — config/image_examples/README.md, tests/samples/image_examples/
  - 12-18 : 무관 2장 + 비슷한 질의 1장은 tests/samples/image_fewshot_queries/, 생성 스크립트 tests/make_fewshot_samples.py

## Phase 2 — Foundational

- [x] T005 [P] 시험 먼저: 폴더 읽기(meta 없음 · 못 여는 파일 건너뜀), 캐시 증분(sha256), 폴더 지문 — tests/test_image_fewshot.py
- [x] T006 `load_examples()` · `build_cache()` · 임베딩 함수 주입 구조(시험용 가짜 · 실모델 dinov2 / siglip2 — transformers `local_files_only=True`, 오프라인 환경변수, SHA256 대조), 캐시 키에 모델 이름 포함 — src/classifier/image_fewshot.py
- [x] T007 [P] `Rationale.fewshot: dict = {}` 추가 — src/server/schemas.py

## Phase 3 — US1 유사 이미지 힌트 (P1) 🎯 MVP

- [x] T008 [US1] 시험 먼저: `match()` 규칙(top-k 평균 · 문턱 · 음성 차이), 두 유형 중 높은 쪽 하나, 힌트 문장, 기능 끔이면 모델 미적재 — tests/test_image_fewshot.py
- [x] T009 [US1] `match()` · `hint_line()` 구현 — src/classifier/image_fewshot.py
- [x] T010 [US1] 시험 먼저: VLM 요청 본문 규칙 끝에 힌트가 들어감(가짜 VLM), 무관 사진은 본문이 기능 끔과 같음 — tests/test_image_fewshot.py
- [x] T011 [US1] `classify_image_with_rules` 앞에서 match → `rules_override` 로 힌트, 근거 dict 반환 — src/classifier/vlm_classifier.py
- [~] T012 [US1] 서버 시작 때 켬이면 FewshotIndex 준비(모델 없으면 오류 로그 + 자동 끔), 응답 `rationale.fewshot` 채움, RAISE_GRADE 면 max 상향 + `fewshot_raise` — src/server/app.py
  - 12-18 : 코드 · 시험 끝(thumb8 가짜 임베더 · 가짜 VLM — 근거 · 상향 · 트리아지 `fewshot_raise` · 모델 없음 자동 끔). **실모델 적재 · 실서버(8085) e2e 는 GPU 사용 가능해지면 실행**
- [x] T013 [US1] 정책 구성 요소 `image_examples`(폴더 지문 + 모델 이름) 등록, `/policy/reload` 때 캐시 갱신 — src/server/app.py, src/policy/policy_version.py

## Phase 4 — US2 예시 점검 도구 (P2)

- [~] T014 [US2] `fewshot_check.py`: 유형별 장수(MIN_POSITIVE 미만 경고) · 양성 내부 유사도 · 음성 분리도 · 유형 간 혼동, 문턱 제안값 출력, `--compare dinov2,siglip2` 로 두 모델 A/B(분리도 · 장당 시간) — tools/fewshot_check.py
  - 12-18 : 도구 뼈대 · 시험 끝(thumb8, 가중치 없는 dinov2 는 적재 실패 보고 · 종료 코드 1). **실모델 실행은 GPU 사용 가능해지면 실행**
- [ ] T015 [US2] — **GPU 사용 가능해지면 실행** 시험 표본(장비 · 시설 · 양식 유형 섞어서)으로 DINOv2-B vs SigLIP2-B A/B → 기본 `MODEL` 확정, 모델별 문턱(SIM_THRESHOLD · NEG_MARGIN) 정하기, settings 기본값 갱신 근거 기록 — specs/MD-022-image-fewshot-examples/research.md

## Phase 5 — US3 정책 버전 (P2)

- [x] T016 [US3] 시험 먼저: 사진 1장 추가 → reload → policy_version · 구성 요소 지문 변경, 재분류 미리보기에 잡힘 — tests/test_image_fewshot.py (또는 tests/test_policy_version.py)

## Phase 6 — Polish

- [ ] T017 [P] — **GPU 사용 가능해지면 실행** 평가: 고객 유형 시험 표본(양성 평가 10장+) · 무관 사진 표본으로 켬/끔 적중 · 오탐 · 시간 비교 보고서(SC-001 · SC-002) — ../report/이미지유형예시_평가보고서_2026MMDD.md
- [x] T018 [P] 사용설명서(폴더 만들기 · 장수 권장 · 음성 예시 · 개인정보 주의 · 켜기) — ../doc/이미지유형예시_사용설명서_2026MMDD.md
- [~] T019 [P] 서드파티 라이선스: torch(BSD-3) · transformers(Apache-2.0) · safetensors(Apache-2.0) · DINOv2 · SigLIP2 가중치(Apache-2.0, NOTICE · 출처 URL · 커밋 해시) — THIRD_PARTY_LICENSES.md
  - 12-18 : 6-2절 추가(패키지 · 가중치 라이선스). **커밋 해시 · 실제 설치 판은 T002a 반입 때 기입**
- [~] T020 기능 끔 회귀 `tests/image_e2e_test.py` · `pytest tests/`(SC-003) — tests/
  - 12-18 : `unittest discover -s tests` 756 통과(건너뜀 42, 기준 main 714 + 새 42). **`image_e2e_test.py`(실서버) 는 GPU 사용 가능해지면 실행**

## 의존 관계

- **T001 이 모든 실모델 작업의 선행**(T012 실서버 · T014 · T015 · T017). 라이선스 · 반입은 확인 끝(12-18), MPS · CPU 속도 실측만 남음. T002a(모델 반입)도 실모델 작업의 선행. 가짜 임베딩 기반 T005~T011 은 T001 과 병렬 가능.
- T006 → T009 → T011 → T012. T007 → T012. T013 은 T012 이후.
- 2단계(별도): 동영상 장면 · CAD 미리보기 재사용, 예시 등록 API.
