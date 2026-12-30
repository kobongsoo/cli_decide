---
type: Spec
title: "MD-029 에이전트 등급 가드 (MCP 서버)"
description: AI 에이전트가 글을 외부로 보내기 직전에 C/S/O 를 묻는 MCP 서버와, 원문 없이 남기는 가드 기록. 막지 않고 기록만 하는 observe 모드.
resource: ../MD-029-agent-grade-guard/spec.md
sources:
- id: s1
  resource: ../MD-029-agent-grade-guard/spec.md
  title: MD-029-agent-grade-guard spec.md
tags:
- 에이전트
- 가드
- MCP
- MCP 서버
- agent guard
- observe
- 외부 전송 검사
- 감사 기록
- classify_text
- get_grade
- DLP
- deepagent
---

# 언제 읽나

* 에이전트에 등급 검사를 붙일 때 (MCP 또는 HTTP)
* 어느 에이전트의 어느 도구 호출이 '막혔을 건'인지 볼 때
* 판정 서버가 바쁘거나 꺼졌을 때 에이전트가 받는 답을 볼 때
* 막기 · 가리기(block · mask)로 넓히려 할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `classify_text` · `get_grade` · `classify_file` | MCP 도구. `classify_file` 은 기본으로 안 보임 | `moai_decide/src/server/mcp_server.py` |
| `GuardTools` · `MoaiClient` | 도구 본체 · 판정 서버 호출(재시도 · 줄 서기) | 같은 파일 |
| `decide_guard` · `AgentGuardStore` | 가드 판단 · 기록 표 `agent_guard_events` | `moai_decide/src/server/agent_guard.py` |
| `POST /classify/text` | API. 요청에 `agent` 칸, 응답에 `guard` 칸 | `moai_decide/src/server/app.py` |
| `GET /agent-guard/events` · `GET /agent-guard/stats` | API. 기록 · 집계 | 같은 파일 |
| `validate_agent_context` | 에이전트 이름 · 도구 이름 검사 | `moai_decide/src/server/security.py` |
| `AGENT_GUARD` · `MCP` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 판정 규칙은 새로 만들지 않는다. MCP 서버는 HTTP API 를 부르는 얇은 별도 프로세스이고, 가드 판단은 판정 서버가 한다.
* 모드는 `observe` 하나. C 면 `would_block=true` 로 표시만 하고 `decision` 은 `allow` 다. `mask` · `block` 을 넣으면 서버가 시작하지 않는다.
* 가드 기록은 기본 켜짐이지만 `agent` 칸이 있는 요청만 남긴다. 칸이 없는 호출은 응답이 바뀌지 않는다.
* 원문은 남기지 않는다(해시 앞 12자 · 길이만). 분류 결과 · N2SF 집계와 섞지 않고 90일 보관한다.
* 판정하지 못하면 기본은 통과(`FAIL_MODE: open`)이고 `status` 로 '검사 못 함'을 알린다. `closed` 면 `deny_unverified`.
* 전송은 stdio 가 기본. http 는 이 컴퓨터 · 사설망 주소와 16자 이상 토큰이 있어야 열린다.

# 문서

* [spec](<../MD-029-agent-grade-guard/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-029-agent-grade-guard/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-029-agent-grade-guard/tasks.md>) - 작업 목록
* [사용설명서](<../MD-029-agent-grade-guard/에이전트등급가드_사용설명서_20261223.md>) - 연결 방법 · 설정
* [평가보고서](<../MD-029-agent-grade-guard/에이전트등급가드_평가보고서_20261223.md>) - 지연 · 일치 측정

# 관련 스펙

* [MD-014 텍스트 판정 API](<MD-014-text-classify-api.md>) - 실제 판정 · 글자 수 · 동시 한도
* [MD-007 등급 조회 API](<MD-007-grades-lookup-api.md>) - `get_grade` 가 부르는 곳
* [MD-019 vLLM 추론 백엔드](<MD-019-inference-backend-vllm.md>) - 처리량을 넓히는 길
