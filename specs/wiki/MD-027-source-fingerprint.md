---
type: Spec
title: "MD-027 기밀 원본 지문"
description: 승인된 기밀 원본의 지문(해시 숫자)만 보관하고, 새 문서가 30% 이상 겹치면 최종 등급을 원본 등급까지 올림. 고친 사본과 발췌본을 모델 판정과 별도로 잡음. 기본은 꺼짐.
resource: ../MD-027-source-fingerprint/spec.md
sources:
- id: s1
  resource: ../MD-027-source-fingerprint/spec.md
  title: MD-027-source-fingerprint spec.md
tags:
- 원본 지문
- 기밀 원본
- 파생본
- 발췌본
- 사본 탐지
- 등급 상속
- 겹침 비율
- 공통 문구
- 양식 오탐
- fingerprint
- containment
- IDM
- shingle
---

# 언제 읽나

* 기밀 원본을 등록 · 승인 · 시험 · 끄는 방법을 볼 때
* 결과의 `grade_source` 가 `fingerprint` 이거나 검토 사유가 `fingerprint_raise` 일 때
* 같은 양식을 쓰는 무관한 문서가 잘못 올라갈 때, 또는 사본을 놓칠 때
* 지문 DB 에 원문이 남는지 보안 질문을 받았을 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /fingerprints` · `GET /fingerprints` · `DELETE /fingerprints/{id}` | 등록 · 목록 · 지우기 | `moai_decide/src/server/fingerprint_store.py` |
| `POST /fingerprints/{id}/approve` · `POST /fingerprints/{id}/disable` · `POST /fingerprints/{id}/test` | 승인 · 끄기 · 등록 전 시험 | 같은 파일 |
| `GET /fingerprints/{id}/history` | 누가 언제 무엇을 했는지 | 같은 파일 |
| `FingerprintService` · `FingerprintStore` | 견주기 · 등급 올리기 · 저장 | 같은 파일 |
| `make_sketch` · `FingerprintIndex` | 지문 계산 · 찾기 | `moai_decide/src/policy/fingerprint.py` |
| `FINGERPRINT` | 설정 (`MATCH_CONTAINMENT` · `HASH_KEY` · `SHINGLE_CHARS` · `MIN_CHARS`) | `moai_decide/config/settings.yaml` |
| `MOAI_FINGERPRINT_KEY` | 해시 비밀값 환경변수 | 같은 파일의 `HASH_KEY` |
| `fingerprint_boilerplate.yaml` | 견줄 때 뺄 공통 양식 문구 | `moai_decide/config/fingerprint_boilerplate.yaml` |

# 핵심 결정

* 기본은 꺼짐. 켜기 전에 비밀값을 정하고 우리 기관 양식 문구를 넣어야 한다. 넣지 않으면 양식만 같은 문서가 잘못 올라간다.
* 새 문서 글 중 원본에 있는 비율(포함률)이 0.3 이상이면 일치다. 발췌본도 잡으려고 양쪽 유사도(Jaccard)로 정하지 않는다.
* 최종 등급을 올리기만 한다. 내용 판정의 등급 · 확률은 그대로 두고, 올린 결과는 검토 목록에 보낸다.
* 원문은 저장하지 않는다. 비밀값을 섞은 해시 숫자만 두고 비밀값은 DB 밖에 둔다. 비밀값이나 조각 크기를 바꾸면 모두 다시 등록한다.
* 처음 계획한 MinHash · LSH 는 발췌본을 놓쳐서 해시 표본 비교로 바꿨다.
* 등록한 사람은 승인할 수 없다(1인 운영이면 설정으로 끔). 지우면 해시는 없어지고 이력은 남는다.
* 한계: 원본을 통째로 붙여도 새 글이 원본의 약 3배를 넘으면 놓친다. 300자보다 짧은 글은 견주지 않는다.

# 문서

* [spec](<../MD-027-source-fingerprint/spec.md>) - 요구사항 · 성공 기준 · 구현 때 달라진 점
* [plan](<../MD-027-source-fingerprint/plan.md>) - 설계. 맨 앞 'Phase 0 결과'가 본문보다 맞음
* [tasks](<../MD-027-source-fingerprint/tasks.md>) - 작업 목록
* [사용설명서](<../MD-027-source-fingerprint/원본지문_사용설명서_20261222.md>) · [평가보고서](<../MD-027-source-fingerprint/원본지문_평가보고서_20261222.md>)

# 관련 스펙

* [MD-034 공개 자료 레지스트리](<MD-034-public-registry.md>) - 같은 API 에 공표 원문(`kind=public`)을 더함
* [MD-013 유사 문서 군집](<MD-013-similar-doc-clusters.md>) - 글자가 아니라 뜻이 비슷한 문서
* [MD-021 사용자 정의 탐지기](<MD-021-custom-detector-selfservice.md>) - 본뜬 등록 · 승인 흐름
* [MD-026 긴 문서 구간 판정](<MD-026-long-doc-chunk-judge.md>) - 같은 전체 글 추출을 씀
