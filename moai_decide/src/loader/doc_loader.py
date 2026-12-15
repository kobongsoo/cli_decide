#----------------------------------------------------------------------
# 문서 로더 — 로컬 파일 읽기 + HTTP/HTTPS URL 다운로드
# - 설치 : pip install requests  (또는 표준 라이브러리 urllib만 사용)
# - 실행 : from src.loader.doc_loader import load_document
# - 출처 : cli_decide/doc/design.md 4-2절 (입력 경로 처리 방식)
#----------------------------------------------------------------------
# 동작 흐름:
#   1) path가 http:// 또는 https://로 시작하면 → HTTP 다운로드
#   2) 그 외에는 로컬 파일로 간주하고 직접 읽기
#   3) YouTube URL이면 → yt-dlp로 다운로드 (Phase 3에서 구현, 현재는 미지원)
#----------------------------------------------------------------------

import os
import tempfile
import urllib.request
import uuid   # [bong][2026-12-09] 임시 파일 이름을 겹치지 않게 만들기 위해 추가
import urllib.error
from typing import Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 다운로드 최대 파일 크기 (bytes). settings.yaml의 MAX_DOWNLOAD_MB에서 읽어야 하지만
# Phase 1에서는 임시로 기본값만 둔다. (설정 파일 연동은 Phase 1-4에서)
DEFAULT_MAX_DOWNLOAD_BYTES:int = 500 * 1024 * 1024  # 500MB

# 임시 저장 디렉터리 기본값
DEFAULT_TMP_DIR:str = "/tmp/moai_decide"

# [bong][2026-12-09] 다운로드할 때 한 번에 읽는 크기 (1MB) => 큰 파일을 메모리에 통째로 올리지 않기 위해
DOWNLOAD_CHUNK_BYTES:int = 1024 * 1024

# [bong][2026-12-09] 텍스트 파일에서 읽을 최대 글자 수 (100만 자) => LLM 에는 앞 1500자만 쓰므로 넉넉한 상한
MAX_TEXT_READ_CHARS:int = 1_000_000


#------------------------------------------------------------------
# 경로가 URL인지 판별한다.
# -in : path = 'http://example.com/file.pdf' 또는 '/local/path/file.pdf'
# -out: bool = True면 URL, False면 로컬 파일
#----------------------------------------------------------------------
def is_url(path:str) -> bool:
    """경로가 http:// 또는 https:// URL인지 판별한다."""
    lower = path.lower()
    return lower.startswith("http://") or lower.startswith("https://")


#------------------------------------------------------------------
# YouTube URL인지 판별한다.
# -in : path = 'https://www.youtube.com/watch?v=...'
# -out: bool = True면 YouTube URL
#----------------------------------------------------------------------
def is_youtube_url(path:str) -> bool:
    """경로가 YouTube URL인지 판별한다."""
    lower = path.lower()
    return "youtube.com" in lower or "youtu.be" in lower


