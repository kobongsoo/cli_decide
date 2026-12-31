#----------------------------------------------------------------------
# PoC 데모용 로컬 암호화 조치 (MD-050 US5) — 원본은 그대로 두고 암호화 사본(.moaienc)을 만듦
# - 설치 : pip install cryptography
# - 설정 : GRADE_ACTIONS.LOCAL_ENCRYPT (기본 꺼짐), 키는 KEY_ENV 에 적은 환경 변수(32바이트 base64)
# - 되돌리기 : tools/demo_decrypt.py
# - 주의 : 시연용이다. 원본이 그대로 남으므로 문서를 보호하지 않는다. 실제 보호는 문서중앙화가 한다
#----------------------------------------------------------------------
# 사본 모양 : 머리(JSON 한 줄 + 줄바꿈) + nonce 12바이트 + AES-256-GCM 암호문(끝 16바이트는 태그)
#   => 머리도 연관 데이터(AAD)로 묶어, 머리나 본문을 한 글자라도 바꾸면 풀리지 않음
#----------------------------------------------------------------------

import base64
import binascii
import hashlib
import json
import os
import tempfile
import threading

from cryptography.exceptions import InvalidTag  # pip install cryptography
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.server.security import is_output_dir_allowed

# 전역 변수들 선언
#----------------------------------------------------------------------
COPY_SUFFIX:str = ".moaienc"
COPY_FORMAT:str = "moai-poc-enc/1"
DEMO_NOTE:str = "PoC 데모용 암호화 — 문서중앙화 보호가 아님"
NONCE_BYTES:int = 12
MAX_HEADER_BYTES:int = 4096
_write_lock = threading.Lock()                 # 이름이 같은 사본 둘이 서로 덮어쓰지 않게


class LocalEncryptError(Exception):
    """사본을 만들지 않은 까닭 (글은 조치 기록에 그대로 남음 — 경로 · 키를 넣지 않는다)"""


# 환경 변수에서 키를 읽음. -out: (key, message) — 메시지에는 값을 넣지 않음
def read_key(key_env:str) -> tuple:
    text = os.environ.get(key_env, "")
    if not text:
        return None, f"데모 암호 키가 없습니다. 환경 변수 {key_env} 에 32바이트 키(base64)를 넣으세요."
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        return None, f"데모 암호 키가 틀립니다. 환경 변수 {key_env} 는 32바이트를 base64 로 적은 값이어야 합니다."
    return key, ""


# 상대 경로는 moai_decide 폴더 기준
def output_dir_of(demo_settings:dict, base_dir:str) -> str:
    return os.path.join(base_dir, str(demo_settings["OUTPUT_DIR"] or ""))


# 데모 조치를 쓸 수 없는 까닭 ('' 이면 쓸 수 있음)
def check_local_encrypt(demo_settings:dict, settings:dict, base_dir:str) -> str:
    if demo_settings["ENABLED"] is not True:
        return "PoC 데모 암호화가 꺼져 있습니다 (GRADE_ACTIONS.LOCAL_ENCRYPT.ENABLED)."
    if not (settings.get("SECURITY") or {}).get("ALLOWED_LOCAL_DIRS"):
        return "SECURITY.ALLOWED_LOCAL_DIRS 가 비어 있어 데모 암호화를 쓸 수 없습니다."
    is_ok, _message = is_output_dir_allowed(output_dir=output_dir_of(demo_settings, base_dir), settings=settings)
    if not demo_settings["OUTPUT_DIR"] or not is_ok:
        return "LOCAL_ENCRYPT.OUTPUT_DIR 가 SECURITY.ALLOWED_LOCAL_DIRS 안에 있어야 합니다."
    return read_key(demo_settings["KEY_ENV"])[1]


#------------------------------------------------------------------
# 암호화 사본을 만든다.
# -in : path = 원본, output_dir = 사본 폴더, key = 32바이트, expected_sha256 = 판정한 본문의 해시(없으면 '')
# -out: copy_path:str = '…/설계도_v3.dwg.moaienc' (이름이 같은 다른 문서가 있으면 '설계도_v3.dwg.1a2b3c4d.moaienc')
#------------------------------------------------------------------
def encrypt_copy(path:str, output_dir:str, key:bytes, grade:str, rule_id:str, expected_sha256:str = "", max_file_mb:int = 200) -> str:
    # 1) 원본 읽기 (읽기만 함)
    if os.path.getsize(path) > max_file_mb * 1024 * 1024:
        raise LocalEncryptError(f"파일이 {max_file_mb}MB 보다 큽니다.")
    with open(path, "rb") as source_file:
        content = source_file.read()
    source_sha256 = hashlib.sha256(content).hexdigest()
    if expected_sha256 and source_sha256 != expected_sha256:
        raise LocalEncryptError("판정한 뒤 파일이 바뀌었습니다. 다시 판정하면 새 등급으로 만듭니다.")

    # 2) 암호화
    header = json.dumps({"format": COPY_FORMAT, "note": DEMO_NOTE, "source_sha256": source_sha256, "grade": grade, "rule_id": rule_id},
                        ensure_ascii=False).encode("utf-8") + b"\n"
    nonce = os.urandom(NONCE_BYTES)
    encrypted = AESGCM(key).encrypt(nonce, content, header)

    # 3) 다 쓴 뒤에 제 이름으로 (쓰다가 꺼져도 반쪽 사본이 남지 않게)
    os.makedirs(output_dir, mode=0o700, exist_ok=True)
    with _write_lock:
        copy_path = os.path.join(output_dir, os.path.basename(path) + COPY_SUFFIX)
        if os.path.exists(copy_path) and source_sha256_of(copy_path) != source_sha256:
            copy_path = os.path.join(output_dir, f"{os.path.basename(path)}.{source_sha256[:8]}{COPY_SUFFIX}")
        handle, temp_path = tempfile.mkstemp(dir=output_dir, prefix=".tmp_")
        try:
            with os.fdopen(handle, "wb") as copy_file:
                copy_file.write(header + nonce + encrypted)
            os.replace(temp_path, copy_path)
        except BaseException:
            os.unlink(temp_path)
            raise
    return copy_path


# 사본 머리에 적힌 원본 해시 (사본이 아니면 '')
def source_sha256_of(copy_path:str) -> str:
    try:
        with open(copy_path, "rb") as copy_file:
            return str(json.loads(copy_file.readline(MAX_HEADER_BYTES))["source_sha256"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


#------------------------------------------------------------------
# 사본을 푼다. (데모 도구 · 시험)
# -out: content:bytes, header:dict  -에러: LocalEncryptError
#------------------------------------------------------------------
def decrypt_copy(copy_path:str, key:bytes) -> tuple:
    with open(copy_path, "rb") as copy_file:
        header_line = copy_file.readline(MAX_HEADER_BYTES)
        rest = copy_file.read()
    try:
        header = json.loads(header_line)
        is_copy = header["format"] == COPY_FORMAT
    except (ValueError, KeyError, TypeError):
        is_copy = False
    if not is_copy:
        raise LocalEncryptError("데모 암호화 사본(.moaienc)이 아닙니다.")
    try:
        content = AESGCM(key).decrypt(rest[:NONCE_BYTES], rest[NONCE_BYTES:], header_line)
    except (InvalidTag, ValueError):
        raise LocalEncryptError("풀지 못했습니다. 키가 다르거나 사본이 바뀌었습니다.")
    return content, header
