#----------------------------------------------------------------------
# 이미지 로더 (moai_decide Phase 2)
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.loader.image_loader import load_image
# - 출처 : moai_decide design.md Phase 2 (2-1 이미지 로더)
#----------------------------------------------------------------------
# 동작 방식:
#   1) 로컬 파일 경로 → 이미지 파일 읽기 (JPEG/PNG/BMP/GIF/TIF 등)
#   2) HTTP/HTTPS URL → 다운로드 후 이미지 파일로 저장
#   3) base64 인코딩된 이미지 데이터 반환
#
# 지원하는 이미지 형식:
#   - JPEG (.jpg, .jpeg)
#   - PNG (.png)
#   - BMP (.bmp)
#   - GIF (.gif)
#   - TIFF (.tif, .tiff)
#   - WebP (.webp)
#----------------------------------------------------------------------

import base64
import os
import time
import urllib.request
import urllib.error
from typing import Optional, Tuple

# 이미지 파일 확장자 → MIME 타입 매핑
IMAGE_MIME_MAP = {
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.bmp': 'image/bmp',
    '.gif': 'image/gif',
    '.tif': 'image/tiff',
    '.tiff': 'image/tiff',
    '.webp': 'image/webp',
}

# URL 다운로드 기본 타임아웃 (초)
DEFAULT_DOWNLOAD_TIMEOUT = 30.0

# [bong][2026-12-09] 이미지 최대 크기 기본값 (50MB) => 예전에는 제한이 없어 큰 파일을 통째로 메모리·VLM 에 보냈다.
#   => 서버는 settings 의 LIMITS.MAX_DOWNLOAD_MB 를 넘겨서 쓴다.
DEFAULT_MAX_IMAGE_BYTES = 50 * 1024 * 1024

# [bong][2026-12-09] 다운로드할 때 한 번에 읽는 크기 (1MB)
DOWNLOAD_CHUNK_BYTES = 1024 * 1024


#------------------------------------------------------------------
# 이미지 파일을 읽고 base64 인코딩된 데이터 반환
# -in : image_path:str = 로컬 이미지 파일 경로 (예: '/path/to/image.jpg')
# -out: image_b64:str = base64 인코딩된 이미지 데이터
# -out: mime_type:str = 이미지 MIME 타입 (예: 'image/jpeg')
# -option : max_bytes:int = 최대 파일 크기 (default=50MB, [bong][2026-12-09] 추가)
# -out: error:int = 에러 코드 (0=성공, 1001=파일 없음, 1002=읽기 실패, 1003=용량 초과)
#------------------------------------------------------------------
def load_local_image(image_path: str, max_bytes: int = DEFAULT_MAX_IMAGE_BYTES) -> Tuple[str, str, int]:
    """로컬 이미지 파일을 읽어 base64로 인코딩한다."""
    error = 0
    image_b64 = ""
    mime_type = ""

    # 1) 파일 존재 확인
    if not os.path.isfile(image_path):
        print(f'[error]load_local_image=>파일 없음: {image_path}')
        return "", "", 1001

    # [bong][2026-12-09] 파일 크기 확인 (한도 초과면 읽지 않음)
    file_size = os.path.getsize(image_path)
    if file_size > max_bytes:
        print(f'[error]load_local_image=>용량 초과: {file_size} bytes > {max_bytes} bytes')
        return "", "", 1003

    # 2) 확장자에서 MIME 타입 추출
    ext = os.path.splitext(image_path)[1].lower()
    mime_type = IMAGE_MIME_MAP.get(ext, 'image/jpeg')  # 기본값: jpeg

    # 3) 파일 읽기
    try:
        with open(image_path, 'rb') as f:
            image_bytes = f.read()
    except Exception as e:
        print(f'[error]load_local_image=>읽기 실패: {e}')
        return "", "", 1002

    # 4) base64 인코딩
    image_b64 = base64.b64encode(image_bytes).decode('utf-8')

    return image_b64, mime_type, error


#------------------------------------------------------------------
# URL에서 이미지 다운로드 후 base64 인코딩
# -in : image_url:str = HTTP/HTTPS 이미지 URL (예: 'https://example.com/image.jpg')
# -in : timeout:float = 다운로드 타임아웃 (초, default=30.0)
# -out: image_b64:str = base64 인코딩된 이미지 데이터
# -out: mime_type:str = 이미지 MIME 타입
# -option : max_bytes:int = 최대 다운로드 크기 (default=50MB, [bong][2026-12-09] 추가)
# -out: error:int = 에러 코드 (0=성공, 2001=다운로드 실패, 2002=URL 형식 오류, 2003=용량 초과)
#------------------------------------------------------------------
def load_url_image(image_url: str, timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
                   max_bytes: int = DEFAULT_MAX_IMAGE_BYTES) -> Tuple[str, str, int]:
    """URL에서 이미지를 다운로드해 base64로 인코딩한다."""
    error = 0
    image_b64 = ""
    mime_type = ""

    # 1) URL 형식 검증
    if not image_url.startswith(('http://', 'https://')):
        print(f'[error]load_url_image=>잘못된 URL: {image_url}')
        return "", "", 2002

    # 2) URL에서 확장자 추출 (MIME 타입 추정)
    url_path = image_url.split('?')[0]  # 쿼리 스트링 제거
    ext = os.path.splitext(url_path)[1].lower()
    mime_type = IMAGE_MIME_MAP.get(ext, 'image/jpeg')

    # 3) 다운로드
    try:
        req = urllib.request.Request(image_url, headers={'User-Agent': 'moai_decide/0.1'})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            # [bong][2026-12-09] 조금씩 읽으면서 크기를 재고, 한도를 넘으면 중단 (예전에는 response.read() 로 통째로)
            chunks:list = []
            total_bytes = 0
            while True:
                chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break   # 다 읽음
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    print(f'[error]load_url_image=>용량 초과: {max_bytes} bytes 넘음')
                    return "", "", 2003
                chunks.append(chunk)
            image_bytes = b"".join(chunks)
    except urllib.error.URLError as e:
        print(f'[error]load_url_image=>다운로드 실패: {e}')
        return "", "", 2001
    except Exception as e:
        print(f'[error]load_url_image=>예기치 않은 오류: {e}')
        return "", "", 2001

    # 4) base64 인코딩
    image_b64 = base64.b64encode(image_bytes).decode('utf-8')

    return image_b64, mime_type, error


