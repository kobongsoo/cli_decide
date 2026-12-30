---
type: Spec
title: "MD-005 업무 기본등급 상속"
description: 업무 코드 · 문서분류 · 폴더에 정해 둔 기본등급을 바닥으로 삼아, 내용 판정과 견줘 더 높은 등급을 최종 등급으로 정하는 기능.
resource: ../MD-005-business-grade-inherit/spec.md
sources:
- id: s1
  resource: ../MD-005-business-grade-inherit/spec.md
  title: MD-005-business-grade-inherit spec.md
tags:
- 업무 기본등급
- 등급 상속
- 폴더 등급
- 업무 코드
- 단위과제
- 최종 등급
- 상향
- N2SF
- BRM
- business_grades
- final_grade
- grade_source
- dc_id
---

# 언제 읽나

* 폴더나 업무 코드마다 최소 등급을 정하고 싶을 때
* 내용은 O 인데 최종 등급이 S 로 나온 이유를 볼 때
* 매핑 파일을 고치고 서버를 끄지 않고 반영할 때
* AI 가 추정한 업무로 등급을 올려도 되는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `business_grades.yaml` | 매핑 파일(`BY_CODE` · `BY_DC_ID` · `BY_FOLDER`) | `moai_decide/config/business_grades.yaml` |
| `load_business_grades` · `BusinessGradeTable` | 매핑 읽기 · 찾기 표 | `moai_decide/src/policy/business_grades.py` |
| `resolve_business` · `decide_final_grade` | 업무 찾기 · 최종 등급 정하기 | `moai_decide/src/policy/business_grades.py` |
| `business_code` · `dc_id` · `folder_path` | 분류 요청 옵션 | `moai_decide/src/server/schemas.py` |
| `final_grade` · `grade_source` · `business_key` | 결과 칸 | `moai_decide/src/server/schemas.py` |
| `GET /policy/business-grades` | API. 지금 매핑 보기 | `moai_decide/src/server/app.py` |
| `POST /policy/reload` | API. 매핑 다시 읽기 | `moai_decide/src/server/app.py` |
| `BUSINESS_GRADE` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본은 꺼짐(`BUSINESS_GRADE.ENABLED: false`)이다. 저장소의 매핑 파일은 예시라 기관에 맞게 바꿔 쓴다.
* 최종 등급은 기본등급과 내용 등급 중 높은 쪽이다. 기본등급은 바닥이라 내용 판정을 낮추지 않는다. AI 판정과 확률도 그대로 남긴다.
* 찾는 순서는 업무 코드, 문서분류(dc_id), 폴더다. 폴더는 가장 긴 접두가 이기고, dc_id 는 매핑에 없으면 가장 가까운 상위 분류 값을 쓴다.
* 시스템이 업무 정보를 하나라도 주면 AI 추정은 하지 않는다. 매핑에 없는 값이어도 같다.
* AI 업무 추정(`INFER`)은 기본 꺼짐이다. 추정이 충분히 정확해지는 확률 문턱을 찾지 못했다. 켜서 등급이 올라가면 검토 목록에 올린다.
* 사람이 정한 등급이 업무 기본등급보다 우선한다.
* 매핑에 C · S · O 가 아닌 값이 있으면, 시작할 때는 업무 상속만 끄고 다시 읽을 때는 이전 매핑을 유지한다(409).

# 문서

* [spec](<../MD-005-business-grade-inherit/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-005-business-grade-inherit/plan.md>) - 설계 결정과 매핑 예시
* [tasks](<../MD-005-business-grade-inherit/tasks.md>) - 작업 목록
* [업무기본등급 사용설명서](<../MD-005-business-grade-inherit/업무기본등급_사용설명서_20261216.md>) - 매핑 쓰는 법, 결과 보는 법
* [규칙적용순서 설명서](<../../report/규칙적용순서_설명서_20261217.md>) - 다른 규칙과 겹칠 때 누가 이기나

# 관련 스펙

* [MD-003 트리아지 · 검토](<MD-003-triage-review.md>) - 올라간 최종 등급 기준으로 검토 여부를 정함
* [MD-004 택소노미 분류](<MD-004-taxonomy-classify-poc.md>) - dc_id 상속 · AI 업무 추정에 쓰는 분류체계
* [MD-024 보존기간 권고](<MD-024-retention-policy-output.md>) - 같은 업무 정보로 보존기간을 찾음
