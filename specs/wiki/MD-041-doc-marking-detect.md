---
type: Spec
title: "MD-041 문서 본문 등급 표시 문구 검출 + 표시·판정 불일치 검토"
description: 문서 머리말 · 꼬리말 · 첫 · 끝 부분에 찍힌 '대외비' · '비공개(n호)' · 'Ⅲ급 비밀' 같은 표시를 읽어 결과에 남기고, 표시 등급과 내용 판정 등급이 다르면 등급은 그대로 두고 검토로 보냄.
resource: ../MD-041-doc-marking-detect/spec.md
sources:
- id: s1
  resource: ../MD-041-doc-marking-detect/spec.md
  title: MD-041-doc-marking-detect spec.md
tags:
- 등급 표시
- 문서 표시
- 대외비 표시
- 머리말 꼬리말
- 비공개 호수
- 표시 판정 불일치
- 옛 표기
- document marking
- text_markings
- marking mismatch
- protective marking
---

# 언제 읽나

* 문서 본문에 찍힌 등급 표시를 어떻게 찾는지 볼 때
* `marking_mismatch_over` · `marking_mismatch_under` 검토 사유를 볼 때
* 표시 사전(`DOC_MARKING_KEYWORDS`)을 기관에 맞게 바꿀 때

# 핵심 결정

* 표시는 등급을 바꾸지 않는다. 내용 우선 원칙을 지키고 검토 사유만 붙인다.
* 머리말 · 꼬리말 · 첫 · 끝 블록만 훑는다. 블록이 없는 형식은 글 앞 · 뒤 일정 글자 수만 본다.
* '비공개(n호)' 는 판정 정책과 같게 1~4호를 C, 나머지를 S 로 본다(`DOC_MARKING.C_ITEMS`).
* 기본 사전은 코드(`doc_markings.py`)에 있다. `cso_policy.yaml` 에 적으면 그 사전으로 바뀌고 정책 버전도 바뀐다.
* 부정어 처리는 CAD 표시(MD-010)의 로직을 재사용한다.
* 판정 글에서 머리말을 빼는 지금 동작은 그대로 둔다. 표시는 따로 훑는다.

# 문서

* [spec](<../MD-041-doc-marking-detect/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-041-doc-marking-detect/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-041-doc-marking-detect/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-010 CAD 표시 신호 분리](<MD-010-cad-markings.md>) - 표시 사전 · 부정어 처리
* [MD-003 확률 기반 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 흐름
* [MD-039 파일에 이미 붙은 라벨 읽기](<MD-039-existing-label-read.md>) - 같은 "등급 불변, 검토만" 원칙
* [MD-016 기관별 세부기준 오버레이](<MD-016-agency-criteria-overlay.md>) - 호수별 등급을 기관마다 바꿈
