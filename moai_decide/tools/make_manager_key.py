#----------------------------------------------------------------------
# 기준 관리 화면의 관리자 키 만들기 (MD-047)
# - 실행 : cd moai_decide && .venv/bin/python tools/make_manager_key.py --name "김담당"
# - 키는 화면에 한 번만 보인다. 파일로 남기지 않으므로 그 사람에게 바로 전한다
# - 설정(config/settings.yaml)에는 키가 아니라 지문만 적는다. 이 도구는 설정 파일을 고치지 않는다
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import secrets
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MD-047 기준 관리 화면의 관리자 키 만들기")
    parser.add_argument("--name", required=True, help="관리자 이름 (예 김담당)")
    arguments = parser.parse_args(argv)
    name = arguments.name.strip()
    if not name or len(name) > 40:
        print("[error]make_manager_key=>이름은 1~40자여야 합니다")
        return 2
    key = secrets.token_urlsafe(32)                      # 256비트 무작위
    key_sha256 = hashlib.sha256(key.encode("utf-8")).hexdigest()
    print(f"*{name} 님의 관리자 키 (지금만 보입니다. 본인에게만 전하세요)")
    print(f"  {key}")
    print("*settings.yaml 의 CRITERIA_ADMIN.MANAGERS 에 아래 한 줄을 더하고 서버를 다시 시작하세요")
    print(f"    - {{NAME: {json.dumps(name, ensure_ascii=False)}, KEY_SHA256: \"{key_sha256}\"}}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
