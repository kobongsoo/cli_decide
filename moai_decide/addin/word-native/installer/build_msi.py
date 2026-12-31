#----------------------------------------------------------------------
# MoaiWordAddin.msi 만들기 (MD-049) — 파이썬에 들어 있는 msilib 만 씀 (WiX 를 내려받지 않음)
# - 실행 : 윈도우의 파이썬 3.12 이하 (3.13 부터 msilib 이 빠짐)
#     python build_msi.py --source <빌드 폴더> --out MoaiWordAddin.msi --version 1.0.0
# - 하나의 MSI 가 32비트 Word 와 64비트 Word 를 모두 등록 (64비트 윈도우용)
# - 출처 : https://learn.microsoft.com/en-us/windows/win32/msi/database-tables
#          https://learn.microsoft.com/en-us/visualstudio/vsto/registry-entries-for-vsto-add-ins (Addins 등록 자리)
#----------------------------------------------------------------------
# 설치 값 : SERVERURL=https://서버:포트 (필수), ENROLLCODE=등록코드 (선택, 로그에 가려짐)
# [bong][2026-12-31] MD-040 : --agent moai_agent.exe 를 주면 PC 문서 에이전트를 고를 수 있는 구성 요소(PcAgent)로 넣음. 고르지 않으면 깔리지 않음
#   ADDLOCAL=Main,PcAgent  AGENTFOLDERS="Desktop;Documents"  AGENTEXTENSIONS=".hwp;.docx"  AGENTWINDOW="18:00-08:00" (always = 언제나 올림)
# 올리기 : 새 판을 그대로 깔면 옛 판을 지우고 SERVERURL · ENROLLCODE 는 이어받음

import argparse
import ctypes
import os
import tempfile
import uuid

import msilib
from msilib import schema

# 전역 변수들 선언
#----------------------------------------------------------------------
PRODUCT_NAME = "MoAI Word 등급 확인"
MANUFACTURER = "MoAI"
UPGRADE_CODE = "{3F2B7C64-8E0D-4B57-9C61-5A7E2D0B4910}"        # 판이 바뀌어도 그대로 (바꾸면 옛 판을 못 알아봄)
COMPONENT_SPACE = uuid.UUID("3f2b7c64-8e0d-4b57-9c61-5a7e2d0b4911")   # 구성 요소 GUID 를 이름에서 늘 같게 만듦
KOREAN = 1042
CODEPAGE = 949
SETTINGS_KEY = r"Software\MoAI\WordAddin"
ADDIN_KEY = r"Software\Microsoft\Office\Word\Addins\Moai.WordAddin"
CLASSES = (("{7C0A3E52-5E0B-4B0B-9C1E-0E6B7B0F4901}", "Moai.WordAddin", "MoaiWordAddin.ThisAddIn"),
           ("{7C0A3E52-5E0B-4B0B-9C1E-0E6B7B0F4902}", "Moai.WordAddin.GradePane", "MoaiWordAddin.GradePane"))
FILES = (("INSTALLDIR", "MoaiWordAddin.dll"), ("INSTALLDIR", "Microsoft.Web.WebView2.Core.dll"), ("INSTALLDIR", "LICENSE-WebView2.txt"),
         ("LOADERX64", r"native\x64\WebView2Loader.dll"), ("LOADERX86", r"native\x86\WebView2Loader.dll"), ("LOADERARM", r"native\arm64\WebView2Loader.dll"))
# [bong][2026-12-31] MD-040 PC 문서 에이전트
AGENT_KEY = r"Software\MoAI\PcAgent"
AGENT_TASK = "MoAI_PcAgent"
AGENT_VALUES = (("ServerUrl", "SERVERURL"), ("EnrollCode", "ENROLLCODE"), ("Folders", "AGENTFOLDERS"), ("Extensions", "AGENTEXTENSIONS"), ("UploadWindow", "AGENTWINDOW"))
AGENT_COMPONENTS = ("AgentExe", "AgentTask", "AgentSettings")
HKLM, CLASS_ROOT = 2, r"Software\Classes"
ATTRIBUTE_64BIT, ATTRIBUTE_REGISTRY_KEY = 256, 4


