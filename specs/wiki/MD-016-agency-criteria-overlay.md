---
type: Spec
title: "MD-016 기관별 비공개 세부기준 얹기"
description: 정보공개법 제9조 호 아래에 기관이 정한 세부항목을 YAML 로 얹어, C · S 판정 근거에 맞는 세부항목 ID 와 이름을 남긴다.
resource: ../MD-016-agency-criteria-overlay/spec.md
sources:
- id: s1
  resource: ../MD-016-agency-criteria-overlay/spec.md
  title: MD-016-agency-criteria-overlay spec.md
tags:
- 기관 세부기준
- 비공개 세부기준
- 정보공개법
- 제9조
- 세부항목
- 호수
- 서울시
- seoul.yaml
- AGENCY_CRITERIA
- agency criteria
- overlay
---

# 언제 읽나

* 판정 근거를 기관 자신의 비공개 세부기준과 맞춰 보이고 싶을 때
* 새 기관의 기준 파일을 만들거나 고칠 때
* 기관 기준을 C/S/O 본 판정에 넣어도 되는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `AGENCY_CRITERIA` | 설정 (`DEFAULT` · `INJECT_ITEM` · `INJECT_CSO` · `MIN_PROB`) | `moai_decide/config/settings.yaml` |
| `seoul.yaml` | 기관 기준 파일. 형식 설명은 같은 폴더 README | `moai_decide/config/agency_criteria/seoul.yaml` |
| `load_agency_dir` · `AgencyCriteria` · `CriteriaItem` | 읽기 · 검사 | `moai_decide/src/policy/agency_criteria.py` |
| `ItemEstimator.estimate_criteria` | 고른 호 안에서 세부항목 고르기 | `moai_decide/src/classifier/item_estimator.py` |
| `GET /policy/agency-criteria` · `POST /policy/reload` | API (조회 · 다시 읽기) | `moai_decide/src/server/app.py` |
| `criteria_id` · `criteria_name` · `criteria_prob` | 결과 근거 칸 | `moai_decide/src/server/schemas.py` |

# 핵심 결정

* 기본 꺼짐(`ENABLED: false`). 켜려면 세부 호수 추정(`ITEM_ESTIMATE`)도 켜져 있어야 한다.
* 세부항목 매칭은 C/S/O 등급과 확률을 바꾸지 않는다. 항목의 기본 등급이 판정과 다르면 검토 사유 `agency_criteria_mismatch` 만 붙인다.
* 본 판정 주입(`INJECT_CSO`)은 끈다. 짧은 글 정확도가 떨어지고 공개 글을 올려 잡는 일이 늘었다.
* 호 추정 보기에 세부항목 이름을 넣는 `INJECT_ITEM` 은 켠다. 호와 세부항목 정답이 모두 늘었다.
* 기관은 설정 `DEFAULT` 하나만 쓴다. 요청마다 기관을 고르는 `options.agency` 는 만들지 않는다.
* 한 호에 세부항목은 9개까지다('해당 없음' 포함 보기 10개). 자동 초안 `*.draft.yaml` 은 읽지 않는다.

# 문서

* [spec](<../MD-016-agency-criteria-overlay/spec.md>) - 요구사항 · 성공 기준 · 사용자 결정 3건
* [plan](<../MD-016-agency-criteria-overlay/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-016-agency-criteria-overlay/tasks.md>) - 작업 목록과 구현 중 정한 것
* [기관세부기준 사용설명서](<../MD-016-agency-criteria-overlay/기관세부기준_사용설명서_20261217.md>) - 켜기 · 파일 만들기
* [기관세부기준 평가보고서](<../MD-016-agency-criteria-overlay/기관세부기준_평가보고서_20261217.md>) - 두 주입 설정의 측정

# 관련 스펙

* [MD-030 세부기준 초안](<MD-030-criteria-draft.md>) - 기관 규정에서 이 형식의 초안 만들기
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 기준 파일 지문과 재분류
* [MD-003 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 사유를 받는 곳
