---
type: Spec
title: "MD-039 파일 내장 기존 라벨 읽기 + 판정 불일치 검토"
description: Office 파일의 MS 보안 라벨(MSIP_Label_*)과 이전 Moai 속성을 읽어 결과에 existing_labels 로 보이고, 판정과 다르면 label_mismatch 사유로 검토에 올림. 판정 등급 · 확률은 그대로.
resource: ../MD-039-existing-label-read/spec.md
sources:
- id: s1
  resource: ../MD-039-existing-label-read/spec.md
  title: MD-039-existing-label-read spec.md
tags:
- 기존 라벨
- 보안 라벨 읽기
- 라벨 불일치
- 퍼뷰
- 민감도 라벨
- 검토 사유
- existing label
- Microsoft Purview
- MSIP
- sensitivity label
- label mismatch
---

# 언제 읽나

* 파일에 이미 붙은 MS 보안 라벨 · 이전 Moai 등급을 판정에 견주는 방법을 볼 때
* 라벨 이름 · ID 를 C/S/O 로 맞추는 매핑 설정을 볼 때
* 검토(MD-003)에 새 사유를 더하려 할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `read_existing_labels` · `compare_labels` | 라벨 읽기 · 판정과 견주기 | `moai_decide/src/label/reader.py` |
| `existing_labels` · `existing_labels_note` | 응답 칸. 라벨 목록 · 못 읽은 까닭 | `moai_decide/src/server/schemas.py` |
| `label_mismatch` | 검토 사유 | `moai_decide/src/server/triage.py` |
| `EXISTING_LABEL` · `TRIAGE.REVIEW_LABEL_MISMATCH` | 설정 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 1단계는 Office 사용자 속성(MSIP_Label_* 중 Enabled 인 것, Moai*)만 읽는다. PDF XMP · hwpx · DRM 헤더는 2단계.
* 매핑은 라벨 ID 먼저, 다음 이름. 매핑이 없으면 unmapped 로 두고 짐작하지 않는다.
* 불일치면 label_mismatch 사유만 붙인다. 기존 라벨이 더 높을 때만 잠정 등급을 올린다.
* 새 라이브러리 없이 writer.py · bundle.py · tag.py 의 읽기 함수를 쓴다. 기본은 꺼짐.

# 문서

* [spec](<../MD-039-existing-label-read/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-039-existing-label-read/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-039-existing-label-read/tasks.md>) - 작업 목록
* [사용설명서](<../MD-039-existing-label-read/기존라벨읽기_사용설명서_20261228.md>) - 켜는 법 · 예시
* [평가보고서](<../MD-039-existing-label-read/기존라벨읽기_평가보고서_20261228.md>) - 측정값 · 한계

# 관련 스펙

* [MD-002 등급 라벨 내보내기 · 사본 기록](<MD-002-label-writeback.md>) - 라벨을 쓰는 쪽
* [MD-003 확률 기반 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 흐름
