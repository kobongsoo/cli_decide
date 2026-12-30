---
type: Spec
title: "MD-020 경량 1차 판정기 (보류)"
description: 4B 모델 앞에 가벼운 판정기를 두어 쉬운 문서를 먼저 끝내려던 안. 후보를 비교한 뒤 이득이 작아 보류했고 그림자 모드는 만들지 않았다.
resource: ../MD-020-fast-cascade-shadow/spec.md
sources:
- id: s1
  resource: ../MD-020-fast-cascade-shadow/spec.md
  title: MD-020-fast-cascade-shadow spec.md
tags:
- 경량 판정기
- 1차 판정
- 캐스케이드
- 속도
- 2B 모델
- Jev
- 임베딩 분류
- 그림자 모드
- 보류
- cascade
- shadow mode
- fast classifier
---

# 언제 읽나

* 판정을 더 빠르게 하려고 작은 모델을 앞에 두자는 말이 나올 때
* 2B LoRA · Jev · 임베딩 분류기를 왜 쓰지 않는지 볼 때
* 처리량이 모자라 이 안을 다시 볼지 정할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `compare_fast_judges.py` | 후보 비교 도구 | `moai_decide/tools/compare_fast_judges.py` |
| `run_time` · `run_judge` · `run_report` | 시간 재기 · 판정 · 표 만들기 | 같은 파일 |
| `text_embedder.py` | 비교 대상이던 임베딩 방식을 되살릴 때 쓸 임베딩 | `moai_decide/src/classifier/text_embedder.py` |
| `MODELS.LLM_BASE_URL` | 지금 판정하는 4B 모델 주소 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* **보류로 확정했다.** 1차 판정기와 그림자 모드는 만들지 않는다. plan 의 `CASCADE` 설정과 `FastClassifier` 는 코드에 없다.
* 까닭: C 를 놓치지 않는 문턱에서 2B 를 앞에 두면 시간이 400자쯤에서 28%, 1,200자가 넘으면 8%만 줄고, 짧은 글은 오히려 14% 늘어난다. 넘어간 문서는 두 번 판정하기 때문이다.
* 4B 를 2B 로 통째로 바꾸지도 않는다. C 를 낮춰 잡는 일이 생기고 실제 공개 문서를 민감으로 올린다.
* Jev 는 문서의 민감 내용을 많이 놓치고, 임베딩 방식은 처음 보는 실제 문서에서 약하다.
* 다시 볼 조건: 처리량이 모자란 고객이 있고, 임베딩을 이미 다른 용도로 만들고 있을 때.
* 그때도 사람 정답이 있는 C 300건 이상에서 놓친 것이 0건이어야 실제 판정에 쓴다.

# 문서

* [spec](<../MD-020-fast-cascade-shadow/spec.md>) - 원래 목표와 후보 비교 결과 · 보류 결정
* [plan](<../MD-020-fast-cascade-shadow/plan.md>) - 만들지 않은 그림자 모드 설계
* [tasks](<../MD-020-fast-cascade-shadow/tasks.md>) - 만들지 않은 작업 목록
* [경량판정기 후보비교 평가보고서](<../MD-020-fast-cascade-shadow/경량판정기_후보비교_평가보고서_20261224.md>) - 정확도 · 시간 비교와 권고

# 관련 스펙

* [MD-013 유사 문서 군집](<MD-013-similar-doc-clusters.md>) - 임베딩을 만드는 기능
* [MD-026 긴 문서 구간 판정](<MD-026-long-doc-chunk-judge.md>) - 긴 문서의 판정 횟수와 시간
* [MD-003 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 확신이 낮은 문서를 사람에게 보내는 규칙
* [MD-019 추론 백엔드(vLLM)](<MD-019-inference-backend-vllm.md>) - 처리량을 늘리는 다른 길
