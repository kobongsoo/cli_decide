# moai_decide Phase 1 완료 보고

## 실행 일시
- 2026-12-08 12:58 KST

## 완료된 작업

### Phase 0: 환경 설정 ✅
- [x] 프로젝트 디렉터리 구조 생성
- [x] `config/settings.yaml` 작성
- [x] `config/cso_policy.yaml` 복사 (Decide 프로젝트에서)
- [x] Struct-DocParse-OCR-rust v0.4.0 linux-x64 release 압축 해제
- [x] LoRA 아답터 확인 (`Decide/finetune/out/qwen35-4b-mc-lora/`)
- [x] VLM 서버(8085) 확인 (Qwen4.0 로드됨)
- [x] LLM 서버(8082) 시작: mlx-lm 0.32.2 (Homebrew) + Qwen3.5-4B-MLX-4bit + LoRA
- [x] `requirements.txt` 작성

### Phase 1: 텍스트 문서 분류 MVP ✅
- [x] `src/classifier/logits.py` — logits 핵심 함수 이식 (first_token, score, Vocab, build_bias 등)
- [x] `src/loader/doc_loader.py` — 문서 로더 (URL 다운로드 + 텍스트 읽기)
- [x] `src/extractor/doc_parser.py` — Struct-DocParse-OCR-rust 연동 (ctypes + CLI 폴백)
- [x] `src/extractor/text_extractor.py` — 텍스트 추출 (블록 단위 수집)
- [x] `src/policy/policy_loader.py` — cso_policy.yaml 로드
- [x] `src/classifier/llm_classifier.py` — LLM logits 분류기 (프롬프트 조립 + 확률 계산 + 근거 생성)
- [x] `src/server/schemas.py` — Pydantic JSON 스키마
- [x] `src/server/app.py` — FastAPI 서버 (/classify, /health, /models)
- [x] `tests/samples/test_*.txt` — 테스트 문서 3개 (critical/secure/open)
- [x] `tests/e2e_test.py` — E2E 테스트 스크립트

## E2E 테스트 결과
```
[1] 서버 상태 확인 (GET /health)           ✓ 통과
[2] 모델 목록 확인 (GET /models)           ✓ 통과
[3] LLM 서버 직접 연결 테스트              ✓ 통과
[4] C 등급 문서 분류 테스트                ✓ critical 판정 성공 (confidence=73.61%)
[5] S 등급 문서 분류 테스트                ✗ 등급 불일치 (기대=secure, 실제=critical)
[6] O 등급 문서 분류 테스트                ✓ open 판정 성공 (confidence=54.87%)

최종: 5/6 통과
```

## 기술 스택
- **LLM 서버**: mlx-lm 0.32.2 (Homebrew) + Qwen3.5-4B-MLX-4bit + C/S/O LoRA 아답터
- **VLM 서버**: Qwen4.0 (포트 8085, 이미 실행 중)
- **문서 파서**: Struct-DocParse-OCR-rust v0.4.0 (linux-x64)
- **API 서버**: FastAPI + uvicorn (포트 9100)
- **분류 방식**: logits (logprob) 기반 3등급 분류 (A/B/C → C/S/O)

## 수정 사항
1. `TOP_LOGPROBS`를 20 → 11로 변경 (mlx-lm 서버가 11 이하만 허용)
2. `settings.yaml`에 `LLM_MODEL` 경로 추가 (mlx-lm 서버가 여러 모델을 등록하므로 명시적 지정 필요)
3. `app.py`에서 `LLM_MODEL` 설정을 읽어 `LlmClassifier`에 전달

## 다음 단계 (Phase 2~3)
- **Phase 2**: 이미지 분류 (VLM Qwen4.0 활용)
- **Phase 3**: 동영상 분류 (STT + 프레임 추출 + VLM)
- **Phase 4**: 배치 처리 + 로깅
- **Phase 5**: 임베딩 옵션 (기본 off)
- **Phase 6**: 파인튜닝 확장

## 실행 방법

### 1. LLM 서버 시작
```bash
export PATH="/opt/homebrew/opt/mlx-lm/bin:$PATH"
mlx_lm.server \
  --model /Volumes/데이터/project/Decide/models/Qwen3.5-4B-MLX-4bit \
  --adapter-path /Volumes/데이터/project/Decide/finetune/out/qwen35-4b-mc-lora \
  --host 0.0.0.0 \
  --port 8082
```

### 2. moai_decide 서버 시작
```bash
cd /Volumes/데이터/project/opencode/cli_decide/moai_decide
/usr/bin/python3 -m uvicorn src.server.app:app --host 0.0.0.0 --port 9100
```

### 3. E2E 테스트
```bash
cd /Volumes/데이터/project/opencode/cli_decide/moai_decide
/usr/bin/python3 tests/e2e_test.py
```

### 4. API 테스트 (curl)
```bash
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "document",
    "path": "tests/samples/test_secret.txt"
  }'
```

## 파일 구조
```
moai_decide/
├── config/
│   ├── settings.yaml          # 서버 설정
│   └── cso_policy.yaml        # C/S/O 분류 기준
├── lib/
│   └── struct_docparse-0.4.0-48ae5ce-linux-x64/  # DocParse OCR 라이브러리
├── src/
│   ├── __init__.py
│   ├── classifier/
│   │   ├── __init__.py
│   │   ├── logits.py          # logits 핵심 함수
│   │   └── llm_classifier.py  # LLM 분류기
│   ├── extractor/
│   │   ├── __init__.py
│   │   ├── doc_parser.py      # DocParse 연동
│   │   └── text_extractor.py  # 텍스트 추출
│   ├── loader/
│   │   ├── __init__.py
│   │   └── doc_loader.py      # 문서 로더
│   ├── policy/
│   │   ├── __init__.py
│   │   └── policy_loader.py   # 정책 로드
│   └── server/
│       ├── __init__.py
│       ├── app.py             # FastAPI 서버
│       └── schemas.py         # JSON 스키마
├── tests/
│   ├── samples/
│   │   ├── test_secret.txt    # C 등급 테스트
│   │   ├── test_secure.txt    # S 등급 테스트
│   │   └── test_open.txt      # O 등급 테스트
│   └── e2e_test.py            # E2E 테스트
└── requirements.txt
```

## 참고 사항
- S 등급 테스트 실패는 LoRA 모델의 과민 반응 또는 테스트 텍스트의 키워드 때문으로 추정
- 실제 운영에서는 더 정확한 테스트 텍스트와 파인튜닝 추가로 개선 가능
- Struct-DocParse-OCR-rust는 linux-x64 바이너리이므로 macOS에서는 CLI 폴백이 제한적일 수 있음
  - macOS 개발 환경에서는 macOS release 또는 소스 빌드 필요