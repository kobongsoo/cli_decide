# Implementation Plan: MD-019 추론 백엔드 추상화 1단계 (텍스트 LLM · vLLM)

- **Feature ID**: MD-019 · **Spec**: `specs/MD-019-inference-backend-vllm/spec.md`
- **작성일**: 2026-12-18 · **기준 커밋**: `9cbfe52`

## Summary

`logits.first_token()` 이 만드는 요청 본문에서 백엔드별로 다른 부분(top_logprobs 상한, `chat_template_kwargs`, 모델 이름)을 작은 프로파일 표로 분리하고, `settings.yaml MODELS.LLM_BACKEND` 로 고른다. 라벨 토큰 번호를 서버 토크나이저와 대조하는 시작 점검을 더하고, 기존 `LlmSelfCheck` 를 그대로 LoRA 점검에 쓴다. MLX LoRA → PEFT 변환 도구와 백엔드 일치 시험 도구를 만든다. 백로그 8~12 MD 중 **1단계 4~6 MD 추정**(VLM · llama.cpp · Dockerfile 제외).

## Technical Context

- **언어 · 버전**: Python 3.12 (`.venv`, 커밋 a61634e 이후 서버 가상환경)
- **의존성**: 서버 쪽 새 의존성 없음(urllib 그대로). 변환 도구만 `safetensors`, `numpy`(개발용 requirements-dev). vLLM 은 **리눅스 서버에 따로 설치**(서버 코드 의존성 아님)
- **저장소**: 결과 DB(`data/moai_decide_results.db`)의 `processing.models` 에 llm_backend 추가
- **테스트**: pytest — HTTP 응답을 흉내 낸 가짜 서버(로컬 스레드 HTTP)로 백엔드별 본문 검사, 실서버 parity 는 도구로
- **대상 환경**: 맥(MLX, 기존) + 리눅스 x86 GPU(vLLM)
- **성능 목표**: 판정 응답 시간은 기록만(1단계 목표 없음)
- **제약**: 기본 동작(mlx) 불변, logits 확률 판정 방식 유지

## Constitution Check

| 원칙 | 이 기능 | 결과 |
|---|---|---|
| settings.yaml 설정 주도 | `MODELS.LLM_BACKEND`, `BACKENDS.<이름>.TOP_LOGPROBS_MAX · TEMPLATE_KWARGS · MODEL_IS_LORA_NAME` | ✅ |
| cso_policy.yaml 정책 | 바꾸지 않음 | ✅ |
| security.py 검사 | 새 엔드포인트 없음. LLM_BASE_URL 은 설정에서만 읽음(요청으로 바꿀 수 없음) | ✅ |
| logits 확률 유지 | 첫 토큰 logprobs + logit_bias 그대로, 백엔드만 바뀜 | ✅ |
| [bong][날짜] 주석 | 바뀌는 줄마다 `# [bong][2026-12-xx] MD-019 …` | ✅ |

## Project Structure

```
moai_decide/
├── config/settings.yaml                 # (수정) MODELS.LLM_BACKEND, BACKENDS 프로파일
├── src/classifier/
│   ├── backends.py                      # (신규) BackendProfile · load_profile(settings) · apply(body)
│   ├── logits.py                        # (수정) first_token(profile=…) 이 본문을 profile 로 조정, top_logprobs 상한 자르기
│   ├── llm_classifier.py                # (수정) 생성 때 profile 받기, 시작 점검 check_label_tokens()
│   └── llm_selfcheck.py                 # (수정 최소) 메시지에 백엔드 이름
├── src/policy/policy_version.py         # (수정) models 에 llm_backend, PEFT 어댑터 지문(adapter_model.safetensors)
├── src/server/app.py                    # (수정) 설정 읽어 profile 전달, VLM · 음성 경로가 vllm 전용 환경에서 불가 시 오류
├── tools/
│   ├── convert_lora_mlx_to_peft.py      # (신규) MLX adapters.safetensors → PEFT
│   └── backend_parity.py                # (신규) 같은 문서 묶음을 두 서버에 보내 비교표
├── tests/
│   ├── test_backends.py                 # (신규) 프로파일별 요청 본문, 상한 자르기, 기본 mlx
│   └── test_label_tokens.py             # (신규) 토큰 번호 대조 실패 시 차단
└── 추론백엔드_vLLM_사용설명서_2026MMDD.md   # (신규)
백엔드일치_평가보고서_2026MMDD.md            # (신규, 이 스펙 폴더)
```

## Phase 0 — Research (결정 · 근거 · 대안)

