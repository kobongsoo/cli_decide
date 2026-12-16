#----------------------------------------------------------------------
# moai_decide 등급 라벨 보조 꼬리표 — NTFS ADS 우선, 사이드카 대체
# - 설치 : 없음 (표준 라이브러리, 윈도우 파일시스템 확인은 ctypes)
# - 실행 : from src.label.tag import choose_tag_mode, write_tag, read_tag
# - 출처 : specs/MD-002-label-writeback (US3, FR-006, plan.md 결정 4 · 6)
# - 설정 : config/settings.yaml 의 LABEL.TAG_MODE · ADS_STREAM_NAME · SIDECAR_SUFFIX
#----------------------------------------------------------------------
# 보조 꼬리표란 :
#   등급 속성을 넣을 수 없는 형식(hwp · dwg · DRM 파일 등)에, 원본 본문은 그대로 두고 라벨 묶음을 붙여 두는 것.
#   - ADS(대체 데이터 스트림) : NTFS 파일에 붙는 숨은 스트림 '<파일>:moai.label'. 탐색기에 안 보이고
#     NTFS 끼리 복사 · 이동 · 이름 바꾸기에 따라간다 (윈도우 Zone.Identifier 와 같은 방식).
#     편집 후 저장 · FAT/exFAT USB · 메일 · zip · 웹 업로드에서는 사라질 수 있다.
#   - 사이드카 : 원본 옆의 '<파일명>.moai-label.json' 파일. 보이는 별도 파일이라 떨어지기 쉽다.
#   => 둘 다 '힌트'다. 사라지면 본문 해시로 DB 에서 다시 찾는다 (GET /label/by-hash).
#
# 방식 선택 (TAG_MODE) :
#   auto    → 윈도우 + NTFS 면 ads, 아니면 sidecar
#   ads     → ads 를 시도, 윈도우가 아니거나 실패하면 sidecar 로 대신 (fallback_reason 기록)
#   sidecar → 항상 사이드카
#   off     → 꼬리표를 만들지 않음 (백신 · DLP 가 ADS 를 문제 삼을 때)
#
# 주의 : 윈도우가 아닌 곳에서 open('a.hwp:moai.label') 을 하면 ':' 가 들어간 '새 파일'이 생긴다.
#        그래서 ADS 읽기 · 쓰기는 os.name == 'nt' 일 때만 한다.
#----------------------------------------------------------------------
# 호출 예시
# mode, reason = choose_tag_mode(tag_mode='auto', path='D:/문서/보고서.hwp')
# tag_result = write_tag(path='D:/문서/보고서.hwp', bundle=bundle, mode=mode, stream_name='moai.label',
#                        sidecar_suffix='.moai-label.json')
# bundle, source = read_tag(path='D:/문서/보고서.hwp', stream_name='moai.label', sidecar_suffix='.moai-label.json')
#----------------------------------------------------------------------

import json
import os
from typing import Callable, Optional, Tuple

from src.label.bundle import file_sha256


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
TAG_MODES = ["auto", "ads", "sidecar", "off"]   # 설정에 쓸 수 있는 값
MAX_TAG_BYTES = 1024 * 1024                     # 꼬리표 읽기 최대 크기 (1MB, 라벨 묶음은 1KB 남짓)


#------------------------------------------------------------------
# 경로가 있는 드라이브의 파일시스템 이름을 돌려준다. (윈도우 전용, 그 밖에서는 "")
# => GetVolumePathNameW 로 'C:\' 같은 볼륨 루트를 찾고 GetVolumeInformationW 로 'NTFS' · 'FAT32' · 'exFAT' 를 얻는다.
# -in : path:str = 'D:\\문서\\보고서.hwp'
# -out: filesystem:str = 'NTFS' (모르면 "")
#------------------------------------------------------------------
def get_filesystem_type(path:str) -> str:
    if os.name != "nt":
        return ""

    try:
        import ctypes   # 윈도우 API 호출용 (표준 라이브러리)

        absolute_path = os.path.abspath(path)
        volume_buffer = ctypes.create_unicode_buffer(261)   # MAX_PATH + 1
        got_volume = ctypes.windll.kernel32.GetVolumePathNameW(absolute_path, volume_buffer, 261)
        if not got_volume:
            return ""

        filesystem_buffer = ctypes.create_unicode_buffer(261)
        got_info = ctypes.windll.kernel32.GetVolumeInformationW(
            volume_buffer.value, None, 0, None, None, None, filesystem_buffer, 261
        )
        if not got_info:
            return ""
        return filesystem_buffer.value
    except Exception as e:
        print(f"[warn]get_filesystem_type=>{path}: {e}")
        return ""


