#----------------------------------------------------------------------
# Word 애드인을 접속 키 없이 배포하고 PC 를 관리하는 도구 (MD-048)
# - 실행 : cd moai_decide && .venv/bin/python tools/make_addin_package.py <명령>
#     make --label "본관 1차" --days 14 --max-devices 50 --out 배포폴더   등록 코드를 만들어 배포 파일에 넣음
#     codes                                                             등록 코드 목록
#     close enr-…                                                       등록 코드 끝내기 (등록된 PC 는 그대로)
#     devices [--status pending]                                        PC 목록
#     approve 3F9A2C …  |  approve --all                                승인 (확인 번호나 device_id)
#     revoke 3F9A2C [--close-code]                                      막기
# - 서버가 켜져 있어도 됨. 서버와 같은 설정 · 결과 DB 를 쓰므로 서버 컴퓨터에서 실행
# - [bong][2026-12-31] MD-040 : 직원 PC 에이전트(PC_AGENT)의 등록 코드 · 승인 · 막기도 이 도구로 함. 같은 코드로 워드와 에이전트를 모두 등록함
# - 배포 폴더에는 등록 코드가 들어 있다. 저장소 · 메일에 올리지 말 것
#----------------------------------------------------------------------

import argparse
import os
import shutil
import sys

import yaml   # pip install PyYAML

SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # moai_decide
sys.path.insert(0, SERVER_ROOT)

from src.server.addin_api import build_manifest, merge_addin_settings              # noqa: E402
from src.server.addin_auth import SCOPE_ADDIN, SCOPE_PC_AGENT, STATUS_ACTIVE, STATUS_PENDING, STATUS_REVOKED, AddinAuthStore   # noqa: E402
from src.server.pc_agent_api import merge_pc_agent_settings                        # noqa: E402
from src.server.result_store import DEFAULT_DB_PATH                                # noqa: E402

INSTALL_DIR = os.path.join(SERVER_ROOT, "addin", "install")
SCOPE_NAMES:dict = {SCOPE_ADDIN: "워드", SCOPE_PC_AGENT: "PC 에이전트"}   # [bong][2026-12-31] MD-040
STATUS_NAMES:dict = {STATUS_PENDING: "승인 대기", STATUS_ACTIVE: "사용", STATUS_REVOKED: "막음"}


def local_time(text) -> str:
    from datetime import datetime
    return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M") if text else "-"


#------------------------------------------------------------------
# 배포 폴더 만들기 : manifest.xml(등록 코드 포함) + 간편 설치 파일 + 설치 프로그램(MD-049) 명령
#------------------------------------------------------------------
# -option : is_agent_on = True 면 PC 에이전트도 까는 명령을 함께 적음  [bong][2026-12-31] MD-040
def make_package(store:AddinAuthStore, settings:dict, arguments, is_addin_on:bool, is_agent_on:bool) -> int:
    out_dir = os.path.abspath(arguments.out)
    if os.path.exists(out_dir) and os.listdir(out_dir):
        print(f"[error]make=>비어 있지 않은 폴더입니다: {out_dir}")
        return 2
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    enroll_id, code = store.create_code(label=arguments.label, days=arguments.days, max_devices=arguments.max_devices)
    if is_addin_on:
        with open(os.path.join(out_dir, "manifest.xml"), "w", encoding="utf-8") as manifest_file:
            manifest_file.write(build_manifest(settings=settings, enroll_code=code))
        for file_name in sorted(os.listdir(INSTALL_DIR)):
            shutil.copyfile(os.path.join(INSTALL_DIR, file_name), os.path.join(out_dir, file_name))
    # [bong][2026-12-31] MD-040 : 깔 것을 고름 (Main = 워드 등급 확인, PcAgent = PC 문서 에이전트). 에이전트가 꺼져 있으면 전과 같은 명령
    features = ",".join((["Main"] if is_addin_on else []) + ["PcAgent"])
    feature_option = f" ADDLOCAL={features}" if is_agent_on else ""
    with open(os.path.join(out_dir, "설치프로그램_명령.txt"), "w", encoding="utf-8") as command_file:
        command_file.write(f"msiexec /i MoaiWordAddin.msi /qn SERVERURL={settings['PUBLIC_BASE_URL'].rstrip('/')} ENROLLCODE={code}{feature_option}\n")
    print(f"*배포 폴더:{out_dir}")
    print(f"*등록 코드 {enroll_id} : {arguments.days}일 동안 {arguments.max_devices}대까지. 끝내려면 close {enroll_id}")
    print("[warn]이 폴더에는 등록 코드가 들어 있습니다. 배포가 끝나면 지우고, 저장소나 메일에 올리지 마세요")
    return 0


