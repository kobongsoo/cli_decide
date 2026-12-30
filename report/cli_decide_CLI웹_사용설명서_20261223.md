# cli_decide CLI · 웹 사용설명서 (2026-12-23)

## 1. 무엇인가

cli_decide(moai_decide)는 문서 · 이미지 · 동영상 · 음성 · CAD 파일을 보안등급 **C(기밀) · S(민감) · O(공개)** 로 나누는 프로그램이다. 쓰는 길은 두 가지다.

| 길 | 무엇에 쓰나 | 들어가는 곳 |
|---|---|---|
| **웹** | 파일 등급 판정, 결과 · 통계 보기 | API 시험 화면 `http://127.0.0.1:9100/docs` |
| **웹** | CAD 도면을 눈으로 보며 판정 | CAD 뷰어 `http://127.0.0.1:9200` |
| **CLI** | 등급 판정 (`curl` 로 서버에 요청) | 터미널 |
| **CLI** | 기준 문서 정리 · 비교 · 점검 | `moai_decide/tools/*.py` |

- 등급 판정만 하는 전용 명령(예: `moai classify 파일`)은 **없다**. 터미널에서는 `curl` 로 9100 서버에 요청한다(4장).
- 로그인하는 관리자 화면도 없다. 웹은 위의 두 화면뿐이다.

## 2. 준비

모든 명령은 이 폴더에서 실행한다.

```bash
cd /Volumes/데이터/project/cli_decide/moai_decide
```

| 필요한 것 | 포트 | 쓰는 곳 |
|---|---|---|
| 분류 서버 | 9100 | 웹 · curl · CAD 뷰어의 판정 버튼 |
| 문서 판정 모델 | 8082 | 문서 · 짧은 글 |
| 그림 판정 모델 | 8085 | 이미지 · 동영상 · CAD, 기준 문서 초안 |

세 서버를 한꺼번에 켜려면 Finder 에서 `moai_decide/start-moai-decide.command` 를 더블클릭한다. 꺼진 것만 켜고, 준비되면 브라우저로 API 시험 화면을 연다.

켜졌는지 확인:

```bash
curl -s localhost:9100/health
```
```
{"status":"ok","version":"0.2.0","timestamp":"2026-12-23T06:39:18.784511+00:00"}
```

모델까지 붙었는지 확인:

```bash
curl -s localhost:9100/models
```
```
{"role": "llm", "name": "Qwen3.5-4B + C/S/O LoRA", "loaded": true, "check": "ok",
 "check_message": "점검 통과 (C 1.000, S 1.000, O 1.000)", …}
```
`loaded` 가 `true`, `check` 가 `ok` 이면 된다.

> 파일은 **허용 폴더(`/Volumes/데이터`) 안**에 있어야 한다. `config/settings.yaml` 의 `SECURITY.ALLOWED_LOCAL_DIRS` 로 정한다.

## 3. 웹

### 3.1 API 시험 화면에서 문서 판정하기

1. 브라우저로 `http://127.0.0.1:9100/docs` 를 연다.
2. 맨 위 **POST /classify** 를 눌러 펼치고 오른쪽 **Try it out** 을 누른다.

![분류 요청을 펼친 화면](images/cli_decide_CLI웹_사용설명서_20261223/01_분류요청_펼친화면.jpg)

3. 검은 칸(Request body)의 예시를 **모두 지우고** 아래를 넣는다. 예시에 든 `system_id` · `repository` 등의 값은 임의 글자이므로 남겨 두지 않는다.

```json
{
  "source_type": "document",
  "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_secret.txt"
}
```

4. 파란 **Execute** 를 누른다.

![본문을 넣고 실행](images/cli_decide_CLI웹_사용설명서_20261223/02_본문넣고_실행.jpg)

5. 아래 **Response body** 에 결과가 나온다. `code` 가 등급이다. 이 문서는 `C` 다.

![판정 결과](images/cli_decide_CLI웹_사용설명서_20261223/03_결과.jpg)

`source_type` 은 파일 종류에 맞춘다.