#------------------------------------------------------------------
# 보조 꼬리표 방식을 정한다. (FR-006)
# -in : tag_mode:str = 'auto' | 'ads' | 'sidecar' | 'off'
# -in : path:str = 꼬리표를 붙일 원본 경로
# -option : os_name:str = 운영체제 이름 (default=os.name, 시험에서는 'nt' 로 바꿔 넣음)
# -option : filesystem_func:Callable = 경로 → 파일시스템 이름 함수 (default=get_filesystem_type, 시험에서 가짜로)
# -out: mode:str = 'ads' | 'sidecar' | 'off'
# -out: reason:str = ads 를 고르지 못한 이유 (auto · ads 일 때만, 아니면 "")
#------------------------------------------------------------------
def choose_tag_mode(tag_mode:str, path:str, os_name:Optional[str]=None,
                    filesystem_func:Optional[Callable]=None) -> Tuple[str, str]:
    if os_name is None:
        os_name = os.name
    if filesystem_func is None:
        filesystem_func = get_filesystem_type

    normalized_mode = (tag_mode or "auto").strip().lower()
    if normalized_mode not in TAG_MODES:
        return "sidecar", f"알 수 없는 TAG_MODE '{tag_mode}' → 사이드카"

    #-------------------------------------------------------------------
    # off · sidecar : 그대로
    #-------------------------------------------------------------------
    if normalized_mode == "off":
        return "off", ""
    if normalized_mode == "sidecar":
        return "sidecar", ""

    #-------------------------------------------------------------------
    # auto · ads : 윈도우 + NTFS 일 때만 ads
    #-------------------------------------------------------------------
    if os_name != "nt":
        return "sidecar", "서버가 윈도우가 아니라 ADS 를 쓸 수 없음"

    filesystem = filesystem_func(path) or ""
    if filesystem.upper() != "NTFS":
        shown_filesystem = filesystem
        if not shown_filesystem:
            shown_filesystem = "알 수 없음"
        return "sidecar", f"NTFS 가 아님 ({shown_filesystem})"

    return "ads", ""


#------------------------------------------------------------------
# ADS 경로 문자열 ('<파일>:<스트림>')
#------------------------------------------------------------------
def ads_path(path:str, stream_name:str) -> str:
    return f"{path}:{stream_name}"


#------------------------------------------------------------------
# 사이드카 경로 ('보고서.hwp' → '보고서.hwp.moai-label.json')
#------------------------------------------------------------------
def sidecar_path(path:str, sidecar_suffix:str) -> str:
    return f"{path}{sidecar_suffix}"


#------------------------------------------------------------------
# 라벨 묶음을 꼬리표에 쓸 바이트로 (사람이 읽기 쉽게 들여쓰기한 UTF-8 JSON)
#------------------------------------------------------------------
def _bundle_bytes(bundle:dict) -> bytes:
    return json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")


#------------------------------------------------------------------
# NTFS ADS 에 라벨 묶음을 쓴다. 쓰기 전후 본문(기본 스트림) sha256 이 같은지 확인한다. (FR-005)
# -in : path:str = 'D:\\문서\\보고서.hwp'
# -in : bundle:dict = 라벨 묶음
# -in : stream_name:str = 'moai.label'
# -option : os_name:str = 운영체제 이름 (default=os.name)
# -out: ok:bool = True 면 성공
# -out: message:str = 실패 이유
#------------------------------------------------------------------
def write_ads(path:str, bundle:dict, stream_name:str, os_name:Optional[str]=None) -> Tuple[bool, str]:
    if os_name is None:
        os_name = os.name
    if os_name != "nt":
        return False, "윈도우가 아니라 ADS 를 쓸 수 없음"   # 다른 OS 에서는 ':' 가 든 새 파일이 생겨 버림

    try:
        sha256_before = file_sha256(path)
        with open(ads_path(path, stream_name), "wb") as stream_handle:
            stream_handle.write(_bundle_bytes(bundle))
        sha256_after = file_sha256(path)

        if not sha256_before or sha256_before != sha256_after:
            return False, "ADS 를 쓴 뒤 본문 해시가 달라짐 (기록 취소 필요)"
        return True, ""
    except Exception as e:
        return False, f"ADS 쓰기 실패: {e}"


#------------------------------------------------------------------
# NTFS ADS 에서 라벨 묶음을 읽는다.
# -in : path:str = 'D:\\문서\\보고서.hwp'
# -in : stream_name:str = 'moai.label'
# -option : os_name:str = 운영체제 이름 (default=os.name)
# -out: bundle:Optional[dict] = 라벨 묶음 (없거나 읽을 수 없으면 None)
#------------------------------------------------------------------
def read_ads(path:str, stream_name:str, os_name:Optional[str]=None) -> Optional[dict]:
    if os_name is None:
        os_name = os.name
    if os_name != "nt":
        return None
    return _read_json_file(ads_path(path, stream_name))


