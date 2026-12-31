# Implementation Plan: 망분리용 워드 등급 확인 설치 프로그램

- **Feature ID**: MD-049 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-30 · **상태**: 구현함 · **기준 커밋**: cli_decide `c8dfd33` · **백로그 ID**: 없음

## Summary
Word 용 **COM 추가 기능**(C#, VSTO 아님)을 만들고 MSI 로 배포한다. 작업창은 새로 만들지 않는다. 창 안에 WebView2 를 두고 **서버가 내보내는 MD-046 작업창을 그대로** 띄운다. Microsoft 의 `office.js` 자리에는 우리가 만든 작은 연결 파일 `office_bridge.js` 를 넣어, 작업창이 쓰는 Word 기능 몇 개만 C# 쪽으로 넘긴다. 서버의 판정 · 확정 · 서명 코드는 고치지 않는다.

```
Word ─ 추가 기능(C#) ─ WebView2 ─ https://서버/addin/word/native.html
          ▲                          └ taskpane.js · grade_view.js (MD-046 그대로)
          └──── 메시지 3가지 ──────── office_bridge.js (office.js 대신)
                본문 읽기 · Moai 속성 읽기 · Moai 속성 쓰기
```

## Technical Context
- **클라이언트**: C# · .NET Framework 4.8 · WebView2 SDK 의 DLL. 설치 파일은 파이썬 3.12 의 msilib. 빌드는 윈도우에서 `build.ps1` 하나(내려받는 패키지 없음).
- **서버**: Python 3.12 · FastAPI (기존). 새 패키지 없음.
- **대상**: 윈도우 10 · 11, 데스크톱 Word 2016 이상 32 · 64비트. **실제 지원 판은 T004 표로 확정한다.**
- **테스트**: C# 단위 시험(문서 속성 · 메시지 검사), 연결 파일은 가짜 Word(`tests/addin/fake_office.js`)와 결과를 견주는 시험, 실기 점검표.
- **성능**: Word 켜는 시간 +0.3초 이하.

## Constitution Check
| 원칙 | 확인 |
|---|---|
| 설정 주도 | 서버는 `ADDIN.NATIVE_ENABLED` 하나. PC 쪽은 등록 정보(정책 → 설치 값) ✅ |
| security.py 로 검사 | 서버 입력 검사는 MD-046 그대로 탐 ✅ |
| logits 확률 유지 | 서버 응답 그대로 표시 ✅ |
| 원문 비보관 | PC 에 본문을 쓰지 않음. WebView2 자료 폴더에 남는지 T017 에서 확인 ✅ |
| 꺼져 있으면 불변 | `NATIVE_ENABLED: false` 면 `native.html` 404 ✅ |
| 주석 `[bong][날짜]` | C# 도 같은 규칙(파일 머리 · 함수 위 한글 설명) ✅ |

## Project Structure
```
moai_decide/
├── addin/word/office_bridge.js            # 새 파일 : 작업창이 쓰는 Office · Word 기능만 흉내 내 C# 로 넘김
├── addin/word-native/                     # 새 폴더 : 윈도우 프로그램 (서버 실행에는 필요 없음)
│   ├── MoaiWordAddin/ThisAddIn.cs         # 시작 (아무 접속도 하지 않음)
│   ├── MoaiWordAddin/GradeRibbon.xml·cs   # [홈] 탭 [등급 확인]
│   ├── MoaiWordAddin/GradePane.cs         # WebView2 를 담은 작업창. 처음 누를 때 만듦
│   ├── MoaiWordAddin/WordBridge.cs        # 메시지 검사 → 본문 · 속성
│   ├── MoaiWordAddin/ClientSettings.cs    # 서버 주소 · 출입증 (DPAPI)
│   ├── MoaiWordAddin.Tests/
│   ├── FakeWord/                          # 설치된 추가 기능을 Word 처럼 불러 보는 시험 프로그램
│   ├── build.ps1                          # 빌드 → 시험 → MSI
│   └── installer/build_msi.py             # MSI (32 · 64비트 Word 함께)
├── src/server/addin_api.py                # 고침 : /addin/word/native.html (office.js 대신 연결 파일, CSP 에 외부 주소 없음)
├── config/settings.yaml                   # 고침 : ADDIN.NATIVE_ENABLED (기본 false)
└── tests/test_addin.py · tests/addin/     # 고침 : native 화면 · 연결 파일 시험
```

## Phase 0 Research

| # | 결정 | 근거 (2026-12-30 문서 확인) | 버린 안 |
|---|---|---|---|
| R1 | 망분리용은 웹 애드인이 아니라 윈도우 프로그램 | 공유 폴더는 정식 배포 미지원, SharePoint 목록은 리본 단추 미지원, 관리 센터는 클라우드 필요 | 공유 폴더를 그룹 정책으로 뿌리기: 되더라도 Microsoft 지원을 못 받음 |
| R2 | **(구현 때 바꿈)** COM 추가 기능(`IDTExtensibility2` · `IRibbonExtensibility` · `ICustomTaskPaneConsumer`) + MSI | VSTO 실행기, manifest 서명과 신뢰 확인이 필요 없어 직원에게 묻는 창이 생길 일이 준다. 등록 자리는 같은 `…\Word\Addins\<ID>`. Office 개발 도구 없이 빌드된다 | VSTO: 실행기 · 게시자 서명 · 신뢰 설정이 더 필요하고, 앞으로의 지원 기간을 확인하지 못함. ClickOnce: 사용자별 설치만 됨 |
| R3 | **(구현 때 바꿈)** MSI 하나가 32 · 64비트 Word 를 모두 등록 | 64비트 MSI 는 레지스트리 두 자리를 모두 쓸 수 있고 DLL 은 AnyCPU 다. 32비트 · 64비트 가짜 Word 로 확인함 | VSTO 문서의 권고대로 둘로 나누기: 관리자가 PC 마다 비트를 가려야 함 |
| R4 | 화면은 서버 것을 WebView2 로 재사용 | MD-046 의 화면 · 문구 · 순수 계산과 시험을 그대로 쓴다. 화면을 고칠 때 PC 에 다시 깔지 않아도 된다 | C# 로 화면 새로 만들기: 두 벌을 똑같이 유지해야 함. WebView2 가 없는 PC 가 많으면 다시 검토 |
| R5 | `office_bridge.js` 는 작업창이 실제로 쓰는 것만 구현 | 쓰는 것: `Office.onReady` · `requirements.isSetSupported` · `document.url` · `Word.run` · `body.text` · `customProperties` 읽기 · 더하기 · 지우기. 시험용 `tests/addin/fake_office.js` 가 이미 같은 범위를 흉내 냄 | office.js 사본: 우리 창 안에서는 동작하지 않음 |
| R6 | C# 로 넘기는 통로는 글 메시지(`postMessage`) 세 종류 | 객체를 통째로 내주면 화면이 Word 의 모든 기능을 쓸 수 있음 | `AddHostObjectToScript` |
| R7 | 켤 때는 단추만 등록. 창은 처음 누를 때 만듦 | 느린 추가 기능은 Word 가 끌 수 있고, 켜는 시간이 가장 눈에 띈다 | 켤 때 서버 확인 |
| R8 | WebView2 는 MSI 에 넣지 않는다. 없으면 작업창이 알리고, 관리자가 오프라인 설치본을 따로 깖 | 지원되는 Office 는 함께 설치한다고 하나, 오래된 판은 없을 수 있음. 오프라인용 전체 설치본과 조용한 설치 명령이 문서에 있음 | 고정판을 통째로 넣기: 250MB 넘고 보안 고침을 우리가 책임져야 함 |
| R9 | 인증서는 설치하지 않음 | 루트 인증서를 몰래 넣는 설치 프로그램은 보안성검토에서 막히고 위험함 | `설치.bat` 처럼 넣기 |
| R10 | MSI 와 DLL 을 정식 인증서로 서명 (아직 안 함) | 서명이 없으면 보안 프로그램이 막거나 기관 정책에 걸릴 수 있음 | 임시 인증서 |

**아직 모르는 것**: 진짜 Word 에서 리본 · 작업창 · 문서 속성이 가짜 Word 와 똑같이 움직이는지.

출처: [배포 방법](https://learn.microsoft.com/en-us/office/dev/add-ins/publish/publish) · [공유 폴더](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/create-a-network-shared-folder-catalog-for-task-pane-and-content-add-ins) · [SharePoint 목록](https://learn.microsoft.com/en-us/office/dev/add-ins/publish/publish-task-pane-and-content-add-ins-to-an-add-in-catalog) · [중앙 배포 조건](https://learn.microsoft.com/en-us/microsoft-365/admin/manage/centralized-deployment-of-add-ins) · [office.js 참조](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/referencing-the-javascript-api-for-office-library-from-its-cdn) · [VSTO MSI 배포](https://learn.microsoft.com/en-us/visualstudio/vsto/deploying-a-vsto-solution-by-using-windows-installer) · [등록 정보](https://learn.microsoft.com/en-us/visualstudio/vsto/registry-entries-for-vsto-add-ins) · [신뢰](https://learn.microsoft.com/en-us/visualstudio/vsto/granting-trust-to-office-solutions) · [WebView2 배포](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)

## Phase 1 Design

### 설치 명령
```bat
msiexec /i MoaiWordAddin.msi /qn SERVERURL=https://서버이름:9100 ENROLLCODE=등록코드
```
`ENROLLCODE` 는 숨김 속성이라 보통 로그에는 가려진다. **자세한 로그(`/l*v`)에는 한 줄 남는 것을 확인했으므로** 그 옵션을 쓰면 로그를 지운다.

### PC 의 설정 (위가 먼저)
| 자리 | 값 |
|---|---|
| `HKLM\Software\Policies\MoAI\WordAddin` | `ServerUrl` (그룹 정책) |
| `HKLM\Software\MoAI\WordAddin` | `ServerUrl` · `EnrollCode` (설치할 때) |
| `%LOCALAPPDATA%\MoAI\WordAddin` | 출입증(DPAPI, 사용자별) · WebView2 자료 폴더 |

`ServerUrl` 이 `https://` 가 아니면 쓰지 않는다. `EnrollCode` 는 PC 의 모든 사용자가 읽을 수 있으므로 기한 · 대수 제한(MD-048)에 기댄다.

### 화면 → 프로그램 메시지
| 메시지 | 하는 일 | 거부하는 경우 |
|---|---|---|
| `readBody` | 지금 문서의 본문 글 | 보낸 화면의 출처가 `ServerUrl` 과 다름 |
| `readProperties` | `Moai` 로 시작하는 문서 속성 | 위와 같음 |
| `writeProperties` | `Moai` 속성을 지우고 새로 씀. 다시 읽어 같은지 확인 | 이름이 `Moai` 로 시작하지 않음, 값이 255자 넘음, 50개 넘음 |

창에서는 다른 주소로 옮겨 가기, 새 창, 내려받기, 개발자 도구를 막는다. 출입증은 화면 저장소에 두지 않고, 프로그램이 우리 서버로 가는 요청에만 `X-Moai-Device` 머리글을 붙인다.

### 등록과 로그인
1. 출입증이 있으면 쓴다. 2. 없고 `EnrollCode` 가 있으면 `POST /addin/enroll` 에 컴퓨터 이름과 함께 보낸다. 3. 둘 다 없으면 화면이 지금처럼 키를 묻는다.
MD-048 의 윈도우 로그인이 WebView2 에서 안 되면, C# 의 `HttpClient`(윈도우 계정 사용)로 처리하는 것을 대안으로 본다.

### quickstart (검증 절차)
1. 서버에서 `ADDIN.ENABLED` · `NATIVE_ENABLED` 를 켠다.
2. 윈도우 PC 의 인터넷을 막고(서버만 허용) 위 설치 명령을 실행한다.
3. Word 를 켜고 [홈 → 등급 확인] → 공개 글 O, 입찰 평가 글 S
4. S 를 O 로 낮춰 사유와 함께 확정 → 저장 → 닫기 → 다시 열기 → 확정 등급, 경고 없음
5. 방화벽 기록에서 서버 말고 나간 접속이 없는지 확인
6. 새 판 덮어 깔기 → 제거 → 남은 것 확인

## Complexity Tracking
| 더한 것 | 필요한 까닭 | 더 간단한 안을 버린 까닭 |
|---|---|---|
| 저장소에 C# 프로젝트 | Word 에 정식으로 깔 수 있는 방법이 이것뿐 | 웹 애드인: 망분리에서 정식 배포 불가 (R1) |
| `office_bridge.js` | 화면 한 벌로 두 방식을 쓰기 위해 | 화면 두 벌 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 고객이 Word 를 거의 안 씀 | 시작 전에 확인(spec 질문 1). T001 ~ T004 까지만 먼저 |
| COM 추가 기능을 쓸 수 없는 Word 가 나옴 | Word 와 닿는 부분을 `ThisAddIn.cs` · `WordDocumentAccess.cs` 에만 둠 |
| 오래된 PC 에 WebView2 가 없거나 못 깖 | T004 표로 비율 확인. 많으면 R4 를 다시 정함 |
| 보안 프로그램이 추가 기능을 막음 | 정식 서명, 시범 PC 에서 먼저 확인, 허용 목록에 넣을 파일 지문 제공 |
| 화면이 바뀌어 옛 프로그램과 어긋남 | 연결 파일과 프로그램이 판 번호를 주고받고, 맞지 않으면 안내 |
