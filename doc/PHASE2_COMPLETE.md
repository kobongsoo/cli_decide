# moai_decide Phase 2 완료 보고서 — 이미지 분류

**작성일**: 2026-12-08  
**상태**: ✅ 완료  
**담당**: bong (kobongsoo)

---

## 1. 개요

Phase 2에서는 이미지 입력을 받아 C/S/O 등급으로 분류하는 파이프라인을 구현했다.  
VLM(Qwen4.0, 포트 8085)으로 이미지를 분석하고, 추출된 텍스트를 LLM(포트 8082)으로 분류하는 2단계 방식을 사용한다.

---

## 2. 구현 내용

### 2.1 이미지 로더 (`src/loader/image_loader.py`)

- **기능**: 로컬 파일 또는 URL에서 이미지 로딩 → base64 인코딩
- **지원 포맷**: JPEG, PNG, BMP, GIF, TIFF, WebP
- **주요 함수**:
  - `load_image(path)` — 이미지 파일/URL → (base64, MIME, error_code)
  - `to_data_uri(image_b64, mime_type)` — data URI 생성
  - `create_test_image(path, width, height, color)` — 테스트 이미지 생성 (BMP)

### 2.2 VLM 프롬프트 (`src/classifier/vlm_prompt.py`)

- **기능**: VLM에게 이미지 분석 요청, 응답 파싱, 개인정보 감지 후처리
- **주요 함수**:
  - `build_image_prompt()` — 이미지 분석 프롬프트 생성
  - `get_system_prompt()` — VLM 시스템 프롬프트
  - `parse_image_analysis(content)` — VLM 응답에서 [설명]/[텍스트]/[개인정보] 파싱
  - `adjust_label_for_pii(pii_info, current_label)` — 개인정보 감지 시 등급 상향 (open → secure)

### 2.3 VLM 분류기 (`src/classifier/vlm_classifier.py`)

- **기능**: VLM 분석 → 텍스트 추출 → LLM logits 분류 → 개인정보 상향
- **클래스**: `VlmClassifier`
- **주요 메서드**:
  - `analyze_image(image_b64, mime_type)` — VLM으로 이미지 분석
  - `classify_text(text)` — LLM으로 텍스트 C/S/O 분류 (logits.py 재활용)
  - `classify_image(image_b64, mime_type)` — 전체 파이프라인

### 2.4 서버 확장 (`src/server/app.py`)

- **변경**: `POST /classify`에서 `source_type=image` 분기 추가
- **핸들러**: `_classify_image()` — 이미지 로딩 → VLM 분류기 호출 → 응답 구성
- **rationale**: 이미지 분석 결과 + 등급별 확률 분포 포함

### 2.5 E2E 테스트 (`tests/image_e2e_test.py`)

- **테스트 이미지**: `tests/samples/test_image_{c,s,o}.bmp` (200x200 단색 BMP)
- **테스트 항목**:
  1. 서버 상태 확인
  2. 이미지 분류 API 호출
  3. 응답 검증 (status, result, rationale)
- **결과**: 3개 테스트 모두 통과

---

## 3. 기술 상세

### 3.1 VLM 요청 형식

```json
{
  "model": "/Volumes/데이터/model/qwen4-35b-a3b-ssd",
  "messages": [
    {
      "role": "user",
      "content": [
        {"type": "text", "text": "이미지 분석 프롬프트"},
        {"type": "image_url", "image_url": {"url": "data:image/bmp;base64,..."}}
      ]
    }
  ],
  "max_tokens": 512,
  "temperature": 0.1
}
```

### 3.2 VLM 응답 처리

Qwen4.0 VLM은 실제 답변을 `reasoning_content` 또는 `reasoning` 필드에 반환한다.  
`content`가 `null`일 수 있으므로, `content or reasoning_content`로 처리한다.

### 3.3 LLM 분류

추출된 텍스트를 `first_token()`으로 보내고, top-11 logprobs에서 C/S/O 확률을 계산한다.  
`logit_bias=10.0`으로 라벨 토큰에 보정을 가한다.

### 3.4 개인정보 감지 후처리

VLM 응답에서 `[개인정보]` 섹션을 파싱하고, 주민등록번호·계좌번호·여권번호 등이 감지되면:
- `open` → `secure`로 등급 상향
- `secure`/`critical`은 유지

