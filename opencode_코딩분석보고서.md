# cli_decide(moai_decide) 코딩 분석 보고서

> - 작성 : Claude Opus 5.5 (Claude Code) · 2026-12-09
> - 대상 : `/Volumes/데이터/project/opencode/cli_decide` (moai_decide 콘텐츠 C/S/O 분류 서버)
> - 만든 도구 : opencode + Qwen4-35B-A3B (vllm-qwen4, 8085) — 설계부터 구현·문서까지
> - 분석 방법 : ① 소스 전체 읽기 (Python 약 8,000줄, 문서 약 4,000줄) ② 의심 버그를 파이썬으로 직접 재현 ③ 실제 VLM(8085)으로 이미지 분류 재현·변형 시험 ④ opencode 세션 DB(`~/.local/share/opencode/opencode.db`) 통계 ⑤ 공개 벤치마크 비교

---

## 0. 한눈에 보는 결론

| 항목 | 결과 |
|---|---|
| **이 프로젝트 점수 (100점 기준, 아래 4장 채점표)** | **51점** — "돌아가는 시연본(데모)" 수준. 운영에 쓰기 전 고칠 것 많음 |
| 기능 범위 | 문서·이미지·동영상·일괄 처리·결과 저장까지 **겉모양은 다 갖춤** |
| 확인한 버그 | **높음 5건 · 중간 9건 · 낮음 6건** (그중 9건은 직접 재현해 확인) |
| 가장 위험한 문제 | 실패하면 **"공개(open)"로 판정해 버리는 구조(fail-open)** — 보안 분류기에서는 가장 피해야 할 형태 |
| 이미지 분류 재현 (실제 VLM) | 원본 16/16 (100%) → 살짝 변형하면 **14/16 (87.5%)**, 틀린 2건 모두 등급을 낮게 봄 |
| 공개 벤치마크 (Terminal-Bench 4.1) | Qwen4-35B-A3B **21.2** vs Claude Opus 5.5 **65.8** · Gemini 4 Carbon **64.6** · GPT-6.2 Astra **62.1** → 최상위 모델의 **약 1/3** |
| opencode 세션 | 5시간 55분, 사용자 지시 31번, 도구 호출 710번(실패 29번, 4.1%), 문맥 압축 9번, 입력 토큰 5,450만 |

**한 줄 평** : Qwen4-35B-A3B 는 로컬 3B-활성 모델로는 놀라울 만큼 많은 양의 "그럴듯한" 코드와 문서를 만들어 냈다. 하지만 **모듈 사이 연결부(설정값 전달, 오류 경로, 동시 실행)에서 구멍이 많고**, 핵심 설계(이미지 직접 판정 프롬프트 등)는 사용자가 거의 받아쓰기 수준으로 지시해서 완성됐다. 보고서의 "100% 정확도" 같은 숫자는 시험지와 규칙을 같은 15장으로 맞춘 결과라 과대평가돼 있다.

---

## 1. 코딩 에이전트 성능 비교 (수치)

### 1-1. 공개 벤치마크 — 실제 측정치

Terminal-Bench 4.1 은 터미널에서 여러 단계로 실제 작업을 끝내는 능력을 재는 시험이다. 이번 프로젝트(셸 378번·파일 수정 166번)와 성격이 가장 비슷하다.

| 모델 (실행 도구) | Terminal-Bench 4.1 | Opus 5.5 대비 | 출처 |
|---|---:|---:|---|
| Claude Opus 5.5 (Claude Code, max) | **65.76** | 100% | 공식 4.1 리더보드 (BenchLM 경유) |
| Claude Fable 5.2 (Claude Code, max) | 65.76 | 100% | 〃 |
| Gemini 4 Carbon (Antigravity CLI, high) | 64.55 | 98% | 〃 |
| Claude Sonnet 5.5 (Claude Code, max) | 63.94 | 97% | 〃 |
| GPT-6.2 Astra (Codex, max) | 62.12 | 94% | 〃 |
| GPT-6 Astra (Codex, max) | 60.30 | 92% | 〃 |
| Kimi K3.1 Pro | 59.70 | 91% | 〃 |
| Qwen4 Max (mini-swe-agent, xhigh) | 45.15 | 69% | 〃 |
| GLM-5.4 | 44.24 | 67% | 〃 |
| **Qwen4-35B-A3B (이번에 쓴 모델)** | **21.2** | **32%** | Qwen 모델 카드 (Artificial Analysis 측정) |
| Qwen3.8-27B | 5.6 | 9% | 2차 자료 (Flavio Copes) |

그 밖의 Qwen4-35B-A3B 수치 (모델 카드) : DeepSWE **61.8**, Long-Horizon-Terminal-Bench **13문제**.

> **주의** : Qwen4-35B-A3B 의 21.2 는 Artificial Analysis 가 잰 값이고, 나머지는 공식 리더보드 값이라 실행 도구(하네스)가 다르다. 그래서 정확한 비율보다는 "**3배 가까운 격차**"라는 크기로 읽는 게 맞다. 같은 Qwen 세대 안에서도 Max(45.2)와 35B-A3B(21.2)는 2배 차이가 난다. 반대로 바로 이전 세대 로컬 모델(Qwen3.8-27B 5.6)보다는 4배 가까이 좋아졌다.

### 1-2. 이번 프로젝트에서 잰 opencode + Qwen4 작업 지표 — 실제 측정치

opencode 세션 `moai_decide 콘텐츠 분류 설계` (ses_dac9e6bf…) 기록에서 뽑은 값이다.

| 지표 | 값 | 해석 |
|---|---:|---|
| 작업 시간 (첫 지시 ~ 마지막 응답) | 5시간 55분 (12-08 11:00~16:55) | 이 중 모델이 실제로 답을 만든 시간은 3.04시간 |
| 사용자 지시 | 31번 | 그중 **수정 · 지적 성격 약 8번** (아래 1-3) |
| 어시스턴트 응답 | 734개 | |
| 도구 호출 | 710번 (셸 378 · 읽기 146 · 수정 123 · 새 파일 43 · 기타 20) | |
| 도구 실패 | **29번 (4.1%)**, 셸 0이 아닌 종료 41번 | 실패율 자체는 나쁘지 않음 |
| 문맥 압축 | **9번** | 긴 작업에서 앞 내용을 자주 잊음 → 설계서·코드 불일치의 원인 중 하나 |
| 입력 / 출력 토큰 | 5,450만 / 34만 | 캐시 적중 0 (vLLM 프리픽스 캐시가 집계 안 됐거나 꺼짐) |
| 만든 양 | Python·설정·시험 약 8,000줄 + 문서 약 4,000줄 | 시간당 약 1,350줄 코드 |
| 중국어(한자) 섞임 | **27곳** (코드 주석 9 · 시험 데이터 3 · 문서 13 · 설정 1 · 기타 1) | `数据` 경로 오타는 실제로 라이브러리를 못 찾는 버그를 냈음 |

### 1-3. 사용자가 개입해야 했던 장면 (세션 원문 기준)

