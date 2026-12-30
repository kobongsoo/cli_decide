---
type: Spec
title: "MD-019 추론 백엔드 고르기 (리눅스 vLLM)"
description: 텍스트 C/S/O 판정 모델을 맥 MLX 서버와 리눅스 GPU vLLM 서버 중 설정으로 고르고, LoRA 변환과 백엔드 비교 도구를 준다.
resource: ../MD-019-inference-backend-vllm/spec.md
sources:
- id: s1
  resource: ../MD-019-inference-backend-vllm/spec.md
  title: MD-019-inference-backend-vllm spec.md
tags:
- vLLM
- 리눅스
- GPU 서버
- 추론 백엔드
- MLX
- LoRA 변환
- PEFT
- logprobs
- LLM_BACKEND
- BACKEND_UNSUPPORTED
- inference backend
---

# 언제 읽나

* 리눅스 GPU 서버에 설치하려고 할 때
* 판정이 `BACKEND_UNSUPPORTED` 나 `MODEL_ERROR` 로 막힐 때
* MLX LoRA 를 vLLM 용으로 바꾸거나 두 백엔드의 판정을 견줄 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `MODELS.LLM_BACKEND` · `BACKENDS` | 설정 (`mlx` · `vllm` 프로파일) | `moai_decide/config/settings.yaml` |
| `BackendProfile` · `load_profile` · `check_label_tokens` | 요청 본문 맞추기 · 토큰 번호 대조 | `moai_decide/src/classifier/backends.py` |
| `first_token` | 첫 토큰 확률 요청 | `moai_decide/src/classifier/logits.py` |
| `check_backend` | 시작 점검 | `moai_decide/src/classifier/llm_classifier.py` |
| `LlmSelfCheck` | LoRA 가 붙었는지 점검 | `moai_decide/src/classifier/llm_selfcheck.py` |
| `convert_folder` | MLX LoRA → PEFT 변환 도구 | `moai_decide/tools/convert_lora_mlx_to_peft.py` |
| `compare_results` | 두 백엔드 비교 도구 | `moai_decide/tools/backend_parity.py` |

# 핵심 결정

* 기본은 `mlx` 이고, 이때 요청 본문은 백엔드 기능이 없던 때와 같다.
* 두 서버 모두 OpenAI 호환 API 라 클래스를 나누지 않고 프로파일 표로 본문만 맞춘다. 첫 토큰 확률로 판정하는 방식은 그대로다.
* vLLM 에서는 `LLM_MODEL` 에 LoRA 이름을 꼭 적는다. 비우면 원본 모델로 조용히 판정할 수 있어서다.
* 라벨 토큰 번호가 서버와 다르면 판정을 막는다. 틀린 토큰에 가중치가 걸리면 모르는 새 오판정이 난다.
* 범위는 문서 · 텍스트 판정이다. vLLM 에서 음성 · 동영상은 막고, 이미지는 `VLM_BASE_URL` 이 있을 때만 받는다.
* 결과의 `llm_backend` 는 mlx 가 아닐 때만 남긴다. 값이 없으면 mlx 다.

# 문서

* [spec](<../MD-019-inference-backend-vllm/spec.md>) - 요구사항 · 성공 기준
* [plan](<../MD-019-inference-backend-vllm/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-019-inference-backend-vllm/tasks.md>) - 작업 목록과 구현 중 정한 것
* [research](<../MD-019-inference-backend-vllm/research.md>) - vLLM 확인표 · LoRA 구조 · 결정과 근거
* [추론백엔드 vLLM 사용설명서](<../MD-019-inference-backend-vllm/추론백엔드_vLLM_사용설명서_20261218.md>) - 기동 · 변환 · 설정 바꾸기

# 관련 스펙

* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 모델 · 백엔드 기록과 재분류
* [MD-014 텍스트 판정 API](<MD-014-text-classify-api.md>) - 같은 백엔드를 쓰는 짧은 글 판정
* [MD-017 음성 파일 판정](<MD-017-audio-classify.md>) - 맥 전용 받아쓰기