def component_guid(name:str) -> str:
    return "{" + str(uuid.uuid5(COMPONENT_SPACE, name)).upper() + "}"


# 32 · 64비트 자리에 똑같이 쓰는 등록 (Word 추가 기능 + .NET 클래스 두 개)
def registry_rows(version:str) -> list:
    rows:list = [(ADDIN_KEY, "FriendlyName", PRODUCT_NAME), (ADDIN_KEY, "Description", "이 문서의 등급을 확인하고 확정합니다"), (ADDIN_KEY, "LoadBehavior", "#3")]
    assembly = f"MoaiWordAddin, Version={version}.0, Culture=neutral, PublicKeyToken=null"
    for class_id, program_id, class_name in CLASSES:
        class_key = rf"{CLASS_ROOT}\CLSID\{class_id}"
        server_key = rf"{class_key}\InprocServer32"
        rows += [(rf"{CLASS_ROOT}\{program_id}\CLSID", None, class_id), (class_key, None, class_name), (rf"{class_key}\ProgId", None, program_id),
                 (server_key, None, "mscoree.dll"), (server_key, "ThreadingModel", "Both"), (server_key, "RuntimeVersion", "v4.0.30319"),
                 (server_key, "Class", class_name), (server_key, "Assembly", assembly), (server_key, "CodeBase", "file:///[INSTALLDIR]MoaiWordAddin.dll")]
    return rows


# '{' 는 MSI 가 특별하게 읽어 [\{] 로 바꿔 적음
def escape_formatted(value:str) -> str:
    return value if value.startswith("file:") else value.replace("{", "[\\{]").replace("}", "[\\}]")