| 값 | 파일 |
|---|---|
| `document` | 문서 (txt · pdf · hwp · docx 등) |
| `image` | 사진 · 그림 |
| `video` · `audio` | 동영상 · 음성 |
| `cad` | 도면 · 3D 모델 |

같은 화면에서 자주 쓰는 다른 요청:

| 요청 | 하는 일 |
|---|---|
| `GET /results` | 지금까지 판정한 목록 |
| `GET /statistics` | 등급별 · 종류별 건수 |
| `POST /classify/text` | 파일 없이 짧은 글만 판정 |
| `POST /classify/batch` | 여러 파일을 한 번에 판정 |

> 이 화면은 그리는 데 필요한 파일을 인터넷(`cdn.jsdelivr.net`)에서 받는다. 인터넷이 막힌 곳에서는 화면이 비어 보일 수 있다. 그때는 4장의 `curl` 을 쓴다.

### 3.2 CAD 뷰어

도면을 그림으로 보면서 등급을 확인하는 화면이다. 먼저 켠다.

```bash
/usr/bin/python3 tools/cad_viewer.py
```
```
*CAD 미리보기 뷰어: http://127.0.0.1:9200
*root: /Volumes/데이터/dataset/캐드
*판정 버튼 → http://127.0.0.1:9100/classify
```

1. 브라우저로 `http://127.0.0.1:9200` 을 연다.
2. 왼쪽에서 폴더(예: `c_군사`)와 도면(예: `C01_유도탄발사포대_배치도.dxf`)을 고른다.
3. **판정 (분류 서버)** 를 누른다. 그림 위 상자에 등급과 근거가 나온다.

![CAD 뷰어 판정 화면](images/cli_decide_CLI웹_사용설명서_20261223/04_CAD뷰어_판정.jpg)

- 빨간 글씨 `C (critical)` 이 등급, 그 옆이 등급별 확률이다.
- 오른쪽 "VLM 에 함께 가는 글" 은 판정 모델이 그림과 함께 읽은 글이다.
- ↑ ↓ 키로 다음 도면으로 넘어간다. 끄려면 켠 터미널에서 `Ctrl+C`.

| 옵션 | 기본값 | 뜻 |
|---|---|---|
| `--root` | `/Volumes/데이터/dataset/캐드` | 보여 줄 폴더. 이 밖의 파일은 못 연다 |
| `--port` | `9200` | 포트 |
| `--classify-url` | `http://127.0.0.1:9100` | 판정을 보낼 서버 |

폴더 밖의 파일을 열려고 하면 막는다.

```bash
curl -s 'http://127.0.0.1:9200/api/preview?path=../../etc/hosts'
```
```
{"error": "root 밖의 파일은 볼 수 없습니다"}      ← HTTP 403
```

자세한 설명: [CAD뷰어 사용설명서](../doc/CAD뷰어_사용설명서_20261215.md)

## 4. CLI — 등급 판정 (curl)

### 4.1 파일 하나

```bash
curl -s -X POST localhost:9100/classify -H 'Content-Type: application/json' \
  -d '{"source_type":"document","path":"/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_secret.txt"}' \
  | .venv/bin/python -m json.tool --no-ensure-ascii
```
```
"status": "success",
"result": {
    "label": "critical",
    "code": "C",
    "confidence": 0.9999,
    "probs": {"critical": 0.9999, "secure": 0.0, "open": 0.0001},
    "rationale": {
        "primary_reason": "critical 등급 — 제9조 1~4호 범위 (세부 호수 추정: 2호 100% — 참고용, 등급 판정과 별개)",
        …
    "review_status": "auto_confirmed",
    "final_grade": "C",
```

| 칸 | 뜻 |
|---|---|
| `code` | 판정 등급 C · S · O |
| `confidence` | 확신 정도 (0~1) |
| `rationale.primary_reason` | 근거 (정보공개법 제9조 몇 호 범위인지) |
| `review_status` | `auto_confirmed` 자동 확정 · `needs_review` 사람이 확인할 것 |
| `final_grade` | 업무 기준 · 사람 검토까지 반영한 최종 등급 |