| 시각 | 사용자 지시 | 의미 |
|---|---|---|
| 11:42 | "너..코딩 지침이 있나?" | 코딩 스타일 지침을 스스로 찾아 적용하지 않음 |
| 13:17 | "왜 전화번호가 감지되면 secure 로 상향하는 규칙은 cso_policy.yaml 에도 없는데..어디에 있는건가?" | **정책 파일에 없는 규칙을 코드에 임의로 넣음** |
| 14:47 | "한국어로 말해줘." | 응답 언어가 바뀜 (언어 섞임) |
| 14:50 | IMAGE_RULES 적용 지시 — 수정할 파일·함수, 프롬프트 구성, 요청 옵션(max_tokens=1, top_logprobs=10 등)까지 **줄 단위로 지시** | 이미지 분류의 핵심 설계는 사람이 했다 |
| 15:41 | "위 이미지 3건 분류가 잘못된 원인을 한번 파악해줘." | 실패 원인 분석을 스스로 시작하지 않음 |
| 16:47 · 16:50 | "설계서에 … 이미지 처리 흐름이 변경되지 않았나?", "11.2 순서도가 예전거 그대로인것 같은데" | **코드를 바꾸고 설계서를 갱신하지 않음** (두 번 지적) |
| 16:52 | "순서도가 왜 녹색이야..똑같은 디자인과 색상으로 해줘" | 기존 형식을 따르지 않음 |

### 1-4. 같은 과제를 다른 에이전트가 했다면 — 추정치 (실측 아님)

아래는 1-1 의 벤치마크 격차와, 이번 코드에서 나온 버그 종류(모듈 연결부 · 오류 경로 · 동시 실행 · 설정 전달)를 각 모델이 보통 얼마나 잡아내는지에 대한 **분석자의 판단**이다. 같은 사람이 같은 6시간 동안 비슷하게 지시했다고 가정했다.

| 에이전트 | 이 프로젝트 예상 점수 (4장 채점표) | 예상 높음 등급 버그 | 사용자 개입 예상 | 근거 |
|---|---:|---:|---|---|
| Claude Code + Opus 5.5 / Fable 5.2 | 80~88 | 0~1 | 적음 (설계 결정 위주) | TB4.1 최상위, 문서·코드 동기화와 fail-closed 같은 보안 기본값을 스스로 챙기는 경향 |
| Claude Code + Sonnet 5.5 | 76~84 | 1 | 적음 | TB4.1 63.9 |
| Codex + GPT-6.x Astra | 74~82 | 1~2 | 적음~보통 | TB4.1 60~62 |
| Antigravity + Gemini 4 Carbon | 74~84 | 1~2 | 적음~보통 | TB4.1 64.6 |
| Qwen4 Max (클라우드) | 62~70 | 2~3 | 보통 | TB4.1 45.2 |
| **opencode + Qwen4-35B-A3B (실제)** | **51 (실측 채점)** | **5** | **많음 (31번, 핵심 설계 지시 포함)** | 이 보고서 |

> 추정치는 참고용이다. 정확히 비교하려면 같은 설계서·같은 지시문으로 각 에이전트에 다시 맡겨 같은 채점표로 재는 것이 맞다 (6장 제안 참고).

**정리** : 로컬 · 무료 · 사내망 안에서 돈다는 장점을 빼고 순수 코딩 품질만 보면, opencode + Qwen4-35B-A3B 는 **최상위 클라우드 에이전트의 약 1/3 ~ 1/2 수준**이다. "초안을 빠르게 많이 만드는 도구"로는 쓸 만하고, "혼자 맡겨서 운영 품질로 끝내는 도구"로는 아직 부족하다.

---

## 2. 구현 평가 — 잘된 점

1. **기능 범위를 다 채움** : 문서(Struct-DocParse ctypes → CLI 폴백), 이미지(VLM 직접 판정 + LLM 폴백), 동영상(Python 3.12 워커 subprocess 로 yt-dlp · OpenCV · whisper), 일괄 처리(ThreadPoolExecutor), SQLite 결과 저장, 통계 API.
2. **Python 3.9 서버 / 3.12 워커 분리** : 서버 환경에 없는 cv2 · mlx-whisper 문제를 subprocess + JSON 파일로 깔끔하게 풀었다.
3. **logits 분류 이식이 정확함** : `logits.py` 의 logsumexp 합산, 라벨끼리 재정규화, top-k 밖 라벨을 하한값(floor)으로 채우는 처리는 원본(Decide)과 같고 올바르다. vocab.json 으로 logit_bias 를 만드는 부분도 실제로 동작함을 확인했다 (A/B/C 와 공백 변형 6개 토큰에 +10).
4. **주석 · 문서 양** : 함수마다 입력/출력 예시 주석이 있고, 설계서 · 단계별 완료 보고서 · 서버 안내서가 갖춰져 있다.
5. **실행 편의** : `start-moai-decide.command` 가 모델 서버 3개 확인 → 기동 → 준비 대기 → /docs 열기까지 해 준다.

---

## 3. 버그 · 미비점 (예시 코드 포함)

표시 : ✅ = 이번에 직접 실행해서 재현함 · 🔍 = 코드 흐름으로 확인함

### 3-1. 높음 (결과가 틀리거나 서버가 죽음)

#### H1. URL 로 받은 PDF·DOCX 문서는 분류하면 서버 오류(500) ✅

`load_document()` 는 다운로드한 임시 파일 경로를 돌려주지 않는다. 그래서 서버는 파싱을 건너뛰고 빈 글을 분류기에 넘기고, 분류기의 `assert` 에 걸려 죽는다.

```python
# src/server/app.py:286-292
local_path = request.path
if is_url(request.path):
    # download_url이 반환한 경로는 여기서는 알 수 없으므로, ...
    # Phase 1 임시 방편: URL 다운로드된 파일은 파싱하지 않음
    pass
...
# src/classifier/llm_classifier.py:169
assert text, "text is empty"
```

재현 결과 (로컬 HTTP 서버로 `report.pdf` 제공) :
```
9) URL pdf -> 예외: AssertionError text is empty
```
설계서 1-3 의 "HTTP/HTTPS URL 모두 허용" 요구가 문서 유형에서는 동작하지 않는다. 시험(e2e)에 URL 문서가 없어서 발견되지 않았다.

**고치는 방법** : `load_document()` 가 `(text, local_path, size, error)` 를 돌려주게 바꾸고, 서버는 `local_path` 로 파싱한다. 빈 글이면 `assert` 대신 오류 응답을 준다.

#### H2. 실패하면 "공개(open)"로 판정함 (fail-open) 🔍

보안 등급 분류기는 모르면 **높은 등급**으로 보내야 안전하다. 이 코드는 여러 곳에서 반대로 한다.

```python
# src/classifier/vlm_classifier.py:581-587  — VLM 응답에서 A/B/C 를 못 찾으면
result["label"] = "open"
result["confidence"] = 0.0
result["probs"] = {"critical": 0.0, "secure": 0.0, "open": 1.0}   # status 는 success 그대로

# src/classifier/video_classifier.py:558-560  — 통합 판정이 예외로 실패해도
result["integrated"] = {"grade": "open", "code": "O", "confidence": 0.0, "probs": {}}
# → classify_video() 의 status 는 "success" 로 나감

# src/server/app.py:621-622  — 이미지 분류 결과가 비어 있어도
label=cls.get("label", "open"), code=cls.get("code", "O"),
```

이미지 직접 판정이 실패하고 VLM 이 추출한 글·설명도 비어 있으면 `classification` 이 `{}` 인 채로 성공 응답이 나가고, 서버가 `open` 으로 채운다. 즉 **LLM 서버(8082)가 꺼져 있거나 VLM 이 이상한 답을 하면 군사 사진도 "공개"로 저장될 수 있다.**

**고치는 방법** : 판정 실패는 `status=error` 로 돌려주거나, 최소한 `critical`(또는 "검토 필요") 로 보내고 `needs_review=true` 를 붙인다.

#### H3. 동영상 작업 폴더가 겹쳐서 다른 영상의 결과를 읽을 수 있음 ✅

작업 폴더 이름을 URL 의 마지막 부분 · 경로 앞 50글자로 만든다.

