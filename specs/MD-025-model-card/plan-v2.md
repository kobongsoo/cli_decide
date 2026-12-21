# Implementation Plan: MD-025 AI 모델 카드 · 데이터 처리 고지 자동 생성

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **판**: v2(확인 질문 답 반영, spec-v2.md 기준) · **백로그 ID**: MD-025 · **스펙**: `spec.md`

## Summary
`src/server/model_card.py` 가 ① 서버 상태(`_current_models()` · `/models` 의 점검 정보 · `_g_policy_registry.snapshot()` · `ENGINE_VERSION`) ② 사람이 쓰는 `config/model_card.yaml`(평가 수치 · 학습 데이터 · 고지 문구) ③ settings.yaml 의 나가는 주소 점검을 모아 카드 dict 를 만들고, `GET /models/card?format=json|html|md` 로 낸다. HTML 은 MD-015 리포트처럼 단일 파일(인라인 CSS · `html.escape`). 공수 **2~3MD**.

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2, PyYAML, 표준 `ipaddress` · `urllib.parse` (새 패키지 없음)
- **재사용**:
  - `src/server/app.py` — `_current_models()`(4596행 부근), `models()`(`GET /models`, `ModelInfo` role · name · base_url · loaded · check · backend), `get_policy_version()`(components · models · engine_version · unregistered_policy_files)
  - `src/policy/policy_version.py` — `lora_label`, `short_model_name`, `bundle_version`
  - `src/__init__.py` — `ENGINE_VERSION`
  - `src/server/report_n2sf.py` — 단일 HTML 렌더 방식(`html.escape(…, quote=True)`, 인라인 CSS)
  - `src/server/result_store.py` — 결과의 `models` 기록 → 지문이 처음 나온 날(갱신 이력, US3)
- **나가는 주소 후보**: settings `MODELS.*_BASE_URL`, STT · 임베딩 주소, `ASYNC` 콜백 허용 주소(MD-001), 그 밖에 `_URL` 로 끝나는 키를 모두 훑는다(키 이름 목록을 코드에 고정하지 않음)
- **테스트**: pytest — `tests/test_model_card.py`(새), 가짜 분류기 · 임시 settings · 임시 doc 폴더
- **성능 목표**: 1초 이내(모델 서버 `/health` 확인은 기존 `_is_model_server_up` 의 시간 상한 사용)

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml 설정 주도 | ✅ 새 `MODEL_CARD` 절(ENABLED=true · FILE · DOC_DIR · FORMATS). 수치 · 문구는 YAML |
| security.py 검사 | ✅ `format` 은 허용 목록만, 보고서 경로는 `DOC_DIR` 아래 파일 이름만(경로 구성 금지) |
| logits 확률 유지 | ✅ 판정 경로를 건드리지 않음(읽기 전용 엔드포인트) |
| 정책 지문(MD-006) | ✅ 지문은 기존 계산을 그대로 씀(FR-002). `model_card.yaml` 은 판정 기준이 아니므로 지문 구성 요소에 넣지 않고 `_unregistered_policy_files()` 제외 목록에 등록 |
| 비밀값 | ✅ 주소에서 userinfo · query · fragment 제거(FR-006) |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-21] MD-025 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml          # MODEL_CARD 절
│   └── model_card.yaml        # 새: 평가 수치 · 학습 데이터 · 고지 문구 (사람이 관리)
├── src/server/
│   ├── model_card.py          # 새: build_card · scan_outbound · check_evidence · render_html · render_md
│   ├── app.py                 # GET /models/card, _unregistered_policy_files 제외 목록
│   └── schemas.py             # ModelCardResponse(JSON)
└── tests/test_model_card.py   # 새
../doc/모델카드_사용설명서_20261221.md
```

## Phase 0: Research
1. settings.yaml 에서 주소가 들어가는 키 전수 조사(`*_URL` · `*_BASE_URL` · 콜백 허용 목록) → 훑기 규칙 확정.
   - **결과 (2026-12-21, T001)** : 저장소 `config/settings.yaml`(main `ca9280b`)에서 주소가 들어간 키는 `MODELS.LLM_BASE_URL`(localhost:8082) · `MODELS.VLM_BASE_URL`(localhost:8085) 둘, 목록은 `ASYNC.CALLBACK_ALLOW_HOSTS`(빈 목록). `SERVER.HOST`(0.0.0.0)는 받는 주소라 뺌. `SECURITY.BLOCK_PRIVATE_URLS`(bool) · `ASYNC.URL_HEAD_TIMEOUT_SEC`(숫자)는 이름에 URL 이 있어도 값이 글이 아니라 뺌. STT · 임베딩은 경로 · 모델 이름이라 주소 아님.
   - 확정 규칙 : `_URL` 로 끝나는 키의 글 값 + `://` 든 글 값(글 안에 섞인 주소도 골라냄) + `_HOSTS` · `_URLS` 로 끝나는 목록 항목. `SERVER.HOST` · `MODEL_CARD` 절 제외. 시험 `OutboundTest.test_scan_rules` 로 고정.
