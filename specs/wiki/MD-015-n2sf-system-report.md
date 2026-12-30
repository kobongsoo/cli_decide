---
type: Spec
title: "MD-015 정보시스템별 등급 집계와 N2SF 리포트"
description: 분류 결과에 정보시스템 · 저장소 태그를 붙여 시스템별 C/S/O 분포와 등급 후보를 집계하고, 보안성검토용 HTML · CSV 리포트를 만든다.
resource: ../MD-015-n2sf-system-report/spec-v2.md
sources:
- id: s1
  resource: ../MD-015-n2sf-system-report/spec-v2.md
  title: MD-015-n2sf-system-report spec-v2.md
tags:
- N2SF
- 정보시스템 등급
- 등급 집계
- 보안성검토
- 리포트
- system_id
- repository
- 태그 일괄 지정
- 하향 이력
- CSV
- system grade report
---

# 언제 읽나

* 정보시스템 하나가 C/S/O 중 무엇인지 근거를 뽑을 때
* 보안성검토에 낼 HTML · CSV 리포트의 내용이나 형식을 고칠 때
* 이미 분류한 결과에 시스템 태그를 한꺼번에 붙이거나 되돌릴 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `GET /reports/n2sf` | API (JSON · html · csv) | `moai_decide/src/server/app.py` |
| `POST /reports/tags` · `POST /reports/tags/{batch_id}/undo` · `GET /reports/tags` | API (일괄 지정 · 되돌리기 · 기록) | 같은 파일 |
| `system_id` · `repository` · `TAG_PATTERN` | 분류 요청 옵션 · 태그 형식 | `moai_decide/src/server/schemas.py` |
| `build_full_report` · `render_html` · `render_csv` | 리포트 만들기 | `moai_decide/src/server/report_n2sf.py` |
| `get_system_group_counts` · `get_lowering_history` · `assign_tags` | 집계 · 하향 이력 · 태그 저장 | `moai_decide/src/server/result_store.py` |
| `REPORT_N2SF` | 설정 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 문서마다 가장 최근 결과 하나만 세고, 태그도 그 결과의 것 하나만 쓴다. 다중 태그는 받지 않는다.
* 최고 등급은 '시스템 등급 후보'일 뿐이다. 확정은 보안 담당자가 한다.
* 검토 · 승인 대기 결과는 잠정 등급으로 넣는다(`PENDING_POLICY: provisional`). 시스템 등급이 낮게 나오는 것을 막기 위해서다.
* 짧은 텍스트 결과는 저장된 문서가 아니라서 집계에서 뺀다. 최신 결과가 실패면 실패로만 센다.
* C 표본 가리기(`MASK_C_SAMPLES`)는 기본 꺼짐. 대신 리포트의 취급 등급을 늘 표시한다.
* 태그 일괄 지정은 미리보기가 기본이다. 적용하려면 미리보기 건수와 실행자가 필요하고, 등급 · 이력은 바꾸지 않는다.

# 문서

* [spec-v2](<../MD-015-n2sf-system-report/spec-v2.md>) - 최신판: 열린 질문의 답과 구현하며 정한 계약
* [spec](<../MD-015-n2sf-system-report/spec.md>) - 앞 판: 사용자 이야기 · 요구사항 (그대로 유효)
* [plan](<../MD-015-n2sf-system-report/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-015-n2sf-system-report/tasks.md>) - 작업 목록과 구현 중 정한 것
* [시스템등급집계 사용설명서](<../MD-015-n2sf-system-report/시스템등급집계_사용설명서_20261217.md>) - 태그 · 조회 · 리포트 쓰는 법
* [시스템등급리포트 성능평가보고서](<../MD-015-n2sf-system-report/시스템등급리포트_성능평가보고서_20261217.md>) - 10만 행 응답 시간

# 관련 스펙

* [MD-007 등급 조회 API](<MD-007-grades-lookup-api.md>) - 현재 등급을 정하는 규칙이 같음
* [MD-003 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 잠정 등급 · 하향 승인 이력
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 재분류 때 태그 유지, 등급 변경 이력