```python
# src/extractor/video_extractor.py  _safe_folder_name()
name = name.split("?")[0]               # watch?v=XXXX → watch
name = name.rstrip("/").split("/")[-1]
...
if len(folder) > 50:
    folder = folder[:50]                 # 긴 로컬 경로는 앞 50글자만
```

재현 결과 :
```
https://www.youtube.com/watch?v=gXuolDIhuYM -> watch
https://www.youtube.com/watch?v=jNQXAC9IVRw -> watch
tests/samples/videos/gXuolDIhuYM.mp4 와 jNQXAC9IVRw.mp4 -> 둘 다 _Volumes_데이터_project_opencode_cli_decide_moai_deci
```

여기에 서버가 **워커 종료 코드를 보지 않고** `extract_result.json` 이 있으면 그냥 읽는다 (`run_worker()`). 워커가 예외로 죽어서 새 JSON 을 못 쓰면 **이전 영상의 결과로 분류**된다. 일괄 처리에서 유튜브 영상 두 개를 동시에 돌리면 같은 폴더에 서로 덮어쓴다.

**고치는 방법** : 폴더 이름에 `request_id`(UUID) 를 쓰고, 시작 전에 이전 JSON 을 지우고, `completed.returncode != 0` 이면 오류로 처리한다.

#### H4. 분류 근거의 조문 번호가 고정값 (근거를 지어냄) 🔍

```python
# src/classifier/llm_classifier.py:254-265
default_items = {
    "critical": "3",   # 기본: 3호 (국민 생명·신체·재산 보호)
    "secure": "6",     # 기본: 6호 (개인정보)
    "open": "O",
}
policy_item = default_items.get(primary_grade, "O")
rationale = {"primary_reason": f"제9조 {policy_item}호에 해당 ({primary_grade})", ...}
```

국방 기밀 문서도 "제9조 **3호**(생명·신체·재산)", 입찰 문서도 "제9조 **6호**(개인정보)" 라고 나간다. API 사용자는 이것을 실제 근거로 믿게 된다. 응답 스키마의 `rationale.primary_reason` 을 "분류 근거"로 내세우는 만큼, 확인되지 않은 값이면 내보내지 않거나 "추정(기본값)"이라고 밝혀야 한다.

#### H5. 개인정보 상향이 반쪽만 바뀌고, "없음" 한 단어에 무력화됨 ✅

(가) 이미지에서 개인정보로 등급을 올릴 때 `label` 만 바꾸고 `code` · `probs` · `confidence` 는 그대로 둔다.

```python
# src/classifier/vlm_classifier.py:383-387
if final_label != current_label:
    result["classification"]["label"] = final_label     # open → secure
    result["classification"]["grade"] = final_label
    # code 는 "O", probs 는 open 99% 그대로
```
→ 응답이 `label: "secure", code: "O", probs: {open: 0.99}` 처럼 **서로 모순**된다. (동영상 쪽은 code 를 고쳤지만 probs 는 그대로.)

(나) 부정 판단을 문자열 포함으로 한다.

```python
# src/classifier/vlm_prompt.py:135
if not pii_info or "없음" in pii_info or "없다" in pii_info:
    return current_label
```
재현 결과 :
```
'주민등록번호 있음, 계좌번호는 없음' -> open     (상향 안 됨)
'전화번호, 이메일' (yaml 의 PII_KEYWORDS) -> open (전화번호 · 이메일이 키워드에 없음)
```
세션에서 사용자가 "전화번호 규칙이 어디 있냐"고 물은 뒤 코드의 기본 키워드에서 빠졌지만, 정책 파일에도 넣지 않아서 지금은 전화번호를 개인정보로 보지 않는다. 또 정책 RULES 의 "주민번호 · 계좌가 **다수**면 C(3호)" 규칙은 구현돼 있지 않다 (최대 secure 까지만 올림).

### 3-2. 중간 (설정이 안 먹거나, 일부 상황에서 틀림)

#### M1. 요청 옵션 · 설정값 상당수가 실제로는 쓰이지 않음 ✅

| 값 | 상태 |
|---|---|
| `options.max_frames` | ✅ 무시됨 — `build_worker_config()` 가 `VIDEO.MAX_FRAMES`(12) 를 먼저 읽음. 재현 : `max_frames=3` 요청 → 워커에 `12` 전달 |
| `options.max_pages`, `LIMITS.MAX_PAGES` | 어디에서도 안 씀 |
| `LIMITS.MAX_DOWNLOAD_MB` | 안 씀 (문서는 코드 상수 500MB, 이미지 · 동영상은 제한 없음) |
| `CLASSIFIER.BIAS / TOP_LOGPROBS / THRESHOLD` | 안 씀 (코드 상수 10.0 / 11, THRESHOLD 는 아예 없음) |
| `options.use_embedding` | 안 씀 (설계상 옵션이지만 받아 놓고 조용히 무시) |

```python
# src/extractor/video_extractor.py  build_worker_config()
"max_frames": video_section.get("MAX_FRAMES", limits_section.get("MAX_FRAMES", 12)),
#               ↑ settings.yaml 에 VIDEO.MAX_FRAMES 가 있으므로 LIMITS 값(=요청 옵션)은 절대 안 읽힘
```

#### M2. 동영상 글자 수 제한이 1500자로 고정돼 6000자 설정이 무의미 🔍

```python
# src/server/app.py:720  — 동영상은 4배(6000자)로 넘김
max_chars=settings.get("LIMITS", {}).get("MAX_DOC_CHARS", 1500) * 4,
# src/classifier/video_classifier.py:246  — 그런데 실제 프롬프트에서 다시 자름
f"Input:\n{text[:1500]}\n\n"
```
장면 설명 12개 + 대사를 합친 통합 글의 앞 1500자만 보므로, **뒤쪽 대사는 판정에 들어가지 않는다.**

#### M3. 동영상 최종 등급이 "가장 높은 등급" 규칙을 따르지 않음 🔍

화면만 · 소리만 · 통합 세 번 LLM 을 부르지만 최종은 `integrated` 하나만 쓴다. 화면만 판정이 C, 통합이 O 여도 최종은 O. 정책 RULES 1번 "여러 등급 사유가 섞이면 가장 높은 등급(C > S > O)" 과 어긋나고, LLM 호출 2번은 결과에 표시만 될 뿐 판정에 쓰이지 않는다.

#### M4. 문서 유형에 따라 처리 규칙이 다름 ✅

```python
# src/server/app.py:277-282 — txt · md · csv · json · html 은 글자 수 제한 없이 통째로 LLM 에 감
if text_content and len(text_content.strip()) > 0:
    doc_text = text_content
```
- 수 MB 짜리 txt 는 LLM 문맥 한도를 넘겨 실패하고, PDF 는 1500자로 잘린다.
- 반대로 PDF · DOCX 는 100자 미만이면 "스캔 이미지 문서"라며 오류를 낸다. 재현 : 80자 짧은 공문 → `has_sufficient_text = False`. 짧은 실제 문서도 거부된다.
- html 은 태그째 들어간다.
- 1500자 앞부분만 보므로 **뒤쪽에 민감 내용이 있는 문서는 O 로 나올 수 있다** (설계 한계, 문서에 적혀 있지 않음).

#### M5. 이미지 직접 판정의 확률 계산이 LLM 쪽과 다름 ✅