같은 방법으로 해 본 다른 파일:

| 파일 (`tests/samples/`) | `source_type` | 결과 |
|---|---|---|
| `test_open.txt` | `document` | O (0.9999) |
| `test_photo_c_tank.bmp` | `image` | C (0.9973) |

### 4.2 여러 파일 한 번에

```bash
curl -s -X POST localhost:9100/classify/batch -H 'Content-Type: application/json' -d '{
  "parallel": 1,
  "requests": [
    {"source_type":"document","path":"/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/docs/doc_o_notice.txt"},
    {"source_type":"document","path":"/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/docs/doc_s_personal.txt"}
  ]}'
```
응답에서 필요한 칸만 옮기면:
```
total 2 · success 2 · failed 0 · elapsed_ms 2296
0번 doc_o_notice.txt   → O (0.9999)
1번 doc_s_personal.txt → C (0.5687)
```

> **확신이 낮은 결과는 그대로 믿지 않는다.** 1번은 민원인 이름 · 연락처 · 주소 명단이라 S 가 맞는 시험 문서인데, C 가 나왔다(C 0.57 · S 0.30 · O 0.13). `review_status` 도 `auto_confirmed` 여서 검토 대상으로 걸리지 않았다. `confidence` 를 함께 보고, 낮으면 사람이 확인한다.

### 4.3 짧은 글

```bash
curl -s -X POST localhost:9100/classify/text -H 'Content-Type: application/json' \
  -d '{"text":"홍길동 주민등록번호 900101-1234567, 급여 이체 계좌 변경 요청드립니다."}'
```
```
"code": "S", "confidence": 0.9998, "policy_item": "5~8",
"keywords": ["주민등록번호", "계좌"], "text_length": 46
```
(위 번호는 지어낸 값이다.)

### 4.4 결과 목록 · 통계

```bash
curl -s 'localhost:9100/results?limit=2'
curl -s localhost:9100/statistics
```
```
"total": 321, "success": 305, "failed": 16,
"by_label": {"critical": 55, "open": 112, "secure": 138},
"by_source_type": {"audio": 85, "cad": 64, "document": 117, "image": 31, "video": 24}
```
`failed` 는 없는 파일 · 막힌 폴더처럼 판정하지 못한 요청 수다.

### 4.5 실패하는 경우

| 넣은 것 | 나온 오류 | 고치는 법 |
|---|---|---|
| 없는 파일 | `PATH_NOT_FOUND` 파일을 찾을 수 없음 | 경로를 확인한다 |
| `/etc/hosts` | `PATH_NOT_ALLOWED` 허용되지 않은 폴더의 파일입니다 … (허용 폴더: /Volumes/데이터) | 파일을 허용 폴더 안으로 옮긴다 |

이때 `status` 는 `error`, `result` 는 `null` 이다.

## 5. CLI — 기준 문서 도구

기준 문서 원문이 담긴 결과는 저장소에 올라가지 않는 `data/criteria_draft/` 에 쓴다. 어느 도구도 운영 중인 기준을 스스로 바꾸지 않는다.

### 5.1 `criteria_draft.py` — 기관 규정에서 세부기준 초안 만들기

규정 문서를 읽어 초안과 검토표를 만든다. `--dry-run` 은 파일을 쓰지 않고 요약만 보인다.

```bash
.venv/bin/python tools/criteria_draft.py --agency gangdong --source /Volumes/데이터/dataset/세부기준/강동구_비공개세부기준_202404.txt --dry-run
```
```
*읽은 블록 368 · 표 0 (세부기준이 아니라 건너뜀 0) · 형식 lines · OCR 블록 0
*후보 136행 · 규칙 0 · 합친 칸 0 · 제목 136 · 깨진 쪽 0 · 숫자 없음 0
*[주의] 세부기준 표가 아닌 문서입니다. 비공개 기준이 아닌 줄이 섞일 수 있으니 검토표를 모두 확인하세요
*호 배정 136 (미배정 0) · 세부항목 54개 (호당 최대 9)
*미리보기만 함 (파일을 쓰지 않음) · 119초
```

