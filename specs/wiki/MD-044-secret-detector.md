---
type: Spec
title: "MD-044 인증정보 · 암호키 노출 탐지기"
description: 문서 · 설정 파일 · 메일 · 짧은 글에 섞인 비밀번호 · 개인키 · 클라우드 접근키 · 토큰을 정규식 · 형식 검증 · 엔트로피로 찾아 정책 등급(기본 S)으로 올리고 검토로 보냄. 근거 값은 늘 가림.
resource: ../MD-044-secret-detector/spec.md
sources:
- id: s1
  resource: ../MD-044-secret-detector/spec.md
  title: MD-044-secret-detector spec.md
tags:
- 비밀번호 탐지
- 암호키 탐지
- 개인키
- 접근키
- 토큰 노출
- 인증정보
- 설정 파일 비밀값
- secret detection
- credential leak
- private key
- SECRET_RULES
---

# 언제 읽나

* 비밀값을 어떤 규칙으로 찾는지 볼 때
* `secret_detected` 검토 사유와 등급 상향 순서를 볼 때
* 짧은 글 판정 · 에이전트 가드에 비밀값 탐지가 어떻게 붙는지 볼 때

# 핵심 결정

* 1단계 규칙은 PEM 개인키 · AWS · GCP 키 형식 · JWT · '비밀번호:' 패턴뿐이다.
* 탐지는 모델이 본 앞부분이 아니라 추출한 글 전체에서 한다.
* 등급은 규칙 등급과 내용 판정 중 높은 쪽으로 한다. logits 확률은 그대로 남긴다.
* 응답 · 기록의 비밀값은 늘 가린다(MD-038 방식).
* 기본 규칙은 코드(`secret_detector.py`)에 있고 `cso_policy.yaml` 의 `SECRET_RULES` 로 덮어쓴다.
* 기본은 켜짐. 켜면 정책 지문이 바뀌어 예전 결과가 재분류 대상이 된다. 설정 파일에 절이 없거나 끄면 바뀌지 않는다.

# 문서

* [spec](<../MD-044-secret-detector/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-044-secret-detector/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-044-secret-detector/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-038 판정 근거 가림](<MD-038-evidence-redact.md>) - 값 가림
* [MD-014 짧은 텍스트 실시간 등급 판정 API](<MD-014-text-classify-api.md>) - 짧은 글 적용
* [MD-029 에이전트 런타임 등급 가드](<MD-029-agent-grade-guard.md>) - 가드 적용
* [MD-003 확률 기반 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 흐름