2. 고를 평가 수치 후보(doc/): 세부호수추정 · 텍스트판정API · 압축메일분류 · CAD표제란크롭 · 택소노미PoC 등 — 각 보고서의 "한 줄 결론" 절에서 수치와 측정 종류(실측 · 모의 · 합성셋)를 사람이 골라 YAML 에 적는다. 보고서가 모의 · 흉내 값이라고 밝힌 수치는 `kind: 모의`.
3. 일반 모델 카드 절 구성(모델 개요 · 용도 · 학습 데이터 · 평가 · 한계 · 데이터 처리 · 갱신) 확정. KOSA AI 제품 · 서비스 확인서나 고객 보안성검토 양식 중 먼저 확보되는 것에 절 대응표를 만든다(2026-12-21 확정). 학습 데이터 문구는 개발팀 초안 → 법무 검토 후 확정, 그 전에는 카드에 "법무 검토 전" 표시.

## Phase 1: Design

### data-model — `config/model_card.yaml`
```yaml
# [bong][2026-12-21] MD-025 모델 카드 — 사람이 관리. 수치는 보고서 원문 구절과 함께 적는다.
CARD_TITLE: "moai_decide 콘텐츠 등급 분류 엔진 모델 카드"
INTENDED_USE: "문서 · 이미지 · CAD · 음성 · 동영상의 C/S/O 등급 판정 보조. 최종 등급은 담당자 검토(MD-003)를 따른다."
TRAINING_DATA:
  - {model: "C/S/O LoRA", source: "…(법무 검토 후 확정)", customer_data: false}
EVALUATIONS:
  - name: "세부 호수 추정 정답률"
    value: "…"                 # 보고서에 적힌 값 그대로
    kind: "실측"               # 실측 | 모의 | 합성셋
    report: "세부호수추정_평가보고서_20261215.md"
    quote: "…"                 # 보고서 원문 구절 (FR-005 검사 대상)
LIMITATIONS:
  - "택소노미 판정은 운영 판정으로 채택하지 않음(최상위 적중 63~77%, 택소노미PoC_평가보고서_20261216.md)"
DATA_HANDLING:
  local_text: "분류할 문서 글 · 이미지를 이 서버 밖으로 보내지 않습니다."
  no_training_on_customer_data: true
```

### settings.yaml
```yaml
# [bong][2026-12-21] MD-025 모델 카드 (GET /models/card)
MODEL_CARD:
  ENABLED: true
  FILE: "config/model_card.yaml"
  DOC_DIR: "../doc"              # 평가 보고서 폴더 (파일 이름만 받음)
  FORMATS: ["json", "html", "md"]
```

### API · 계약
- `GET /models/card?format=json|html|md` → 200. `MODEL_CARD.ENABLED=false` 면 503. 잘못된 format 400.
- JSON: `{card_format: 1, generated_at, server_name, engine_version, policy_version, models: [{role, name, fingerprint, backend, loaded, check}], evaluations: [{…, verified: true|false, warning?}], training_data, limitations, data_handling: {statement, outbound: [{key, host, scope: loopback|private|public}], statement_auto: bool}, warnings: [...], history?: [...]}`
- 공인 주소가 있으면 `data_handling.statement` 는 YAML 문구 대신 "외부 주소가 설정돼 있어 자동 고지를 쓰지 않음" + `warnings`.

### quickstart 검증 절차
1. 기본 settings(모두 localhost) → `curl localhost:9100/models/card | jq .data_handling` → loopback 만, 고지 문구 있음
2. `curl 'localhost:9100/models/card?format=html' > card.html` → 브라우저에서 인쇄 미리보기
3. settings VLM 주소를 사설 IP로 → 다시 → `scope: private`
4. model_card.yaml 에 틀린 구절 하나 → `warnings` 에 그 항목

## Complexity Tracking
| 더한 복잡도 | 이유 | 버린 더 단순한 안 |
|---|---|---|
| 수치를 사람이 고르고 구절로 검증 | 보고서 숫자의 맥락(실측 · 모의)을 잃지 않게 | 보고서에서 숫자 자동 추출 → 잘못된 수치 · 모의 값이 실측처럼 나감 |
| 주소 자동 분류 | 설정과 고지 문구가 어긋나지 않게 | 고지 문구 고정 → 설정이 바뀌면 거짓 문구 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 카드 문구가 법적 효력처럼 읽힘 | 카드 머리에 "생성 시점 설정 기준 자동 생성" 표시, 고지 문구는 법무 검토 후 YAML 에 |
| 보고서 갱신 뒤 YAML 수치가 낡음 | FR-005 구절 검사 + 보고서보다 YAML 이 오래되면 경고 |
| 주소 훑기에서 빠진 키 | `_URL` 접미 규칙 + Phase 0 전수 조사 결과를 시험으로 고정 |
