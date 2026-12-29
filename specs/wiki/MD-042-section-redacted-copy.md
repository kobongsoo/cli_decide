---
type: Spec
title: "MD-042 구간(문단)별 등급 표시 + 부분공개 가림 사본"
description: 긴 문서의 구간별 등급 · 호수 · 근거 위치를 목록으로 돌려주고, C · S 구간만 '[비공개 n호]'로 바꾼 공개용 txt 사본을 만들어 정보공개 부분공개 결정을 도움. 원본은 바꾸지 않음.
resource: ../MD-042-section-redacted-copy/spec.md
sources:
- id: s1
  resource: ../MD-042-section-redacted-copy/spec.md
  title: MD-042-section-redacted-copy spec.md
tags:
- 구간별 등급
- 문단 등급
- 부분공개
- 가림 사본
- 공개용 사본
- 정보공개 청구
- 비공개 호수
- section grade
- redacted copy
- partial disclosure
---

# 언제 읽나

* 긴 문서의 어느 구간이 몇 호 비공개인지 보는 API(`GET /results/{id}/sections`)를 볼 때
* 가림 사본(`POST /results/{id}/redacted-copy`)을 만드는 규칙을 볼 때
* 구간 판정(MD-026) 결과를 구간 단위로 쓰는 방법을 볼 때

# 핵심 결정

* 1단계 사본은 txt만 만든다. docx · hwpx 사본은 블록 경계 쓰기를 검증한 뒤 2단계로 미룬다.
* 구간 글은 저장하지 않는 MD-026 원칙을 지킨다. 사본은 원본 파일을 다시 읽어 만든다.
* C 구간에서 판정을 멈추는 설정 때문에 판정하지 않은 구간이 있으면 다시 판정하는 경로를 둔다.
* 가린 구간 바로 옆에 민감 신호가 조금 있으면 함께 가린다(`SECTION_VIEW.NEIGHBOR_MIN_P`). 문단 끝 문장이 남는 것을 막는다.
* 민감 문서인데 가릴 구간이 없으면 사본을 만들지 않는다(409 `NOTHING_TO_REDACT`).
* 설정은 `SECTION_VIEW`, 본체는 `moai_decide/src/server/section_view.py`. 긴 문서 구간 판정(`DOC_CHUNK`)도 켜야 쓸 수 있다.

# 문서

* [spec](<../MD-042-section-redacted-copy/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-042-section-redacted-copy/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-042-section-redacted-copy/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-026 긴 문서 구간 분할 판정](<MD-026-long-doc-chunk-judge.md>) - 구간 판정의 바탕
* [MD-038 판정 근거 가림](<MD-038-evidence-redact.md>) - 치환 규칙
* [MD-037 최소 웹 화면](<MD-037-minimal-web-ui.md>) - 구간 색 표시 · 사본 단추
