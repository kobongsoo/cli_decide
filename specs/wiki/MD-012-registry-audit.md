---
type: Spec
title: "MD-012 기록물 등록부 공개구분 점검"
description: 기관 등록부의 공개구분 · 비공개 호수와 moai_decide 판정을 행마다 견줘 불일치 목록과 CSV · HTML 리포트를 냄. 등급은 바꾸지 않음.
resource: ../MD-012-registry-audit/spec.md
sources:
- id: s1
  resource: ../MD-012-registry-audit/spec.md
  title: MD-012-registry-audit spec.md
tags:
- 기록물 등록부
- 등록부 점검
- 공개구분
- 부분공개
- 비공개 호수
- 정보공개법 제9조
- audit
- registry
- disclosure
- 불일치
- CSV 리포트
---

# 언제 읽나

* 등록부의 공개 · 비공개 구분이 맞는지 한꺼번에 점검할 때
* 불일치 유형의 뜻과 표시 순서를 볼 때
* 기관마다 다른 열 이름 · 공개구분 표기 · 호수 대응을 맞출 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /audit/batch` | API. 등록부 점검 실행 | `moai_decide/src/server/audit_api.py` |
| `GET /audit/{audit_id}` | API. 점검 결과 다시 보기 | 같은 파일 |
| `GET /audit/{audit_id}/report` | API. `format=csv` 또는 `html` | 같은 파일 |
| `read_registry` · `expected_grade` · `compare_row` · `run_audit` | 읽기 · 기대 등급 · 비교 · 실행 | `moai_decide/src/server/registry_audit.py` |
| `AuditStore` | 저장소 (`audits` · `audit_items` 표) | `moai_decide/src/server/audit_store.py` |
| `build_csv` · `build_html` | 리포트 만들기 | `moai_decide/src/server/audit_report.py` |
| `AUDIT` | 설정 절 (`COLUMNS` · `DISCLOSURE_MAP` · `ITEM_TO_GRADE` 등) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 점검만 한다. 기존 결과의 등급 · 검토 상태를 바꾸지 않고, 새로 판정한 결과에는 `audit-` 로 시작하는 `batch_id` 를 남긴다.
* 공개는 O, 1~4호는 C, 5~8호는 S 로 견준다. 대응은 코드가 아니라 설정에 있어 기관마다 바꿀 수 있다.
* 과소 공개구분 의심(판정이 등록부보다 높음)을 맨 앞에 보인다. 정보 유출 위험이 가장 크다.
* 호수 없는 부분공개는 등급을 견주지 않고 따로 센다. 호수 없는 비공개는 최소 S 로 본다.
* 호수 추정은 참고용이다. 1위 확률이 0.3 보다 낮으면 호수를 견주지 않는다.
* 같은 본문 · 같은 정책 지문의 성공 결과가 있으면 다시 판정하지 않는다(기본 켜짐).
* 동기 방식이고 한 번에 100행까지다. 등록부는 파일 업로드가 아니라 JSON(`registry_path` · `csv_text` · `rows`)으로 받는다.

# 문서

* [spec](<../MD-012-registry-audit/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-012-registry-audit/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-012-registry-audit/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [등록부점검 사용설명서](<../MD-012-registry-audit/등록부점검_사용설명서_20261217.md>) - 요청 방법과 설정
* [등록부점검 평가보고서](<../MD-012-registry-audit/등록부점검_평가보고서_20261217.md>) - 공개 등록부로 잰 결과

# 관련 스펙

* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 결과 재사용을 가르는 정책 지문
* [MD-024 보존기간 권고](<MD-024-retention-policy-output.md>) - 같은 점검에 더한 보존기간 비교
* [MD-016 기관 세부기준](<MD-016-agency-criteria-overlay.md>) - 기관별 세부 호수 기준
