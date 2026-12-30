---
type: Spec
title: "MD-007 문서 ID 등급 조회 · 외부 AI 전송 판단"
description: 문서 ID 여러 개를 보내면 문서마다 지금 유효한 등급과 외부 AI 로 보내도 되는지, 그 이유를 한 번에 돌려주는 읽기 전용 API.
resource: ../MD-007-grades-lookup-api/spec.md
sources:
- id: s1
  resource: ../MD-007-grades-lookup-api/spec.md
  title: MD-007-grades-lookup-api spec.md
tags:
- 등급 조회
- 문서 ID
- 외부 AI 전송
- 생성형 AI 차단
- 등급 게이트
- 유효 등급
- 인덱서 연동
- RAG
- grades
- ai_allowed
- ai_reason
- doc_id
---

# 언제 읽나

* RAG 색인에 문서 등급을 붙이거나 등급으로 검색을 거를 때
* 문서를 외부 AI 로 보내기 전에 허용 여부를 물을 때
* `ai_allowed` 가 false 인 이유를 볼 때
* 콜백과 조회 중 무엇을 써야 하는지 정할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `GET /grades` | API. 쉼표로 이은 `doc_ids` 조회 | `moai_decide/src/server/app.py` |
| `POST /grades/lookup` | API. ID 가 많을 때 본문으로 조회 | `moai_decide/src/server/app.py` |
| `effective_grade` | 지금 유효한 등급 정하기 | `moai_decide/src/server/grades.py` |
| `ai_gate` | 외부 AI 전송 허용 여부 · 이유 | `moai_decide/src/server/grades.py` |
| `build_grade_entry` · `normalize_doc_ids` | 응답 항목 만들기 · ID 정리와 검사 | `moai_decide/src/server/grades.py` |
| `GradeEntry` · `GradesResponse` | 응답 형식 | `moai_decide/src/server/schemas.py` |
| `get_latest_by_doc_ids` | 문서마다 최신 결과 찾기 | `moai_decide/src/server/result_store.py` |
| `GRADES_API` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본은 켜짐이고, 저장된 결과만 읽는다. 모델을 부르지 않는다.
* 외부 AI 전송은 확정된 O 만 허용한다. 결과가 없거나, 분류에 실패했거나, 검토 · 승인을 기다리면 막는다(모르면 막음).
* 유효 등급은 `final_grade` 이고 없으면 AI 판정이다. 검토를 기다리는 동안은 잠정 등급과 견줘 높은 쪽을 준다.
* 문서마다 가장 최근 결과만 본다. 그것이 실패면 `error` 로 답하고, 직전 성공 등급은 `last_success_grade` 에 참고로만 준다.
* 한 번에 기본 500개까지다. 넘으면 일부만 답하지 않고 요청 전체를 400 으로 거절한다.
* 사람이 등급을 바꿔도 콜백은 다시 나가지 않는다. 색인하거나 전송하기 직전에 조회하는 것이 기준이다.
* 사용자별 열람 권한과 실제 차단은 부르는 쪽 몫이다. 문서 ID 없이 분류한 결과는 찾을 수 없다.

# 문서

* [spec](<../MD-007-grades-lookup-api/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-007-grades-lookup-api/plan.md>) - 응답 필드와 API 계약
* [tasks](<../MD-007-grades-lookup-api/tasks.md>) - 작업 목록과 구현 메모
* [등급조회API 사용설명서](<../MD-007-grades-lookup-api/등급조회API_사용설명서_20261217.md>) - 부르는 법과 설정
* [등급조회 연동계약](<../MD-007-grades-lookup-api/MD-007_등급조회_연동계약.md>) - 인덱서 · 외부 AI 프록시가 따를 규칙

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 문서 ID 를 붙여 분류하고 콜백을 받는 길
* [MD-003 트리아지 · 검토](<MD-003-triage-review.md>) - 검토 상태와 잠정 등급
* [MD-014 텍스트 판정 API](<MD-014-text-classify-api.md>) - 문서가 아닌 짧은 글을 보내기 전에 판정
* [MD-029 에이전트 등급 가드](<MD-029-agent-grade-guard.md>) - AI 에이전트가 주고받는 글의 등급 확인
