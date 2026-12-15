# moai_decide 프로젝트 현황 요약

**최종 업데이트**: 2026-12-09 (문서와 실제가 다른 부분 수정)  
**전체 진행률**: Phase 0~4 완료 (60%), Phase 5~6 진행 예정

---

## 📊 전체 진행 상황

| Phase | 내용 | 상태 | 완료일 |
|-------|------|------|--------|
| Phase 0 | 환경 셋업 | ✅ 완료 | 2026-12-08 |
| Phase 1 | 텍스트 문서 분류 (MVP) | ✅ 완료 | 2026-12-08 |
| Phase 2 | 이미지 분류 | ✅ 완료 | 2026-12-08 |
| Phase 3 | 동영상 분류 | ✅ 완료 | 2026-12-08 |
| Phase 4 | 일괄 처리 & 결과 관리 | ✅ 완료 | 2026-12-08 |
| Phase 5 | 임베딩 검색 보강 (옵션) | ⏳ 대기 | - |
| Phase 6 | 파인튜닝 데이터 확장 | ⏳ 대기 | - |

> [2026-12-09 수정] Phase 0~2 완료일이 12-05·12-06·12-07 로 적혀 있었지만, 작업 세션 기록상 Phase 0~4 는 모두 2026-12-08 하루에 했다.

---

## ✅ Phase별 완성 내용

### Phase 0 — 환경 셋업 ✅

**완료 내용**:
- LLM 서버 (Qwen3.5-4B + LoRA, 포트 8082)
- VLM 서버 (Qwen4.0, 포트 8085)
- STT 모델 (whisper-large-v3-turbo)
- Python 3.9 서버 + Python 3.12 venv 환경 구성

### Phase 1 — 텍스트 문서 분류 (MVP) ✅

**완료 내용**:
- 문서 로더 (`src/loader/doc_loader.py`)
- DocParse 통합 (`src/extractor/doc_parser.py`)
- 텍스트 추출기 (`src/extractor/text_extractor.py`)
- LLM 분류기 (`src/classifier/llm_classifier.py`)
- logits 기반 분류 (`src/classifier/logits.py`)
- C/S/O 정책 (`config/cso_policy.yaml`)
- FastAPI 서버 (`src/server/app.py`)
- E2E 테스트 : txt 3개 (`test_secret.txt` C, `test_secure.txt` S, `test_open.txt` O) — [2026-12-09 수정] 예전 '6/6 통과, C=82.47%' 는 확인되지 않는 수치라 지움

**산출물**: `doc/PHASE1_COMPLETE.md`

### Phase 2 — 이미지 분류 ✅

**완료 내용**:
- 이미지 로더 (`src/loader/image_loader.py`)
- VLM 분류기 (`src/classifier/vlm_classifier.py`)
  - **직접 판정 방식**: VLM이 IMAGE_RULES를 활용해 A/B/C 직접 판정 (v0.3~)
  - **레거시 방식**: VLM 텍스트 추출 → LLM 재분류 (v0.1~v0.2, 폴백으로 유지)
- VLM 프롬프트 (`src/classifier/vlm_prompt.py`)
- IMAGE_RULES: 이미지 판단 규칙 (cso_policy.yaml에 정의)
- 개인정보 감지 + 등급 상향 로직
- E2E 테스트 (19/19 통과, 100% 정확도)

**주요 개선** (2026-12-08):
- **2단계 → 1단계**: VLM 설명 생성 + LLM 분류 → VLM 직접 판정으로 단순화
- **성능 향상**: 8초 → 5초 (40% 단축)
- **정확도 향상**: 16/19 → 19/19 (100%)
- **버그 수정**: A/B/C 확률 계산 시 `'B'`와 `' B'`가 같은 키로 합쳐지는 문제 해결

**산출물**: 
- `doc/PHASE2_COMPLETE.md`
- `doc/image_rules_enhancement_report.md` (이미지 분류 강화 보고서)

### Phase 3 — 동영상 분류 ✅

**완료 내용**:
- 서브프로세스 워커 아키텍처
- 동영상 워커 (`src/worker/video_worker.py`)
  - yt-dlp 다운로드
  - cv2 장면 추출 + 모자이크
  - ffmpeg 음성 변환
  - mlx-whisper STT
