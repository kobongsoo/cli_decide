---
type: Spec
title: "MD-030 기관 세부기준 초안 자동 생성"
description: 기관의 비공개 세부기준 · 규정 문서를 읽어 정보공개법 호별 세부항목 초안 YAML 과 검토표를 만드는 명령줄 도구. 승인 전에는 서버가 읽지 않음.
resource: ../MD-030-criteria-draft/spec.md
sources:
- id: s1
  resource: ../MD-030-criteria-draft/spec.md
  title: MD-030-criteria-draft spec.md
tags:
- 세부기준
- 비공개 세부기준
- 기관 규정
- 초안
- 자동 생성
- 정보공개법
- 호 배정
- 검토표
- 승인
- criteria draft
- agency_criteria
- 오버레이
---

# 언제 읽나

* 새 기관의 규정 문서로 세부기준 파일을 만들 때
* 초안 · 검토표 · 승인 순서를 볼 때
* 문서를 표의 행 · 조문으로 나누는 규칙을 고칠 때
* 원문에 호가 없는 줄이 왜 미배정인지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `criteria_draft.py` | 명령. `--agency` · `--resume` · `--approve` · `--as` | `moai_decide/tools/criteria_draft.py` |
| `split_candidates` · `Candidate` | 표 행 · 조문 나누기, 원문 위치 | `moai_decide/src/policy/criteria_draft/segment.py` |
| `find_numbers` · `assign_with_model` | 호 배정 (규칙 · 모델) | `moai_decide/src/policy/criteria_draft/assign.py` |
| `build_items` | 세부항목으로 묶기 | `moai_decide/src/policy/criteria_draft/group.py` |
| `check_with_loader` · `approved_section` | 로더 검사 · 승인 반영 | `moai_decide/src/policy/criteria_draft/writer.py` |
| `LocalModel` | 로컬 모델 연결 | `moai_decide/src/policy/criteria_draft/llm.py` |
| `criteria_draft_eval.py` | 정답과 견주는 채점 | `moai_decide/tools/criteria_draft_eval.py` |
| `CRITERIA_DRAFT` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 초안은 `{기관}.draft.yaml` 이고 서버 로더가 건너뛴다. 검토표를 고친 뒤 `--approve` 해야 `{기관}.yaml` 이 생기며, 있는 승인본은 덮어쓰지 않는다.
* 승인본 파일은 `POST /policy/reload` 로 읽히지만, 쓸 기관(`AGENCY_CRITERIA.DEFAULT`)을 바꾸면 서버를 다시 시작해야 한다.
* 호는 원문 표기를 규칙으로 먼저 읽고, 없을 때만 모델이 고른다. 확률이 0.7 보다 낮으면 지어내지 않고 미배정으로 검토표에 남긴다.
* 모든 항목에 원문 위치(쪽 · 블록 · 인용)를 붙인다. 원문 행이 없는 묶음은 버리고, 기본 등급은 원문에 있을 때만 넣는다.
* 모델은 생성용 서버(8085)를 쓴다. 판정용 8082 는 C/S/O LoRA 가 붙어 있어 쓰지 않는다. 주소는 이 컴퓨터 · 사설망만 된다.
* 만드는 것은 세부기준 파일뿐이다. 보존기간은 MD-032, 정책 비교는 MD-033 으로 나눴다.
* 검토표에는 원문 글이 들어 있어 저장소에 넣지 않는다.

# 문서

* [spec](<../MD-030-criteria-draft/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-030-criteria-draft/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-030-criteria-draft/tasks.md>) - 작업 목록
* [사용설명서](<../MD-030-criteria-draft/규정초안생성_사용설명서_20261223.md>) - 명령 · 검토표 고치는 법
* [평가보고서](<../MD-030-criteria-draft/규정초안생성_평가보고서_20261223.md>) - 호 배정 정확도

# 관련 스펙

* [MD-016 기관 세부기준 오버레이](<MD-016-agency-criteria-overlay.md>) - 승인본의 형식과 쓰임
* [MD-032 보존기간 규칙 초안](<MD-032-retention-draft.md>) - 같은 틀을 쓰는 도구
* [MD-033 지침 ↔ 정책 비교표](<MD-033-guideline-policy-diff.md>) - 조문 나누기를 함께 씀