#------------------------------------------------------------------
# 한글 글자표(949)를 쓰는 빈 MSI 만들기 (msilib 은 글자표를 정할 수 없어 msi.dll 을 직접 부름. 정하지 않으면 한글이 깨짐)
#------------------------------------------------------------------
def create_korean_database(path:str):
    msi = ctypes.WinDLL("msi")
    handle = ctypes.c_uint(0)
    with tempfile.TemporaryDirectory() as folder:
        with open(os.path.join(folder, "codepage.idt"), "w", newline="") as codepage_file:
            codepage_file.write(f"\r\n\r\n{CODEPAGE}\t_ForceCodepage\r\n")
        steps = ((msi.MsiOpenDatabaseW, (ctypes.c_wchar_p(path), ctypes.c_void_p(3), ctypes.byref(handle))),      # 3 = 새로 만듦
                 (msi.MsiDatabaseImportW, (handle, ctypes.c_wchar_p(folder), ctypes.c_wchar_p("codepage.idt"))), (msi.MsiDatabaseCommit, (handle,)))
        for function, values in steps:
            error = function(*values)
            assert error == 0, f'{function.__name__} 실패: {error}'
        msi.MsiCloseHandle(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--agent", default="", help="moai_agent.exe (없으면 Word 추가 기능만)")
    parser.add_argument("--agent-task", default="", help="pc_agent_task.xml")
    arguments = parser.parse_args()
    if os.path.exists(arguments.out):
        os.remove(arguments.out)
    product_code = "{" + str(uuid.uuid5(COMPONENT_SPACE, "product " + arguments.version)).upper() + "}"

    # 1) 빈 데이터베이스와 요약
    create_korean_database(arguments.out)
    database = msilib.OpenDatabase(arguments.out, msilib.MSIDBOPEN_TRANSACT)
    for table in schema.tables:
        table.create(database)
    msilib.add_data(database, "_Validation", schema._Validation_records)
    summary = database.GetSummaryInformation(20)
    for number, value in ((msilib.PID_CODEPAGE, CODEPAGE), (msilib.PID_TITLE, "Installation Database"), (msilib.PID_SUBJECT, PRODUCT_NAME),
                          (msilib.PID_AUTHOR, MANUFACTURER), (msilib.PID_TEMPLATE, f"x64;{KOREAN}"), (msilib.PID_REVNUMBER, msilib.gen_uuid()),
                          (msilib.PID_WORDCOUNT, 2), (msilib.PID_PAGECOUNT, 500), (msilib.PID_APPNAME, "MoAI build_msi.py")):
        summary.SetProperty(number, value)
    summary.Persist()
    database.Commit()

    # 2) 속성 : ENROLLCODE 는 로그에 가림
    msilib.add_data(database, "Property", [
        ("ProductName", PRODUCT_NAME), ("ProductCode", product_code), ("ProductVersion", arguments.version), ("ProductLanguage", str(KOREAN)),
        ("Manufacturer", MANUFACTURER), ("UpgradeCode", UPGRADE_CODE), ("ALLUSERS", "1"), ("ARPNOMODIFY", "1"), ("MSIRESTARTMANAGERCONTROL", "Disable"),
        ("SecureCustomProperties", "OLDVERSION;NEWVERSION;SERVERURL;ENROLLCODE;AGENTFOLDERS;AGENTEXTENSIONS;AGENTWINDOW"), ("MsiHiddenProperties", "ENROLLCODE;OLDENROLLCODE")])

    # 3) 폴더와 파일
    msilib.add_data(database, "Directory", [
        ("TARGETDIR", None, "SourceDir"), ("ProgramFiles64Folder", "TARGETDIR", "."), ("MOAIDIR", "ProgramFiles64Folder", "MoAI"),
        ("INSTALLDIR", "MOAIDIR", "WORDADD|WordAddin"), ("NATIVEDIR", "INSTALLDIR", "native"),
        ("LOADERX64", "NATIVEDIR", "x64"), ("LOADERX86", "NATIVEDIR", "x86"), ("LOADERARM", "NATIVEDIR", "arm64")])
    msilib.add_data(database, "Feature", [("Main", None, PRODUCT_NAME, None, 1, 1, None, 0)])
    files:list = [(directory, relative_path, os.path.join(arguments.source, relative_path), f"File{index}") for index, (directory, relative_path) in enumerate(FILES)]
    if arguments.agent:                                    # 3 = 기본 설치(1)보다 높아 ADDLOCAL 로 고를 때만 깔림
        msilib.add_data(database, "Feature", [("PcAgent", None, "MoAI PC 문서 에이전트", None, 3, 3, None, 0)])
        msilib.add_data(database, "Directory", [("AGENTDIR", "MOAIDIR", "PCAGENT|PcAgent"), ("ProgramMenuFolder", "TARGETDIR", ".")])
        files += [("AGENTDIR", "moai_agent.exe", arguments.agent, "AgentExe"), ("AGENTDIR", "pc_agent_task.xml", arguments.agent_task, "AgentTask")]
    cabinet = msilib.CAB("files.cab")
    components:list = []
    for index, (directory, relative_path, path, name) in enumerate(files):
        sequence_number, _logical = cabinet.append(path, relative_path, name)
        file_name = os.path.basename(relative_path)
        short_name = f"MOAI{index}{os.path.splitext(file_name)[1].upper()}"
        msilib.add_data(database, "File", [(name, name, f"{short_name}|{file_name}", os.path.getsize(path), get_file_version(path), None, 512, sequence_number)])
        components.append((name, component_guid(relative_path), directory, ATTRIBUTE_64BIT, None, name))

    # 4) 레지스트리 : 설정은 64비트 자리에만 (프로그램이 늘 그 자리를 읽음)
    registry:list = [("Settings1", HKLM, SETTINGS_KEY, "ServerUrl", "[SERVERURL]", "Settings"), ("Settings2", HKLM, SETTINGS_KEY, "EnrollCode", "[ENROLLCODE]", "Settings")]
    components.append(("Settings", component_guid("settings"), "INSTALLDIR", ATTRIBUTE_64BIT | ATTRIBUTE_REGISTRY_KEY, None, "Settings1"))
    for name, attributes in (("Office64", ATTRIBUTE_64BIT), ("Office32", 0)):
        rows = registry_rows(arguments.version)
        registry += [(f"{name}_{number}", HKLM, escape_formatted(key), value_name, escape_formatted(value), name) for number, (key, value_name, value) in enumerate(rows)]
        components.append((name, component_guid(name), "INSTALLDIR", attributes | ATTRIBUTE_REGISTRY_KEY, None, f"{name}_0"))
    if arguments.agent:
        registry += [(f"AgentSettings{number}", HKLM, AGENT_KEY, value_name, f"[{property_name}]", "AgentSettings")
                     for number, (value_name, property_name) in enumerate(AGENT_VALUES)]
        components.append(("AgentSettings", component_guid("agent settings"), "AGENTDIR", ATTRIBUTE_64BIT | ATTRIBUTE_REGISTRY_KEY, None, "AgentSettings0"))
        msilib.add_data(database, "Shortcut", [("AgentList", "ProgramMenuFolder", "MOAILIST|내 PC 문서 등급", "AgentExe", "[#AgentExe]", "ui", None, None, None, None, None, "AGENTDIR")])
    msilib.add_data(database, "Component", components)
    msilib.add_data(database, "Registry", registry)
    msilib.add_data(database, "FeatureComponents", [("PcAgent" if component[0] in AGENT_COMPONENTS else "Main", component[0]) for component in components])

    # 5) 올리기 : 옛 판의 설정을 이어받고 옛 판을 지움. 더 새 판이 있으면 멈춤
    msilib.add_data(database, "Upgrade", [(UPGRADE_CODE, None, arguments.version, None, 1, None, "OLDVERSION"), (UPGRADE_CODE, arguments.version, None, None, 2, None, "NEWVERSION")])
    msilib.add_data(database, "RegLocator", [("OldServer", HKLM, SETTINGS_KEY, "ServerUrl", 2 | 16), ("OldEnroll", HKLM, SETTINGS_KEY, "EnrollCode", 2 | 16)])
    msilib.add_data(database, "AppSearch", [("OLDSERVERURL", "OldServer"), ("OLDENROLLCODE", "OldEnroll")])
    msilib.add_data(database, "CustomAction", [("KeepServer", 51, "SERVERURL", "[OLDSERVERURL]"), ("KeepEnroll", 51, "ENROLLCODE", "[OLDENROLLCODE]")])
    keep_agent:list = []
    if arguments.agent:
        # 에이전트만 깐 PC 는 서버 주소가 에이전트 자리에만 있음
        msilib.add_data(database, "RegLocator", [(f"OldAgent{number}", HKLM, AGENT_KEY, value_name, 2 | 16) for number, (value_name, _name) in enumerate(AGENT_VALUES)])
        msilib.add_data(database, "AppSearch", [("OLD" + property_name, f"OldAgent{number}") for number, (_value, property_name) in enumerate(AGENT_VALUES)])
        for number, (_value, property_name) in enumerate(AGENT_VALUES[2:]):
            msilib.add_data(database, "CustomAction", [(f"KeepAgent{number}", 51, property_name, f"[OLD{property_name}]")])
            keep_agent.append((f"KeepAgent{number}", f"OLD{property_name} AND NOT {property_name}", 62 + number))
        # 시스템 권한으로 함 : 34 = 프로그램 실행, 18 = 깔린 exe 실행, 1024 + 2048 = 설치 도중 시스템 권한, 256 = 설치가 실패했을 때, 64 = 실패해도 계속
        schtasks, as_system = '"[System64Folder]schtasks.exe"', 1024 + 2048
        msilib.add_data(database, "CustomAction", [
            ("StopAgent", 34 + as_system + 64, "TARGETDIR", '"[System64Folder]taskkill.exe" /f /t /im moai_agent.exe'),
            ("DeleteTask", 34 + as_system + 64, "TARGETDIR", f'{schtasks} /delete /f /tn "{AGENT_TASK}"'),
            ("PurgeAgent", 18 + as_system + 64, "AgentExe", "purge"),
            ("UndoTask", 34 + as_system + 64 + 256, "TARGETDIR", f'{schtasks} /delete /f /tn "{AGENT_TASK}"'),
            ("CreateTask", 34 + as_system, "TARGETDIR", f'{schtasks} /create /f /tn "{AGENT_TASK}" /xml "[AGENTDIR]pc_agent_task.xml"')])
        # &PcAgent=2 지우는 중 · 3 까는 중. 새 판으로 올릴 때는 직원의 목록과 출입증을 남김
        msilib.add_data(database, "InstallExecuteSequence", [
            ("StopAgent", "&PcAgent=2", 1701), ("DeleteTask", "&PcAgent=2", 1702), ("PurgeAgent", "&PcAgent=2 AND NOT UPGRADINGPRODUCTCODE", 1703),
            ("RemoveShortcuts", None, 3200), ("UndoTask", "&PcAgent=3", 4101), ("CreateTask", "&PcAgent=3", 4102), ("CreateShortcuts", None, 4500)])
    msilib.add_data(database, "LaunchCondition", [
        ("Installed OR SERVERURL ~<< \"https://\" OR SERVERURL ~<< \"http://localhost:\"", "설치 명령에 SERVERURL=https://서버이름:포트 를 적어야 합니다."),
        ("NOT NEWVERSION", "더 새 판이 이미 설치돼 있습니다."), ("VersionNT64", "64비트 윈도우에서만 설치할 수 있습니다.")])

    # 6) 순서
    keep = [("KeepServer", "OLDSERVERURL AND NOT SERVERURL", 60), ("KeepEnroll", "OLDENROLLCODE AND NOT ENROLLCODE", 61)]
    # [bong][2026-12-31] MD-040 : MigrateFeatureStates = 올릴 때 전에 고른 구성 요소를 그대로
    common = [("FindRelatedProducts", None, 25), ("AppSearch", None, 50)] + keep + keep_agent + [("MigrateFeatureStates", None, 1200),("LaunchConditions", None, 100), ("CostInitialize", None, 800), ("FileCost", None, 900),
                                                                                     ("CostFinalize", None, 1000)]
    msilib.add_data(database, "InstallUISequence", common + [("ExecuteAction", None, 1300)])
    msilib.add_data(database, "InstallExecuteSequence", common + [
        ("InstallValidate", None, 1400), ("InstallInitialize", None, 1500), ("RemoveExistingProducts", None, 1510), ("ProcessComponents", None, 1600),
        ("UnpublishFeatures", None, 1800), ("RemoveRegistryValues", None, 2600), ("RemoveFiles", None, 3500), ("InstallFiles", None, 4000),
        ("WriteRegistryValues", None, 5000), ("RegisterProduct", None, 6100), ("PublishFeatures", None, 6300), ("PublishProduct", None, 6400), ("InstallFinalize", None, 6600)])
    cabinet.commit(database)
    database.Commit()
    print(f"*만듦:{arguments.out} {arguments.version} {product_code}")


# DLL 의 판 번호 (올릴 때 새 DLL 로 바뀌게). 없으면 None
def get_file_version(path:str):
    api = ctypes.windll.version
    size = api.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    api.GetFileVersionInfoW(path, 0, size, data)
    pointer, length = ctypes.c_void_p(), ctypes.c_uint()
    api.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length))
    numbers = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32 * 4)).contents
    high, low = numbers[2], numbers[3]
    return f"{high >> 16}.{high & 0xffff}.{low >> 16}.{low & 0xffff}"


if __name__ == "__main__":
    main()
