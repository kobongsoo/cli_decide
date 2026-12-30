---
type: Spec
title: "MD-006 정책 버전 기록 · 재분류 · 등급 이력"
description: 결과마다 어떤 정책과 모델로 판정했는지 지문으로 남기고, 바뀐 기준에 해당하는 결과만 골라 다시 분류하며 등급 변경 이력을 보는 기능.
resource: ../MD-006-policy-version-reclassify/spec.md
sources:
- id: s1
  resource: ../MD-006-policy-version-reclassify/spec.md
  title: MD-006-policy-version-reclassify spec.md
tags:
- 정책 버전
- 정책 지문
- 재분류
- 등급 이력
- 변경 리포트
- 모델 버전
- 감사
- policy_version
- policy_components
- reclassify
- grade_history
- LoRA
- fingerprint
---

# 언제 읽나

* 정책이나 모델을 바꾼 뒤 어떤 결과를 다시 분류할지 고를 때
* 어떤 기준으로 판정했는지 감사 자료로 보여 줄 때
* 새 판정 기준 파일이나 설정 절을 더할 때(지문 등록)
* 문서 등급이 언제 왜 바뀌었는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `PolicyRegistry` | 판정 기준 지문 등록부 | `moai_decide/src/policy/policy_version.py` |
| `bundle_version` · `lora_label` | 묶음 지문 · LoRA 이름과 지문 | `moai_decide/src/policy/policy_version.py` |
| `GET /policy/version` | API. 지금 지문 · 모델 · 등록 안 된 정책 파일 | `moai_decide/src/server/app.py` |
| `POST /reclassify` · `GET /reclassify/preview` | API. 재분류 · 대상 수만 보기 | `moai_decide/src/server/app.py` |
| `GET /reclassify/{batch_id}` | API. 배치 진행률 | `moai_decide/src/server/app.py` |
| `GET /statistics/changes` | API. 등급 변경 리포트 | `moai_decide/src/server/app.py` |
| `select_targets` · `enqueue_targets` | 대상 고르기 · 작업 넣기 | `moai_decide/src/server/reclassify.py` |
| `grade_history` | 등급 이력 표 | `moai_decide/src/server/result_store.py` |
| `RECLASSIFY` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 지문은 둘이다. `policy_version` 은 서버가 읽은 기준 전체의 묶음, `policy_components` 는 그 결과에 실제로 쓰인 기준만이다. 바뀐 원인별로 대상을 고르기 위해서다.
* 파일은 바이트 그대로 지문을 낸다. 주석만 고쳐도 바뀌므로 재분류 전에 `preview` 로 대상 수를 본다.
* 설정은 판정에 영향을 주는 절만 지문을 낸다. 포트나 경로가 바뀌었다고 정책이 바뀐 것으로 보지 않는다.
* 자동 재분류는 하지 않는다. 운영자가 조건(정책 · 구성 요소 · 모델 · 기간 · 등급 · 문서 ID)을 주고 요청한다.
* 재분류는 비동기 큐에 낮은 우선순위로 넣어 실시간 요청을 막지 않는다. `ASYNC` 가 꺼져 있으면 503, 대상이 `MAX_BATCH` 를 넘으면 400 이다.
* 문서마다 최신 결과 하나만 대상이다. 문서 ID 가 없으면 경로로 구분하고 '키 약함'으로 표시한다.
* 사람이 정한 등급은 재분류해도 바뀌지 않는다.

# 문서

* [spec](<../MD-006-policy-version-reclassify/spec.md>) - 구성 요소 표, 요구사항 · 성공 기준
* [plan](<../MD-006-policy-version-reclassify/plan.md>) - 설계 결정과 응답 · 요청 예시
* [tasks](<../MD-006-policy-version-reclassify/tasks.md>) - 작업 목록과 구현 메모
* [정책버전재분류 사용설명서](<../MD-006-policy-version-reclassify/정책버전재분류_사용설명서_20261216.md>) - 지문 보는 법, 재분류 순서

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 재분류 작업을 처리하는 큐
* [MD-003 트리아지 · 검토](<MD-003-triage-review.md>) - 사람 확정 등급 유지
* [MD-005 업무 기본등급](<MD-005-business-grade-inherit.md>) - 매핑 지문과 `POST /policy/reload`
* [MD-025 모델 카드](<MD-025-model-card.md>) - 모델과 정책 정보를 문서로 보여 줌
