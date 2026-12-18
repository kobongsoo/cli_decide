# Feature Specification: 추론 백엔드 추상화 1단계 — 리눅스 GPU(vLLM)에서 텍스트 C/S/O 판정

- **Feature ID**: MD-019 · **폴더**: `specs/MD-019-inference-backend-vllm/`
- **작성일**: 2026-12-18 · **상태**: Draft
- **기준 커밋**: `9cbfe52` (cli_decide, 맥북 로컬)
- **입력(백로그 요약)**: 지금은 LLM · VLM 이 Apple MLX(mlx_vlm) 서버 전용이라 공공 · 국방 고객의 리눅스 x86 서버에 설치할 수 없다. 첫 토큰 logprobs 를 주는 OpenAI 호환 서버(vLLM, llama.cpp server)를 설정으로 골라 쓰게 하고, LoRA 도 각 백엔드 형식으로 변환한다.
- **검토 의견 반영(12-18)**: 개발 권장. `src/classifier/logits.py` 가 이미 OpenAI 호환 `/v1/chat/completions` 에 `logprobs · top_logprobs · logit_bias` 를 보내므로 호출 형식은 그대로 쓴다. MLX 고유 부분은 top_logprobs 11 상한, `chat_template_kwargs`, HF 캐시 기준 `find_vocab` 정도다. **1단계 = 텍스트 LLM(8082) 판정만 vLLM 으로 + C/S/O 확률 일치 시험.** VLM(8085 이미지 · 동영상 · 택소노미) · llama.cpp(CPU) · Dockerfile 은 2단계.

## User Scenarios & Testing

### User Story 1 — 설정만 바꿔 리눅스 GPU 서버로 문서 판정 (Priority: P1)

납품 담당자가 리눅스 GPU 서버에 vLLM 으로 Qwen3.5-4B + C/S/O LoRA 를 띄우고 `settings.yaml` 에서 백엔드를 `vllm` 으로 바꾸면, `POST /classify` 가 맥에서와 같은 형태의 등급 · 확률을 돌려준다.

**Why this priority**: 리눅스 서버 조달 사양에 응할 수 없는 것이 납품 장벽이다. 텍스트 문서 판정이 제품 핵심 경로다.

**Independent Test**: vLLM 서버를 가리키게 설정한 뒤 `tests/samples` 의 문서 1건을 `/classify` 에 보내면 `grade` · `probabilities{C,S,O}` · `processing.models.llm` 이 채워진 응답이 온다.

**Acceptance Scenarios**:
1. **Given** `MODELS.LLM_BACKEND: vllm`, `LLM_BASE_URL: "http://gpu-srv:8000"`, **When** `POST /classify` 로 hwp 문서를 보내면, **Then** 응답 형식 · 필드가 MLX 때와 같고 `processing.models.llm_backend = "vllm"` 이 남는다.
2. **Given** (설치 실수) vLLM 을 `--lora-modules` 없이 기본 모델만으로 기동했거나 `LLM_MODEL` 이 LoRA 이름이 아님, **When** 서버 시작 · 첫 요청, **Then** 기존 `LlmSelfCheck` 가 실패해 `BLOCK_ON_FAIL` 설정대로 판정을 막고 "LoRA 미적용" 이유를 알린다. (정상 운영은 LoRA 를 붙여 기동 — User Story 3)
3. **Given** `LLM_BACKEND` 미설정, **When** 시작, **Then** 지금처럼 mlx 로 동작한다(기본값 mlx).

### User Story 2 — 백엔드 간 확률 일치 시험 (Priority: P1)

개발자가 같은 문서 묶음을 MLX · vLLM 양쪽에 보내 등급 일치율과 확률 차이를 표로 받는다.

**Why this priority**: 백엔드가 바뀌어도 같은 등급이 나온다는 근거 없이 납품할 수 없다(LoRA 변환 · 양자화 차이).

**Independent Test**: 표본 문서 묶음으로 `tools/backend_parity.py --a mlx --b vllm` 실행 → 문서별 C/S/O 확률 · 1위 등급 · 차이와 요약(일치율 · 평균 절대 차이)이 나온다.

**Acceptance Scenarios**:
1. **Given** 두 서버가 떠 있음, **When** parity 실행, **Then** 요약표와 불일치 문서 목록이 `report/` 에 저장된다.
2. **Given** 한쪽 서버가 꺼짐, **When** 실행, **Then** 어느 서버가 안 되는지 알리고 멈춘다.

### User Story 3 — LoRA 를 vLLM 형식으로 변환 (Priority: P2)

개발자가 MLX 로 학습한 C/S/O LoRA(`finetune/out/qwen35-4b-mc-lora`)를 vLLM 이 읽는 PEFT 형식으로 변환하고, 지문(policy_version 의 lora 라벨)을 남긴다.

