---
type: Spec
title: "MD-036 AI 게이트웨이 가역 가명화 + 응답 복원"
description: 외부 AI 로 보내기 전에 인명 · 주민번호 · 금액을 <인물_1> 같은 토큰으로 바꾸고, 돌아온 답을 같은 세션의 메모리 맵으로 원래 값으로 되돌림. 맵은 디스크에 남기지 않음.
resource: ../MD-036-reversible-pseudonym/spec.md
sources:
- id: s1
  resource: ../MD-036-reversible-pseudonym/spec.md
  title: MD-036-reversible-pseudonym spec.md
tags:
- 가명화
- 가명 처리
- 복원
- 개인정보 가리기
- 외부 AI 전송
- 게이트웨이
- pseudonymization
- reversible masking
- PII
- pseudonymize
- restore
- MCP
---

# 언제 읽나

* S 등급 글을 외부 AI 에 보내야 할 때 민감값을 빼는 방법을 볼 때
* 외부 AI 답에 남은 토큰을 원래 값으로 되돌리는 규칙(세션 · 만료 · 호출자)을 볼 때
* 에이전트 가드(MD-029)의 가리기(mask) 모드를 만들려 할 때

# 핵심 결정

* 1단계는 인명 · 주민번호 · 금액 3종만 바꾼다.
* 복원 맵은 판정 서버 메모리에만 두고 디스크 · DB · 로그에 남기지 않는다. 서버가 다시 켜지면 복원할 수 없는 것이 정상이다.
* C 등급 글은 기본으로 가명 글을 주지 않는다.
* 모르는 토큰은 지어내지 않고 그대로 둔다.
* 민감값 유형 정의와 탐지는 MD-038 근거 가리기와 한 모듈을 같이 쓴다.
* 기본은 꺼짐이고, 외부 AI 를 실제로 쓰려는 고객이 있을 때 착수한다.

# 주요 이름

| 이름 | 종류 | 있는 곳 (예정) |
|---|---|---|
| `POST /pseudonymize` · `POST /restore` · `GET /pseudonym/events` | API | `moai_decide/src/server/app.py` |
| `PseudonymStore` · `pseudonymize` · `restore` | 세션 맵 · 바꾸기 · 되돌리기 | `moai_decide/src/server/pseudonym.py` |
| `find_sensitive_types` | 값 탐지 (MD-038 과 공유) | `moai_decide/src/server/sensitive_types.py` |
| `pseudonymize_text` · `restore_text` | MCP 도구 (넣을 때만 보임) | `moai_decide/src/server/mcp_server.py` |
| `PSEUDONYM` | 설정 절 | `moai_decide/config/settings.yaml` |

# 문서

* [spec](<../MD-036-reversible-pseudonym/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준, 지금 상태(머리말)
* [plan](<../MD-036-reversible-pseudonym/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-036-reversible-pseudonym/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-014 짧은 텍스트 실시간 판정](<MD-014-text-classify-api.md>) - 등급 확인에 쓰는 판정 경로
* [MD-029 에이전트 등급 가드](<MD-029-agent-grade-guard.md>) - MCP 어댑터와 원문 없는 기록 방식
* [MD-038 판정 근거 민감값 비노출 모드](<MD-038-evidence-redact.md>) - 같은 민감값 유형 모듈
