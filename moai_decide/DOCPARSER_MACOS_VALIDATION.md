# DocParse macOS 검증 보고서

## 검증 일시
- 2026-12-08 13:15 KST

## 검증 대상
- **경로**: `/Volumes/데이터/project/Struct-DocParse-OCR-rust/dist/struct_docparse-0.7.0-1feb569-macos-arm64/`
- **버전**: 0.7.0+1feb569
- **플랫폼**: macOS arm64 (Apple Silicon)

## 검증 결과: 전체 통과

### 1. 바이너리 아키텍처 확인
| 파일 | 타입 | 상태 |
|------|------|------|
| `lib/sdp` | Mach-O 64-bit executable arm64 | 통과 |
| `lib/libstruct_docparse.dylib` | Mach-O dynamically linked shared library arm64 | 통과 |
| `lib/libpdfium.dylib` | Mach-O dynamically linked shared library arm64 | 통과 |
| `lib/libonnxruntime.dylib` | Mach-O dynamically linked shared library arm64 | 통과 |

### 2. sdp CLI 동작 확인
```bash
$ ./sdp version
0.7.0 blocks=11 chunk=2 ocr=ppocrv6-tiny-det+ko-ppocrv5-mobile-rec/1 (abi 1)
```
- 정상 동작 (exit 0)
- OCR 모델 포함: PP-OCRv6-tiny-det + Korean PP-OCRv5-mobile-rec

### 3. 문서 파싱 테스트

#### 3.1 텍스트 파일 (.txt)
- **입력**: `/tmp/test_parse.txt` (한글 보고서)
- **결과**:
  - format: `legacy`
  - raw_text: 142자 추출
  - blocks: 0개 (legacy 형식은 블록 없음)
- 통과

#### 3.2 DOCX 파일
- **입력**: `Decide/finetune/ipynb/sample_docs/02_...docx` (회의록)
- **결과**:
  - format: `docx`
  - title: 정상 추출
  - blocks: **19개** (paragraph, heading, table 등 구조화)
  - 예시 블록:
    - `[paragraph]` 하람시 공공도서관 통합 전산시스템 고도화 용역 제안서 평가 회의록
    - `[paragraph]` 일시: 2026. 11. 24.(화) 13:30~16:40
    - `[table]` 표 데이터 정상 추출
- 통과

#### 3.3 PDF 파일
- **입력**: `Parallels/AKD-736132317793.pdf` (영수증)
- **결과**:
  - format: `pdf`
  - pages: 1개
  - blocks: **35개** (heading, paragraph 등)
  - OCR: enabled=True (스캔 문서 대비)
- 통과

### 4. Python ctypes 래퍼 확인
- **래퍼 경로**: `bindings/python/struct_docparse.py`
- **import 테스트**: 통과
- **DocParser 생성**: 통과 (`libstruct_docparse.dylib` 로드 성공)
- **파싱 테스트**:
  - TXT: 통과 (legacy 형식)
  - DOCX: 통과 (19개 블록 추출)
- **OCR 옵션**: `{"ocr": {"enabled": True, "mode": "inline"}}` 정상 동작

### 5. OCR 모델 확인
- **감지 모델**: PP-OCRv6-tiny-det
- **인식 모델**: Korean PP-OCRv5-mobile-rec
- **위치**: `lib/models/ocr/`
- **상태**: 준비 완료

## moai_decide 연동 업데이트

### 수정된 파일
1. **`config/settings.yaml`**
   - `DOCPARSER.LIB_DIR`를 macOS v0.7.0 경로로 변경
   - 기존: `.../release/v0.4.0`
   - 신규: `.../dist/struct_docparse-0.7.0-1feb569-macos-arm64/lib`

2. **`src/extractor/doc_parser.py`**
   - `_DEFAULT_LIB_DIR`: macOS v0.7.0 경로로 변경
   - `_DEFAULT_BINDING_PATH`: macOS v0.7.0 ctypes 래퍼 경로로 변경
   - DLL 파일 이름 목록에 `libstruct_docparse.dylib` 추가 (macOS 지원)

### 검증 명령어
```python
# ctypes 래퍼 테스트
from struct_docparse import DocParser

with DocParser("/path/to/libstruct_docparse.dylib", {"ocr": {"enabled": True}}) as parser:
    doc = parser.parse("/path/to/document.docx")
    print(f"blocks: {len(doc['blocks'])}")
```

## 결론

**Struct-DocParse-OCR-rust v0.7.0 macOS-arm64 release가 완전히 동작합니다.**

- sdp CLI 정상 동작
- PDF/DOCX/TXT 파싱 모두 성공
- Python ctypes 래퍼 정상 동작
- OCR 모델 (한글 지원) 준비 완료
- moai_decide 연동 경로 업데이트 완료

**Phase 1의 기술 부채(DocParse macOS 미지원)가 해결되었습니다.**

이제 moai_decide 서버는 macOS에서 PDF/DOCX 문서를 실제로 파싱하고 분류할 수 있습니다.
