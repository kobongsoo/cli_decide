---
type: Spec
title: "MD-003 확률 기반 트리아지 · 사람 검토"
description: 분류 확률로 자동 확정할 결과와 사람이 볼 결과를 나누고, 담당자의 확인 · 상향 · 하향 승인을 기록하며 사람이 정한 등급을 지키는 규칙과 API.
resource: ../MD-003-triage-review/spec.md
sources:
- id: s1
  resource: ../MD-003-triage-review/spec.md
  title: MD-003-triage-review spec.md
tags:
- 트리아지
- 검토 필요
- 사람 검토
- 승인
- 하향
- 과소 분류
- 표본 점검
- 문턱
- 잠정 등급
- triage
- review_status
- needs_review
- manual_override
---

# 언제 읽나

* 결과가 왜 `needs_review` 또는 `auto_confirmed` 인지 볼 때
* 검토 문턱이나 표본 점검 비율을 바꿀 때
* 새 기능의 결과를 검토 목록에 올리는 사유를 더할 때
* 재분류했는데 등급이 안 바뀌는 이유(사람 확정)를 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `decide_review_status` | 검토 여부 · 사유 · 잠정 등급 정하기 | `moai_decide/src/server/triage.py` |
| `is_sampled` · `underclass_risk` | 표본 뽑기 · 과소 분류 위험 계산 | `moai_decide/src/server/triage.py` |
| `validate_review_action` · `validate_approve_action` | 검토 · 승인 규칙 | `moai_decide/src/server/triage.py` |
| `REVIEW_REASONS_BY_RISK` | 검토 사유 목록(위험한 순서) | `moai_decide/src/server/triage.py` |
| `POST /results/{request_id}/review` · `POST /results/{request_id}/approve` | API. 확인 · 변경 · 하향 승인 | `moai_decide/src/server/app.py` |
| `GET /results/{request_id}/history` · `GET /triage/stats` | API. 검토 이력 · 통계 | `moai_decide/src/server/app.py` |
| `find_manual_override` | 사람이 정한 등급 찾기 | `moai_decide/src/server/result_store.py` |
| `TRIAGE` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본은 켜짐이다. AI 판정 등급(`code`)과 확률은 바꾸지 않고, 최종 등급은 `final_grade` 에 따로 둔다.
* 유출로 이어지는 쪽은 과소 분류다. 그래서 최종 등급보다 높은 등급일 확률이 문턱을 넘으면 검토로 보낸다.
* 확신이 높은 C 는 검토하지 않는다. 틀려도 과잉 분류라서다. 기관 규정이 요구하면 `ALWAYS_REVIEW_GRADES` 에 C 를 넣는다.
* 검토 대기 중에는 `provisional_grade`(최종 등급과 위험 등급 중 높은 쪽)로 다룬다. 대기가 쌓여도 자동 확정으로 넘기지 않는다.
* 상향은 바로 반영한다. 하향은 사유가 필수이고, 기본 설정에서는 요청한 사람이 아닌 승인자가 승인해야 반영된다.
* 사람이 정한 등급은 같은 문서를 다시 분류해도 유지한다. 문서 ID 로 찾고, 없으면 본문 해시로 찾는다.
* 자동 확정분도 일부(기본 5%)를 표본으로 검토한다. 요청 ID 해시로 뽑아 언제 다시 계산해도 같다.

# 문서

* [spec](<../MD-003-triage-review/spec.md>) - 판정 규칙과 예시, 요구사항 · 성공 기준
* [plan](<../MD-003-triage-review/plan.md>) - 설계 결정과 API 예시
* [tasks](<../MD-003-triage-review/tasks.md>) - 작업 목록
* [트리아지검토 사용설명서](<../MD-003-triage-review/트리아지검토_사용설명서_20261216.md>) - 검토 · 승인하는 법
* [트리아지 보정](<../MD-003-triage-review/트리아지_보정_20261216.md>) - 문턱 기본값의 근거와 한계
* [규칙적용순서 설명서](<../../report/규칙적용순서_설명서_20261217.md>) - 판정부터 검토까지 적용 순서

# 관련 스펙

* [MD-005 업무 기본등급](<MD-005-business-grade-inherit.md>) - 트리아지보다 먼저 최종 등급을 올림
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 재분류해도 사람 확정은 유지
* [MD-007 문서 ID 등급 조회](<MD-007-grades-lookup-api.md>) - 검토 대기 문서의 AI 전송 차단
* [MD-037 최소 웹 화면](<MD-037-minimal-web-ui.md>) - 검토 탭