#------------------------------------------------------------------
# 이미지 로딩 메인 함수 (로컬 파일 또는 URL 자동 판별)
# -in : source:str = 이미지 경로 또는 URL (예: '/path/to/image.jpg' 또는 'https://...')
# -in : timeout:float = URL 다운로드 타임아웃 (초, default=30.0)
# -out: image_b64:str = base64 인코딩된 이미지 데이터
# -out: mime_type:str = 이미지 MIME 타입
# -out: error:int = 에러 코드 (0=성공)
#------------------------------------------------------------------
# [bong][2026-12-09] max_bytes 추가 (최대 크기, default=50MB)
def load_image(source: str, timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
               max_bytes: int = DEFAULT_MAX_IMAGE_BYTES) -> Tuple[str, str, int]:
    """이미지 로딩 진입점. 로컬 파일이면 직접 읽고, URL이면 다운로드한다."""
    error = 0
    image_b64 = ""
    mime_type = ""

    # 1) URL인지 로컬 파일인지 판별
    if source.startswith(('http://', 'https://')):
        # URL 다운로드
        image_b64, mime_type, error = load_url_image(source, timeout=timeout, max_bytes=max_bytes)
    else:
        # 로컬 파일 읽기
        image_b64, mime_type, error = load_local_image(source, max_bytes=max_bytes)

    # 2) 결과 로그
    if error == 0:
        print(f'*load_image=>이미지 로드 완료: {source}, 크기: {len(image_b64)}자 (base64)')
    else:
        print(f'[error]load_image=>실패: {source}, error={error}')

    return image_b64, mime_type, error


#------------------------------------------------------------------
# 이미지 데이터를 data URI 문자열로 변환
# -in : image_b64:str = base64 인코딩된 이미지 데이터
# -in : mime_type:str = 이미지 MIME 타입 (예: 'image/jpeg')
# -out: data_uri:str = data URI 문자열 (예: 'data:image/jpeg;base64,...')
#------------------------------------------------------------------
def to_data_uri(image_b64: str, mime_type: str) -> str:
    """base64 이미지 데이터를 data URI 형식으로 변환한다."""
    return f"data:{mime_type};base64,{image_b64}"


#------------------------------------------------------------------
# 테스트용 이미지 파일 생성 (디버그/테스트용)
# -in : output_path:str = 저장할 파일 경로
# -in : width:int = 이미지 너비 (픽셀)
# -in : height:int = 이미지 높이 (픽셀)
# -in : color:tuple = RGB 색상 (예: (255, 0, 0) = 빨간색)
# -out: success:bool = 생성 성공 여부
#------------------------------------------------------------------
def create_test_image(output_path: str, width: int = 100, height: int = 100,
                      color: tuple = (255, 0, 0)) -> bool:
    """테스트용 단일 색상 BMP 이미지를 생성한다."""
    import struct

    # BMP 포맷으로 저장 (PIL 없이 동작)
    row_size = (width * 3 + 3) & ~3  # 4바이트 정렬
    #==============================================================
    # [bong][2026-12-09] 줄 끝 패딩을 '한 줄' 기준으로 고침 (L1)
    #   => 예전에는 첫 줄을 만든 뒤 '전체 이미지 크기 - 지금까지 길이' 만큼 0 을 채워서
    #      첫 줄만 색이 있고 나머지는 검정, 파일 크기도 두 배 가까이 됐다 (100×100 → 59,754바이트).
    #==============================================================
    one_pixel = bytes([color[2], color[1], color[0]])   # BGR 순서 (BMP는 BGR)
    padding = b'\x00' * (row_size - width * 3)          # 한 줄을 4바이트 배수로 맞추는 0
    one_row = one_pixel * width + padding               # 한 줄 = 픽셀 width 개 + 패딩
    pixel_data = one_row * height                       # 모든 줄이 같은 색이므로 height 번 반복

    file_size = 14 + 40 + len(pixel_data)
    bmp = (
        b'BM' +
        struct.pack('<I', file_size) +
        struct.pack('<HH', 0, 0) +
        struct.pack('<I', 14 + 40) +
        struct.pack('<IiiHHIIiiII', 40, width, height, 1, 24, 0, len(pixel_data), 96, 96, 0, 0) +
        pixel_data
    )

    try:
        with open(output_path, 'wb') as f:
            f.write(bmp)
        return True
    except Exception as e:
        print(f'[error]create_test_image=>쓰기 실패: {e}')
        return False