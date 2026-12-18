# Research: MD-019 추론 백엔드 1단계 (텍스트 LLM · vLLM)

- 작성 2026-12-18 · 브랜치 `md019-vllm-backend`
- 이 문서는 tasks T001 · T016 의 기록이다. **T001(리눅스 vLLM 실제 확인)은 리눅스 GPU 서버 확보 후 실행** — 아래 1절은 그때 채울 빈 칸이다.

## 1. T001 — vLLM 사전 확인 (리눅스 GPU 서버 확보 후 실행, 미검증)

확인할 것과 명령 (서버 확보 뒤 그대로 돌리고 결과를 표에 적는다):

```bash
# 1) 원본 + 변환 LoRA 로 기동
vllm serve /models/Qwen3.5-4B --enable-lora --lora-modules mc=/models/qwen35-4b-mc-lora-peft \
  --max-logprobs 20 --max-lora-rank 16 --port 8000
# 2) 모델 목록에 LoRA 이름(mc)이 보이는지
curl -s http://gpu-srv:8000/v1/models
# 3) 라벨 토큰 번호 (/tokenize)
curl -s http://gpu-srv:8000/tokenize -H 'Content-Type: application/json' -d '{"model":"mc","prompt":" A","add_special_tokens":false}'
# 4) 첫 토큰 logprobs · logit_bias · thinking 끔
curl -s http://gpu-srv:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"mc","messages":[{"role":"user","content":"Answer with one letter (A/B/C):"}],"max_tokens":1,"temperature":0,"chat_template_kwargs":{"enable_thinking":false},"logprobs":true,"top_logprobs":20,"logit_bias":{"32":10}}'
```

| 항목 | 기대 | 결과 |
|---|---|---|
| Qwen3.5-4B 원본 기동 (Gated DeltaNet `linear_attn` 층 지원) | 뜸 | (미검증) |
| `--lora-modules` 로 변환 LoRA 붙음 — `linear_attn.in_proj_*` · `out_proj` 대상 포함 | `/v1/models` 에 `mc` | (미검증) |
| `logprobs` · `top_logprobs` 20 | `choices[0].logprobs.content[0].top_logprobs` 20개 | (미검증) |
| `logit_bias` | 라벨 토큰 확률 오름 | (미검증) |
| `chat_template_kwargs.enable_thinking=false` | 첫 토큰이 `<think>` 아님 | (미검증) |
| `/tokenize` | `{"tokens":[…]}` | (미검증) |

**가장 큰 위험**: 이 LoRA 는 언어모델 Linear 층 전부(248개 모듈)에 붙어 있고, 그중 24개 층은 `linear_attn.in_proj_qkv · in_proj_z · in_proj_a · in_proj_b · out_proj` 이다. vLLM 이 이 층들을 한 행렬로 묶어(packed) 두면 PEFT LoRA 가 그 이름으로 붙지 않을 수 있다. 안 붙으면 **대안 = LoRA 를 원본에 병합한 단일 모델로 서빙**(리눅스 서버에서 PEFT `merge_and_unload()`), 이때 `LLM_MODEL` 은 병합 모델 이름, `MODEL_IS_LORA_NAME: false`.

## 2. T016 — MLX 어댑터 구조 (확인함, 2026-12-18)

대상: `/Volumes/데이터/project/Decide/finetune/out/qwen35-4b-mc-lora` (머리만 읽음, 모델은 올리지 않음)

| 항목 | 값 | 출처 |
|---|---|---|
| 형식 | `adapter_config.json` + `adapters.safetensors` (130MB, F32) | 폴더 |
| 설정 | `fine_tune_type: lora`, `num_layers: -1`, `lora_parameters {rank: 16, scale: 2.0, dropout: 0.05, keys: [...]}` | adapter_config.json |
| 학습 값 | `LORA_RANK 16`, `LORA_ALPHA 32` → scale = 32/16 = 2.0 | train_settings.json |
| 텐서 | 496개 = 모듈 248개 × (lora_a, lora_b) | safetensors 머리 |
| 키 이름 | `language_model.model.layers.{0..31}.{mlp.gate_proj · up_proj · down_proj, self_attn.q/k/v/o_proj, linear_attn.in_proj_qkv · in_proj_z · in_proj_a · in_proj_b · out_proj}.lora_a/.lora_b` | 〃 |
| 층 구성 | mlp 32층, self_attn 8층(3 · 7 · 11 … 31), linear_attn 24층 | 〃 |
| 모양 | `lora_a (in, r)`, `lora_b (r, out)` 예) in_proj_qkv a [2560,16] · b [16,8192] | 〃 |
| 계산식 | `y = W·x + scale·(x @ lora_a) @ lora_b` | `~/mlx/.venv/…/mlx_vlm/trainer/peft/lora_layers.py` LoRALinear |

→ PEFT 로는 `lora_A.weight = lora_aᵀ (r, in)`, `lora_B.weight = lora_bᵀ (out, r)`, `lora_alpha = scale × r = 32`. 이름은 `base_model.model.<HF 접두>layers.N.….lora_A.weight`. HF 접두는 원본 가중치의 `model.safetensors.index.json` 으로 확인해야 한다(기본값 `model.language_model.` 로 둠, **미검증**).

## 3. 결정 · 근거 (구현하며 정한 것)

| 결정 | 근거 | 대안 |
|---|---|---|
| 프로파일 표(`src/classifier/backends.py`)로 본문만 조정 | 두 서버 모두 OpenAI 호환 `/v1/chat/completions` | 백엔드별 클래스 (중복) |
| 프로파일이 없거나 mlx 면 요청 본문 바이트까지 예전과 같음 | SC-004, 시험으로 못 박음 | — |
| vllm 은 `LLM_MODEL` 필수(LoRA 이름), 시작 때 `/v1/models` 에 있는지 확인 | 비우면 목록 첫 모델(원본)로 조용히 판정 | — |
| 로컬 vocab 이 없으면 서버 `/tokenize` 번호로 logit_bias | vllm 은 모델 이름이 LoRA 이름이라 HF 캐시에서 vocab 을 못 찾음 → bias 0개가 됨 | VOCAB_PATH 필수 (설치 부담) |
| 로컬 vocab 이 있고 번호가 다르면 판정 막음(5005 → MODEL_ERROR) | FR-003, 조용한 오판정 방지 | 경고만 |
| `processing.models.llm_backend` 는 **mlx 가 아닐 때만** 기록 (없으면 mlx) | 맥 결과 · 기존 결과의 models 가 그대로(기존 시험 불변, 재분류 비교 일관) | 늘 기록 — 결정 필요하면 사용자 확인 |
| 음성 · 동영상은 `SUPPORTS_STT=false` 면, 이미지 · 동영상은 `VLM_BASE_URL` 이 비면 `BACKEND_UNSUPPORTED` (mlx 는 검사 안 함) | FR-007 | — |
| LoRA 변환 도구는 표준 라이브러리만 (safetensors 직접 읽고 씀) | 서버 `.venv` 에 numpy · safetensors 없음, 새 의존성 0 | safetensors + numpy 개발 의존성 |
