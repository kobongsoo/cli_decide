---
type: Spec
title: "MD-004 고객 분류체계(택소노미) 자동 분류 PoC"
description: C/S/O 등급과 별도로, 고객의 문서분류체계를 위에서 아래로 한 단계씩 물어 문서에 맞는 분류(dc_id)를 고르는 시험 기능.
resource: ../MD-004-taxonomy-classify-poc/spec.md
sources:
- id: s1
  resource: ../MD-004-taxonomy-classify-poc/spec.md
  title: MD-004-taxonomy-classify-poc spec.md
tags:
- 택소노미
- 분류체계
- 업무분류
- 문서분류
- 단계별 판정
- 유의어 사전
- 규칙 엔진 보완
- taxonomy
- dc_id
- logits
- fallback
- PoC
---

# 언제 읽나

* 등급 말고 업무분류까지 자동으로 붙이고 싶을 때
* 고객 분류체계 파일을 새로 넣거나 읽기 오류를 볼 때
* 분류가 부모에서 멈추거나 `unassigned` 로 나온 이유를 볼 때
* 분류 설명을 보강해 정확도를 올리려 할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `TaxonomyClassifier` | 단계별 판정기 | `moai_decide/src/classifier/taxonomy_classifier.py` |
| `load_taxonomy` · `Taxonomy` | 내보내기 JSON · YAML 읽기, 분류 트리 | `moai_decide/src/policy/taxonomy_loader.py` |
| `describe_nodes` · `load_descriptions` | 분류 설명 자동 생성 · 고객 설명 읽기 | `moai_decide/src/policy/taxonomy_describe.py` |
| `options.taxonomy` · `rule_candidates` | 분류 요청 옵션 | `moai_decide/src/server/schemas.py` |
| `taxonomy_result` | 분류 결과 칸 | `moai_decide/src/server/schemas.py` |
| `GET /taxonomies` · `GET /taxonomies/{name}` | API. 읽어 둔 분류체계 · 설명 보기 | `moai_decide/src/server/app.py` |
| `taxonomy_eval.py` | 정답지 채점 도구 | `moai_decide/tools/taxonomy_eval.py` |
| `TAXONOMY` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기능은 켜져 있지만 `SETS` 가 비어 있다. 분류체계를 등록하고 요청에 `options.taxonomy` 를 줄 때만 판정한다.
* 업무분류를 이 결과로 자동 확정하지 않는다. 규칙 엔진이 못 정한 문서에 후보를 내는 보조로 쓴다. 기본값은 `MODE: always`(늘 판정)이므로 보조로 쓰려면 `fallback` 으로 바꾼다.
* 텍스트 LLM 은 C/S/O 용으로 학습돼 다른 보기에 치우치므로 VLM 서버의 첫 토큰 확률로 묻는다.
* 최상위부터 한 단계씩 내려간다. 한 단계 보기는 '해당 없음'까지 10개이고, 넘는 분류체계는 읽을 때 거부한다.
* 확신이 낮으면 부모에서 멈추고(`STOP_PROB`), 최상위부터 맞지 않으면 `unassigned` 로 둔다.
* 폐지된 분류는 보기에서 빼고, 그 아래 쓰는 분류는 한 단계 올려 보여 준다.
* 문서와 CAD 만 판정한다. 고객 분류체계와 정답지는 경로로만 읽고 저장소에 넣지 않는다.

# 문서

* [spec](<../MD-004-taxonomy-classify-poc/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-004-taxonomy-classify-poc/plan.md>) - 설계 결정, 보기 글 · 응답 예시
* [tasks](<../MD-004-taxonomy-classify-poc/tasks.md>) - 작업 목록
* [택소노미분류 사용설명서](<../MD-004-taxonomy-classify-poc/택소노미분류_사용설명서_20261216.md>) - 분류체계 등록 · 요청하는 법
* [택소노미PoC 평가보고서](<../MD-004-taxonomy-classify-poc/택소노미PoC_평가보고서_20261216.md>) - 측정 결과와 다음 단계 판단

# 관련 스펙

* [MD-005 업무 기본등급](<MD-005-business-grade-inherit.md>) - 분류(dc_id)로 기본등급을 찾음
* [MD-021 사용자 정의 탐지기](<MD-021-custom-detector-selfservice.md>) - 탐지기를 단층 분류체계로 판정
* [MD-023 문서유형 팩](<MD-023-doc-type-pack.md>) - 업무가 아닌 문서 종류 판별