#------------------------------------------------------------------
# 원본 옆에 사이드카 파일을 쓴다.
# -in : path:str = '/Volumes/데이터/문서/보고서.hwp'
# -in : bundle:dict = 라벨 묶음
# -in : sidecar_suffix:str = '.moai-label.json'
# -out: output_path:str = 만든 사이드카 경로 (실패하면 "")
# -out: message:str = 실패 이유
#------------------------------------------------------------------
def write_sidecar(path:str, bundle:dict, sidecar_suffix:str) -> Tuple[str, str]:
    output_path = sidecar_path(path, sidecar_suffix)
    try:
        with open(output_path, "wb") as sidecar_handle:
            sidecar_handle.write(_bundle_bytes(bundle))
        return output_path, ""
    except Exception as e:
        return "", f"사이드카 쓰기 실패: {e}"


#------------------------------------------------------------------
# 사이드카에서 라벨 묶음을 읽는다.
# -out: bundle:Optional[dict] = 라벨 묶음 (없으면 None)
#------------------------------------------------------------------
def read_sidecar(path:str, sidecar_suffix:str) -> Optional[dict]:
    return _read_json_file(sidecar_path(path, sidecar_suffix))


#------------------------------------------------------------------
# JSON 파일(또는 ADS)을 읽어 dict 로. 없거나 너무 크거나 JSON 이 아니면 None.
#------------------------------------------------------------------
def _read_json_file(json_path:str) -> Optional[dict]:
    try:
        if not os.path.exists(json_path):
            return None
        with open(json_path, "rb") as json_handle:
            raw_bytes = json_handle.read(MAX_TAG_BYTES + 1)
        if len(raw_bytes) > MAX_TAG_BYTES:
            print(f"[warn]_read_json_file=>꼬리표가 너무 큼: {json_path}")
            return None
        loaded = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(loaded, dict):
            return loaded
        return None
    except Exception as e:
        print(f"[warn]_read_json_file=>{json_path}: {e}")
        return None


#------------------------------------------------------------------
# 정한 방식으로 꼬리표를 쓴다. ADS 가 실패하면 사이드카로 대신한다. (FR-006)
# -in : path:str = 원본 경로
# -in : bundle:dict = 라벨 묶음
# -in : mode:str = 'ads' | 'sidecar' | 'off' (choose_tag_mode 결과)
# -in : stream_name:str = 'moai.label'
# -in : sidecar_suffix:str = '.moai-label.json'
# -option : fallback_reason:str = 방식을 고를 때 이미 생긴 대체 이유 (default="")
# -option : os_name:str = 운영체제 이름 (default=os.name)
# -out: tag_result:dict = {'mode': 'ads'|'sidecar'|'off'|'failed', 'output_path': '…', 'fallback_reason': '…', 'message': '…'}
#------------------------------------------------------------------
def write_tag(path:str, bundle:dict, mode:str, stream_name:str, sidecar_suffix:str,
              fallback_reason:str="", os_name:Optional[str]=None) -> dict:
    tag_result = {"mode": mode, "output_path": "", "fallback_reason": fallback_reason, "message": ""}

    #-------------------------------------------------------------------
    # off : 아무것도 쓰지 않음
    #-------------------------------------------------------------------
    if mode == "off":
        tag_result["message"] = "LABEL.TAG_MODE=off 라 꼬리표를 만들지 않음 (등급은 DB · 해시 조회로 확인)"
        return tag_result

    #-------------------------------------------------------------------
    # ads : 실패하면 사이드카로
    #-------------------------------------------------------------------
    if mode == "ads":
        ads_ok, ads_message = write_ads(path=path, bundle=bundle, stream_name=stream_name, os_name=os_name)
        if ads_ok:
            tag_result["output_path"] = ads_path(path, stream_name)
            return tag_result
        tag_result["mode"] = "sidecar"
        tag_result["fallback_reason"] = ads_message

    #-------------------------------------------------------------------
    # sidecar
    #-------------------------------------------------------------------
    output_path, sidecar_message = write_sidecar(path=path, bundle=bundle, sidecar_suffix=sidecar_suffix)
    if not output_path:
        tag_result["mode"] = "failed"
        tag_result["message"] = sidecar_message
        return tag_result

    tag_result["mode"] = "sidecar"
    tag_result["output_path"] = output_path
    return tag_result


#------------------------------------------------------------------
# 파일에 붙은 꼬리표를 읽는다. (ADS → 사이드카 순)
# -in : path:str = 원본 경로
# -in : stream_name:str = 'moai.label'
# -in : sidecar_suffix:str = '.moai-label.json'
# -option : os_name:str = 운영체제 이름 (default=os.name)
# -out: bundle:Optional[dict] = 라벨 묶음 (없으면 None)
# -out: source:str = 'ads' | 'sidecar' | ""
#------------------------------------------------------------------
def read_tag(path:str, stream_name:str, sidecar_suffix:str, os_name:Optional[str]=None) -> Tuple[Optional[dict], str]:
    ads_bundle = read_ads(path=path, stream_name=stream_name, os_name=os_name)
    if ads_bundle is not None:
        return ads_bundle, "ads"

    sidecar_bundle = read_sidecar(path=path, sidecar_suffix=sidecar_suffix)
    if sidecar_bundle is not None:
        return sidecar_bundle, "sidecar"

    return None, ""