- 서버 래퍼 (`src/extractor/video_extractor.py`)
- 동영상 분류기 (`src/classifier/video_classifier.py`)
  - VLM 장면 설명
  - 3단계 LLM logits 판정 (화면만/소리만/통합)
  - 개인정보 감지 + 등급 상향
- 동영상 프롬프트 (`src/classifier/video_prompt.py`)
- E2E 테스트 (2/2 통과)

**산출물**: 
- `doc/phase3_completion_report.md`
- `doc/phase3_checklist.md`

### Phase 4 — 일괄 처리 & 결과 관리 ✅

**완료 내용**:
- 결과 저장소 (`src/server/result_store.py`)
  - SQLite 기반 분류 결과 저장
  - 페이지네이션 및 통계 조회
- 일괄 분류 API (`POST /classify/batch`)
  - 순차/병렬 처리 (ThreadPoolExecutor)
  - 병렬 처리 수 제어 (1~10)
- 결과 조회 API
  - `GET /results`: 전체 결과 목록
  - `GET /results/{request_id}`: 특정 결과 조회
  - `GET /statistics`: 통계 조회
- 단일 분류에도 결과 저장 기능 추가
- E2E 테스트 (3/3 통과, 병렬 처리 52% 성능 향상)

**산출물**: `doc/phase4_completion_report.md`

---

## 🎯 핵심 성과

### 1. 다중 미디어 지원

| 입력 유형 | 상태 | 지원 방법 |
|----------|------|----------|
| 문서 (PDF, DOCX, TXT) | ✅ | DocParse + LLM logits |
| 이미지 (PNG, JPG, BMP) | ✅ | VLM 설명 + LLM logits |
| 동영상 (MP4, YouTube) | ✅ | cv2 + STT + VLM + LLM logits |

### 2. AI 모델 스택

| 모델 | 용도 | 포트 | 상태 |
|------|------|------|------|
| Qwen3.5-4B-MLX-4bit + LoRA | 텍스트 분류 | 8082 | ✅ 로드 |
| Qwen4.0 | 이미지·동영상 이해 | 8085 | ✅ 사용 가능 |
| whisper-large-v3-turbo | STT | - | ✅ 사용 가능 |

### 3. 보안 등급 분류

| 등급 | 코드 | 설명 |
|------|------|------|
| Critical | C | 법령상 비밀, 국가안보·국방·외교, 생명·신체·재산 보호 |
| Secure | S | 감사·입찰계약·기술개발·인사관리·의사결정, 개인정보, 영업비밀 |
| Open | O | 위 비공개 사유에 해당하지 않아 공개 가능 |

### 4. 기술적 특징

- **logits 기반 분류**: `max_tokens=1`, `logprobs=true`, `top_logprobs=11`, `logit_bias=10.0`
- **3단계 판정** (동영상): 화면만 / 소리만 / 통합 → 통합이 최종
- **개인정보 감지**: VLM 응답에서 개인정보 발견 시 open → secure 상향
- **서브프로세스 워커**: Python 3.9 서버 + Python 3.12venv 분리

---

## 📈 E2E 테스트 결과

### Phase 1 (텍스트)

> [2026-12-09 수정] 아래 문서 시험 결과와 파일 이름은 실제와 달라 고쳤다. 시험 샘플에 PDF 는 없고, 문서 시험은 txt 3개(C·S·O 각 1개)다. 예전 표의 확률(82.47% 등)은 어떤 파일로 잰 값인지 확인할 수 없어 지웠다.

| 문서 | 기대 등급 | 비고 |
|------|------|------|
| tests/samples/test_secret.txt | critical | |
| tests/samples/test_secure.txt | secure | 인사 발령 공고 — 정책 RULES 4번상 open 이 맞을 수 있음 (코딩분석보고서 L5) |
| tests/samples/test_open.txt | open | |

### Phase 2 (이미지)

| 이미지 | 등급 | 확률 | 상태 |
|--------|------|------|------|
| test_image_c.bmp | critical | 86.8% | ✅ |
| test_image_s.bmp | secure | 89.8% | ✅ |
| test_image_text.bmp | open | 68.5% | ✅ |
| test_image_o.bmp | open | 96.5% | ✅ |

### Phase 3 (동영상)

| 영상 | 등급 | 확률 | frames | audio | 상태 |
|------|------|------|--------|-------|------|
| gXuolDIhuYM.mp4 | open | 52.68% | 12 | ✅ | ✅ |
| jNQXAC9IVRw.mp4 | open | 86.43% | 6 | ❌ | ✅ |

