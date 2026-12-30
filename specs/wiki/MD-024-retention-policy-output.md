---
type: Spec
title: "MD-024 보존기간 · 처리 권고"
description: 업무 코드 · 문서분류 · 폴더로 보존 규칙을 찾아 분류 응답에 보존기간과 처리(이관 · 폐기 · 재검토) 권고를 넣고, 등록부의 보존기간이 규칙과 다른지 점검.
resource: ../MD-024-retention-policy-output/spec-v2.md
sources:
- id: s1
  resource: ../MD-024-retention-policy-output/spec-v2.md
  title: MD-024-retention-policy-output spec-v2.md
tags:
- 보존기간
- 보존연한
- 처리 권고
- 이관
- 폐기
- 기록관리기준표
- 단위과제
- 등록부 점검
- retention
- retention_check
- disposition
- records management
---

# 언제 읽나

* 분류 응답의 `retention` · `retention_note` 가 어떻게 정해지는지 볼 때
* 기관 기록관리기준표를 규칙 파일로 옮기거나 바꿀 때
* 등록부 점검에서 보존기간 불일치가 어떻게 나오는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `RETENTION` | 설정 (`FILE` · `TAXONOMY` · `ALLOWED_PERIODS` · `DISPOSITIONS`) | `moai_decide/config/settings.yaml` |
| `BY_CODE` · `BY_DC_ID` · `BY_FOLDER` | 보존 규칙 (예시 값) | `moai_decide/config/retention_rules.yaml` |
| `load_retention_rules` · `resolve_retention` · `normalize_period` | 규칙 읽기 · 찾기 · 표기 맞추기 | `moai_decide/src/policy/retention_rules.py` |
| `RetentionService` | 서버 연결. 응답에 붙이기 · 다시 읽기 | `moai_decide/src/server/retention_service.py` |
| `check_retention_row` · `summarize_retention` | 등록부 행 점검 · 집계 | `moai_decide/src/server/retention_audit.py` |
| `GET /policy/retention` | 규칙 수 · 출처 · 경고 보기 | `moai_decide/src/server/retention_service.py` |
| `POST /policy/reload` | 규칙 다시 읽기. 실패하면 이전 규칙 유지 | `moai_decide/src/server/app.py` |

# 핵심 결정

* 기본은 꺼짐. 들어 있는 규칙은 예시라서 기관 기준표로 바꾼 뒤 켠다.
* 찾는 순서와 물려받기는 업무 기본등급과 같다: 업무 코드 → 문서분류(가까운 조상) → 폴더(가장 긴 앞부분).
* AI 가 추정한 업무로는 보존기간을 내지 않는다(정확도 부족). 설정으로도 켤 수 없고, 정하지 않은 이유를 `retention_note` 에 적는다.
* 처리는 권고일 뿐이다. 시스템은 파일을 지우거나 옮기지 않는다. 등급 · 확률도 바뀌지 않는다.
* 등록부 점검은 기존 불일치 유형을 건드리지 않고 `retention_check` 칸을 따로 둔다(일치 · 불일치 · 규칙 없음 · 빈 값 · 점검 안 함).
* 보존기간은 1 · 3 · 5 · 10 · 30년 · 준영구 · 영구만 받는다. "10 년" · "10Y" 는 "10년"으로 맞추고, 틀린 규칙 줄은 그 줄만 빼고 경고한다.
* 규칙은 등급표와 다른 파일에 둔다. 등급 없이 보존기간만 정하는 업무가 있기 때문이다. 규칙 파일은 정책 지문에 들어간다.

# 문서

* [spec-v2](<../MD-024-retention-policy-output/spec-v2.md>) - 최신판: 요구사항 · 성공 기준 · 확정한 답
* [plan](<../MD-024-retention-policy-output/plan.md>) - 규칙 파일 모양 · API · 검증 절차
* [tasks](<../MD-024-retention-policy-output/tasks.md>) - 작업 목록
* [spec](<../MD-024-retention-policy-output/spec.md>) - 앞 판
* [사용설명서](<../MD-024-retention-policy-output/보존기간권고_사용설명서_20261221.md>) · [공개 기준표로 해 본 점검](<../MD-024-retention-policy-output/보존기간점검_시범_20261221.md>)

# 관련 스펙

* [MD-032 보존기간 규칙 초안](<MD-032-retention-draft.md>) - 기준표에서 규칙 파일 초안을 만드는 도구
* [MD-005 업무 기본등급](<MD-005-business-grade-inherit.md>) - 같은 찾기 순서
* [MD-012 등록부 점검](<MD-012-registry-audit.md>) - 보존기간 칸이 붙는 점검
* [MD-004 택소노미 분류](<MD-004-taxonomy-classify-poc.md>) - 문서분류 상속 · AI 추정의 한계