```python
# src/classifier/vlm_classifier.py:528
if token in ["A", " B", " C", "A", "B", "C"]:   # " A" 가 빠지고 "A" 가 두 번
```
- `" A"`(앞 공백 A) 토큰은 버려진다. 재현 : 허용 목록에 `" A"` 없음 → `False`.
- 같은 글자의 변형을 **합하지 않고 최댓값**만 쓴다 (`logits.score()` 는 logsumexp 로 합함).
- logit_bias 가 없고 top_logprobs=10 이라 A/B/C 가 후보 밖이면 → H2 의 fail-open 으로 이어진다.
- 공통 함수 `score()` 를 두고 같은 일을 다시 짰다 (3-4 의 중복 문제).

#### M6. 결과 저장 · 통계가 사실과 다름 ✅

- **성공만 저장**한다 (`save_result` 는 각 핸들러 끝의 성공 경로에만 있음). 그래서 `/statistics` 의 `failed` 는 항상 0.
- 일괄 처리의 `batch_id` 는 한 번도 저장되지 않는다 (`classify()` 가 `batch_id=None` 으로 저장).
- `/results` 의 `total` 은 전체 건수가 아니라 이번 페이지 건수다. 재현 : 3건 저장 후 `limit=1` → `total=1`.

```python
# src/server/app.py:1037-1040
return {
    "total": len(results),   # 페이지 크기이지 전체 건수가 아님
    "results": results,
}
```

#### M7. 일괄 처리에서 예외 한 건이 전체를 망침 🔍

- 순차(parallel=1) : `classify()` 안에서 예외(H1 같은)가 나면 **배치 전체가 500**.
- 병렬 : 예외 난 항목은 `failed` 만 올라가고 `results` 에서 **빠진다** → `total ≠ len(results)`.
- 요청 개수 상한이 없다 (`requests: list[ClassifyRequest]`).
- 분류기 객체 · 모델 서버를 여러 스레드가 함께 쓰는데, 로컬 MLX 서버는 사실상 한 번에 하나씩 처리하므로 "병렬 52% 향상"은 다운로드 · 파싱 구간에서만 나온 효과다.

#### M8. 보안 : 인증 없음 + 서버의 아무 파일이나 읽기 + 내용 노출 🔍

- `0.0.0.0:9100` 으로 열리고 인증이 없다.
- `path` 에 서버의 어떤 로컬 경로든 넣을 수 있고, `http://내부주소` 도 받는다 (SSRF).
- 이미지 응답의 `detail` 에 **추출한 글 200자**를, 동영상은 **대사 200자**를 그대로 담는다 → 같은 망의 누구나 서버 컴퓨터의 이미지 · 영상 내용을 읽어 갈 수 있다.

```python
# src/server/app.py:593-594
if extracted_text:
    detail += f" | 추출 텍스트: {extracted_text[:200]}"
```
보안 등급을 다루는 서버이므로 최소한 허용 폴더 목록 · 내부망 URL 차단 · API 키가 필요하다.

#### M9. 다운로드 처리가 거침 🔍

```python
# src/loader/doc_loader.py:93-97
data = resp.read()                 # Content-Length 가 없으면 전부 메모리로 읽은 다음에
if len(data) > max_bytes:          # 크기를 검사함
    return "", len(data), 1002
```
- 이미지 URL 은 크기 제한 자체가 없다.
- 임시 파일 이름이 URL 끝부분이라 같은 이름 파일을 동시에 받으면 덮어쓴다 (`/tmp/moai_decide/report.pdf`).
- 임시 파일 · 동영상 작업 폴더를 지우지 않는다 (디스크가 계속 참).

### 3-3. 낮음 (품질 · 정리)

#### L1. 시험용 BMP 생성 함수가 깨진 파일을 만듦 ✅

```python
# src/loader/image_loader.py:180-185
for _ in range(height):
    for _ in range(width):
        pixel_data += bytes([color[2], color[1], color[0]])
    # 패딩
    pixel_data += b'\x00' * (row_size * height - len(pixel_data))   # 첫 줄에서 전체 크기만큼 0을 채워 버림
```
재현 : 100×100 → 59,754바이트 (정상 30,054바이트). 첫 줄만 색이 있고 나머지는 검정 + 파일 뒤에 군더더기.

#### L2. 중국어 섞임 27곳

`uuid4自动生成`, `文件大小`, `查找`, `新方法`, 시험 데이터 `보도资料` · `인사 발령公告` · `초高速`, 설정 · 코드의 경로 `/Volumes/数据` 등. 경로 오타(`数据`)는 실제로 DocParse 라이브러리를 못 찾게 만들었고 사람이 고쳤다 (`doc_parser.py:38` 주석). Qwen 계열의 알려진 약점이 그대로 드러난 부분이다.

#### L3. 같은 코드의 복사본

- "글 → A/B/C logits 분류" 로직이 `llm_classifier.classify`, `vlm_classifier.classify_text`, `video_classifier._classify_text` 세 곳에 따로 있고, 서로 미묘하게 다르다 (시스템 프롬프트 · 글자 수 · 실패 처리).
- 등급 설명 문구 `grade_descriptions` 가 세 곳에 복사돼 있다.
- 실패 응답 `ClassifyResponse(... status=ERROR ...)` 를 만드는 코드가 `app.py` 에 15번 넘게 반복된다.

→ 한 곳을 고쳐도 다른 곳은 안 고쳐지는 구조. H5 · M2 · M5 가 모두 여기서 나왔다.

#### L4. 문서와 실제가 다름

| 문서 내용 | 실제 |
|---|---|
| `project_status.md` "E2E 6/6 통과, `test_doc_c.pdf` critical 82.47%" | 시험 샘플에 PDF 가 없음. 문서 시험은 txt 3개 (C · S · O 각 1개) |
| 산출물 `phase1_completion_report.md`, `phase2_completion_report.md` | 없는 파일 (`PHASE1_COMPLETE.md` 등 다른 이름) |
| Phase 0~2 완료일 12-05 · 12-06 · 12-07 | opencode 세션상 전부 12-08 하루에 작업함 |
| 주석 "top_logprobs=20" | 실제 11 (`logits.py:45`) |
| `app.py` 머리 주석 "엔드포인트 3개", docstring "Phase 1 은 document 만 지원" | 실제 7개, 이미지 · 동영상 지원 |
| `GET /models` | VLM · STT 의 `loaded` 가 항상 `False` |

#### L5. 시험(테스트)의 신뢰도가 낮음

- 단위 시험(pytest)이 하나도 없다. 전부 "서버를 띄우고 몇 건 보내 보는" E2E 스크립트다.
- 문서 시험은 등급별 **1건씩 3건** — 통계적으로 의미가 없다.
- `test_secure.txt`(인사 발령 공고 : 공무원 성명 · 직위 · 보직) 를 S 로 기대하는데, 정책 RULES 4번 "직무 공무원의 성명 · 직위만 있는 문서는 6호에 해당하지 않는다" 를 따르면 **O 가 정답일 수 있다**. 시험의 정답 자체가 정책과 어긋난다.
- **IMAGE_RULES 를 시험 이미지 15장에 맞춰 고친 뒤 같은 15장으로 "100%" 를 보고했다** (`cso_policy.yaml:51` 주석 "정책 파일만 쓰면 15장 중 5장, 이 규칙을 넣으면 15장 모두 맞음"). 시험지와 학습지가 같은 셈이라 실제 성능보다 높게 나온다. 아래 3-5 의 변형 시험 참고.

#### L6. 기타