실제로 만들 때는 `--dry-run` 을 빼고, 검토표(csv)를 고친 뒤 `--approve gangdong` 으로 승인한다. 기관 키는 영소문자 · 숫자 · `_` 만 된다.

```bash
.venv/bin/python tools/criteria_draft.py --approve 없는초안
```
```
[error]criteria_draft=>기관 키 '없는초안' 는 영소문자 · 숫자 · _ 40자 이하여야 합니다
```
자세한 설명: [규정초안생성 사용설명서](../specs/MD-030-criteria-draft/규정초안생성_사용설명서_20261223.md)

### 5.2 `retention_draft.py` — 기록관리기준표에서 보존기간 규칙 초안 만들기

예시 표(엑셀, 이 표를 만들어 돌렸다):

| 단위과제코드 | 부서 | 단위과제명 | 보존기간 | 처리 |
|---|---|---|---|---|
| 00120001 | 총무과 | 사무분장 | 5년 | 폐기 |
| 00120002 | 총무과 | 인사발령 | 준영구 | 이관 |
| 00120004 | 홍보과 | 보도자료 | 2년 | 폐기 |

```bash
.venv/bin/python tools/retention_draft.py --agency demo --name "시험기관" --source data/criteria_draft/예시_기준표.xlsx --edition 2025 --dry-run
```
```
*표 1 (기준표가 아니라 건너뜀 0) · 읽은 열 code, dept, disposition, period, task
*단위과제 3줄 · 보존기간 읽음 2 · 못 읽음 1 · 건너뛴 줄 0 · 표로 안 읽힌 줄 0
*상태: bad_period 1 · ok 2
*미리보기만 함 (파일을 쓰지 않음)
```
`bad_period 1` 은 보도자료의 "2년" 이다. 법령에서 쓰는 보존기간(1 · 3 · 5 · 10 · 30년 · 준영구 · 영구)이 아니라서 사람이 고쳐야 한다.
승인(`--approve`)과 새 판 비교(`--diff` · `--with`)는 [보존기간초안생성 사용설명서](../specs/MD-032-retention-draft/보존기간초안생성_사용설명서_20261223.md)에 예시가 있다.

### 5.3 `policy_diff.py` — 정부 지침과 지금 기준 비교

```bash
.venv/bin/python tools/policy_diff.py --source /Volumes/데이터/dataset/세부기준/정보공개법_20231117.txt --no-model
```
```
*지침 단위 204개 · 짝지은 호 8개
*예외가 정책에 없음 1 · 글자가 다름 18 · 정책에만 있음 1 · 정책과 잇지 못함 4
*확인할 줄 24 / 24
*비교표: …/data/criteria_draft/policy_diff_20261223-2.md
*걸린 시간 0.0초
```
- `확인할 줄 24` 만큼 비교표를 읽으면 된다. `--no-model` 을 빼면 표현만 다른 줄을 모델이 골라 접어 준다(8085 필요).
- 같은 날 다시 돌리면 `-2` 가 붙고 덮어쓰지 않는다.
- 허용 폴더 밖의 문서를 주면 `[error]policy_diff=>허용되지 않은 폴더의 파일입니다: /etc/hosts` 로 멈춘다.

자세한 설명: [지침정책비교 사용설명서](../specs/MD-033-guideline-policy-diff/지침정책비교_사용설명서_20261223.md)

## 6. CLI — 점검 도구

### 6.1 `dwg_preview_probe.py` — DWG 안에 미리보기 그림이 있는지

```bash
.venv/bin/python tools/dwg_preview_probe.py /Volumes/데이터/dataset/캐드/2d_dwg
```
```
*2000_TS1.dwg AC1015 BMP 180x90 후보 1 (저해상도)
*2010_Leader.dwg AC1024 BMP 704x448 후보 1
…
*미리보기 있음 10/10 · 저해상도(짧은 변 < 300px) 7
```
`(저해상도)` 가 붙은 도면은 내장 그림만으로는 글자를 읽기 어렵다.

