---
type: Spec
title: "MD-049 망분리용 워드 등급 확인 설치 프로그램"
description: 인터넷과 Microsoft 365 가 없는 기관의 Word 에 등급 확인을 넣는 윈도우 설치 프로그램(COM 추가 기능 · MSI). 화면은 서버의 MD-046 작업창을 그대로 씀.
resource: ../MD-049-addin-offline-installer/spec.md
sources:
- id: s1
  resource: ../MD-049-addin-offline-installer/spec.md
  title: MD-049-addin-offline-installer spec.md
tags:
- 망분리
- 오프라인
- 설치 프로그램
- MSI
- COM 추가 기능
- WebView2
- 워드 애드인
- 조용한 설치
- 그룹 정책
- PC 관리 도구
- air-gapped
- offline installer
- office_bridge
- MoaiWordAddin
---

# 언제 읽나

* 인터넷이 막힌 기관에 Word 등급 확인을 배포할 때
* 웹 애드인을 공유 폴더나 SharePoint 로 정식 배포할 수 없는 까닭을 볼 때
* 설치 · 새 판 · 제거를 관리자가 한꺼번에 하는 방법을 볼 때

# 주요 이름

| 이름 | 종류 | 있을 곳 |
|---|---|---|
| `office_bridge.js` | `office.js` 대신 쓰는 연결 파일 | `moai_decide/addin/word/` |
| `MoaiWordAddin` | Word 추가 기능 (C#) | `moai_decide/addin/word-native/` |
| `/addin/word/native.html` | 화면 | `moai_decide/src/server/addin_api.py` |
| `ADDIN.NATIVE_ENABLED` | 설정 | `moai_decide/config/settings.yaml` |
| `SERVERURL` · `ENROLLCODE` | 설치 명령 값 | MSI |

# 핵심 결정

* Microsoft 365 가 없으면 웹 애드인을 리본 단추까지 갖춰 정식 배포할 방법이 없다(2026-12-30 문서 확인). 그래서 윈도우 프로그램으로 만든다.
* 화면과 판정은 새로 만들지 않는다. 창 안의 WebView2 가 서버의 작업창을 띄운다.
* 화면이 Word 에 시킬 수 있는 일은 본문 읽기와 `Moai` 속성 읽기 · 쓰기뿐이다.
* VSTO 가 아니라 COM 추가 기능이다. 실행기와 manifest 서명이 필요 없고, MSI 하나가 32 · 64비트 Word 를 모두 등록한다.
* Word 를 켤 때는 접속하지 않는다. 어떤 오류도 Word 를 멈추게 하지 않는다.
* 설치 프로그램은 인증서를 넣지 않는다. 기관이 먼저 배포한다.
* 가짜 Word 로만 확인했다. 납품 전에 진짜 Word 확인, 서명, 고객의 Word 사용 비율 확인이 필요하다. 한글(HWP)은 범위 밖이다.

# 문서

* [spec](<../MD-049-addin-offline-installer/spec.md>) - 시나리오 · 요구사항 · 정해야 할 것
* [plan](<../MD-049-addin-offline-installer/plan.md>) - 결정과 근거 · 설계
* [tasks](<../MD-049-addin-offline-installer/tasks.md>) - 작업 순서
* [사용설명서](<../MD-049-addin-offline-installer/망분리설치프로그램_사용설명서_20261230.md>) · [평가보고서](<../MD-049-addin-offline-installer/망분리설치프로그램_평가보고서_20261230.md>)

# 관련 스펙

* [MD-046 워드 작성 시점 등급 권고 애드인](<MD-046-office-grade-addin.md>) - 화면 · 서버 경로
* [MD-048 접속 키 없애기](<MD-048-addin-keyless-auth.md>) - 출입증
* [MD-002 등급 라벨 내보내기 · 사본 기록](<MD-002-label-writeback.md>) - 문서 속성 · 서명