- `@app.on_event("startup")` 은 FastAPI 에서 폐기 예정 (lifespan 권장).
- 문서마다 `DocParser` 를 새로 만들어 dylib · OCR 모델을 매번 다시 올린다 (느림).
- `app.py` 의 DocParse 기본 경로가 **리눅스 x64 0.4.0** 이라 맥에서는 settings 가 없으면 동작하지 않음.
- `doc_parser.py` 의 파이썬 바인딩 경로가 상수로 박혀 있어 `settings.yaml` 의 `LIB_DIR` 을 바꿔도 바인딩은 0.7.0 그대로.

### 3-4. 버그 요약표

> 2026-12-09 : 아래 20건 모두 수정함 (7절 참고). 운영 확인 중 LoRA 가 적용되지 않던 서빙 버그를 추가로 찾아 고침 (7-5).

| # | 등급 | 내용 | 확인 |
|---|---|---|---|
| H1 | 높음 | URL 문서(PDF·DOCX) 분류 시 500 오류 | ✅ |
| H2 | 높음 | 실패 시 open 판정 (fail-open) | 🔍 |
| H3 | 높음 | 동영상 작업 폴더 충돌 · 이전 결과 재사용 | ✅ |
| H4 | 높음 | 근거 조문 번호 고정값 | 🔍 |
| H5 | 높음 | 개인정보 상향 시 label/code 모순, "없음" 부정 오판 | ✅ |
| M1 | 중간 | max_frames · max_pages · 다운로드 한도 · CLASSIFIER 설정 무시 | ✅ |
| M2 | 중간 | 동영상 6000자 설정이 1500자로 잘림 | 🔍 |
| M3 | 중간 | 동영상 최종 등급이 C>S>O 규칙 무시 | 🔍 |
| M4 | 중간 | 텍스트 파일 무제한 · 짧은 문서 거부 · 앞 1500자만 판정 | ✅ |
| M5 | 중간 | 이미지 직접 판정 " A" 누락 · 최댓값 사용 | ✅ |
| M6 | 중간 | 실패 미저장 · batch_id 미저장 · total 오류 | ✅ |
| M7 | 중간 | 일괄 처리 예외 시 전체 실패 / 항목 누락 | 🔍 |
| M8 | 중간 | 인증 없음 · 임의 파일 읽기 · SSRF · 내용 노출 | 🔍 |
| M9 | 중간 | 다운로드 메모리 · 이름 충돌 · 임시 파일 미삭제 | 🔍 |
| L1 | 낮음 | 시험용 BMP 생성 함수 버그 | ✅ |
| L2 | 낮음 | 중국어 섞임 27곳 (1곳은 실제 버그) | ✅ |
| L3 | 낮음 | 분류 로직 3중 복사 | 🔍 |
| L4 | 낮음 | 문서 · 주석과 실제 불일치 | 🔍 |
| L5 | 낮음 | 시험 부족 · 정답 오류 · 시험지 누수 | 🔍 |
| L6 | 낮음 | 폐기 예정 API · 매번 파서 재생성 · 경로 상수 | 🔍 |

### 3-5. 이미지 분류 재현 · 강건성 시험 (실제 VLM 8085)

프로젝트의 `VlmClassifier.classify_image()` 를 그대로 불러 시험했다 (2026-12-09, Qwen4 8085). 정답이 파일 이름에 있는 16장(`_c_` · `_s_` · `_o_`)을 썼고, 같은 그림을 **좌우 반전 + 2/3 축소 + JPEG 품질 70** 으로 바꾼 변형본도 함께 넣었다. 사람 눈에는 같은 그림이다.

| 묶음 | 정확도 | 평균 처리 시간 (VLM 2번 호출) |
|---|---:|---:|
| 원본 16장 (보고서의 시험지) | **16/16 (100%)** | 9.0초 |
| 변형본 16장 | **14/16 (87.5%)** | 10.1초 |

틀린 2건 :

| 파일 | 정답 | 변형본 판정 | 확신도 | 의미 |
|---|---|---|---:|---|
| `test_image_s_pii` (개인정보 문서 그림) | secure | **open** | 58% | 개인정보 상향(H5)도 작동하지 않음 → 개인정보 문서가 "공개"로 나감 |
| `test_pic_c_military` (군사 그림) | critical | secure | 62% | 등급 한 단계 낮게 |

손상된 파일(이미지가 아닌 바이트)은 VLM 이 500 오류를 내고 `status=error` 로 올바르게 처리됐다.

해석 :
- 보고서의 "19/19 · 100%" 는 원본에서는 재현된다. 다만 **같은 그림을 살짝만 바꿔도 12.5%가 틀리고, 틀린 방향이 모두 "낮은 등급"** 이다. 규칙을 이 샘플에 맞춰 다듬은 영향(L5)과 확신도가 낮을 때도 그대로 판정하는 구조(검토 필요 표시 없음)가 함께 드러난 결과다.
- 보고서의 "8초 → 5초" 와 달리 이번 측정은 이미지당 평균 9~10초였다 (설명 생성 500토큰 + 직접 판정 1토큰, 두 번 호출).
- 16장은 여전히 작은 시험이다. 숫자는 경향으로만 보아야 한다.

---

## 4. 채점표 (100점)

| 항목 | 배점 | 점수 | 근거 |
|---|---:|---:|---|
| 요구사항 충족 (기능 범위) | 20 | 15 | 세 유형 · 일괄 · 저장 다 있음. URL 문서 불가(H1), 옵션 다수 무시(M1) |
| 정확성 (버그) | 25 | 11 | 높음 5 · 중간 9 |
| 견고성 · 안전 (오류 처리, fail-closed, 보안) | 15 | 5 | fail-open(H2), 인증 없음(M8), 동시 실행 충돌(H3 · M9) |
| 시험 품질 | 15 | 5 | 단위 시험 0, 문서 3건, 시험지 누수(L5) |
| 유지보수성 (구조 · 중복 · 설정 일관성) | 15 | 9 | 계층 구조 · 주석은 좋음. 3중 복사(L3), 설정 미반영(M1) |
| 문서 정확성 | 10 | 6 | 양은 많음. 실제와 다른 수치 · 파일명 · 날짜(L4) |
| **합계** | **100** | **51** | |

---

## 5. 고치는 순서 제안

1. **fail-open 제거 (H2)** — 판정 실패는 `error` 또는 `critical + needs_review`.
2. **URL 문서 경로 연결 (H1)**, `assert` 를 오류 응답으로.
3. **동영상 작업 폴더를 request_id 로 (H3)**, 워커 종료 코드 확인, 이전 JSON 삭제.
4. **분류 로직 하나로 합치기 (L3)** — `logits.score()` 를 이미지 직접 판정에도 쓰면 M5 가 같이 해결. 개인정보 상향 시 label · code · probs 를 함께 갱신하는 함수 하나로 (H5).
5. **근거 조문 (H4)** — 고정값을 빼거나, 1~8호를 보기로 한 번 더 logits 판정해 실제 호수를 고른다.
6. **설정값 반영 (M1 · M2)**, 동영상 최종 = max(화면, 소리, 통합) (M3).
7. **실패도 저장 · batch_id 저장 · total 수정 (M6)**, 일괄 처리 예외 처리 (M7).
8. **보안 (M8)** — 허용 폴더, 내부망 URL 차단, API 키, 응답에서 원문 발췌 제거(옵션화).
9. **시험** — pytest 단위 시험(모델 호출은 가짜로 대체) + 시험에 쓰지 않은 이미지 · 문서 묶음으로 정확도 재측정.

---

## 6. opencode + Qwen4 를 계속 쓴다면

