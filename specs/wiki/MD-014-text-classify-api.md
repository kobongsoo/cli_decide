---
type: Spec
title: "MD-014 짧은 텍스트 실시간 등급 판정 API"
description: 파일 없이 텍스트(AI 프롬프트 · 붙여넣기 · 메일 본문)를 받아 C/S/O 등급 · 확률 · 근거 키워드 위치를 바로 돌려주는 /classify/text.
resource: ../MD-014-text-classify-api/spec.md
sources:
- id: s1
  resource: ../MD-014-text-classify-api/spec.md
  title: MD-014-text-classify-api spec.md
tags:
- 텍스트 판정
- 실시간
- 프롬프트 검사
- 붙여넣기
- DLP
- AI 게이트
- 마스킹
- 키워드 위치
- classify text
- span
- cache
- BUSY
- Retry-After
---

# 언제 읽나

* AI 게이트나 DLP 에서 보내기 직전의 글을 검사할 때
* `BUSY` · `MODEL_TIMEOUT` · `TEXT_TOO_LONG` 응답을 처리할 때
* 키워드 위치로 글을 가릴 때
* 동시 처리 수 · 캐시 · 저장 여부를 조절할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /classify/text` | API. 텍스트 판정 | `moai_decide/src/server/app.py` |
| `GET /classify/text/stats` | API. 요청 수 · 캐시 적중 · 지연 | 같은 파일 |
| `_classify_text` | 검사 → 캐시 → 동시 한도 → 판정 | 같은 파일 |
| `normalize_text` · `cache_key` · `TextResultCache` · `TextGate` · `TextApiMetrics` | 정규화 · 캐시 · 동시 한도 · 지표 | `moai_decide/src/server/text_api.py` |
| `validate_text_input` | 길이 · NUL 검사 | `moai_decide/src/server/security.py` |
| `find_keyword_spans` | 원문 기준 키워드 위치 | `moai_decide/src/classifier/llm_classifier.py` |
| `TextClassifyRequest` · `TextClassifyResponse` | 요청 · 응답 모양 | `moai_decide/src/server/schemas.py` |
| `TEXT_API` | 설정 절 (기본 켜짐) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 문서 분류와 같은 모델 · 정책으로 판정한다. 빠르게 답하려고 세부 호수 추정과 분류체계 판정은 하지 않는다.
* 원문은 캐시 · 로그 · DB 에 남기지 않는다. 결과 저장은 기본 꺼짐이고, 켜도 해시만 남긴다.
* 입력은 20,000자까지, 판정은 앞 1,500자만 한다. 잘리면 `truncated` 로 알린다. 뒤쪽 키워드도 위치는 준다(`in_judged_part=false`).
* 모델 서버가 요청을 차례로 처리하므로 동시 2건, 대기 1.5초로 막는다. 넘으면 503 `BUSY` 와 `Retry-After` 를 준다.
* 모델 제한 시간은 3초다. 넘으면 504 `MODEL_TIMEOUT` 이고, 보낼지 막을지는 부르는 쪽이 정한다.
* 캐시 키에 정책 지문과 모델이 들어가 정책이나 모델이 바뀌면 새로 판정한다.
* 검토 필요 여부는 신호로만 준다. 원문이 없어 검토 목록에는 올리지 않는다.

# 문서

* [spec](<../MD-014-text-classify-api/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-014-text-classify-api/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-014-text-classify-api/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [quickstart](<../MD-014-text-classify-api/quickstart.md>) - curl 예, 오류 코드 표, BUSY 때 권장 처리
* [텍스트판정API 사용설명서](<../MD-014-text-classify-api/텍스트판정API_사용설명서_20261217.md>) - 설정과 사용법
* [텍스트판정API 평가보고서](<../MD-014-text-classify-api/텍스트판정API_평가보고서_20261217.md>) - 정확도와 부하 시험

# 관련 스펙

* [MD-029 에이전트 등급 가드](<MD-029-agent-grade-guard.md>) - 이 API 에 `agent` 칸을 붙여 쓰는 기능
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 검토 신호의 규칙
* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 캐시 키에 넣는 정책 지문
* [MD-015 시스템 등급 집계](<MD-015-n2sf-system-report.md>) - 저장한 텍스트 결과를 집계에서 빼는 곳
