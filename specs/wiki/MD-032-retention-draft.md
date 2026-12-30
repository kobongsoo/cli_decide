---
type: Spec
title: "MD-032 보존기간 규칙 초안 자동 생성"
description: 기록관리기준표(xlsx · hwpx · pdf 등)를 읽어 보존기간 규칙 YAML 초안과 검토표를 만들고, 승인하고, 새 판과 비교하는 명령줄 도구. 모델을 쓰지 않음.
resource: ../MD-032-retention-draft/spec.md
sources:
- id: s1
  resource: ../MD-032-retention-draft/spec.md
  title: MD-032-retention-draft spec.md
tags:
- 보존기간
- 보존연한
- 기록관리기준표
- 단위과제
- 이관
- 폐기
- 초안
- 검토표
- 판 비교
- retention
- retention draft
- 공공기록물
---

# 언제 읽나

* 기관의 기록관리기준표를 보존 규칙 파일로 옮길 때
* 검토표의 `need_key` · `conflict` 같은 상태의 뜻을 볼 때
* 기준표가 개정돼 짧아진 보존기간을 찾을 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `retention_draft.py` | 명령. `--agency` · `--approve` · `--diff` · `--with` | `moai_decide/tools/retention_draft.py` |
| `read_rows` · `read_period` | 표 읽기 · 보존기간 읽기 | `moai_decide/src/policy/retention_draft.py` |
| `mark_status` · `approved_rules` | 줄 상태 · 승인 규칙 | 같은 파일 |
| `compare_editions` | 두 판 비교 | 같은 파일 |
| `load_retention_rules` · `normalize_period` | 서버가 쓰는 로더 · 기간 정리 | `moai_decide/src/policy/retention_rules.py` |
| `RETENTION_DRAFT` | 설정 절 (폴더). 허용 값은 `RETENTION` 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 모델을 쓰지 않는다. 보존기간은 표 칸에 적힌 값만 옮기고, 하나로 정해지지 않으면 고르지 않고 검토표에 남긴다.
* 원문에 없는 업무 코드 · 폴더 · 분류는 비워 두고 사람이 검토표에서 채운다.
* 처리(이관 · 폐기)는 원문에 있거나 `--disposition-rule archive30`(30년 이상 이관, 그 밖 폐기)을 고른 때만 채운다. 처리가 없는 줄은 초안에 넣지 않는다.
* 초안은 서버가 읽지 않는다. `--approve` 로만 승인본이 생기고 덮어쓰지 않는다. 키가 있는데 값이 틀린 줄이 있으면 승인을 멈춘다.
* 적용은 `RETENTION.FILE` 을 승인본으로 바꾸고 서버를 다시 시작한다(`/policy/reload` 로는 설정이 바뀌지 않음).
* 판 비교는 짧아진 보존기간을 맨 위에 두고, 비슷한 이름은 단정하지 않고 '이름 바뀜?'으로 보인다.

# 문서

* [spec](<../MD-032-retention-draft/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-032-retention-draft/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-032-retention-draft/tasks.md>) - 작업 목록
* [사용설명서](<../MD-032-retention-draft/보존기간초안생성_사용설명서_20261223.md>) - 명령 · 검토표 고치는 법
* [평가보고서](<../MD-032-retention-draft/보존기간초안생성_평가보고서_20261223.md>) - 원문과 견준 결과

# 관련 스펙

* [MD-024 보존기간 권고](<MD-024-retention-policy-output.md>) - 승인본을 읽어 권고하는 기능
* [MD-030 기관 세부기준 초안](<MD-030-criteria-draft.md>) - 검토표 · 승인 틀
* [MD-033 지침 ↔ 정책 비교표](<MD-033-guideline-policy-diff.md>) - 함께 나뉜 후속 도구
