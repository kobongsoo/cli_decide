---
type: Spec
title: "MD-035 미분류 문서 군집에서 새 범주 발견 · 자동 명명"
description: 택소노미 '해당 없음' · 저확신 결과만 묶고, 묶음 대표 3건을 로컬 LLM 이 읽어 이름 · 설명 · 키워드 초안을 만들어 MD-021 미승인 탐지기로 제안. 자동 적용 없음.
resource: ../MD-035-category-discovery/spec.md
sources:
- id: s1
  resource: ../MD-035-category-discovery/spec.md
  title: MD-035-category-discovery spec.md
tags:
- 미분류 문서
- 새 범주 찾기
- 기타 문서 정리
- 문서 묶기
- 자동 이름 짓기
- 탐지기 초안
- category discovery
- clustering
- topic naming
- custom detector
---

# 언제 읽나

* 분류체계 '기타' · 저확신으로 남은 문서를 정리하려 할 때
* 묶음 이름 · 설명을 로컬 LLM 으로 짓는 규칙(대표 고르기 · 보내는 글 길이)을 볼 때
* 제안을 사용자 정의 탐지기(MD-021)로 넘기는 흐름을 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /discovery/runs` · `GET /discovery/runs/{id}` | API. 묶고 이름 짓기 · 다시 보기 | `moai_decide/src/server/category_discovery.py` |
| `POST /discovery/proposals/{id}/register` · `/feedback` | API. 탐지기 초안 등록 · 쓸모 표시 | 같은 파일 |
| `DiscoveryService` · `select_targets` | 본체 · 미분류 문서 고르기 | 같은 파일 |
| `discovery_runs` · `discovery_proposals` | 표 (`data/cluster.db`) | `moai_decide/src/server/discovery_store.py` |
| `make_discovery_samples.py` | 합성 표본 · 순도 재기 (`--evaluate`) | `moai_decide/tests/make_discovery_samples.py` |
| `DISCOVERY` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 대상은 택소노미 '해당 없음'이거나 1위 확률이 문턱 미만인 최신 결과만이다.
* 대표 3건의 앞부분만 이 컴퓨터 · 사설망 LLM 에 보낸다. C 문서는 기본으로 대표에서 뺀다.
* 제안은 미승인 탐지기로만 등록한다. 결과 DB 의 등급 · 검토 상태는 바꾸지 않는다.
* 묶기는 MD-013 build_clusters 를 그대로 쓴다. 기본은 꺼짐.

# 문서

* [spec](<../MD-035-category-discovery/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-035-category-discovery/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-035-category-discovery/tasks.md>) - 작업 목록
* [사용설명서](<../MD-035-category-discovery/범주발견_사용설명서_20261228.md>) - 켜는 법 · 예시
* [평가보고서](<../MD-035-category-discovery/범주발견_평가보고서_20261228.md>) - 측정값 · 한계

# 관련 스펙

* [MD-013 유사 문서 군집](<MD-013-similar-doc-clusters.md>) - 묶기
* [MD-021 사용자 정의 탐지기](<MD-021-custom-detector-selfservice.md>) - 등록 · 사전 시험
