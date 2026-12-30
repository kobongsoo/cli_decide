---
type: Spec
title: "MD-034 공개 자료 등록부 (O 제안)"
description: 이미 공표한 보도자료 · 공고를 지문으로 등록해 두고, S 로 판정된 문서가 이와 많이 겹치면 검토 목록에 O 를 제안하는 기능. 등급은 바꾸지 않음.
resource: ../MD-034-public-registry/spec.md
sources:
- id: s1
  resource: ../MD-034-public-registry/spec.md
  title: MD-034-public-registry spec.md
tags:
- 공개 자료
- 공표 원문
- 보도자료
- 레지스트리
- 과대분류
- 오탐
- 지문
- 겹침
- public registry
- public_match
- fingerprint
- 제안 등급
---

# 언제 읽나

* 공표한 자료를 붙인 문서가 S 로 나와 바로잡고 싶을 때
* 공표 원문을 등록 · 승인 · 한꺼번에 등록할 때
* 겹치는데도 O 제안이 안 붙은 까닭을 볼 때
* 자동 O 확정을 검토할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /fingerprints` · `GET /fingerprints` | API. `kind=public` 으로 등록 · 목록 | `moai_decide/src/server/fingerprint_store.py` |
| `FingerprintService` | 등록 · 승인 · 견주기 (기밀 원본과 함께 씀) | 같은 파일 |
| `judge_public` · `apply_public` | 제안할지 정하기 · 근거 글 | 같은 파일 |
| `public_match` | 응답 칸이자 검토 사유 | `moai_decide/src/server/triage.py` |
| `GET /triage/stats` | API. 제안 수 · 받아들인 수 | `moai_decide/src/server/app.py` |
| `public_registry_import.py` | CSV 일괄 등록 명령 | `moai_decide/tools/public_registry_import.py` |
| `PUBLIC_REGISTRY` · `REVIEW_PUBLIC_MATCH` | 설정 절 · `TRIAGE` 의 스위치 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본 꺼짐. 원본 지문(`FINGERPRINT`)과 따로 켜고 끈다. 켜도 승인된 원문이 없으면 결과가 같다.
* 제안만 한다. 등급 · 확률은 그대로이고 하향은 기존 검토 · 승인으로만 한다. `MODE` 가 `suggest` 가 아니면 서버가 시작하지 않는다.
* 많이 겹쳐도 나머지에 민감한 문단이 있을 수 있다. 그래서 겹치지 않은 글자 수를 근거 맨 앞에 둔다.
* 최종 등급이 S 일 때만 제안한다. C 일 가능성이 있거나, 기밀 원본과 겹치거나, 업무 · 탐지기로 올라간 등급이면 하지 않는다.
* 등록에는 공표처 · 공표일이 필요하고, 다른 사람이 승인한다. 기밀 원본과 같거나 많이 겹치면 거부한다.
* 문턱은 겹침 0.8. 더 낮추면 짧은 공문끼리 잘못 걸린다. 원문 글은 저장하지 않는다.
* 압축 · 메일은 하위 항목만 견주고 겉 결과에는 제안하지 않는다.

# 문서

* [spec](<../MD-034-public-registry/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-034-public-registry/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-034-public-registry/tasks.md>) - 작업 목록
* [사용설명서](<../MD-034-public-registry/공개자료레지스트리_사용설명서_20261224.md>) - 등록 기준 · 끄는 법
* [평가보고서](<../MD-034-public-registry/공개자료레지스트리_평가보고서_20261224.md>) - 문턱을 정한 근거

# 관련 스펙

* [MD-027 원본 지문](<MD-027-source-fingerprint.md>) - 지문 계산 · 저장 · 승인
* [MD-003 트리아지와 검토](<MD-003-triage-review.md>) - 검토 사유 · 하향 승인
* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 공표 원문 목록도 정책 버전에 들어감