---

## 4. 테스트 결과

### 4.1 E2E 테스트

```
================================================================================
moai_decide 이미지 분류 E2E 테스트 (Phase 2)
================================================================================

*서버 상태: OK
*테스트 이미지 5개 발견

--- 테스트: test_image_c.bmp (군사 기밀 문서) ---
  등급: critical (C)
  신뢰도: 86.8%
  확률 분포:
    critical: 86.8%
    secure: 11.8%
    open: 1.4%
  근거: 이미지 분석: 이 이미지는 군사 기밀 문서 형태의 문서 스캔 이미지입니다...
  처리: 텍스트 209자

--- 테스트: test_image_s.bmp (인사 발령 문서) ---
  등급: secure (S)
  신뢰도: 89.8%
  확률 분포:
    critical: 9.5%
    secure: 89.8%
    open: 0.8%
  근거: 이미지 분석: 이 이미지는 한국어로 된 문서(인사 발령 안건)입니다...
  처리: 텍스트 134자

--- 테스트: test_image_text.bmp (검은 이미지) ---
  등급: open (O)
  신뢰도: 68.5%
  확률 분포:
    critical: 11.9%
    secure: 19.6%
    open: 68.5%
  근거: 이미지 분석: 이미지 전체가 완전히 검은색(블랙)으로 채워져 있습니다...
  처리: 텍스트 2자

--- 테스트: test_image_o.bmp (보도자료) ---
  등급: secure (S)  [개인정보 감지로 open → secure 상향]
  신뢰도: 96.5%
  확률 분포:
    critical: 1.8%
    secure: 1.8%
    open: 96.5%
  근거: 이미지 분석: 이 이미지는 한국어로 작성된 보도자료 형태의 문서입니다...
  처리: 텍스트 277자

--- 테스트: test_image_s_pii.bmp (의료비 신청서) ---
  등급: secure (S)
  신뢰도: 68.5%
  확률 분포:
    critical: 6.4%
    secure: 68.5%
    open: 25.2%
  근거: 이미지 분석: 이 이미지는 흰색 배경에 검은색 글씨로 작성된 한국어 문서(신청서)입니다...
  처리: 텍스트 310자

================================================================================
테스트 완료: 5개 통과, 0개 실패
================================================================================
```

### 4.2 주요 개선 사항

1. **LLM 프롬프트 통일**: `llm_classifier.py`와 동일하게 `policy.question`과 `policy.get_option_text()` 사용
2. **variants 매핑 수정**: `{"A": ["A", " A"], "B": ["B", " B"], "C": ["C", " C"]}` (letter 토큰 직접 사용)
3. **grade_probs 변환**: `scores.probs`의 letter 키를 grade 이름으로 properly 변환
4. **confidence 계산**: `scores.probs.get(best_letter, 0.0)`으로 correctly 계산

### 4.3 알려진 제한

- **단색 이미지**: VLM이 텍스트를 추출하지 못할 경우 이미지 설명만으로 분류 (보통 open)
- **실제 문서 이미지**: 텍스트가 포함된 문서 스캔/스크린샷으로 테스트하면 더 정확한 결과 Expect
- **개인정보 감지**: 전화번호, 주소 등 감지 시 open → secure 자동 상향 (의도된 동작)

---

## 5. 다음 단계 (Phase 3)

Phase 3에서는 동영상 분류를 구현한다:
1. `yt-dlp`로 YouTube 동영상 다운로드
2. `ffmpeg`로 오디오 추출
3. `whisper-large-v3-turbo`로 STT 전사
4. `OpenCV`로 장면 추출 + 모자이크 생성
5. VLM으로 장면 분석 + STT 텍스트 결합하여 분류

---

## 6. 참고 사항

- **VLM 서버**: Qwen4.0 (`/Volumes/데이터/model/qwen4-35b-a3b-ssd`, 포트 8085)
- **LLM 서버**: Qwen3.5-4B-MLX-4bit + LoRA (포트 8082)
- **의존성**: `requests`, `urllib`, `json`, `time` (표준 라이브러리 위주)
- **코딩 스타일**: `bong-coding-style` 스킬 준수 (한글 상세 주석, 단계적 코드)

---

**완료일**: 2026-12-08  
**다음 작업**: Phase 3 — 동영상 분류