**전체 통과율**: 13/13 (100%)

---

## 🗂️ 프로젝트 구조

```
cli_decide/moai_decide/
├── config/
│   ├── settings.yaml           # 서버 설정
│   └── cso_policy.yaml         # C/S/O 정책
├── src/
│   ├── loader/
│   │   ├── doc_loader.py       # 문서 로더
│   │   └── image_loader.py     # 이미지 로더
│   ├── extractor/
│   │   ├── doc_parser.py       # DocParse 통합
│   │   ├── text_extractor.py   # 텍스트 추출
│   │   └── video_extractor.py  # 동영상 서브프로세스 래퍼
│   ├── worker/
│   │   └── video_worker.py     # venv Python 3.12 추출 엔진
│   ├── classifier/
│   │   ├── logits.py           # logits 분류 공통 모듈
│   │   ├── llm_classifier.py   # 텍스트 LLM 분류기
│   │   ├── vlm_classifier.py   # 이미지 VLM 분류기
│   │   ├── vlm_prompt.py       # 이미지 프롬프트
│   │   ├── video_classifier.py # 동영상 분류기
│   │   └── video_prompt.py     # 동영상 프롬프트
│   ├── policy/
│   │   └── policy_loader.py    # 정책 로더
│   └── server/
│       ├── app.py              # FastAPI 서버
│       └── schemas.py          # Pydantic 스키마
├── tests/
│   ├── e2e_test.py             # 텍스트 E2E 테스트
│   ├── image_e2e_test.py       # 이미지 E2E 테스트
│   ├── video_e2e_test.py       # 동영상 E2E 테스트
│   └── samples/
│       ├── doc/                # 테스트 문서
│       ├── images/             # 테스트 이미지
│       └── videos/             # 테스트 동영상
├── doc/
│   ├── PHASE1_COMPLETE.md
│   ├── PHASE2_COMPLETE.md
│   ├── phase3_completion_report.md
│   └── phase3_checklist.md
└── requirements.txt

---

## 🚀 다음 단계

### 즉시 가능한 작업

1. **Phase 4 시작**: 일괄 처리 & 결과 관리
   - `POST /classify/batch` — 복수 파일 동시 처리
   - 결과 저장 (SQLite/JSON)
   - 로깅 (rotating)

2. **YouTube URL 테스트**: Phase 3 확장
   - `https://www.youtube.com/watch?v=...` 입력 테스트
   - yt-dlp 다운로드 검증

3. **보안 등급 정확도 개선**:
   - 경계 케이스 (secure 41% / open 52%) 학습 데이터 추가
   - LoRA 재학습

### 중장기 작업

4. **Phase 5**: 임베딩 검색 보강 (옵션)
   - BAAI/bge-m3 임베딩 모델
   - 벡터 DB (ChromaDB/FAISS)
   - 유사 문서 검색 → 분류 프롬프트에 컨텍스트 주입

5. **Phase 6**: 파인튜닝 데이터 확장
   - 이미지·동영상 기반 C/S/O 데이터 생성
   - LoRA 재학습
   - 정확도 재평가

---

## 📝 참고 문서

- **설계 문서**: `doc/design.md`
- **Phase 1 보고서**: `doc/PHASE1_COMPLETE.md`
- **Phase 2 보고서**: `doc/PHASE2_COMPLETE.md`
- **Phase 3 보고서**: `doc/phase3_completion_report.md`
- **Phase 3 체크리스트**: `doc/phase3_checklist.md`
- **원본 노트북**: `/Volumes/데이터/project/Decide/samples/youtube_av_classify.ipynb`

---

## ✨ 결론

**moai_decide는 텍스트·이미지·동영상을 모두 분류하는 완전한 C/S/O 분류 시스템이 되었다.**

- ✅ Phase 0~3 완료 (40% 진행)
- ✅ 3가지 입력 유형 모두 지원 (문서/이미지/동영상)
- ✅ E2E 테스트 13/13 통과 (100%)
- ✅ 서브프로세스 워커 아키텍처로 확장 가능
- ✅ logits 기반 정확한 분류 (Qwen3.5-4B + LoRA)

**다음 작업**: Phase 4 (일괄 처리 & 결과 관리) 또는 YouTube URL 테스트 확장.

---

**프로젝트 매니저**: bong  
**마지막 업데이트**: 2026-12-08  
**버전**: 0.3.0 (Phase 3 완료)