#----------------------------------------------------------------------
# 화면에서 승인한 기준 '판' 과 "지금 쓰는 판" (MD-047)
# - 실행 : src/server/app.py 가 설정을 처음 읽을 때 overlay_settings(), src/server/criteria_admin.py 가 적용 · 되돌리기 때 씀
# - 두는 곳 : <CRITERIA_ADMIN.DIR>/versions/agency/<기관>/0003/<기관>.yaml · versions/retention/<기관>/0001/<기관>.yaml
#             <CRITERIA_ADMIN.DIR>/active.json = 종류마다 지금 쓰는 판 하나
# - 지키는 것 : 판은 한 번 쓰면 고치지 않는다. settings.yaml 과 원래 있던 기준 파일은 읽기만 한다
#----------------------------------------------------------------------
# active.json 예시
# {"agency": {"mode": "version", "key": "busan", "version": 3, "sha256": "…"}, "retention": {"mode": "settings"}}
#   mode : version = 이 판 · settings = 설정 파일에 적힌 대로 · off = 쓰지 않음.  파일이 없으면 모두 settings
#----------------------------------------------------------------------

import copy
import hashlib
import json
import os
import re
import shutil
import uuid

# 전역 변수들 선언
#----------------------------------------------------------------------
ADMIN_DEFAULTS:dict = {"ENABLED": False, "DIR": "data/criteria_admin", "MANAGERS": [], "MAX_FILE_MB": 50}
SECTIONS:dict = {"agency": "AGENCY_CRITERIA", "retention": "RETENTION"}      # 종류 → settings.yaml 절 이름
KEY_PATTERN = re.compile(r"^[a-z0-9_]{1,40}$")
MODE_VERSION, MODE_SETTINGS, MODE_OFF = "version", "settings", "off"
BASE_KEY:str = "_CRITERIA_ADMIN_BASE"        # 메모리 설정 안에 원래 절을 남겨 두는 자리 (설정 파일 값으로 되돌릴 때 씀)
ERROR_KEY:str = "_CRITERIA_ADMIN_ERRORS"     # 적용하지 못한 까닭 {'agency': '…'}


class ActiveCriteriaError(Exception):
    """판을 쓰거나 읽을 수 없음"""


def merge_admin_settings(settings:dict) -> dict:
    return {**ADMIN_DEFAULTS, **((settings or {}).get("CRITERIA_ADMIN") or {})}


#------------------------------------------------------------------
# 기준 관리 폴더 (상대 경로면 moai_decide 기준)
#------------------------------------------------------------------
def admin_dir(settings:dict, base_dir:str) -> str:
    return os.path.realpath(os.path.join(base_dir, str(merge_admin_settings(settings)["DIR"])))


#------------------------------------------------------------------
# 판 파일 경로. 이름 · 번호가 이상하면 거부 (폴더 밖을 가리키지 못하게)
#------------------------------------------------------------------
def version_path(root:str, kind:str, key:str, version:int) -> str:
    if kind not in SECTIONS or not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise ActiveCriteriaError("판 이름이 잘못됐습니다")
    if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 9999:
        raise ActiveCriteriaError("판 번호가 잘못됐습니다")
    path = os.path.join(root, "versions", kind, key, f"{version:04d}", f"{key}.yaml")
    if os.path.realpath(path) != path:                # 도중에 링크가 끼어 있으면 다른 파일을 읽게 될 수 있음
        raise ActiveCriteriaError("판 폴더에 링크가 있어 쓰지 않습니다")
    return path


def file_sha256(path:str) -> str:
    with open(path, "rb") as target_file:
        return hashlib.sha256(target_file.read()).hexdigest()


#------------------------------------------------------------------
# 새 판 쓰기 : 임시 폴더에 다 쓴 뒤 이름을 바꿈 (도중에 꺼져도 반쯤 쓴 판이 보이지 않게)
# -out: version:int = 새 번호, sha256:str = 파일 지문
#------------------------------------------------------------------
def write_version(root:str, kind:str, key:str, text:str):
    parent = os.path.dirname(os.path.dirname(version_path(root, kind, key, 1)))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    numbers = [int(name) for name in os.listdir(parent) if re.fullmatch(r"\d{4}", name)]
    version = max(numbers, default=0) + 1
    path = version_path(root, kind, key, version)
    temp_dir = os.path.join(parent, f".tmp_{uuid.uuid4().hex}")
    os.makedirs(temp_dir, mode=0o700)
    try:
        temp_path = os.path.join(temp_dir, f"{key}.yaml")
        with open(temp_path, "x", encoding="utf-8") as version_file:
            version_file.write(text)
            version_file.flush()
            os.fsync(version_file.fileno())
        os.rename(temp_dir, os.path.dirname(path))
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return version, file_sha256(path)


#------------------------------------------------------------------
# 방금 쓴 판을 없던 일로 (적용에 실패했을 때만. 한 번이라도 적용된 판은 지우지 않음)
#------------------------------------------------------------------
def discard_version(root:str, kind:str, key:str, version:int):
    shutil.rmtree(os.path.dirname(version_path(root, kind, key, version)), ignore_errors=True)