1. **추상화 위치 = 요청 본문 프로파일** — 근거: 세 백엔드 모두 OpenAI 호환 `/v1/chat/completions` 를 쓰므로 클라이언트 클래스를 나눌 필요가 없다. 대안: 백엔드별 어댑터 클래스(코드 중복).
2. **vLLM 지원 확인(T001)** — Qwen3.5-4B 원본 가중치가 vLLM 에서 도는지, `logprobs/top_logprobs`(서버 `--max-logprobs`), `logit_bias`, `chat_template_kwargs`(enable_thinking=false) 동작을 실제 서버로 확인. 안 되면 대안: SGLang(같은 OpenAI 호환) 또는 2단계 llama.cpp 를 먼저.
3. **LoRA = PEFT 로 변환 후 `--enable-lora --lora-modules mc=<경로>`** — 근거: vLLM 은 PEFT LoRA 를 읽음. MLX 키 이름 · 행렬 방향(transposed)을 매핑. 대안: LoRA 를 원본에 병합(merge)해 단일 모델로 서빙 — 더 단순하지만 어댑터 교체 · 지문 관리(MD-006)가 어려움 → 변환 실패 시 대안으로 남김.
4. **토큰 번호 대조** — vocab.json 은 HF 토크나이저 것이므로 같은 원본이면 같아야 하나, 시작 때 `/tokenize`(vLLM 제공) 로 라벨 문자열을 다시 토크나이즈해 대조. 대안: 대조 없이 신뢰(잘못되면 조용히 오판정 — 8082 LoRA 무시 사고와 같은 종류라 거부).
5. **일치 기준** — 1위 등급 일치율 + C/S/O 확률 평균 절대 차이, C 등급 불일치는 따로 표시. 기준값은 clarification 2.

## Phase 1 — Design

### data-model

`processing.models` (추가): `"llm_backend": "mlx" | "vllm"`. lora 라벨은 기존 `'<폴더>@<지문12>'` — PEFT 폴더면 `adapter_model.safetensors` 로 지문.

### 설정 계약 (settings.yaml)

```yaml
MODELS:
  # [bong][2026-12-xx] MD-019 텍스트 LLM 추론 백엔드 (mlx = 맥 mlx_vlm 서버, vllm = 리눅스 GPU)
  LLM_BACKEND: "mlx"
  LLM_BASE_URL: "http://localhost:8082"
  LLM_MODEL: "…"            # vllm 이면 --lora-modules 에 준 이름 (예: "mc")
BACKENDS:
  mlx:  {TOP_LOGPROBS_MAX: 11, TEMPLATE_KWARGS: {enable_thinking: false}}
  vllm: {TOP_LOGPROBS_MAX: 20, TEMPLATE_KWARGS: {enable_thinking: false}, CHECK_TOKENIZE: true}
```

### 서버 기동 예 (리눅스)

```bash
vllm serve /models/Qwen3.5-4B --enable-lora --lora-modules mc=/models/qwen35-4b-mc-lora-peft \
  --max-logprobs 20 --port 8000
```

### 도구 계약

```bash
python tools/convert_lora_mlx_to_peft.py --mlx finetune/out/qwen35-4b-mc-lora --base Qwen/Qwen3.5-4B --out out/qwen35-4b-mc-lora-peft
python tools/backend_parity.py --a http://localhost:8082 --b http://gpu-srv:8000 --model-b mc \
  --samples tests/samples --out ../specs/MD-019-inference-backend-vllm/백엔드일치_평가보고서_2026MMDD.md
```

### quickstart (검증 절차)

1. 맥에서 `pytest tests/test_backends.py tests/test_label_tokens.py` → 기본 mlx 본문이 지금과 같음.
2. 리눅스에서 변환 LoRA 로 vLLM 기동 → 맥 서버 settings 를 vllm 으로 → `/health` · 자가 점검 통과.
3. `tests/e2e_test.py` 문서 표본 → 응답 형식 확인.
4. `backend_parity.py` → 일치율 · 불일치 목록 확인.

## Complexity Tracking

| 항목 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 토큰 번호 대조 | logit_bias 가 틀린 토큰에 걸리면 조용히 오판정 | 대조 없이 신뢰 — 과거 LoRA 무시 사고와 같은 위험 |
| LoRA 변환 도구 | 어댑터 교체 · 지문 유지 | 병합 모델 — 변환 실패 시 대안으로만 |

## 위험과 대책

- **vLLM 이 Qwen3.5 를 지원하지 않음** → T001 에서 먼저 확인, 안 되면 SGLang 또는 llama.cpp(2단계) 우선으로 계획 수정.
- **변환 LoRA 확률 차이** → parity 로 측정, 기준 미달이면 리눅스용 LoRA 재학습(PEFT) 검토.
- **양자화 차이(MLX 4bit ↔ vLLM bf16)** → 확률 분포가 달라 TRIAGE 문턱 재조정이 필요할 수 있음 → parity 보고서에 확신도 분포 비교 포함.
- **VLM · 음성 경로 부재** → 1단계 납품 범위를 문서 · 텍스트로 명시.
