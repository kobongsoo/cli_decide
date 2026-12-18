# Tasks: MD-019 추론 백엔드 추상화 1단계 (텍스트 LLM · vLLM)

- 기준 커밋: `9cbfe52` · 입력: `spec.md`, `plan.md`
- 형식: `- [ ] T번호 [P] [US#] 설명 — 파일 경로` (경로는 `moai_decide/` 기준, [P] = 다른 파일이라 병렬 가능). 테스트를 구현보다 먼저 쓰고 실패를 확인한다.
- **MVP 범위**: Phase 1~3 (US1) — vLLM 서버를 가리켜 `/classify` 텍스트 판정이 끝까지 동작하고 자가 점검이 통과.

## Phase 1 — Setup

- [ ] T001 리눅스 서버에서 vLLM 사전 확인: Qwen3.5-4B 원본 기동, `logprobs/top_logprobs`, `logit_bias`, `chat_template_kwargs.enable_thinking=false`, `/tokenize` 응답을 curl 로 확인하고 결과를 기록 — specs/MD-019-inference-backend-vllm/research.md — ⏸ 리눅스 GPU 서버 확보 후 실행 (명령 · 확인표는 research.md 1절)
- [x] T002 [P] `MODELS.LLM_BACKEND: "mlx"` 와 `BACKENDS` 프로파일 추가(기본 동작 불변, [bong][날짜] MD-019 주석) — config/settings.yaml — 12-18

## Phase 2 — Foundational

- [x] T003 [P] 시험 먼저: 프로파일별 요청 본문(top_logprobs 상한 자르기, 템플릿 인자), LLM_BACKEND 미설정 = mlx 본문이 지금과 바이트까지 같음 — tests/test_backends.py — 12-18, tests/test_backends.py (+ tests/fake_llm_server.py 가짜 OpenAI 호환 서버)
- [x] T004 `BackendProfile` · `load_profile(settings)` · `apply(body)` 구현 — src/classifier/backends.py
- [x] T005 `first_token(…, profile=None)` 이 profile 로 본문 조정(None 이면 지금 그대로) — src/classifier/logits.py — 프로파일이 없으면 profile 인자를 넘기지 않아 예전 호출 그대로

## Phase 3 — US1 vLLM 으로 텍스트 판정 (P1) 🎯 MVP

- [x] T006 [US1] 시험 먼저: 라벨 토큰 번호 대조 — 가짜 `/tokenize` 가 다른 번호를 주면 분류기가 `MODEL_ERROR` 로 막음 — tests/test_label_tokens.py — 12-18, 13개
- [x] T007 [US1] `check_label_tokens()` 구현(CHECK_TOKENIZE 인 백엔드만), 시작 로그 — src/classifier/llm_classifier.py — check_backend() = /v1/models 의 LoRA 이름 + /tokenize 대조, 실패 5005 · 서버 꺼짐이면 첫 판정 때 다시
- [x] T008 [US1] 서버가 settings 에서 profile 을 만들어 분류기 · 자가 점검 · 텍스트 API(MD-014) · 재분류에 전달 — src/server/app.py — 문서 · /classify/text · 재분류 · 비동기는 모두 _g_classifier 를 거쳐 자동 적용. VLM · 동영상 scene_text 의 8082 호출은 프로파일 없이 예전 본문(1단계 범위 밖)
- [x] T009 [US1] `processing.models.llm_backend` 기록 · PEFT 폴더 지문 — src/policy/policy_version.py — llm_backend 는 mlx 가 아닐 때만 기록 (없으면 mlx), 재분류 model_changed 에 llm_backend 추가
- [x] T010 [US1] vllm 전용 환경에서 VLM · 음성 · 동영상 요청은 "이 백엔드에서 지원 안 함" 오류(설정 `MODELS.VLM_BASE_URL` 이 비었을 때) — src/server/app.py — 오류 코드 BACKEND_UNSUPPORTED — 음성 · 동영상(SUPPORTS_STT=false), 이미지 · 동영상(VLM_BASE_URL 비었을 때). CAD 는 막지 않음
- [x] T011 [US1] 자가 점검 메시지에 백엔드 이름 — src/classifier/llm_selfcheck.py — 메시지 '[vllm]' 표시 + vLLM 기동 안내, 5005 는 '실패'
- [ ] T012 [US1] 리눅스 vLLM 실서버로 `tests/e2e_test.py` 문서 표본 실행, 응답 형식 확인(SC-001) — tests/e2e_test.py (--base-url 옵션 필요 시 추가) — ⏸ 리눅스 GPU 서버 확보 후 실행 (가짜 vLLM 서버 + 실제 moai_decide 서버 9119 로 문서 · 텍스트 · 이미지 · 동영상 응답 형식은 12-18 확인 — 사용설명서 7절)

## Phase 4 — US2 백엔드 일치 시험 (P1)

