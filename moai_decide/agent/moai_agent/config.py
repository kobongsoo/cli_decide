#----------------------------------------------------------------------
# PC 에이전트 설정 읽기 (MD-040)
# - 설치 : 없음 (설정 파일을 직접 줄 때만 PyYAML)
# - 윈도우에 설치한 것 : 설치 프로그램이 HKLM\Software\MoAI\PcAgent 에 적은 값
# - 개발 · 시험 : --config agent_settings.yaml
#----------------------------------------------------------------------
# 폴더에 'Desktop' · 'Documents' 라고 적으면 지금 사용자의 바탕화면 · 문서 폴더
#   => 설치 명령에 %USERPROFILE% 를 적으면 설치하는 사람(관리자)의 폴더로 바뀌어 버려서 이름으로 적게 함
#   => 바탕화면이 OneDrive 로 옮겨진 PC 도 실제 자리를 찾음
#----------------------------------------------------------------------

import os
import re
import sys
from datetime import datetime, time

# 전역 변수들 선언
#----------------------------------------------------------------------
REGISTRY_KEY:str = r"Software\MoAI\PcAgent"
SHELL_FOLDERS_KEY:str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
KNOWN_FOLDERS:dict = {"desktop": ("Desktop", "Desktop"), "documents": ("Personal", "Documents")}   # 이름 → (레지스트리 값 이름, 기본 폴더 이름)
DEFAULT_SETTINGS:dict = {
    "server": "", "enroll_code": "",
    "folders": ["Desktop", "Documents"],
    "extensions": [".hwp", ".hwpx", ".docx", ".xlsx", ".pptx", ".pdf", ".txt", ".dwg", ".dxf"],
    "exclude": ["~$*", "*.tmp", "*/AppData/*"],
    "upload_window": "18:00-08:00",      # 이 시간에만 올림. "" 이면 언제나
    "max_file_mb": 200,                  # 서버의 한도와 견주어 작은 쪽을 씀
    "max_uploads_per_run": 50,
    "recheck_hours": 24,                 # 받은 등급을 다시 물어보는 간격 (서버에서 사람이 등급을 고칠 수 있음)
    "wait_result_sec": 300,              # 올린 뒤 결과를 기다리는 시간. 넘으면 다음 스캔에서 받음
}
REGISTRY_NAMES:dict = {"ServerUrl": "server", "EnrollCode": "enroll_code", "Folders": "folders", "Extensions": "extensions", "UploadWindow": "upload_window"}
LIST_KEYS:tuple = ("folders", "extensions", "exclude")
NUMBER_KEYS:tuple = ("max_file_mb", "max_uploads_per_run", "recheck_hours", "wait_result_sec")
WINDOW_PATTERN = re.compile(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)")


class ConfigError(Exception):
    pass


# 설치 프로그램이 적은 값. 목록은 ';' 로 나눔
def read_registry() -> dict:
    import winreg
    given:dict = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            for registry_name, name in REGISTRY_NAMES.items():
                try:
                    value = str(winreg.QueryValueEx(key, registry_name)[0]).strip()
                except FileNotFoundError:
                    continue
                if value:
                    given[name] = [part.strip() for part in value.split(";") if part.strip()] if name in LIST_KEYS else value
    except FileNotFoundError:
        raise ConfigError("설치 설정이 없습니다. 설치 프로그램으로 다시 설치해 주세요.")
    if given.get("upload_window") == "always":          # 설치 값은 비워 둘 수 없어서 (비면 기본값)
        given["upload_window"] = ""
    return given


#------------------------------------------------------------------
# 설정을 읽고 검사한다.
# -option : config_path = 'agent_settings.yaml' ('' 이면 윈도우에 설치된 설정)
# -out: settings:dict = DEFAULT_SETTINGS 와 같은 키, folders 는 실제 경로
#------------------------------------------------------------------
def load_settings(config_path:str = "") -> dict:
    # 1) 읽기
    if config_path:
        import yaml  # pip install PyYAML
        with open(config_path, encoding="utf-8") as config_file:
            given = yaml.safe_load(config_file) or {}
    elif sys.platform == "win32":
        given = read_registry()
    else:
        raise ConfigError("--config 로 설정 파일을 알려 주세요.")
    unknown = sorted(set(given) - set(DEFAULT_SETTINGS))
    if unknown:
        raise ConfigError(f"모르는 설정입니다: {', '.join(unknown)}")
    settings = {**DEFAULT_SETTINGS, **given}

    # 2) 검사
    server = str(settings["server"]).rstrip("/")
    is_local = re.match(r"http://(localhost|127\.0\.0\.1)(:\d+)?$", server) is not None      # 개발 시험용
    if not is_local and not re.fullmatch(r"https://[^/\s?#@]+", server):
        raise ConfigError("server 는 https://서버이름:포트 여야 합니다.")
    settings["server"] = server
    if settings["upload_window"] and not WINDOW_PATTERN.fullmatch(str(settings["upload_window"])):
        raise ConfigError('upload_window 는 "18:00-08:00" 처럼 적어야 합니다.')
    for name in LIST_KEYS:
        if not isinstance(settings[name], list):
            raise ConfigError(f"{name} 는 목록이어야 합니다.")
    for name in NUMBER_KEYS:
        if isinstance(settings[name], bool) or not isinstance(settings[name], (int, float)) or settings[name] < 0:
            raise ConfigError(f"{name} 는 0 이상의 수여야 합니다.")

    # 3) 실제 폴더로
    settings["extensions"] = [str(extension).lower() for extension in settings["extensions"]]
    settings["folders"] = remove_nested([resolve_folder(str(folder)) for folder in settings["folders"]])
    return settings


# 'Desktop' → 'C:\\Users\\kim\\OneDrive\\바탕 화면'
def resolve_folder(folder:str) -> str:
    known = KNOWN_FOLDERS.get(folder.lower())
    if known is None:
        return os.path.abspath(os.path.expanduser(os.path.expandvars(folder)))
    registry_name, default_name = known
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SHELL_FOLDERS_KEY) as key:
                return os.path.abspath(os.path.expandvars(winreg.QueryValueEx(key, registry_name)[0]))
        except OSError:
            pass
    return os.path.join(os.path.expanduser("~"), default_name)


# 다른 폴더 안에 든 폴더는 뺌 (같은 파일을 두 번 보지 않게)
def remove_nested(folders:list) -> list:
    kept:list = []
    for folder in sorted(set(folders), key=len):
        if not any(os.path.normcase(folder).startswith(os.path.join(os.path.normcase(parent), "")) for parent in kept):
            kept.append(folder)
    return kept


# 지금 올려도 되는 시간인지. 끝이 시작보다 이르면 자정을 넘는 시간대
def is_upload_time(window:str, now:datetime) -> bool:
    if not window:
        return True
    start_hour, start_minute, end_hour, end_minute = (int(part) for part in WINDOW_PATTERN.fullmatch(window).groups())
    start, end, current = time(start_hour, start_minute), time(end_hour, end_minute), now.time()
    if start <= end:
        return start <= current < end
    return current >= start or current < end


# 이 사용자의 자료를 두는 폴더
def default_data_dir() -> str:
    if sys.platform == "win32":
        return os.path.join(os.environ["LOCALAPPDATA"], "MoAI", "PcAgent")
    return os.path.join(os.path.expanduser("~"), ".moai_agent")
