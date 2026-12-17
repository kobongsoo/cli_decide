# Quickstart: MD-014 짧은 텍스트 실시간 등급 판정 API

- **작성일**: 2026-12-17 · **대상**: 생성형 AI 게이트 · DLP 연동 개발자
- 자세한 사용법 · 실측 예시는 `doc/텍스트판정API_사용설명서_20261217.md`, 지연 측정은 `doc/텍스트판정API_평가보고서_20261217.md`

## 1. 호출

```bash
curl -s -X POST http://<서버>:9100/classify/text \
  -H 'Content-Type: application/json' -H 'X-API-Key: <키>' \
  -d '{"text":"주민등록번호와 계좌 정보가 포함된 영업비밀 고객 목록입니다","context":"paste","client_ref":"dlp-0001"}'
```

| 요청 필드 | 필수 | 설명 |
|---|---|---|
| `text` | ✅ | 판정할 글. 원문 최대 `TEXT_API.MAX_INPUT_CHARS`(20,000자), LLM 은 앞 1,500자만 봄 |
| `context` | | `prompt` · `paste` · `email` · `other`(기본). 로그 · 지표용 (판정에는 안 씀) |
| `include_spans` | | 기본 `true`. 근거 키워드의 원문 위치를 돌려줌 |
| `client_ref` | | 호출 측 추적 ID (최대 128자, 서버 로그에 남음) |

응답 `result`: `code`(C/S/O) · `label` · `confidence` · `probs` · `primary_reason` · `detail` · `policy_item` · `keywords` · `spans[{keyword,start,end,in_judged_part}]` · `truncated` · `judged_chars` · `text_length` · `review_status` · `review_reason`. 바깥: `cached` · `policy_version` · `model_ms` · `elapsed_ms`.

- `spans` 위치는 **보낸 원문 기준 코드 포인트 인덱스**다 (`text[start:end] == keyword`). 서로 다른 키워드는 겹칠 수 있다(`영업비밀` 안의 `비밀`) → 합집합으로 가리면 된다.
- `truncated=true` 면 앞 `judged_chars` 글자만 판정했다. 뒤쪽 키워드도 `in_judged_part=false` 로 표시된다.

## 2. 오류 코드

| HTTP | `error.code` | 뜻 | 호출 측 권장 동작 |
|---|---|---|---|
| 400 | `TEXT_EMPTY` | 빈 글 · 공백 · 제어 문자만 | 보낼 내용이 없으므로 통과 |
| 400 | `TEXT_INVALID` | NUL 문자 포함 (이진 자료) | 기관 정책 (차단 권장) |
| 413 | `TEXT_TOO_LONG` | 원문이 `MAX_INPUT_CHARS` 초과 (`detail` 에 허용 길이) | 앞부분만 잘라 다시 보내거나 차단 |
| 401 | — | API 키 없음 · 틀림 | 설정 확인 |
| 404 | `TEXT_API_DISABLED` | `TEXT_API.ENABLED=false` | 문서 경로(`/classify`) 또는 차단 |
| 503 | `BUSY` | 동시 한도 대기 시간 초과 (헤더 `Retry-After`) | 아래 3절 |
| 503 | `MODEL_ERROR` | 분류기 없음 · LLM 점검 실패 · LLM 오류 | 차단 또는 경고 후 진행 (모르면 막음) |
| 504 | `MODEL_TIMEOUT` | LLM 이 `TIMEOUT_SEC`(3초) 안에 답하지 않음 | `MODEL_ERROR` 와 같게 |

## 3. BUSY 일 때 호출 측 권장 정책

- 서버는 몰리면 오래 붙잡지 않고 `QUEUE_WAIT_MS`(1500ms) 뒤 `BUSY` 를 돌려준다. 게이트가 사용자 작업을 오래 막지 않게 하기 위해서다.
- 권장: `Retry-After`(1초) 뒤 **한 번만** 다시 보내고, 또 `BUSY` 면 기관 정책을 따른다.
  - 보안 우선 기관: 차단 + "잠시 후 다시 시도" 안내
  - 업무 연속성 우선: 경고 후 진행 + 감사 로그 (DLP 쪽에서 남김)
- `GET /classify/text/stats` 의 `busy_rejects` · `miss_p95_ms` 로 감시하고, 거절이 늘면 `MAX_CONCURRENCY` · `QUEUE_WAIT_MS` 를 조정한다.

## 4. 검증 순서 (2026-12-17 실제로 한 것)

1. 단위: `cd moai_decide && .venv/bin/python -m unittest tests.test_text_api` (모델 없이, 32개)
2. 실서버 e2e: `.venv/bin/python tests/text_api_e2e_test.py --url http://127.0.0.1:9113 --api-key <키> --files-dir <허용 폴더> --server-log <로그> --db <결과 DB>` (15개 항목)
3. 평가셋: `.venv/bin/python tools/text_api_eval.py --url … --api-key … --out <폴더>` (159문항)
4. 부하: `.venv/bin/python tools/text_api_loadtest.py --url … --api-key … --concurrency 1,2,4,8 --n 200 --mode miss,hit --out <폴더>`
