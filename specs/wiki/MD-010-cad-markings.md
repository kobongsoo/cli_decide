---
type: Spec
title: "MD-010 CAD 도면의 보안 표시 신호 모으기"
description: 레이어 · 블록 속성 · 외부 참조 · 도면 글에 흩어진 보안 표시(대외비 · ITAR 등)를 markings 로 모아 판정 글과 근거에 넣고, 표시보다 낮게 판정되면 검토로 보냄.
resource: ../MD-010-cad-markings/spec.md
sources:
- id: s1
  resource: ../MD-010-cad-markings/spec.md
  title: MD-010-cad-markings spec.md
tags:
- CAD
- 도면
- 보안 표시
- 마킹
- marking
- 대외비
- ITAR
- 수출통제
- export control
- 레이어
- xref
- 외부 참조
- 부정 표현
- marking_not_supported
---

# 언제 읽나

* 도면에 '대외비' 표시가 있는데 등급이 왜 낮은지 볼 때
* 표시 단어나 부정어 사전을 고칠 때
* 검토 사유 `marking_not_supported` 가 많이 나올 때
* CAD 판정 글에 무엇이 어떤 순서로 들어가는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `CAD_MARKING_KEYWORDS` · `CAD_MARKING_NEGATIONS` · `CAD_MARKING_NEGATION_WINDOW` | 정책. 표시 단어 · 부정어 · 앞뒤 글자 수 | `moai_decide/config/cso_policy.yaml` |
| `TEXT_BUDGET` | 설정 (`CAD` 절). 절마다 글자 몫 | `moai_decide/config/settings.yaml` |
| `extract_markings` · `find_negation` · `build_markings_rationale` | 사전 대조 · 부정 찾기 · 근거 문구 | `moai_decide/src/cad/cad_markings.py` |
| `extract_xrefs` · `build_llm_text` | 외부 참조 경로 뽑기 · 판정 글 조립 | `moai_decide/src/cad/cad_worker.py` |
| `marking_grade` · `review_grade` | 결과 `processing.cad.markings` 칸. 표시가 가리키는 등급 · 그중 검토에 쓰는 등급 | `moai_decide/src/cad/cad_classifier.py` |
| `marking_not_supported` | 검토 사유 | `moai_decide/src/server/triage.py` |
| `REVIEW_MARKING_NOT_SUPPORTED` | 설정 (`TRIAGE` 절). 검토 연동 켜기 · 끄기 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 표시 문구만으로 등급을 올리지 않는다. 양식에서 딸려 온 표시일 수 있어서다.
* 대신 표시 등급이 최종 등급보다 높으면 `marking_not_supported` 로 사람 검토에 보낸다(기본 켜짐). 놓치면 유출 쪽 위험이 크다.
* 단어마다 등급(C · S)과 `review` 값을 둔다. 회사 양식에 늘 붙는 표시는 `review: false` 로 검토에서만 뺀다.
* '대외비 아님' 같은 부정 표현은 `negated` 로 따로 적고 등급 · 검토에 세지 않는다. 긍정과 부정이 함께 있으면 긍정을 남긴다.
* 영문은 단어 경계로 맞춘다. SECRETARY 나 UNCLASSIFIED 는 걸리지 않는다.
* 판정 글 순서는 `[표시 신호]`(300자) → `[표제란 영역 글]`(600자) → `[도면 글]` 이고, 남은 몫은 다음 절로 넘긴다.
* 외부 참조는 경로 글자만 사전과 견준다. 가리키는 파일은 열지 않는다.

# 문서

* [spec](<../MD-010-cad-markings/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-010-cad-markings/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-010-cad-markings/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [CAD표시신호 사용설명서](<../MD-010-cad-markings/CAD표시신호_사용설명서_20261216.md>) - 사전 고치기와 결과 보기
* [CAD표시신호 평가보고서](<../MD-010-cad-markings/CAD표시신호_평가보고서_20261216.md>) - 표시 · 부정 표현 측정

# 관련 스펙

* [MD-009 CAD 표제란](<MD-009-cad-titleblock-crop.md>) - 표제란 글 묶음과 확대 그림
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 검토 상태와 사유
* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 표시 사전을 고치면 바뀌는 정책 지문