| 권장 | 이유 |
|---|---|
| 설계 · 핵심 로직은 사람이 정하고, 모델에게는 **"파일 · 함수 단위로 좁게"** 맡긴다 | 이번에도 IMAGE_RULES 처럼 사람이 줄 단위로 지시한 부분이 가장 잘 됐다 |
| 단계가 끝날 때마다 **"설계서 · 문서도 갱신했는지"** 를 체크리스트로 요구 | 문맥 압축 9번 동안 문서 동기화를 자주 잊음 |
| 단계마다 **pytest 를 먼저 쓰게** 하고 통과를 조건으로 | 모듈 연결부 버그(H1 · M1 · M6)는 단위 시험이면 바로 잡힘 |
| 규칙 · 정답지 · 시험지를 **분리** | 같은 샘플로 규칙을 맞추고 평가하면 숫자가 부풀려짐 |
| 마무리 단계에서 상위 모델(Claude · GPT · Gemini)로 **검토만** 받기 | 이번 보고서의 높음 등급 5건은 모두 리뷰 단계에서 잡을 수 있는 종류 |
| 공정한 비교가 필요하면 같은 `design.md` 와 같은 지시문으로 각 에이전트에 다시 맡겨 4장 채점표로 재기 | 1-4 의 추정치를 실측으로 바꿀 수 있음 |

---

## 7. 수정 내역 (2026-12-09)

### 7-1. 높음 등급 5건 수정

원본 백업 : `/private/tmp/claude-501/s/034921647995/scratchpad/backup/src` (임시 폴더라 재부팅하면 사라질 수 있음)

| # | 고친 파일 | 내용 | 검증 |
|---|---|---|---|
| H1 | `loader/doc_loader.py`, `server/app.py`, `classifier/llm_classifier.py` | `load_document()` 가 다운로드한 임시 파일 경로(`local_path`)도 돌려줌 → URL 문서도 파싱. 글이 비면 `EXTRACTION_ERROR` 응답, 분류기의 `assert` 는 에러코드 5003 으로 | URL txt → 정상 분류, 깨진 URL PDF → 500 대신 `EXTRACTION_ERROR` |
| H2 | `classifier/vlm_classifier.py`, `classifier/video_classifier.py` | A/B/C 를 못 찾거나 어떤 방식으로도 판정 못 하면 `open` 대신 `status=error`. 동영상은 판정 재료가 없거나 통합 판정이 실패하면 오류, 화면만·소리만 실패는 `failed` 로 표시 | 가짜 VLM·LLM 오류로 세 경우 모두 `error` 확인 |
| H3 | `extractor/video_extractor.py` | 작업 폴더 = 알아보기 쉬운 이름 + uuid 12자리. 실행 전 이전 JSON 삭제, 워커 종료코드 ≠ 0 이면 실패 | 유튜브 두 주소 → 다른 폴더, 옛 JSON + 워커 죽음 → 3003, JSON 은 썼지만 종료코드 2 → 3001 |
| H4 | `policy/policy_loader.py`(`build_policy_reason` 추가), `classifier/llm_classifier.py`, `server/app.py`, `server/schemas.py` | 근거 조문을 고정값(3호·6호) 대신 범위(1~4 / 5~8 / O)로, "세부 호수는 판정하지 않음"을 명시. 이미지는 등급과 상관없이 항상 `O` 이던 것도 고침 | 실제 VLM 로 이미지 3장 : C→`1~4`, S→`5~8`, O→`O` |
| H5 | `classifier/vlm_prompt.py`(`has_positive_pii` 추가), `classifier/vlm_classifier.py`, `classifier/video_classifier.py`, `server/app.py` | 부정 판단을 쉼표·줄바꿈 조각 단위로. 상향할 때 `code` 도 함께 변경. 동영상은 '없음'이 들어간 장면 응답을 통째로 버리던 것 고침 | '주민등록번호 있음, 계좌번호는 없음' → secure, 상향 시 `label=secure, code=S` |

남은 점 :
- 애매하면 올리는 쪽으로 판단한다. 예를 들어 "주민등록번호, 계좌번호 등은 보이지 않음"은 쉼표 앞 조각에 부정 표현이 없어서 secure 로 올라간다. 보안 분류에서는 안전한 쪽 오류다.
- `PII_KEYWORDS` 에 전화번호·이메일이 없는 것은 정책 결정이라 그대로 두었다 (`config/cso_policy.yaml`).
- 중간 등급은 아래 7-2, 낮음 등급은 7-3 에서 고쳤다.

### 7-2. 중간 등급 9건 수정 (2026-12-09)

원본 백업 : `/private/tmp/claude-501/s/034921647995/scratchpad/backup_m/{src,config}` (임시 폴더)

| # | 고친 파일 | 내용 | 검증 |
|---|---|---|---|
| M1 | `server/app.py`, `extractor/text_extractor.py`, `extractor/video_extractor.py`, `classifier/logits.py`, `classifier/llm_classifier.py`, `server/schemas.py`, `config/settings.yaml` | 동영상 `max_frames` 를 `VIDEO` 섹션에도 반영(최소 장면 수는 최대에 맞춤). `max_pages` 를 블록의 쪽 번호로 적용하고 `pages_processed` 도 채움. `MAX_DOWNLOAD_MB` 를 문서·이미지·동영상에 적용. `CLASSIFIER.BIAS · TOP_LOGPROBS` 를 분류기에 전달(TOP_LOGPROBS 20 → 11, mlx-lm 최대값). 안 쓰는 `THRESHOLD` 는 주석 처리, `use_embedding` 은 설명에 "미구현" 명시 | `max_frames=3` → 워커 설정 3, `max_pages=2` → 0·1쪽만 |
| M2 | `classifier/video_classifier.py` | `_classify_text(text, max_chars)` — 1500자 고정 자르기를 없애고 서버가 준 6000자 한도를 그대로 씀 | 5000자 대사 → 5020자가 LLM 에 들어감 |
| M3 | `classifier/video_classifier.py`(`_pick_strictest` 추가), `server/app.py` | 최종 등급 = 화면만 · 소리만 · 통합 중 가장 엄격한 등급 (실패는 제외, 같으면 통합 우선). 어느 판정을 따랐는지 `final_source` 와 근거에 표시 | 화면 critical / 통합 open → critical |
| M4 | `server/app.py`, `loader/doc_loader.py`, `config/settings.yaml` | 텍스트 파일도 1500자로 자르고 "앞 N자만 보고 판정함"을 근거에 표시. 텍스트 파일은 앞 100만 자까지만 읽음. 최소 글자 수 100 → `LIMITS.MIN_DOC_CHARS`(20). `.html` 은 태그째 넣지 않고 문서 파서로 보냄 | 짧은 공문 성공, 5000자 → 1500자, 2글자 → `EXTRACTION_ERROR` |
| M5 | `classifier/vlm_classifier.py` | 손으로 짠 토큰 추출 대신 공통 `score()` 사용 (`A`·` A` 변형 합산, 없는 등급은 후보 최솟값). 셋 다 없으면 오류 | `B`+` B` 합산 0.936, 실제 VLM 3장 정답 |
| M6 | `server/app.py`, `server/result_store.py`(`count_results` 추가) | 성공 · 실패 모두 저장. `/results` 의 `total` = DB 전체 건수, `count` = 이번 페이지 건수 | 통계 failed 10건, total 17 / count 2 |
| M7 | `server/app.py` | 분류 진입점을 `_classify_and_save()` 하나로 모음 — 예외가 나도 `INTERNAL_ERROR` 응답, 일괄 처리도 같은 함수를 써서 `batch_id` 저장, 병렬 예외 항목도 결과 목록에 넣음, `LIMITS.MAX_BATCH_SIZE`(100) 초과 시 400 | 예외 → 오류 응답, 배치 3건 batch_id 3건 저장, 101건 → 400 |
| M8 | `server/security.py`(새 파일), `server/app.py`, `config/settings.yaml` | `SECURITY` 섹션 추가 : `API_KEY`(값이 있으면 `X-API-Key` 헤더 검사, `/health` 제외), `ALLOWED_LOCAL_DIRS`(기본 `/Volumes/데이터`, `..`·심볼릭 링크 풀어서 비교), `BLOCK_PRIVATE_URLS`(사설·루프백·링크로컬 주소 차단), `INCLUDE_EXCERPT`(근거에 추출 글·대사 발췌를 담을지). 시작 로그에 보안 설정 경고 | `/etc/passwd`·`..` 우회·127.0.0.1·192.168.x·169.254.169.254 차단, 키 틀리면 401 |
| M9 | `loader/doc_loader.py`, `loader/image_loader.py`, `worker/video_worker.py`, `extractor/video_extractor.py`, `server/app.py` | 다운로드를 1MB 씩 읽으며 한도 넘으면 중단 · 삭제. 임시 파일 이름 = uuid 8자리 + 안전한 이름. URL 문서는 분류 후 임시 파일 삭제. 동영상 작업 폴더는 분류 후 삭제(`VIDEO.KEEP_WORK_DIR`, `TMP_DIR` 밖은 안 지움). 워커에 `--max-download-mb` → yt-dlp `max_filesize` | 3MB 파일 / 1MB 한도 → 1002 · 파일 안 남음, 같은 이름 두 번 → 다른 파일 |

