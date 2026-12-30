---
type: Spec
title: "MD-047 기준 관리 화면 (세부기준 · 보존기간 · 법/지침)"
description: 웹 화면에 기준 문서를 넣어 초안을 만들고, 사람이 확인 · 승인하면 재시작 없이 적용하고 되돌리는 [기준] 탭. 법 · 지침은 비교표와 변경 요청서까지만.
resource: ../MD-047-criteria-admin-ui/spec.md
sources:
- id: s1
  resource: ../MD-047-criteria-admin-ui/spec.md
  title: MD-047-criteria-admin-ui spec.md
tags:
- 기준 관리
- 관리 화면
- 관리자
- criteria admin
- 세부기준
- 기록관리기준표
- 보존기간
- 정부 지침
- 승인
- 되돌리기
- 이력
- yaml 자동 업데이트
---

# 언제 읽나

* 기준 문서를 화면에 넣어 설정까지 바꾸게 하고 싶을 때
* 승인한 기준을 재시작 없이 적용하거나 전 판으로 되돌리는 방법을 볼 때
* 왜 `cso_policy.yaml` 은 자동으로 고치지 않는지 알고 싶을 때
* 관리자 키와 두 사람 승인 규칙을 볼 때

# 주요 이름

| 이름 | 종류 | 있을 곳 |
|---|---|---|
| `/ui/criteria/*` | API (화면 전용) | `moai_decide/src/server/criteria_admin.py` |
| `active.json` · 판 폴더 | 지금 쓰는 판 · 바뀌지 않는 기준 사본 | `moai_decide/data/criteria_admin/` (저장소에 넣지 않음) |
| `CriteriaAdminService` | 초안 · 확인 · 승인 · 적용 · 되돌리기 | `moai_decide/src/server/criteria_admin.py` |
| `CriteriaAdminStore` | 초안 · 이력 저장 (`admin.db`) | `moai_decide/src/server/criteria_admin_store.py` |
| `active_criteria` | 판 쓰기 · 설정에 덮어쓰기 | `moai_decide/src/policy/active_criteria.py` |
| `criteria.js` | [기준] 탭 화면 | `moai_decide/src/web/criteria.js` |
| `make_manager_key.py` · `measure_criteria_admin.py` | 관리자 키 만들기 · 측정 | `moai_decide/tools/` |
| `guess_kind` | 문서 종류 추정 | `moai_decide/src/policy/criteria_kind.py` |
| `CRITERIA_ADMIN` | 설정 절 (`MANAGERS` 등) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 문서를 넣는다고 바로 적용되지 않는다. 초안 → 사람이 확인 → 다른 관리자 승인 → 적용이고, 이 순서를 건너뛰는 설정은 없다.
* 세부기준과 보존기간은 적용까지, 법 · 지침은 비교표 · 결정 기록 · 변경 요청서까지만 한다. `cso_policy.yaml` 의 글은 판정 모델이 학습한 글과 같아야 하기 때문이다.
* 어느 것을 적용해도 C/S/O 등급과 확률은 바뀌지 않는다.
* `settings.yaml` 과 원래 기준 파일을 고치지 않는다. 판마다 폴더를 따로 두고 `active.json` 이 가리키며, 되돌리기는 가리키는 곳만 바꾼다.
* 관리자는 사람마다 다른 키로 구분한다. 만든 사람과 고친 사람은 승인할 수 없다. 되돌리기는 한 사람이 할 수 있다.
* 초안 규칙은 MD-030 · 032 · 033 을 그대로 쓴다. 명령줄과 화면이 같은 함수를 부른다.
* 문서 종류는 확실할 때만 추정하고, 조문형 규정은 사람이 고른다.
* 기준표에 업무 코드와 처리가 없으면 적용할 줄이 없다. 처리 원칙 · 코드 표 · 지난 판으로 한꺼번에 채우게 한다.

# 문서

* [spec](<../MD-047-criteria-admin-ui/spec.md>) - 화면 그림 · 시나리오 · 요구사항 · 한계
* [plan](<../MD-047-criteria-admin-ui/plan.md>) - 적용 순서 · 데이터 · API · 종류 추정 예비 측정
* [tasks](<../MD-047-criteria-admin-ui/tasks.md>) - 작업 순서

# 관련 스펙

* [MD-030 세부기준 초안](<MD-030-criteria-draft.md>) · [MD-032 보존기간 초안](<MD-032-retention-draft.md>) · [MD-033 지침 비교표](<MD-033-guideline-policy-diff.md>) - 화면이 부르는 기능
* [MD-016 기관 세부기준](<MD-016-agency-criteria-overlay.md>) · [MD-024 보존기간 권고](<MD-024-retention-policy-output.md>) - 적용한 기준을 쓰는 곳
* [MD-037 최소 웹 화면](<MD-037-minimal-web-ui.md>) - 탭을 더하는 화면
* [MD-006 정책 버전 기록](<MD-006-policy-version-reclassify.md>) - 정책 지문 · 다시 판정
