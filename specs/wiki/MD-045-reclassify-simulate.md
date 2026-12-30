---
type: Spec
title: "MD-045 정책 · 모델 변경 영향 시뮬레이션 (등급 이동 미리보기)"
description: 정책 파일이나 모델을 바꾸기 전에 저장된 결과에서 층화 표본을 뽑아 새 기준으로 저장 없이 다시 판정하고, 등급 이동 행렬 · 하향 목록 · 근거가 바뀐 문서를 리포트로 보여 줌. 기본 꺼짐.
resource: ../MD-045-reclassify-simulate/spec.md
sources:
- id: s1
  resource: ../MD-045-reclassify-simulate/spec.md
  title: MD-045-reclassify-simulate spec.md
tags:
- 재분류 시뮬레이션
- 영향 분석
- 등급 이동
- 하향 목록
- 미리보기
- 정책 변경
- 모델 변경
- 층화 표본
- simulation
- dry run
- what-if
- reclassify simulate
- RECLASSIFY_SIMULATE
---

# 언제 읽나

* `cso_policy.yaml` 이나 LoRA 모델을 바꾸기 전에 등급이 얼마나 바뀔지 볼 때
* 재분류(MD-006) 전에 내려가는 문서가 있는지 확인할 때
* 저장하지 않고 판정만 하는 길(`_classify_pipeline`)이 왜 있는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /reclassify/simulate` · `GET /reclassify/simulate/{id}` | API. 시뮬레이션 만들기 · 리포트(`?format=md`), 목록 · 취소도 있음 | `moai_decide/src/server/simulate_api.py` |
| `draw_stratified_sample` · `build_report` | 층화 표본 · 리포트 계산 | `moai_decide/src/server/reclassify_simulate.py` |
| `SimulationStore` | 시뮬레이션 기록(결과 DB와 다른 파일) | `moai_decide/src/server/simulate_store.py` |
| `RECLASSIFY_SIMULATE` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 후보 정책은 후보 폴더(`config/candidates/`) 안의 파일 이름으로 고른다. 후보 모델은 설정에 등록한 이름으로만 고른다(요청에 주소를 받지 않음).
* 표본은 지금 등급 × 업무 코드 × 확장자로 층을 나눠 뽑는다. 기본 300건, 상한 500건. 같은 seed면 같은 표본이다.
* 판정은 지금 분류 경로(logits 확률 · 상향 사슬 · 트리아지)를 그대로 타고, 판정기만 요청 하나 동안 후보로 바꾼다.
* 결과 DB · 등급 이력 · 검토 이력 · 경보에는 아무것도 쓰지 않는다.
* 작업 큐에 재분류보다 낮은 우선순위로 넣는다. 한 번에 하나만 돈다. 비동기(`ASYNC`)가 꺼져 있으면 쓸 수 없다.
* 원본이 없거나 본문이 바뀐 문서는 '재판정 불가'로 세고, 텍스트 · URL · 문서 외 유형은 처음부터 표본에서 뺀다(`excluded`).
* 도는 중에 후보나 지금 정책이 바뀌면 `stale` 로 끝난다.
* 리포트에는 문서 글 · 키워드 · 발췌를 넣지 않는다. 근거는 호수 범위 · 기관 세부항목 · 등급 출처 · 검토 사유만 견준다.
* 시뮬레이션 ID를 재분류 승인 조건으로 걸 수 있다(`REQUIRE_FOR_RECLASSIFY`, 기본 꺼짐).

# 문서

* [spec](<../MD-045-reclassify-simulate/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-045-reclassify-simulate/plan.md>) - 결정과 고치는 곳, API · 설정 예시
* [tasks](<../MD-045-reclassify-simulate/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-006 정책 버전 기록 · 재분류 · 등급 이력](<MD-006-policy-version-reclassify.md>) - 대상 고르기 · 지문 · 실제 재분류
* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 시뮬레이션 작업을 돌리는 큐
* [MD-003 확률 기반 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 사람 확정 등급 유지
* [MD-038 판정 근거 가림](<MD-038-evidence-redact.md>) - 리포트에 글을 넣지 않는 원칙
* [MD-019 추론 백엔드 고르기](<MD-019-inference-backend-vllm.md>) - 두 LLM 서버 비교 도구
