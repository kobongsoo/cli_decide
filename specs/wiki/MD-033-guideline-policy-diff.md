---
type: Spec
title: "MD-033 정부 지침 ↔ 정책 파일 비교표"
description: 정부 지침 문서와 cso_policy.yaml 의 문구 차이를 표로 뽑고, 바꾸면 무엇을 다시 재야 하는지 알려 주는 명령줄 도구. 정책은 고치지 않음.
resource: ../MD-033-guideline-policy-diff/spec.md
sources:
- id: s1
  resource: ../MD-033-guideline-policy-diff/spec.md
  title: MD-033-guideline-policy-diff spec.md
tags:
- 정부 지침
- 정책 비교
- 차이 비교표
- 정보공개법
- 개정
- cso_policy
- policy diff
- 가이드라인
- 예외 조항
- OPTION_TEXT
- 재학습
---

# 언제 읽나

* 지침 · 법이 바뀌어 판정 기준의 어디가 달라졌는지 볼 때
* `cso_policy.yaml` 문구를 바꾸기 전에 필요한 일을 볼 때
* 지침의 지난 판과 새 판을 견줄 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `policy_diff.py` | 명령. `--source` · `--no-model` · `--old` · `--new` | `moai_decide/tools/policy_diff.py` |
| `units_of` · `compare_document` | 본문 · 단서 · 목으로 나누기, 글자 비교 | `moai_decide/src/policy/policy_diff.py` |
| `add_actions` | 문구의 쓰임과 바꿀 때 할 일 | 같은 파일 |
| `label_with_model` | 모델 의견 붙이기 | 같은 파일 |
| `compare_editions` | 지침 두 판 비교 | 같은 파일 |
| `read_articles` | 조문 나누기 (MD-030 과 함께 씀) | `moai_decide/src/policy/criteria_draft/segment.py` |
| `CRITERIA_DRAFT` | 설정 절. 모델 주소 · 결과 폴더를 함께 씀 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* `cso_policy.yaml` 은 읽기만 한다. 고치거나 승인하는 기능을 두지 않고 결정은 정책 담당자가 한다.
* `OPTION_TEXT` 는 모델이 학습한 문구와 같아야 한다. 재학습이나 A/B 측정 전에는 바꾸지 말라고 표에 적는다.
* 차이는 글자 비교로 찾아 모두 내보낸다. 모델은 종류만 붙이며, 모델이 없거나 멈춰도 표는 나온다(종류는 `differs`).
* 모델이 '같은 뜻'이라 해도 숫자 · 부정 · 예외 · 한정 · 정도 낱말이 다르면 확인할 것으로 위쪽에 둔다.
* 1~8호 틀이 아닌 지침은 호에 억지로 맞추지 않고, 잇지 못한 조항은 `unmapped` 로 모두 보인다.
* 결과 파일은 덮어쓰지 않는다. 지침 원문이 들어가므로 저장소에 넣지 않는 폴더에 쓴다.

# 문서

* [spec](<../MD-033-guideline-policy-diff/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-033-guideline-policy-diff/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-033-guideline-policy-diff/tasks.md>) - 작업 목록
* [사용설명서](<../MD-033-guideline-policy-diff/지침정책비교_사용설명서_20261223.md>) - 명령 · 표 읽는 법
* [평가보고서](<../MD-033-guideline-policy-diff/지침정책비교_평가보고서_20261223.md>) - 차이 찾기 측정

# 관련 스펙

* [MD-030 기관 세부기준 초안](<MD-030-criteria-draft.md>) - 문서 읽기 · 조문 나누기
* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 정책을 바꾼 뒤의 절차
* [MD-032 보존기간 규칙 초안](<MD-032-retention-draft.md>) - 함께 나뉜 후속 도구
