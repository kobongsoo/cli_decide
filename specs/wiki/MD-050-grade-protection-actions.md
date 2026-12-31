---
type: Spec
title: "MD-050 등급별 보호 조치 자동 연결 (백로그 MD-048)"
description: 판정이 저장되면 grade_actions.yaml 규칙표대로 문서중앙화 · DRM 에 암호화 · 반출 금지 같은 보호 조치를 서명된 웹훅으로 요청함. 켜기 전 사전 시험, 규칙이 바뀌면 바뀐 문서만 다시 적용. 기본 꺼짐.
resource: ../MD-050-grade-protection-actions/spec-v2.md
sources:
- id: s1
  resource: ../MD-050-grade-protection-actions/spec-v2.md
  title: MD-050-grade-protection-actions spec-v2.md
tags:
- 보호 조치
- 등급별 조치
- 암호화 연동
- 반출 금지
- DRM 연동
- 문서중앙화 연동
- 사전 시험
- 다시 적용
- 규칙표
- grade actions
- protection policy
- dry run
- reapply
- webhook
- GRADE_ACTIONS
---

# 언제 읽나

* 등급이 정해진 뒤 암호화 · 반출 금지를 자동으로 걸고 싶을 때
* grade_actions.yaml 규칙표 쓰는 법 · 웹훅 본문 계약을 볼 때
* 규칙을 바꾸기 전에 몇 건에 걸릴지 미리 볼 때

# 핵심 결정

* 판정 저장 직후(사람 확인 대기면 확정 직후) 규칙을 찾아 뒤 스레드로 조치를 보낸다.
* 1단계 어댑터는 웹훅. 서명 · 재전송 · 허용 호스트는 MD-001 콜백과 같다.
* 같은 조치가 이미 걸려 있으면 다시 보내지 않는다. 조치 키에는 풀리거나 바뀐 횟수도 들어가, 풀었다가 다시 걸 수 있다.
* 규칙 겹침은 더 강한 조치(strictest).
* 사전 시험은 저장된 결과에 규칙을 대어 보기만 하고 아무것도 보내지 않는다. 다시 적용은 같은 규칙표 지문의 사전 시험 ID 가 있어야 시작. 규칙표를 처음 쓰거나 바꿨을 때도 사전 시험 뒤 `/actions/activate` 를 불러야 보낸다.
* 등급이 내려가도 자동으로 풀지 않는다. 사람이 풀고 `/actions/released` 로 알린다.
* 조치 본문에 근거 글 · 파일 경로를 넣지 않는다. command 조치는 받지 않는다.
* PoC 데모용 local_encrypt(v2): 켜면 S · C 로컬 문서의 AES-256-GCM 암호화 사본(.moaienc)을 만들고 원본은 그대로. 키는 환경 변수, 데모 복호화 도구 제공, 'PoC 데모용' 표시.
* 문서중앙화 API 직접 어댑터는 다음 단계. 스펙 번호 MD-050, 백로그 ID MD-048(번호 충돌로 저장소 규칙을 따름).

# 문서

* [spec-v2](<../MD-050-grade-protection-actions/spec-v2.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준, 지금 상태(머리말) — 새 판
* [spec](<../MD-050-grade-protection-actions/spec.md>) - 1판
* [plan-v2](<../MD-050-grade-protection-actions/plan-v2.md>) - 결정과 고치는 곳
* [사용설명서](<../MD-050-grade-protection-actions/등급보호조치_사용설명서_20261231.md>) - 규칙표 쓰는 법 · 켜는 순서 · 받는 쪽 계약
* [평가보고서](<../MD-050-grade-protection-actions/등급보호조치_평가보고서_20261231.md>) - 측정값 · 스펙과 다르게 한 것
* [tasks-v2](<../MD-050-grade-protection-actions/tasks-v2.md>) - 작업 목록

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 콜백 서명 · 재전송
* [MD-045 영향 시뮬레이션](<MD-045-reclassify-simulate.md>) - 사전 시험의 형식
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 등급이 바뀐 문서
* [MD-043 저장소 허용 등급](<MD-043-zone-violation-alert.md>) - 조치 조건