#------------------------------------------------------------------
# URL에서 파일을 다운로드하고 로컬 임시 경로를 돌려준다.
# -in : url = 'http://example.com/file.pdf'
# -option : tmp_dir = '/tmp/moai_decide' (임시 저장 디렉터리)
# -option : max_bytes = 500MB (최대 다운로드 크기)
# -out: Tuple[str, int, int] = (로컬 파일 경로, 파일 크기 bytes, 에러코드)
#        에러코드: 0=성공, 1001=다운로드 실패, 1002=용량 초과
#----------------------------------------------------------------------
def download_url(
    url:str,
    tmp_dir:str = DEFAULT_TMP_DIR,
    max_bytes:int = DEFAULT_MAX_DOWNLOAD_BYTES,
) -> Tuple[str, int, int]:
    """URL에서 파일을 다운로드하고 로컬 임시 경로를 돌려준다."""
    assert url, "url is empty"

    # 임시 저장 디렉터리가 없으면 생성
    os.makedirs(tmp_dir, exist_ok=True)

    # URL에서 파일명 추출 (경로의 마지막 부분)
    # 예) 'http://example.com/docs/report.pdf' → 'report.pdf'
    filename = url.split("/")[-1].split("?")[0]  # 쿼리 스트링 제거
    if not filename:
        # 파일명이 없으면 기본 이름 사용
        filename = "download"

    #==============================================================
    # [bong][2026-12-09] 임시 파일 이름을 겹치지 않게 + 안전하게 만듦 (M9)
    #   => 예전에는 URL 끝부분을 그대로 써서, 같은 이름(report.pdf)을 동시에 받으면 서로 덮어썼고
    #      '..' 같은 이름이면 tmp_dir 밖을 가리킬 수 있었다.
    #   => 영숫자·'.'·'_'·'-' 만 남기고, 앞에 고유값(uuid 8자리)을 붙인다.
    #   => 확장자는 남긴다 (문서 파서가 확장자로 형식을 판단하기 때문)
    #==============================================================
    safe_chars:list = []
    for char in filename:
        if char.isalnum() or char in (".", "_", "-"):
            safe_chars.append(char)
        else:
            safe_chars.append("_")   # 그 외 문자는 _ 로 대체
    safe_filename = "".join(safe_chars).lstrip(".")   # 앞의 '.' 제거 ('..' 같은 이름 방지)
    if not safe_filename:
        safe_filename = "download"
    unique_filename = f"{uuid.uuid4().hex[:8]}_{safe_filename[-100:]}"   # 예) '3f9a1c0b_report.pdf' (너무 긴 이름은 뒤 100자)

    # 로컬 저장 경로 구성
    local_path = os.path.join(tmp_dir, unique_filename)

    try:
        # HTTP 요청 보내기 (타임아웃 60초)
        req = urllib.request.Request(url, headers={"User-Agent": "moai_decide/0.1"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            # Content-Length 확인: 용량 초과 여부 판단 (서버가 알려준 경우에만)
            content_length = resp.headers.get("Content-Length")
            if content_length:
                size = int(content_length)
                if size > max_bytes:
                    # 용량 초과: 다운로드하지 않고 에러 반환
                    return "", size, 1002

            #==============================================================
            # [bong][2026-12-09] 조금씩(1MB) 읽으면서 크기를 재고, 한도를 넘으면 바로 중단 (M9)
            #   => 예전에는 resp.read() 로 전부 메모리에 올린 뒤 크기를 검사해서,
            #      Content-Length 가 없는 큰 파일이면 메모리를 다 쓸 수 있었다.
            #==============================================================
            total_bytes:int = 0
            with open(local_path, "wb") as f:
                while True:
                    chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break   # 다 읽음
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        break   # 한도 초과 → 아래에서 파일 지우고 오류
                    f.write(chunk)

            if total_bytes > max_bytes:
                os.remove(local_path)   # 받다 만 파일 삭제
                print(f"[error]download_url=>용량 초과 ({max_bytes} bytes 넘음): {url}")
                return "", total_bytes, 1002

            return local_path, total_bytes, 0  # 성공

    except urllib.error.HTTPError as e:
        # HTTP 오류 (404, 403 등)
        print(f"[error]download_url=>HTTP 오류 {e.code}: {url}")
        return "", 0, 1001

    except urllib.error.URLError as e:
        # 네트워크 오류 (연결 실패, DNS 등)
        print(f"[error]download_url=>네트워크 오류: {url} => {e.reason}")
        return "", 0, 1001

    except Exception as e:
        # 그 외 예외
        print(f"[error]download_url=>{e}")
        return "", 0, 1001


#------------------------------------------------------------------
# 로컬 파일을 읽어서 텍스트 내용을 돌려준다.
# -in : path = '/local/path/to/file.pdf'
# -out: Tuple[str, int] = (파일 내용 문자열, 파일 크기 bytes)
#        텍스트 파일이 아닌 경우 (이미지, PDF 등)는 빈 문자열 반환
#----------------------------------------------------------------------
def read_local_text(path:str) -> Tuple[str, int]:
    """로컬 텍스트 파일을 읽어서 내용을 돌려준다."""
    assert path, "path is empty"
    assert os.path.exists(path), f"path not found: {path}"

    file_size = os.path.getsize(path)

    # 텍스트로 읽을 수 있는 확장자 목록
    # [bong][2026-12-09] .html 제외 => 태그(<div> 등)째 LLM 에 들어갔다. html 은 문서 파서(Struct-DocParse)가 글만 뽑아 준다.
    text_extensions = {".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml"}

    # 확장자 확인
    _, ext = os.path.splitext(path)
    ext = ext.lower()

    if ext in text_extensions:
        # 텍스트 파일: 앞부분만 읽기
        # [bong][2026-12-09] 통째로 읽지 않고 MAX_TEXT_READ_CHARS 글자까지만 읽음
        #   => 어차피 LLM 에는 앞 MAX_DOC_CHARS(1500자)만 들어가므로, 수백 MB 파일을 메모리에 다 올릴 필요가 없다.
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(MAX_TEXT_READ_CHARS)
        return content, file_size
    else:
        # 텍스트가 아닌 파일 (PDF, DOCX, 이미지 등)
        # → Struct-DocParse-OCR-rust에서 처리하므로 여기서는 빈 문자열 반환
        return "", file_size


#------------------------------------------------------------------
# 입력 경로(로컬 또는 URL)에서 문서를 로딩한다.
# 최종적으로 텍스트 내용을 돌려준다.
# -in : path = '/local/path/file.pdf' 또는 'http://example.com/file.pdf'
# -option : tmp_dir = '/tmp/moai_decide' (URL 다운로드 시 임시 저장 경로)
# -option : max_bytes = 500MB (URL 다운로드 최대 크기, [bong][2026-12-09] 추가)
# -out: content:str = 텍스트 내용 (이진 파일이면 빈 문자열)
# -out: local_path:str = 실제로 읽을 로컬 파일 경로
#        => 로컬 파일이면 입력 path 그대로, URL 이면 다운로드한 임시 파일 경로, 실패하면 ""
# -out: file_size:int = 파일 크기 bytes
# -out: error:int = 에러코드 (0=성공, 1001=다운로드 실패, 1002=용량 초과,
#                  2001=파일 없음, 2002=읽기 실패)
#
# 주의: 이 함수는 텍스트 파일만 직접 읽는다.
#       PDF/DOCX/이미지 등 이진 파일은 빈 문자열을 반환하고,
#       호출자(서버)에서 local_path 를 Struct-DocParse-OCR-rust로 넘겨서 처리한다.
#
# [bong][2026-12-09] 반환값에 local_path 추가 (3개 → 4개)
#   => 예전에는 URL 로 받은 PDF·DOCX 의 임시 파일 경로를 돌려주지 않아서
#      서버가 파싱을 못 하고 빈 글을 분류기에 넘겨 AssertionError(500) 로 죽었다.
#----------------------------------------------------------------------
def load_document(
    path:str,
    tmp_dir:str = DEFAULT_TMP_DIR,
    max_bytes:int = DEFAULT_MAX_DOWNLOAD_BYTES,
) -> Tuple[str, str, int, int]:
    """입력 경로에서 문서를 로딩한다.

    처리 흐름:
      1) URL이면 → 다운로드 후 임시 저장
      2) YouTube URL이면 → 아직 미지원 (Phase 3에서 구현)
      3) 로컬 파일이면 → 직접 읽기 (텍스트만, 이진 파일은 빈 문자열)
    """
    assert path, "path is empty"

    # 1) URL인 경우
    if is_url(path):
        # YouTube URL은 아직 미지원
        if is_youtube_url(path):
            print(f"[error]load_document=>YouTube URL은 문서가 아니라 동영상(source_type=video)으로 보내야 합니다: {path}")
            return "", "", 0, 1001

        # 일반 HTTP/HTTPS URL → 다운로드
        # [bong][2026-12-09] max_bytes 를 settings(LIMITS.MAX_DOWNLOAD_MB) 에서 받아 전달
        local_path, file_size, error = download_url(path, tmp_dir=tmp_dir, max_bytes=max_bytes)
        if error != 0:
            return "", "", 0, error

        # 다운로드된 파일이 텍스트 파일이면 읽기, 이진 파일이면 빈 문자열
        content, _ = read_local_text(local_path)

        # [bong][2026-12-09] 다운로드한 임시 파일 경로(local_path)도 함께 돌려줌 => 서버가 PDF·DOCX 파싱에 사용
        return content, local_path, file_size, 0

    # 2) 로컬 파일인 경우
    if not os.path.exists(path):
        print(f"[error]load_document=>파일 없음: {path}")
        return "", "", 0, 2001

    # 텍스트 파일 읽기 시도
    content, file_size = read_local_text(path)

    # [bong][2026-12-09] 로컬 파일은 입력 경로가 곧 읽을 경로
    return content, path, file_size, 0