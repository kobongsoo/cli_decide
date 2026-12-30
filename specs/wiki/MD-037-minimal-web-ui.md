---
type: Spec
title: "MD-037 최소 웹 화면 (판정 · 검토)"
description: 브라우저에서 파일이나 주소(URL)를 넣어 등급을 보고, 애매한 문서를 확정하는 /ui 화면. 판정 · 검토 두 탭.
resource: ../MD-037-minimal-web-ui/spec.md
sources:
- id: s1
  resource: ../MD-037-minimal-web-ui/spec.md
  title: MD-037-minimal-web-ui spec.md
tags:
- 웹 화면
- web ui
- 화면
- 브라우저
- 파일 올리기
- 주소 입력
- URL
- 유튜브
- 검토 탭
- 승인
- 드래그
- 폐쇄망
---

# 언제 읽나

* 담당자가 명령어 없이 판정 · 검토하게 하고 싶을 때
* `/ui` 가 404 · 403 으로 안 열릴 때
* 주소로 넣은 파일을 받고 막는 규칙을 볼 때
* 화면에 기능을 더하려 할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `GET /ui` | 화면 (HTML · CSS · JS, 프레임워크 없음) | `moai_decide/src/web/index.html` · `moai_decide/src/web/app.js` |
| `POST /ui/classify` · `GET /ui/classify/{job_id}` | API. 접수 · 상태 묻기 | `moai_decide/src/server/web_ui.py` |
| `WebUiService` · `check_access` | 접수 · 임시 파일 · 접근 검사 | 같은 파일 |
| `fetch_url` · `normalize_youtube_url` | 안전한 내려받기 · 유튜브 주소 정리 | `moai_decide/src/server/url_fetch.py` |
| `decide_kind` | 파일 종류 정하기 | `moai_decide/src/server/file_kind.py` |
| `WEB_UI` | 설정 절 (`URL_INPUT` · `MAX_FILE_MB` 등) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본 꺼짐이고 꺼지면 `/ui` 는 404. `SECURITY.API_KEY` 가 비어 있으면 서버와 같은 컴퓨터에서만 열린다.
* 판정은 `/classify` 와 같은 함수, 검토 · 승인은 기존 `/results` API 를 쓴다. 비동기 기능(`ASYNC`)에는 기대지 않는다.
* 받은 파일은 판정이 끝나면 지운다. 그래서 검토 화면에서 원문을 볼 수 없다.
* 주소에서 받은 것이 웹 페이지면 판정하지 않는다(로그인 화면을 공개로 답하지 않게).
* 사내 주소는 막는다. 다른 주소로 넘어갈 때마다 다시 검사하고 검사한 IP 로만 접속한다.
* 브라우저가 인터넷에서 받는 것이 없다(폐쇄망). 등급은 색만이 아니라 글자로도 보인다.
* 로그인이 없어 적은 이름을 믿는다. 운영 승인에 쓰려면 로그인이 먼저다.

# 문서

* [spec](<../MD-037-minimal-web-ui/spec.md>) - 화면 · 요구사항 · 한계 · 구현 기록 (plan · tasks 는 없음)
* [mockup.html](<../MD-037-minimal-web-ui/mockup.html>) - 눌러 보는 시안 (지어낸 자료)
* [사용설명서](<../MD-037-minimal-web-ui/웹화면_사용설명서_20261224.md>) - 켜는 법 · 쓰는 법 · 측정 결과

# 관련 스펙

* [MD-003 트리아지와 검토](<MD-003-triage-review.md>) - 검토 탭이 쓰는 API 와 승인 규칙
* [MD-017 음성 판정](<MD-017-audio-classify.md>) - 화면이 받는 음성 판정
* [MD-028 영업비밀 정책 팩](<MD-028-trade-secret-pack.md>) - 이 정책을 쓰면 화면도 문서만 받음