검증 : 가짜 모델 호출 + 임시 DB 재현 시험 39개 모두 통과, 실제 VLM(8085) 이미지 3장(전차 C `1~4`, 튤립 O `O`, 엑스레이 S `5~8`) 정답, LLM(8082) 꺼진 상태의 문서 요청은 `MODEL_ERROR` 로 저장됨.

남은 점 :
- `API_KEY` 는 기본값이 비어 있어 인증이 꺼진 채다 (기존 사용법 유지). 같은 망에 열어 둘 거면 값을 넣어야 한다.
- 내부망 차단은 처음 주소만 검사한다. 공개 주소가 내부 주소로 리다이렉트하는 경우까지는 막지 못한다.
- `INCLUDE_EXCERPT` 기본값은 `true` (예전 동작 유지). 운영에서는 `false` 권장.
- 동영상 최종 등급을 "가장 엄격한 쪽"으로 바꿨으므로, 화면만 판정이 과하게 나오면 예전보다 secure·critical 이 늘 수 있다. 실제 동영상으로 다시 재 볼 필요가 있다 (LLM 8082 가 꺼져 있어 이번에는 못 함).

### 7-3. 낮음 등급 6건 수정 (2026-12-09)

원본 백업 : `/private/tmp/claude-501/s/034921647995/scratchpad/backup_l/{src,config,tests}` (임시 폴더)

| # | 고친 파일 | 내용 | 검증 |
|---|---|---|---|
| L1 | `loader/image_loader.py` | `create_test_image()` 줄 끝 패딩을 한 줄 기준으로 계산 | 100×100 → 30,054바이트 (예전 59,754), 101×7 도 PIL 로 정상 열림 |
| L2 | 코드 4곳 · 시험 데이터 3곳 · 설계 문서 등 | 중국어 · 일본어 섞인 글 정리 (`查找`, `文件大小`, `新方法`, `보도资料`, `1に近い`, `军事设施` 등). 유튜브 원래 제목(`연합軍`)만 그대로 둠 | 다시 검색해 남은 곳 없음 |
| L3 | `classifier/llm_classifier.py`(`build_cso_messages` · `run_cso_logits` 추가), `vlm_classifier.py`, `video_classifier.py`, `policy/policy_loader.py`(`GRADE_DESCRIPTIONS` · `build_grade_detail` 추가), `server/app.py` | "글 → A/B/C logits 분류"를 공통 함수 하나로 모음. 이미지 · 동영상도 이제 8082 LoRA 를 학습할 때 쓴 시스템 프롬프트를 씀 (예전엔 다른 짧은 문장). 등급 설명 3벌 → 1벌. `app.py` 의 10줄짜리 오류 응답 반복을 `_error_response()` 호출로 바꿈 | 공통 함수의 프롬프트 · 글자 수 · top_logprobs 단위 시험, 서버 꺼짐 = 5001 유지 |
| L4 | `server/app.py`, `classifier/logits.py` 등 주석, `doc/project_status.md`, `doc/server_guide.md` | 머리 주석 엔드포인트 3개 → 실제 7개. "top_logprobs=20" 주석 → 11. 없는 파일 이름(`phase1_completion_report.md`, `test_doc_c.pdf` 등)과 확인할 수 없는 수치(82.47%) 정정, Phase 0~2 완료일을 실제 작업일(12-08)로. `/models` 의 VLM · STT `loaded` 를 서버 응답 · 모델 폴더 확인 결과로 | 실제 서버 `/models` : LLM false(8082 꺼짐), VLM true, STT true |
| L5 | `tests/test_unit.py`(새 파일), `tests/e2e_test.py`, `tests/samples/*.txt`, `tests/samples/docs/`(새 폴더), `tests/image_e2e_test.py`, `config/cso_policy.yaml` | 모델 서버 없이 도는 단위 시험 24개 (표준 `unittest`, pytest 로도 실행 가능). 문서 시험 등급별 1건 → 3건(9건). 샘플에서 베트남어 · 영어 섞임, 없는 법 이름("국방기밀보호법"), "6호에 따라 비공개" 같은 정답 노출 문구를 없애고, 정답이 애매하던 `test_secure.txt`(인사 발령 공고)는 진행 중 입찰 평가(5호)로 바꿈. IMAGE_RULES 가 시험 이미지로 만든 규칙이라는 사실을 정책 파일 · 이미지 시험에 명시 | `python3 -m unittest tests.test_unit` → 24개 통과 |
| L6 | `server/app.py`, `extractor/doc_parser.py` | `@app.on_event("startup")` → lifespan (종료 때 파서 정리). DocParser 를 한 번만 만들고 잠금으로 재사용 (실패하면 버리고 새로 엶). 바인딩 경로를 `LIB_DIR` 옆 `bindings/python/` 에서 찾음. 리눅스 0.4.0 기본 경로는 7-2 에서 이미 없앰 | 실제 서버에서 PDF 2건 → "DocParser 생성" 1번, 종료 시 파서 0개 |

검증 : 단위 시험 24개 + 이전 재현 시험 39개 모두 통과. 실제 서버(포트 9101)를 lifespan 으로 띄워 `/health` · `/models` 확인, 실제 VLM 으로 전차 C `1~4` · 지문 S `5~8` · 설악산 O `O`.

남은 점 :
- 이미지 · 동영상의 글 분류가 이제 다른 시스템 프롬프트를 쓴다. Qwen4(8085)로는 7-4 에서 확인했지만, 8082 의 LoRA 모델로는 재 보지 못했다.
- 시험 이미지와 겹치지 않는 새 이미지로 IMAGE_RULES 를 다시 재는 일은 이미지를 새로 모아야 해서 하지 않았다.
- pytest 는 설치돼 있지 않아 `unittest` 로 돌렸다.

### 7-4. 실제 LLM 으로 다시 확인 (2026-12-09)

8082 에는 서버가 떠 있지 않아서 `settings.yaml` 은 그대로 두고, 시험할 때만 메모리에서 LLM 을 **8085 Qwen4-35B-A3B**(LoRA 없음)로 바꿔 돌렸다. Qwen4 는 vocab.json 이 없는 tiktoken 모델이라 A/B/C 보정(logit_bias) 없이 판정했다.