**Why this priority**: US1 이 실제 등급을 내려면 필요하지만, 변환 방법이 정해지면 일회성 작업이다.

**Independent Test**: 변환 결과 폴더에 `adapter_config.json` · `adapter_model.safetensors` 가 생기고, vLLM `--lora-modules` 로 띄운 서버에서 `LlmSelfCheck` 가 통과한다.

### Edge Cases

- vLLM 의 `max_logprobs`(서버 옵션) 보다 큰 top_logprobs 요청 → 설정 `TOP_LOGPROBS` 를 백엔드별 상한으로 자르고 경고.
- vLLM 에 LoRA 를 여러 개 올림 → 요청 `model` 은 LoRA 이름이어야 함 → `LLM_MODEL` 에 LoRA 이름을 쓰게 하고 `/v1/models` 목록과 대조.
- vLLM 토크나이저와 `vocab.json` 의 토큰 번호가 다름 → `logit_bias` 가 엉뚱한 토큰에 걸림 → 시작 때 라벨 토큰 번호를 서버 토크나이즈 결과와 대조(가능하면 `/tokenize`).
- 리눅스에 동영상 · 음성(mlx_whisper) 경로는 여전히 없음 → 1단계에서는 그 요청에 "이 백엔드에서 지원 안 함" 오류.
- `chat_template_kwargs.enable_thinking` 이 무시되어 첫 토큰이 `<think>` → `first_token` 이 이미 RuntimeError 를 냄 → 백엔드별 템플릿 인자 설정으로 해결.

## Functional Requirements

- **FR-001**: 시스템은 텍스트 LLM 추론 백엔드를 설정(`mlx` | `vllm`)으로 골라야 하며, 미설정이면 `mlx` 여야 한다.
- **FR-002**: 시스템은 백엔드별로 top_logprobs 상한 · 템플릿 인자 · 모델 이름 규칙을 적용해 같은 요청 형식(`/v1/chat/completions`)으로 첫 토큰 확률을 받아야 한다.
- **FR-003**: 시스템은 시작 때 라벨 토큰 번호(logit_bias 대상)가 서버 토크나이저와 맞는지 확인하고, 다르면 시작 로그에 오류를 남기고 판정을 막아야 한다.
- **FR-004**: 시스템은 결과 `processing.models` 에 백엔드 이름을 남겨야 한다(정책 버전 · 재분류 대상 구분, MD-006).
- **FR-005**: 시스템은 LoRA 가 붙었는지 기존 자가 점검으로 백엔드와 무관하게 확인해야 한다.
- **FR-006**: 시스템은 두 백엔드의 판정 결과를 같은 문서 묶음으로 비교하는 도구를 제공해야 한다.
- **FR-007**: 시스템은 지원하지 않는 경로(VLM · 음성)를 요청받으면 분명한 오류를 돌려줘야 한다(1단계).

## Key Entities

- **백엔드 설정**: LLM_BACKEND · LLM_BASE_URL · LLM_MODEL(서버 모델 · LoRA 이름) · 백엔드별 TOP_LOGPROBS 상한 · 템플릿 인자.
- **판정 결과**: grade · probabilities · first_token · processing.models{llm, lora, llm_backend}.
- **일치 시험 결과**: 문서 id · 백엔드별 확률 · 1위 등급 · 차이.

## Success Criteria

- **SC-001**: 리눅스 GPU 서버(vLLM)에서 `/classify` 텍스트 문서 판정이 끝까지 동작(기존 e2e 문서 표본 전부 응답).
- **SC-002**: 표본 문서 묶음에서 MLX 대비 1위 등급 일치율이 사용자가 정한 기준 이상(제안: 95% 이상, 불일치 문서는 전부 목록화).
- **SC-003**: `LlmSelfCheck` 가 vLLM 에서 통과(세 점검 문장 모두 정답 · 확신도 0.98 이상 — 기존 기준).
- **SC-004**: 백엔드 미설정 맥 환경에서 기존 시험(`pytest tests/`) 결과 변화 없음.

## Assumptions

- 리눅스 검증 서버(GPU 1장 이상)를 쓸 수 있다.
- Qwen3.5-4B 원본(비-MLX) 가중치를 받을 수 있고 vLLM 이 그 구조를 지원한다 — Phase 0 에서 확인.
- MLX LoRA 는 PEFT 형식으로 변환 가능하다(같은 대상 층 · rank) — Phase 0 에서 확인.

## 불명확한 점

- [NEEDS CLARIFICATION: 리눅스 검증 서버는 어떤 GPU 이고 언제 쓸 수 있나요? (AgenticRAG 의 A30 서버를 같이 써도 되는지)]
- [NEEDS CLARIFICATION: 일치율 기준(SC-002) — 95% 로 할지, C 등급만은 100% 일치를 요구할지?]
