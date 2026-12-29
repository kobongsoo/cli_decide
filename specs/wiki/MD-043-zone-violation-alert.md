---
type: Spec
title: "MD-043 저장소 망 등급 상한 위반(spill) 경보"
description: 정보시스템 · 저장소마다 허용 최고 등급(max_grade)을 두고, 그보다 높은 판정 결과에 zone_violation 사유를 붙여 검토 목록 · 위반 목록에 올리고 사내 웹훅으로 경보함. 등급 · 확률은 그대로.
resource: ../MD-043-zone-violation-alert/spec.md
sources:
- id: s1
  resource: ../MD-043-zone-violation-alert/spec.md
  title: MD-043-zone-violation-alert spec.md
tags:
- 망 등급 위반
- 망 구분
- 허용 등급
- 상위 등급 유출
- 저장소 경보
- 인터넷망 기밀 문서
- 위반 목록
- spill
- zone violation
- max_grade
- N2SF
---

# 언제 읽나

* 저장소 · 시스템마다 허용 최고 등급을 두고 넘는 문서를 찾는 방법을 볼 때
* `zone_violation` 검토 사유와 위반 목록 API 를 볼 때
* 위반 경보(웹훅)의 본문 · 서명 · 중복 막기를 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `ZONE_CHECK` · `REPO_SCAN.ROOTS[].max_grade` | 설정 | `moai_decide/config/settings.yaml` |
| `zone_check` | 응답 칸 | `moai_decide/src/server/schemas.py` |
| `zone_violation` | 검토 사유 | `moai_decide/src/server/triage.py` |
| `GET /reports/zone-violations` | 위반 목록 API | `moai_decide/src/server/app.py` |
| 점검 · 경보 | 모듈 | `moai_decide/src/server/zone_check.py` |

# 핵심 결정

* 허용 등급은 system_id(+repository) 기준으로 찾는다. ROOTS 의 max_grade 는 그 항목 태그의 줄임말이다.
* 검토 중이면 최종 등급과 잠정 등급 중 높은 쪽으로 점검한다(과소 분류 방지).
* 위반 목록은 조회할 때 지금 설정으로 다시 계산한다. 설정을 바꿔도 다시 판정하지 않는다.
* 경보는 기존 콜백 서명 · 재시도(send_callback)를 쓰고, 같은 위반은 한 번만 보낸다. 본문에 글 · 키워드를 넣지 않는다. 보내지 못했으면 다음 저장 때 다시 보낸다.
* 기본은 꺼짐. 꺼져 있으면 트리아지 지문이 바뀌지 않는다.

# 문서

* [spec](<../MD-043-zone-violation-alert/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-043-zone-violation-alert/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-043-zone-violation-alert/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-015 정보시스템 단위 등급 집계](<MD-015-n2sf-system-report.md>) - system_id · repository 태그, N2SF 리포트
* [MD-031 저장소 증분 스캔](<MD-031-repo-incremental-scan.md>) - REPO_SCAN.ROOTS
* [MD-003 확률 기반 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 흐름
* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 콜백 서명 · 전송