#------------------------------------------------------------------
# active.json 읽기 / 쓰기
# -out: active:dict = {'agency': {...}, 'retention': {...}}. 파일이 깨졌으면 ActiveCriteriaError
#------------------------------------------------------------------
def read_active(root:str) -> dict:
    path = os.path.join(root, "active.json")
    active = {kind: {"mode": MODE_SETTINGS} for kind in SECTIONS}
    if not os.path.exists(path):
        return active
    try:
        with open(path, encoding="utf-8") as active_file:
            saved = json.load(active_file)
        for kind in SECTIONS:
            entry = saved.get(kind) or active[kind]
            if entry["mode"] not in (MODE_VERSION, MODE_SETTINGS, MODE_OFF):
                raise ValueError(entry["mode"])
            active[kind] = entry
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise ActiveCriteriaError(f"지금 쓰는 판을 적은 파일(active.json)을 읽지 못했습니다 ({type(e).__name__})")
    return active


def write_active(root:str, active:dict):
    os.makedirs(root, mode=0o700, exist_ok=True)
    temp_path = os.path.join(root, f".active_{uuid.uuid4().hex}.tmp")
    try:
        with open(temp_path, "x", encoding="utf-8") as active_file:
            json.dump(active, active_file, ensure_ascii=False, indent=1)
            active_file.flush()
            os.fsync(active_file.fileno())
        os.replace(temp_path, os.path.join(root, "active.json"))
    except BaseException:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


#------------------------------------------------------------------
# 지금 쓰는 판 하나 → 메모리에서 쓸 설정 절
#   => 원래 절에서 켜기 · 파일 자리만 바꾼다 (MAX_CHOICES · INJECT_ITEM 같은 값은 설정 파일 그대로)
# -in : base:dict = settings.yaml 의 원래 절, entry:dict = active.json 의 한 칸
# -out: section:dict. 판 파일이 없거나 지문이 다르면 ActiveCriteriaError
#------------------------------------------------------------------
def section_for(root:str, kind:str, base:dict, entry:dict) -> dict:
    section = copy.deepcopy(base or {})
    if entry["mode"] == MODE_SETTINGS:
        return section
    if entry["mode"] == MODE_OFF:
        section["ENABLED"] = False
        return section
    path = version_path(root, kind, entry.get("key"), entry.get("version"))
    if not os.path.isfile(path):
        raise ActiveCriteriaError(f"승인한 판 파일이 없습니다 ({entry['key']} {entry['version']}판)")
    if file_sha256(path) != entry.get("sha256"):
        raise ActiveCriteriaError(f"승인한 판 파일이 승인할 때와 다릅니다 ({entry['key']} {entry['version']}판)")
    section["ENABLED"] = True
    if kind == "agency":
        section.update(DIR=os.path.dirname(path), DEFAULT=entry["key"])
    else:
        section["FILE"] = path
    return section


#------------------------------------------------------------------
# 설정을 처음 읽은 직후 : 화면에서 정한 판을 덮어쓴다
#   => 기능이 꺼져 있으면 설정을 한 글자도 바꾸지 않는다
#   => 판을 쓸 수 없으면 설정 파일 값으로 조용히 넘어가지 않고, 그 기능을 끄고 까닭을 남긴다
# -in : settings:dict = 메모리 설정 (그 자리에서 고침), base_dir:str = moai_decide 폴더
# -out: messages:list = 시작 로그에 보일 글
#------------------------------------------------------------------
def overlay_settings(settings:dict, base_dir:str) -> list:
    root = admin_dir(settings, base_dir)
    if not merge_admin_settings(settings)["ENABLED"]:
        if os.path.exists(os.path.join(root, "active.json")):
            return ["[warn]기준 관리 화면이 꺼져 있어(CRITERIA_ADMIN.ENABLED=false) 화면에서 승인한 기준을 쓰지 않습니다. 설정 파일의 기준을 씁니다."]
        return []

    settings[BASE_KEY] = {kind: copy.deepcopy(settings.get(name) or {}) for kind, name in SECTIONS.items()}
    settings[ERROR_KEY] = {}
    messages:list = []
    try:
        active, broken = read_active(root), ""
    except ActiveCriteriaError as e:
        active, broken = {}, str(e)
    for kind, name in SECTIONS.items():
        try:
            if broken:
                raise ActiveCriteriaError(broken)
            settings[name] = section_for(root=root, kind=kind, base=settings[BASE_KEY][kind], entry=active[kind])
        except ActiveCriteriaError as e:
            settings[name] = {**settings[BASE_KEY][kind], "ENABLED": False}
            settings[ERROR_KEY][kind] = str(e)
            messages.append(f"[error]기준 관리 => {name} 을 껐습니다: {e}")
            continue
        entry = active[kind]
        if entry["mode"] == MODE_VERSION:
            messages.append(f"*기준 관리: {name} 은 화면에서 승인한 {entry['key']} {entry['version']}판 (설정 파일 값 대신)")
        elif entry["mode"] == MODE_OFF:
            messages.append(f"*기준 관리: {name} 은 화면에서 '쓰지 않음' 으로 정함 (설정 파일 값 대신)")
    return messages
