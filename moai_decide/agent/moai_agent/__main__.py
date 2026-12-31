#----------------------------------------------------------------------
# PC 에이전트 실행 (MD-040)
# - 실행 : python -m agent.moai_agent scan   --config agent_settings.yaml     한 번 스캔 (작업 스케줄러가 한 시간마다)
#          python -m agent.moai_agent ui     --config …                       내 PC 문서 목록 열기
#          python -m agent.moai_agent status --config …                       건수를 글로
# - 윈도우 설치본 : moai_agent.exe scan | ui | status | purge (purge 는 제거 프로그램이 부름)
#----------------------------------------------------------------------

import argparse
import os
import sys
import webbrowser
from datetime import datetime

from .client import TOKEN_FILE, AgentClient
from .config import ConfigError, default_data_dir, load_settings
from .scanner import AlreadyRunning, Scanner, scan_lock
from .snapshot import LocalStore
from .ui import PAGE_FILE, count_grades, write_page

# 전역 변수들 선언
#----------------------------------------------------------------------
LOG_FILE:str = "agent.log"
MAX_LOG_BYTES:int = 512 * 1024
DATA_FILES:tuple = ("agent.db", "agent.db-journal", TOKEN_FILE, PAGE_FILE, LOG_FILE, "scan.lock")
PROFILE_LIST_KEY:str = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"


# 한 줄 기록 (파일 이름은 적지 않음). 창 없는 exe 에서는 print 할 곳이 없음
def write_log(data_dir:str, text:str):
    path = os.path.join(data_dir, LOG_FILE)
    mode = "w" if os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES else "a"
    with open(path, mode, encoding="utf-8") as log_file:
        log_file.write(f"{datetime.now().isoformat(timespec='seconds')} {text}\n")
    if sys.stdout is not None:
        print(text)


def scan(config_path:str, data_dir:str) -> int:
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    try:
        settings = load_settings(config_path)
        with scan_lock(data_dir):
            store = LocalStore(data_dir)
            try:
                result = Scanner(settings=settings, store=store, client=AgentClient(server=settings["server"], data_dir=data_dir)).run()
                write_page(store=store, data_dir=data_dir)
            finally:
                store.close()
    except ConfigError as e:
        write_log(data_dir, f"[error]scan=>{e}")
        return 2
    except AlreadyRunning:
        write_log(data_dir, "[info]scan=>이미 스캔하고 있어 그만둡니다")
        return 0
    except Exception as e:
        write_log(data_dir, f"[error]scan=>{type(e).__name__}")        # 오류 글에는 파일 이름이 들어 있을 수 있음
        raise
    write_log(data_dir, f"*스캔: 파일 {result['files']} · 해시 {result['hashed']} · 조회 {result['asked']} · 업로드 {result['uploaded']}"
                        + (f" · {result['message']}" if result["message"] else ""))
    return 0


#------------------------------------------------------------------
# 이 PC 모든 사용자의 자료 지우기 (제거 프로그램이 시스템 권한으로 부름)
# => 정해 둔 이름의 파일만 지움. 폴더가 다른 곳으로 이어져 있으면 건드리지 않음 (시스템 권한으로 남의 파일을 지우지 않게)
#------------------------------------------------------------------
def purge() -> int:
    if sys.platform != "win32":
        return 2
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PROFILE_LIST_KEY) as profiles:
        for index in range(winreg.QueryInfoKey(profiles)[0]):
            try:
                with winreg.OpenKey(profiles, winreg.EnumKey(profiles, index)) as profile:
                    home = os.path.expandvars(winreg.QueryValueEx(profile, "ProfileImagePath")[0])
            except OSError:
                continue
            remove_data(os.path.join(home, "AppData", "Local", "MoAI", "PcAgent"))
    return 0


def remove_data(data_dir:str):
    if not os.path.isdir(data_dir) or os.path.normcase(os.path.realpath(data_dir)) != os.path.normcase(os.path.abspath(data_dir)):
        return
    for name in DATA_FILES:
        try:
            os.remove(os.path.join(data_dir, name))
        except OSError:
            pass
    for folder in (data_dir, os.path.dirname(data_dir)):               # 비었을 때만 지워짐
        try:
            os.rmdir(folder)
        except OSError:
            return


def main(arguments:list = None) -> int:
    parser = argparse.ArgumentParser(prog="moai_agent")
    parser.add_argument("command", choices=("scan", "ui", "status", "purge"))
    parser.add_argument("--config", default="", help="설정 파일 (윈도우 설치본은 필요 없음)")
    parser.add_argument("--data-dir", default="", help="이 PC 의 목록을 두는 폴더")
    given = parser.parse_args(arguments)
    if given.command == "purge":
        return purge()
    data_dir = given.data_dir or default_data_dir()
    if given.command == "scan":
        return scan(config_path=given.config, data_dir=data_dir)

    if given.command == "status" and sys.stdout is None:               # 창 없는 exe 를 명령창에서 부름 → 그 창에 씀
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8")
    store = LocalStore(data_dir)
    try:
        if given.command == "ui":
            path = write_page(store=store, data_dir=data_dir)
            os.startfile(path) if sys.platform == "win32" else webbrowser.open("file://" + path)
        else:
            counts = count_grades(list(store.load().values()))
            print(f"*마지막 스캔: {store.get_state('scanned_at') or '없음'}")
            print(f"*C {counts['C']} · S {counts['S']} · O {counts['O']} · 등급 없음 {counts['unknown']}")
            if store.get_state("message"):
                print(f"*알림: {store.get_state('message')}")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