### 6.2 `fewshot_check.py` — 이미지 유형 예시 묶음 점검

```bash
.venv/bin/python tools/fewshot_check.py --dir tests/samples/image_examples --model thumb8
```
```
  - 유형 '시험유형' (기본 등급 S) 양성 5 · 음성 3
      … 분리도 0.9081 · 문턱 제안 0.5259
  [warn] TOO_FEW_POSITIVE 시험유형  양성 5장 — 권장 20장 이상
```
`thumb8` 은 시험용 간이 모델이다. 실제 문턱은 실제 모델로 다시 정한다.

### 6.3 개발 · 평가용 도구

아래는 개발할 때 쓰는 측정 도구다. 평소에는 쓸 일이 없고, 이 설명서에서는 `--help` 만 확인했다.

| 도구 | 하는 일 |
|---|---|
| `triage_calibrate.py` | 사람 검토 문턱 보정 |
| `agency_criteria_eval.py` | 기관 세부기준 맞춤 평가 |
| `eval_doc_type.py` | 문서유형 판별 평가 |
| `taxonomy_eval.py` | 분류체계 분류 평가 |
| `backend_parity.py` | 두 모델 서버의 판정이 같은지 |

옵션은 `.venv/bin/python tools/<이름>.py --help` 로 본다.

## 7. AI 에이전트에서 부르기 (MCP)

AI 에이전트가 글을 밖으로 보내기 전에 등급을 묻게 할 수 있다. 에이전트의 MCP 설정에 넣는다.

- 실행 파일: `/Volumes/데이터/project/cli_decide/moai_decide/.venv/bin/python`
- 인자: `-m src.server.mcp_server` (실행 폴더는 `moai_decide`)

붙이면 `classify_text` · `get_grade` 두 도구가 보인다. `classify_text` 에 "다음 주 구내식당 식단을 공지합니다." 를 넣은 결과:
```
{"code":"O","confidence":0.9987, … "guard":{"mode":"observe","would_block":false,"decision":"allow","status":"ok"}}
```
지금은 `observe`(기록만) 방식이라 막지는 않는다. 자세한 설명: [에이전트등급가드 사용설명서](../specs/MD-029-agent-grade-guard/에이전트등급가드_사용설명서_20261223.md)

## 8. 결과물이 남는 곳

| 하는 일 | 남는 곳 |
|---|---|
| 웹 · curl · CAD 뷰어 판정 | `data/moai_decide_results.db` (경로 · 등급 · 근거) |
| 기준 문서 도구의 검토표 · 비교표 | `data/criteria_draft/` |
| 세부기준 초안 | `config/agency_criteria/<기관>.draft.yaml` |
| 서버 기록 | `/tmp/moai_decide_server.log` |

시험으로 판정한 것도 결과 DB와 통계에 들어간다.

## 9. 문제 해결

| 나온 말 · 현상 | 할 일 |
|---|---|
| `curl` 이 아무 답도 없음 | 9100 이 꺼짐. `start-moai-decide.command` 를 더블클릭 |
| `PATH_NOT_ALLOWED` | 파일을 `/Volumes/데이터` 안으로 옮긴다 |
| API 화면이 비어 있음 | 인터넷이 막힌 곳. `curl` 을 쓴다 |
| `http://127.0.0.1:9100/` 이 404 | 첫 화면은 없다. 뒤에 `/docs` 를 붙인다 |
| CAD 뷰어가 `포트 9200 를 이미 쓰고 있습니다` | 이미 켜져 있으면 그대로 열고, 아니면 `--port 9201` |

## 10. 검증 기록 (2026-12-23)

- 3~7장의 출력은 이날 운영 서버(9100 · 8082 · 8085)와 이 컴퓨터에서 실제로 실행한 것이다. 긴 출력은 `…` 로 줄였다.
- 웹 두 화면은 브라우저로 직접 눌러 보고 찍었다.
- 확인하지 않은 것: 인터넷이 막힌 곳에서의 API 화면, 포트가 겹칠 때의 안내(코드로만 확인), 6.3 도구의 실제 평가 실행.