# 확인 번호('3F9A2C')나 device_id → device_id 목록 (여럿이 걸리면 틀린 것으로 봄)
def find_ids(devices:list, names:list) -> tuple:
    found:list = []
    for name in names:
        matched = [device["device_id"] for device in devices if name in (device["device_id"], device["check_number"]) or name.upper() == device["check_number"]]
        if len(matched) != 1:
            return [], f"'{name}' 에 맞는 PC 가 {len(matched)}대입니다"
        found.append(matched[0])
    return found, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MD-048 Word 애드인 배포 · PC 관리")
    parser.add_argument("--settings", default=os.path.join(SERVER_ROOT, "config", "settings.yaml"), help="서버가 쓰는 설정 파일")
    parser.add_argument("--db", default=os.path.join(SERVER_ROOT, DEFAULT_DB_PATH), help="서버가 쓰는 결과 DB")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("make", help="등록 코드를 만들어 배포 폴더에 넣음")
    make.add_argument("--label", required=True, help="이 배포의 이름 (예 '본관 1차')")
    make.add_argument("--days", type=int, default=14, help="등록 코드 기한 (일, 기본 14)")
    make.add_argument("--max-devices", type=int, required=True, help="최대 대수")
    make.add_argument("--out", required=True, help="만들 폴더 (비어 있거나 없어야 함)")
    commands.add_parser("codes", help="등록 코드 목록")
    commands.add_parser("close", help="등록 코드 끝내기").add_argument("enroll_id")
    commands.add_parser("devices", help="PC 목록").add_argument("--status", choices=list(STATUS_NAMES))
    approve = commands.add_parser("approve", help="승인")
    approve.add_argument("names", nargs="*", help="확인 번호나 device_id")
    approve.add_argument("--all", action="store_true", help="기다리는 PC 모두")
    revoke = commands.add_parser("revoke", help="막기")
    revoke.add_argument("names", nargs="+", help="확인 번호나 device_id")
    revoke.add_argument("--close-code", action="store_true", help="그 PC 가 쓴 등록 코드도 끝냄")
    arguments = parser.parse_args(argv)

    # 1) 설정 확인
    with open(arguments.settings, encoding="utf-8") as settings_file:
        all_settings = yaml.safe_load(settings_file) or {}
    settings, message = merge_addin_settings(all_settings)
    is_addin_on = not message and settings["ENABLED"] and "device" in settings["AUTH"]["METHODS"]
    # [bong][2026-12-31] MD-040 : 애드인 없이 PC 에이전트만 써도 됨
    agent_settings, agent_message = merge_pc_agent_settings(all_settings)
    is_agent_on = not agent_message and agent_settings["ENABLED"] is True
    if not is_addin_on and not is_agent_on:
        agent_reason = agent_message if agent_settings["ENABLED"] is True else ""
        print(f"[error]make_addin_package=>{message or agent_reason or 'ADDIN.ENABLED 를 true 로, ADDIN.AUTH.METHODS 에 device 를 넣으세요 (PC 에이전트는 PC_AGENT.ENABLED)'}")
        return 2
    if arguments.command == "make" and not str(settings["PUBLIC_BASE_URL"]).startswith("https://"):
        print("[error]make=>ADDIN.PUBLIC_BASE_URL 에 PC 에서 보이는 서버 주소(https://…)를 적으세요")
        return 2
    if arguments.command == "make" and (arguments.days < 1 or arguments.max_devices < 1 or not arguments.label.strip()):
        print("[error]make=>이름 · 기한 · 대수를 확인하세요")
        return 2
    store = AddinAuthStore(db_path=arguments.db)

    # 2) 명령
    if arguments.command == "make":
        return make_package(store=store, settings=settings, arguments=arguments, is_addin_on=is_addin_on, is_agent_on=is_agent_on)
    if arguments.command == "codes":
        for code in store.list_codes():
            state = "끝냄" if code["closed_at"] else "사용"
            print(f"{code['enroll_id']}  {state}  {code['used_count']}/{code['max_devices']}대  PC 에이전트 {code['agent_used_count']}/{code['max_devices']}대  기한 {local_time(code['expires_at'])}  {code['label']}")
        return 0
    if arguments.command == "close":
        is_done = store.close_code(arguments.enroll_id)
        print("*끝냈습니다" if is_done else "[error]close=>그 등록 코드가 없습니다")
        return 0 if is_done else 1
    if arguments.command == "devices":
        for device in store.list_devices(status=arguments.status):
            print(f"{device['check_number']}  {STATUS_NAMES[device['status']]}  {SCOPE_NAMES[device['scope']]}  {device['user_name'] or '-'}  {device['pc_name'] or '-'}  {device['client_ip']}  "
                  f"등록 {local_time(device['created_at'])}  마지막 {local_time(device['last_seen_at'])}  {device['enroll_id']}")
        return 0

    # 3) 승인 · 막기
    is_all = arguments.command == "approve" and arguments.all
    devices = store.list_devices(status=STATUS_PENDING if arguments.command == "approve" else None)
    device_ids, message = ([device["device_id"] for device in devices], "") if is_all else find_ids(devices=devices, names=arguments.names)
    if message:
        print(f"[error]{arguments.command}=>{message}")
        return 1
    for device_id in device_ids:
        if arguments.command == "approve":
            store.approve(device_id=device_id)
        else:
            store.revoke(device_id=device_id, is_code_closed=arguments.close_code)
    print(f"*{len(device_ids)}대를 {'승인했습니다' if arguments.command == 'approve' else '막았습니다'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