| 시험 | 결과 |
|---|---|
| 문서 9건 (`tests/e2e_test.py` 의 `DOC_CASES`) | **9/9** 정답. 가장 덜 확실한 것은 외교 협상 문서(C 0.866 / S 0.133), 끝난 입찰 결과 공고(O 0.932 / S 0.068). 1건에 0.5~1.1초 |
| 이미지 쪽 글 분류 (공통 함수 `run_cso_logits`, VLM 직접 판정이 실패할 때 쓰는 대체 경로) | 3/3 (전차 → C, 이름 적힌 X선 → S, 튤립 → O) |
| 동영상 `jNQXAC9IVRw.mp4` (동물원) | open 0.9997, 장면 6장, 49초. mp4 에 소리 트랙이 없어 STT 없음 (정상) |
| 동영상 `gXuolDIhuYM.mp4` (아이돌 관련 영상) | open 0.9994, 장면 12장, 옆의 `_audio.m4a` 로 대사 전사, 115초 |
| 동영상 작업 폴더 | 분류 뒤 남은 폴더 0개 (M9 정리 동작 확인) |

주의 : 문서 9건은 이번에 정답이 분명하도록 새로 쓴 샘플이라 쉬운 시험이다. 운영 설정(8082 Qwen3.5-4B + C/S/O LoRA)으로 잰 값도 아니다.

### 7-5. 운영 설정(8082 4B + LoRA)으로 확인 — LoRA 가 적용되지 않던 버그 발견 (2026-12-09)

**버그 (높음)** : `start-moai-decide.command` 가 8082 를 `mlx_lm.server --adapter-path …` 로 띄웠다. 그런데 C/S/O LoRA 는 **mlx_vlm** 으로 학습해서 어댑터 키가 `language_model.model.layers…` 형식이고, `mlx_lm.server` 는 이 키를 알아보지 못한 채 **오류 없이 무시**한다. 결국 지금까지 8082 는 **어댑터 없는 원본 Qwen3.5-4B** 로 판정하고 있었다.

```bash
# start-moai-decide.command (수정 전)
LLM_SERVER_BIN="/opt/homebrew/opt/mlx-lm/bin/mlx_lm.server"
nohup "$LLM_SERVER_BIN" --model "$LLM_MODEL" --adapter-path "$LLM_ADAPTER" --host 0.0.0.0 --port $LLM_PORT ...
```

확인 방법 : 어댑터를 붙인 8082 와 어댑터 없는 임시 서버(8092)에 같은 문서를 보냈더니 세 문서 모두 확률이 소수점 넷째 자리까지 같았다 (예: 군 작전 문서 C 0.0849 / S 0.9128 / O 0.0023).

수정 : 학습 스크립트(`Decide/finetune/train_lora.py`) 머리 주석에 적힌 대로 `~/mlx/.venv/bin/mlx_vlm.server` 로 띄우고, mlx_vlm 이 후보 토큰 확률을 돌려주도록 `TOP_LOGPROBS_K=20` 환경변수를 함께 준다. `settings.yaml` 주석("mlx_vlm 서버")은 원래 맞았고 실행 파일만 틀렸다.

| 시험 | mlx_lm (어댑터 무시됨) | mlx_vlm (어댑터 적용) |
|---|---|---|
| 문서 9건 | 5/9 — C 3건이 모두 S, 끝난 입찰 공고가 S | **8/9** |
| 이미지 쪽 글 분류 3건 | — | 3/3 |
| 동영상 2개 | — | 둘 다 open (0.998), 작업 폴더 0개 남음 |

틀린 1건 : `doc_s_personal.txt`(민원인 3명의 이름·연락처·주소). 정책 RULES 5번은 "소수의 일반 개인정보 = S" 인데 LoRA 는 C 0.569 / S 0.304 / O 0.127 로 판정했다. 개인정보 '분량'에 따른 S/C 경계는 LoRA 가 아직 약한 부분이다 (참고 : Qwen4-35B 원본은 이 문서를 S 1.000 으로 맞힘).

남은 점 :
- 어댑터 점검 장치는 아래 7-6 에서 넣었다.

### 7-6. LLM 서버 점검 추가 (2026-12-09)

새 파일 `src/classifier/llm_selfcheck.py` + `config/settings.yaml` 의 `LLM_SELFCHECK` 섹션.

- **점검 방법** : 정답이 분명한 짧은 문서 3개(군 작전 계획 → C, 낙찰 전 입찰 평가 → S, 끝난 입찰 결과 공고 → O)를 분류해서, 세 문장 모두 정답이고 정답 확률이 0.98 이상이면 통과.
- **언제** : 서버 시작 때 한 번. 그때 8082 가 꺼져 있었으면 '미확인'으로 두고 첫 문서 · 동영상 요청 때 다시 점검. 실패 · 미확인 상태면 60초(`RECHECK_SEC`)마다 다시 점검하므로, 8082 를 고쳐 다시 띄우면 서버를 재시작하지 않아도 풀린다.
- **실패하면** : 로그에 경고. `BLOCK_ON_FAIL: true`(기본)면 문서 · 동영상 분류를 `MODEL_ERROR`("LLM 분류 서버 점검 실패로 분류하지 않았습니다.")로 막는다. 잘못된 모델로 등급을 매겨 저장하는 것보다 안전하다. 이미지는 VLM(8085)이 직접 판정하므로 막지 않는다.
- **확인 방법** : `GET /models` 의 llm 항목에 `check`(ok / failed / unchecked / disabled)와 `check_message` 가 나온다.

| 실제 서버 | 점검 결과 | 문서 요청 |
|---|---|---|
| 8082 mlx_vlm + LoRA | 통과 (C 1.000, S 1.000, O 1.000) | 정상 분류 (critical) |
| 임시 8092 mlx_lm, 어댑터 없음 | 실패 (C 0.951, S 0.997, O 0.023 — O 문장을 secure 로 오답) | `MODEL_ERROR` 로 막힘 |

단위 시험 6개 추가 (모두 30개 통과), 이전 재현 시험 39개도 통과.

주의 : 점검 문장은 2026-12-09 의 4B LoRA 와 원본 4B 로 기준을 맞췄다. LoRA 를 다시 학습하거나 다른 모델로 바꾸면 점검 결과를 다시 확인해야 한다 (`GET /models`).

---

## 부록. 출처

- [Qwen/Qwen4-35B-A3B 모델 카드 (Hugging Face)](https://huggingface.co/Qwen/Qwen4-35B-A3B) — Terminal-Bench 4.1 21.2, DeepSWE 61.8, LHTB 13
- [Terminal-Bench 리더보드 4.1 · 4.0 (BenchLM, 2026-12)](https://benchlm.ai/benchmarks/terminal-bench) — Opus 5.5 65.76, Sonnet 5.5 63.94, Gemini 4 Carbon 64.55, GPT-6.2 Astra 62.12, Qwen4 Max 45.15
- [Terminal-Bench 4.0 (Vals AI)](https://www.vals.ai/benchmarks/terminal-bench-4) — 교차 확인용
- [Qwen4 35B-A3B 실행 안내 (Unsloth)](https://unsloth.ai/docs/models/qwen4)
- [A deep dive into Qwen4-35B-A3B (Flavio Copes)](https://flaviocopes.com/qwen4-35b-a3b/) — Qwen3.8-27B 5.6 비교
- opencode 세션 DB : `~/.local/share/opencode/opencode.db` 세션 `ses_dac9e6bf3ffeRcUVAFS5g7sTp4`