- [x] T013 [US2] 시험 먼저: 가짜 두 서버 응답으로 비교표 계산(일치율 · 평균 절대 차이 · C 불일치 표시) — tests/test_backends.py — 12-18, tests/test_backend_parity.py 6개
- [x] T014 [US2] `backend_parity.py` 구현(서버 접속 실패 시 어느 쪽인지 알리고 멈춤) — tools/backend_parity.py — 종료 코드 2 = 서버 접속 실패(A/B 표시), 3 = 백엔드 시작 점검 실패, 4 = 표본 없음
- [ ] T015 [US2] MLX ↔ vLLM 실측, 확신도 분포 · TRIAGE 문턱 영향 포함 보고서(SC-002) — ../report/백엔드일치_평가보고서_2026MMDD.md — ⏸ 리눅스 GPU 서버 확보 후 실행 (T018 이후 의미 있음). 일치율 기준은 [NEEDS CLARIFICATION] 2 — 사용자 결정

## Phase 5 — US3 LoRA 변환 (P2)

- [x] T016 [US3] MLX 어댑터 구조 조사(키 이름 · rank · 대상 층 · 행렬 방향) — specs/MD-019-inference-backend-vllm/research.md — 12-18, research.md 2절 (rank 16 · scale 2.0 · 248 모듈 · linear_attn 24층)
- [x] T017 [US3] 시험 먼저: 작은 가짜 어댑터로 변환 → PEFT 키 · 모양 확인 — tests/test_backends.py (또는 tests/test_lora_convert.py) — 12-18, tests/test_lora_convert.py 7개 (작은 가짜 텐서 · MLX 식 = PEFT 식 값 비교 · 실제 어댑터는 이름만)
- [ ] T018 [US3] `convert_lora_mlx_to_peft.py` 구현 → 실제 어댑터 변환 → vLLM `--lora-modules` 기동 → `LlmSelfCheck` 통과(SC-003). 실패 시 병합 모델 대안 기록 — tools/convert_lora_mlx_to_peft.py — ⏸ 변환 도구 구현 완료(12-18, 표준 라이브러리만). 실제 4B 어댑터 변환 → vLLM --lora-modules 기동 → LlmSelfCheck 는 리눅스 GPU 서버 확보 후 실행. HF 층 이름 접두(--target-prefix)와 linear_attn LoRA 지원 여부가 미검증 — research.md 1절 위험

## Phase 6 — Polish

- [x] T019 [P] 사용설명서(리눅스 vLLM 기동 · LoRA 변환 · settings 바꾸기 · 지원 범위) — ../doc/추론백엔드_vLLM_사용설명서_2026MMDD.md — doc/추론백엔드_vLLM_사용설명서_20261218.md (실서버 단계는 미검증 표시)
- [x] T020 [P] design.md 9-1 AI 모델 표에 백엔드 선택 반영 — ../doc/design.md
- [x] T021 [P] 서드파티 라이선스(vLLM 은 서버 설치물 — 고지 여부 확인) — THIRD_PARTY_LICENSES.md — vLLM 은 고객 서버에 따로 설치(Apache-2.0) — 6-1절 추가
- [x] T022 맥 기본 환경 회귀 `pytest tests/`(SC-004) — tests/ — 12-18 714 OK (skipped=42), 기준선 668 OK (skipped=42) + 새 시험 46

## 의존 관계

- T001 이 먼저(안 되면 계획 수정). T003 → T004 → T005 → T006~T011.
- US1 실서버 확인(T012)과 US2 실측(T015)은 **US3 변환(T018) 이후**에 의미가 있음 — 코드 작업(T006~T011, T013~T014)은 병렬로 먼저 가능.
- 2단계(별도 기능으로 분리 예정): VLM(8085) vLLM Qwen-VL, llama.cpp CPU(`convert_lora_to_gguf`), 리눅스 Dockerfile, 음성(mlx_whisper 대체).

## 진행 기록

- 2026-12-18 코드 작업(브랜치 `md019-vllm-backend`) : T002~T011 · T013 · T014 · T016 · T017 · T019~T022 완료. 맥 GPU 학습 중이라 MLX 서버는 띄우지 않았고, 모든 시험은 가짜 OpenAI 호환 서버로 했다.
- 남은 것 (리눅스 GPU 서버 확보 후 실행) : T001 vLLM 사전 확인, T012 실서버 e2e, T015 MLX ↔ vLLM 실측 보고서, T018 실제 4B LoRA 변환 · vLLM 기동 · 자가 점검.
- 사용자 결정 남음 (spec '불명확한 점') : ① 리눅스 검증 서버 GPU · 시기 (AgenticRAG A30 공용 여부) ② SC-002 일치율 기준 (95% / C 100%).
- 구현 중 정한 것 (뒤집을 수 있음) : `processing.models.llm_backend` 는 mlx 가 아닐 때만 기록 — 늘 기록하려면 app `_recorded_llm_backend()` 한 곳만 바꾸면 되지만 기존 결과 · 시험의 models 비교가 바뀐다.
