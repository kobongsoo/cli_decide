#----------------------------------------------------------------------
# PoC 데모 암호화 사본(.moaienc) 풀기 (MD-050 US5)
# - 설치 : pip install cryptography
# - 실행 : MOAI_POC_ENCRYPT_KEY=… .venv/bin/python tools/demo_decrypt.py data/poc_encrypted/설계도_v3.dwg.moaienc --out 풀린파일
# - 키 만들기 : .venv/bin/python tools/demo_decrypt.py --make-key
# - 주의 : 키는 환경 변수로만 받는다 (명령에 적으면 셸 기록에 남음)
#----------------------------------------------------------------------

import argparse
import base64
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.server.actions.local_encrypt import COPY_SUFFIX, DEMO_NOTE, LocalEncryptError, decrypt_copy, read_key   # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=f"데모 암호화 사본 풀기 ({DEMO_NOTE})")
    parser.add_argument("copy", nargs="?", help="풀 사본 (.moaienc)")
    parser.add_argument("--out", default="decrypted", help="풀린 파일을 둘 폴더 (기본 decrypted)")
    parser.add_argument("--key-env", default="MOAI_POC_ENCRYPT_KEY", help="키를 담은 환경 변수 이름")
    parser.add_argument("--make-key", action="store_true", help="새 키를 만들어 보여 줌")
    args = parser.parse_args()

    if args.make_key:
        print(base64.b64encode(os.urandom(32)).decode("ascii"))
        return 0
    if not args.copy:
        parser.error("풀 사본을 적으세요.")

    key, message = read_key(args.key_env)
    if key is None:
        print(f"[error]{message}")
        return 1
    try:
        content, header = decrypt_copy(copy_path=args.copy, key=key)
    except (OSError, LocalEncryptError) as e:
        print(f"[error]{e}")
        return 1

    # 원본 이름 = 사본 이름에서 .moaienc 를 뺀 것. 이미 있는 파일은 덮어쓰지 않음
    out_path = os.path.join(args.out, os.path.basename(args.copy).removesuffix(COPY_SUFFIX))
    os.makedirs(args.out, exist_ok=True)
    try:
        with open(out_path, "xb") as out_file:
            out_file.write(content)
    except FileExistsError:
        print(f"[error]이미 있는 파일이라 쓰지 않았습니다: {out_path}")
        return 1
    is_same = hashlib.sha256(content).hexdigest() == header["source_sha256"]
    print(f"*풀었습니다: {out_path} (등급 {header['grade']} · 원본과 {'같음' if is_same else '다름'})")
    print(f"*{DEMO_NOTE}")
    return 0 if is_same else 1


if __name__ == "__main__":
    sys.exit(main())
