---
type: Spec
title: "MD-046 워드 작성 시점 등급 권고 애드인 (Office · Outlook)"
description: Word 작업창에서 쓰는 중인 본문을 짧은 글 판정으로 보내 등급 · 확률 · 가린 근거를 보여 주고, 작성자가 확정한 등급을 MD-002 서명 라벨로 문서 속성에 남김. 1단계는 Word만, 기본 꺼짐.
resource: ../MD-046-office-grade-addin/spec.md
sources:
- id: s1
  resource: ../MD-046-office-grade-addin/spec.md
  title: MD-046-office-grade-addin spec.md
tags:
- 워드 애드인
- 작업창
- 작성 시점 분류
- 등급 권고
- 사용자 확정 등급
- 문서 속성
- 오피스
- 아웃룩
- Office add-in
- Office.js
- task pane
- manifest
- user-driven classification
- ADDIN
---

# 언제 읽나

* Word에서 쓰는 중에 등급을 보여 주는 방법을 볼 때
* 작성자가 확정한 등급을 문서에 어떻게 남기는지 볼 때
* 애드인 배포 · HTTPS · office.js 같은 사내망 조건을 볼 때

# 핵심 결정

* 1단계는 Word 작업창 하나다. Outlook 발송 경고 · Excel · PowerPoint는 2단계, 한글(HWP)은 지원하지 않는다.
* 판정은 새로 만들지 않는다. `/addin/classify`가 `/classify/text`와 같은 함수를 부르고, 근거는 MD-038 새 채널 `addin`으로 가린다.
* 작업창 파일과 manifest는 moai_decide 서버가 같은 주소에서 내보낸다. 그래서 CORS가 필요 없다. Office는 HTTPS 작업창만 연다.
* 본문은 '등급 확인'을 누를 때만 보낸다. 원문은 어디에도 남기지 않는다.
* Word 는 속성 값을 255자에서 자르므로 긴 `MoaiLabelJson` 은 `MoaiLabelJson_2` … 로 나눠 쓰고 읽을 때 이어 붙인다(`src/label/writer.py`).
* Word 는 날짜처럼 생긴 글을 날짜 형식으로 바꾼다. 그래서 확정 시각 · 정책 지문 · 키 이름 등은 따로 쓰지 않고 서명된 `MoaiLabelJson` 안에만 둔다.
* 확정은 서버가 기억한 권고로만 서명한다(작업창이 보낸 확률은 믿지 않음). 속성 이름 · 서명은 MD-002 `Moai*` 그대로다.
* 권고보다 낮게 확정하면 사유를 받고 기록만 한다. 확정 기록은 새 표 `addin_confirmations`에 원문 없이 남는다.
* 설정은 `settings.yaml`의 `ADDIN` 절이고 기본은 꺼짐이다. 망분리면 `OFFICE_JS_URL`을 내부 사본으로 바꾼다.

# 주요 이름

| 이름 | 있는 곳 |
|---|---|
| `/addin/classify` · `/addin/confirm` · `/addin/label/verify` · `/addin/confirmations` | `moai_decide/src/server/addin_api.py` |
| 확정 기록 `AddinConfirmStore` | `moai_decide/src/server/addin_store.py` |
| 작업창 · manifest 틀 | `moai_decide/addin/word/` |
| 윈도우 간편 설치 · 제거 (시험 · 시범용) | `moai_decide/addin/install/` |
| 가짜 office.js | `moai_decide/tests/addin/fake_office.js` |

# 문서

* [spec](<../MD-046-office-grade-addin/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-046-office-grade-addin/plan.md>) - 결정과 고치는 곳
* [tasks](<../MD-046-office-grade-addin/tasks.md>) - 작업 목록

# 관련 스펙

* [MD-014 짧은 텍스트 실시간 등급 판정 API](<MD-014-text-classify-api.md>) - 판정 경로
* [MD-002 등급 라벨 내보내기 · 사본 기록](<MD-002-label-writeback.md>) - 속성 이름 · 서명
* [MD-038 판정 근거 가림](<MD-038-evidence-redact.md>) - 근거 가림
* [MD-039 파일에 이미 붙은 라벨 읽기](<MD-039-existing-label-read.md>) - 저장 뒤 작성자 등급 대조
* [MD-044 비밀번호 · 암호키 탐지](<MD-044-secret-detector.md>) - 본문 속 비밀값
* [MD-037 최소 웹 화면 (판정 · 검토)](<MD-037-minimal-web-ui.md>) - 정적 화면 내보내기 틀
* [MD-048 접속 키 없애기](<MD-048-addin-keyless-auth.md>) · [MD-049 망분리용 설치 프로그램](<MD-049-addin-offline-installer.md>) - 정식 배포를 위한 다음 단계
