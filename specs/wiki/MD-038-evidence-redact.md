---
type: Spec
title: "MD-038 판정 근거 민감값 비노출 모드 (근거 가림)"
description: C 판정 근거(detail · primary_reason · 탐지기 낱말) 속 주민번호 · 계좌 · 이름 같은 원문 값을 '유형 · 개수 · 위치'로 바꿔 응답 · 콜백 · 웹 화면 · MCP 로 내보냄. 등급 · 확률은 그대로.
resource: ../MD-038-evidence-redact/spec.md
sources:
- id: s1
  resource: ../MD-038-evidence-redact/spec.md
  title: MD-038-evidence-redact spec.md
tags:
- 근거 가리기
- 근거 마스킹
- 민감값 비노출
- 개인정보 가림
- 판정 이유
- evidence redaction
- masking
- PII
- MCP
- callback
---

# 언제 읽나

* 판정 근거가 응답 · 결과 조회 · 콜백 · 웹 화면 · MCP 로 원문을 내보내는지 볼 때
* 나가는 길(채널)마다 가림을 다르게 정하는 방법을 볼 때
* 가명화(MD-036)와 같이 쓰는 민감값 유형 정의를 찾을 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `find_sensitive` · `SENSITIVE_TYPES` | 민감값 찾기 · 유형 정의 | `moai_decide/src/server/sensitive_types.py` |
| `redact_result` · `redact_response_dict` | 근거 가리기 | `moai_decide/src/server/evidence_redact.py` |
| `rationale.redacted` · `rationale.redaction` | 응답 칸. 무엇을 가렸나 · 가림 여부와 까닭 | `moai_decide/src/server/schemas.py` |
| `measure_redact.py` | 새어 나감 · 이름 규칙 재기 | `moai_decide/tools/measure_redact.py` |
| `EVIDENCE_REDACT` · `MCP.REDACT` | 설정 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 새는 자리는 keywords 가 아니라 detail(INCLUDE_EXCERPT 발췌) · primary_reason · 탐지기 낱말이다.
* 1단계는 조회 · 전송할 때만 가린다. 결과 DB 저장은 바꾸지 않는다.
* 등급 · 확률은 바꾸지 않는다. 가림이 실패하면 원문 대신 고정 문구를 낸다.
* 해시는 서버 비밀값을 섞은 HMAC 앞부분이라 원래 값을 되찾을 수 없다.
* 유형 정의는 src/server/sensitive_types.py 한 곳에 두고 MD-036 이 가져다 쓴다. 기본은 꺼짐.

# 문서

* [spec](<../MD-038-evidence-redact/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-038-evidence-redact/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-038-evidence-redact/tasks.md>) - 작업 목록
* [사용설명서](<../MD-038-evidence-redact/근거가림_사용설명서_20261228.md>) - 켜는 법 · 예시
* [평가보고서](<../MD-038-evidence-redact/근거가림_평가보고서_20261228.md>) - 측정값 · 한계

# 관련 스펙

* [MD-036 AI 게이트웨이 가역 가명화](<MD-036-reversible-pseudonym.md>) - 같은 유형 모듈을 씀
* [MD-015 N2SF 리포트](<MD-015-n2sf-system-report.md>) - 지금 유일한 가림(MASK_C_SAMPLES)
* [MD-029 에이전트 등급 가드](<MD-029-agent-grade-guard.md>) - MCP 도구
