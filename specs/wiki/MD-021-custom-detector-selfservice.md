---
type: Spec
title: "MD-021 사용자 정의 문서유형 탐지기"
description: 고객 담당자가 이름 · 설명 · 키워드 · 예시 문서로 새 문서유형을 등록하고, 사전 시험과 승인을 거쳐 판정에 쓰는 API.
resource: ../MD-021-custom-detector-selfservice/spec.md
sources:
- id: s1
  resource: ../MD-021-custom-detector-selfservice/spec.md
  title: MD-021-custom-detector-selfservice spec.md
tags:
- 사용자 정의 탐지기
- 문서유형 등록
- 탐지기
- 예시 문서
- 사전 시험
- 승인
- 키워드
- custom.yaml
- DETECTORS
- custom detector
- self-service
---

# 언제 읽나

* 고객 고유의 문서유형을 코드 없이 추가할 때
* 시험 경고(`LOW_POSITIVE` · `NEGATIVE_HIT` · `CONFUSED`)나 승인 409 의 뜻을 볼 때
* 탐지기가 최종 등급에 영향을 주는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /detectors` · `GET /detectors` | API (등록 · 목록) | `moai_decide/src/server/app.py` |
| `POST /detectors/{detector_id}/test` · `/approve` · `/disable` | API (시험 · 승인 · 끄기) | 같은 파일 |
| `DetectorStore` · `judge_warnings` | 저장 · 시험 · 승인, 경고 판단 | `moai_decide/src/server/detectors.py` |
| `DETECTORS` | 설정 (문턱 · `APPLY_GRADE`) | `moai_decide/config/settings.yaml` |
| `custom.yaml` | 승인된 탐지기 파일. API 가 만들고 고침 | `moai_decide/config/taxonomies/` 폴더 |
| `detectors` · `detector_history` | 결과 DB 표 | `moai_decide/src/server/result_store.py` |

# 핵심 결정

* API 는 기본 켜짐이고, 등급 반영(`APPLY_GRADE`)은 기본 꺼짐이라 탐지 표시만 한다. 켜도 등급은 올리기만 하고 `detector_raise` 로 검토에 보낸다.
* 시험은 메모리의 임시 분류체계로 한다. 승인 전에는 운영 판정이 바뀌지 않는다.
* 시험을 안 했거나 경고가 있으면 승인을 막는다. `force=true` 로 넘길 수 있지만 개수 한도는 넘길 수 없다.
* 탐지기는 9개까지다. 한 단계 보기가 '해당 없음'을 포함해 10개이기 때문이다.
* 요청에 `options.taxonomy="custom"` 을 줘야 판정한다. 짧은 텍스트 API 는 택소노미 판정을 하지 않는다.
* `custom.yaml` 을 손으로 고치면 다음 API 쓰기를 409 로 막는다. 사람이 고친 내용을 덮지 않기 위해서다.

# 문서

* [spec](<../MD-021-custom-detector-selfservice/spec.md>) - 요구사항 · 성공 기준
* [plan](<../MD-021-custom-detector-selfservice/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-021-custom-detector-selfservice/tasks.md>) - 작업 목록과 구현 중 정한 것
* [사용자정의탐지기 사용설명서](<../MD-021-custom-detector-selfservice/사용자정의탐지기_사용설명서_20261218.md>) - 등록 · 시험 · 승인 흐름과 경고 뜻

# 관련 스펙

* [MD-004 택소노미 분류](<MD-004-taxonomy-classify-poc.md>) - 판정에 쓰는 택소노미 엔진
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 승인 · 끄기마다 바뀌는 정책 버전
* [MD-023 문서유형 팩](<MD-023-doc-type-pack.md>) - 미리 만들어 둔 문서유형 묶음
* [MD-005 업무 기본등급](<MD-005-business-grade-inherit.md>) - 등급을 올리기만 하는 같은 규칙
