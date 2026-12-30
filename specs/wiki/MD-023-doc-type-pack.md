---
type: Spec
title: "MD-023 문서유형 판별 (doc_type)"
description: 등급과 별도로 문서 양식 유형(기안문 · 계약서 · 회의록 등)을 2단으로 판별해 응답 doc_type 에 넣음. 유형의 등급 힌트는 근거에만 쓰고 등급은 바꾸지 않음.
resource: ../MD-023-doc-type-pack/spec-v2.md
sources:
- id: s1
  resource: ../MD-023-doc-type-pack/spec-v2.md
  title: MD-023-doc-type-pack spec-v2.md
tags:
- 문서유형
- 문서 종류
- 양식 판별
- 기안문
- 계약서
- 회의록
- 등급 힌트
- 도면
- doc_type
- document type
- taxonomy
- grade_hint
---

# 언제 읽나

* 분류 응답의 `doc_type` 칸 뜻과 켜는 법을 볼 때
* 문서유형을 더하거나 끄거나 설명을 고칠 때(고객 확장)
* "유형은 인사기록인데 왜 등급은 O 인가"처럼 힌트와 등급이 다를 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `DOC_TYPE` | 설정 (`FILE` · `EXTENSION_FILE` · `MIN_PROB` · `RELIABILITY` · `HINT_TO_REVIEW`) | `moai_decide/config/settings.yaml` |
| `doc_types_public` | 문서유형 팩. 상위 묶음 → 유형 2단 | `moai_decide/config/taxonomies/doc_types_public.yaml` |
| `judge_doc_type` · `cad_fixed_doc_type` | 유형 판정 · CAD 는 '도면' 고정 | `moai_decide/src/classifier/doc_type.py` |
| `load_doc_type_pack` · `merge_pack_data` | 팩 읽기 · 고객 확장 파일 합치기 | 같은 파일 |
| `apply_grade_hint` · `review_with_hint_conflict` | 힌트 비교 · 검토 사유 `doc_type_hint_conflict` | 같은 파일 |
| `load_yaml_data` | `PARENT` · `ACTIVE` · `HINT_ONLY` 칸을 읽는 분류체계 읽기 | `moai_decide/src/policy/taxonomy_loader.py` |
| `GET /taxonomies` | 읽은 팩 보기 | `moai_decide/src/server/app.py` |
| `eval_doc_type.py` | 표본으로 적중 · 시간 재기 | `moai_decide/tools/eval_doc_type.py` |

# 핵심 결정

* 기본은 꺼짐. 켜면 문서마다 VLM 을 두 번(묶음 · 유형) 더 부른다. 보기 순서 섞기는 이득이 없어 쓰지 않는다.
* 유형 판정은 등급 · 확률 · 최종 등급을 바꾸지 않는다. 실패해도 등급 판정은 성공으로 끝난다.
* 한 단계 보기가 10개까지라 묶음 → 유형 2단으로 나눈다. 주제가 아니라 양식(칸 · 표현)으로 묶는다.
* 신뢰 표시는 `reference`(참고용)가 기본이다. 상위 묶음 적중 90% · 유형 적중 80% 를 넘고 사람이 확인해야 `production` 으로 바꾼다.
* 확률이 낮으면 유형을 단정하지 않고(`unassigned`) 후보만 남긴다. 글이 거의 없으면 `skipped`.
* CAD 는 모델을 부르지 않고 '도면'으로 정한다. 이미지 · 음성 · 동영상은 판정하지 않는다.
* 팩은 `TAXONOMY.SETS` 가 아니라 `DOC_TYPE.FILE` 로 따로 읽는다. 팩과 확장 파일은 정책 지문에 들어간다. 결과는 응답에만 있고 DB 칸은 없다.

# 문서

* [spec-v2](<../MD-023-doc-type-pack/spec-v2.md>) - 최신판: 요구사항 · 성공 기준 · 확정한 답
* [research](<../MD-023-doc-type-pack/research.md>) - 유형 목록 · 묶음 · 설명 쓰는 법 · 구현 결정
* [plan](<../MD-023-doc-type-pack/plan.md>) - 처음 설계
* [tasks-v2](<../MD-023-doc-type-pack/tasks-v2.md>) - 작업 목록
* [spec](<../MD-023-doc-type-pack/spec.md>) · [tasks](<../MD-023-doc-type-pack/tasks.md>) - 앞 판
* [사용설명서](<../MD-023-doc-type-pack/문서유형판별_사용설명서_20261221.md>) · [평가보고서](<../MD-023-doc-type-pack/문서유형판별_평가보고서_20261221.md>)

# 관련 스펙

* [MD-004 택소노미 분류](<MD-004-taxonomy-classify-poc.md>) - 함께 쓰는 단계별 분류기
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 힌트 충돌을 보내는 검토 목록
* [MD-021 사용자 정의 탐지기](<MD-021-custom-detector-selfservice.md>) - 등급을 올릴 수 있는 다른 길
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 정책 지문
