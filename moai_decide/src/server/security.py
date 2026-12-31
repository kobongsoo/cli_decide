#----------------------------------------------------------------------
# moai_decide 서버 보안 검사 — 입력 경로 제한 + API 키 확인
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.server.security import validate_source_path, is_api_key_valid
# - 설정 : config/settings.yaml 의 SECURITY 섹션
#     API_KEY            : 비어 있으면 키 검사 안 함. 값이 있으면 요청 헤더 X-API-Key 가 같아야 함
#     ALLOWED_LOCAL_DIRS : 로컬 파일은 이 폴더 아래만 허용. 빈 목록이면 제한 없음
#     BLOCK_PRIVATE_URLS : true 면 내부망·localhost 주소(URL)를 막음 (SSRF 방지)
#     INCLUDE_EXCERPT    : true 면 응답 근거(detail)에 추출 글·대사 일부를 담음
#   [bong][2026-12-16] ASYNC.CALLBACK_ALLOW_HOSTS : 비동기 분류 콜백을 보낼 수 있는 호스트 목록 (is_callback_url_allowed)
#   [bong][2026-12-17] MD-014 TEXT_API.MIN_CHARS · MAX_INPUT_CHARS : 텍스트 판정 입력 길이 · NUL 검사 (validate_text_input)
# - 만든 이유 :
#     서버가 0.0.0.0 으로 열려 있고 인증이 없어서, 같은 망의 누구나
#     ① 서버 컴퓨터의 아무 파일 경로나 넣어 분류시키고 (예: /Users/.../.ssh/...)
#     ② 응답 근거에 담긴 추출 글 200자로 내용을 읽어 가거나
#     ③ http://192.168.x.x 같은 내부 주소를 서버가 대신 요청하게 만들 수 있었다.
#----------------------------------------------------------------------
# 호출 예시
# ok, message = validate_source_path(path='/etc/passwd', settings=settings)
# => ok=False, message='허용되지 않은 폴더의 파일입니다: /etc/passwd'
#----------------------------------------------------------------------

import hashlib        # [bong][2026-12-23] MD-031 스캔 루트 ID
import ipaddress
import os
import re
import socket
import unicodedata    # [bong][2026-12-23] MD-031 루트 이름 NFC 비교
import urllib.parse
from typing import Optional, Tuple

# [bong][2026-12-17] MD-014 텍스트 판정 입력 검사 (TEXT_API 기본값 · 정규화)
from src.server.text_api import merge_text_api_settings, normalize_text


#------------------------------------------------------------------
# 호스트 이름이 내부망 · localhost 주소로 풀리는지 확인한다.
# => DNS 로 실제 IP 를 찾아서, 그중 하나라도 사설·루프백·링크로컬·예약 대역이면 내부 주소로 본다.
# -in : hostname:str = 'www.youtube.com' 또는 '192.168.0.10'
# -out: is_private:bool = True 면 내부 주소 (이름을 못 풀어도 안전하게 True)
# -out: reason:str = 판단 이유 (로그·오류 메시지용)
#------------------------------------------------------------------
def is_private_host(hostname:str) -> Tuple[bool, str]:
    assert hostname, f'hostname is empty'

    # 1) DNS 로 IP 목록 얻기
    try:
        address_infos = socket.getaddrinfo(hostname, None)
    except Exception as e:
        # 이름을 못 풀면 어차피 다운로드도 안 되지만, 판단 불가이므로 막는 쪽으로
        return True, f"호스트 이름을 찾을 수 없음: {hostname} ({e})"

    # 2) IP 마다 내부 대역인지 확인
    for address_info in address_infos:
        ip_text = address_info[4][0]          # getaddrinfo 결과의 (주소, 포트, ...) 에서 주소만
        ip_text = ip_text.split("%")[0]       # IPv6 링크로컬의 '%en0' 같은 꼬리 제거
        ip = ipaddress.ip_address(ip_text)

        is_internal = (
            ip.is_private          # 10.x, 172.16~31.x, 192.168.x 등 사설 대역
            or ip.is_loopback      # 127.0.0.1, ::1
            or ip.is_link_local    # 169.254.x (클라우드 메타데이터 주소 포함)
            or ip.is_reserved      # 예약 대역
            or ip.is_multicast     # 멀티캐스트
            or ip.is_unspecified   # 0.0.0.0
        )
        if is_internal:
            return True, f"내부망 주소로 연결됨: {hostname} → {ip_text}"

    return False, ""


#------------------------------------------------------------------
# 분류 요청의 입력 경로(로컬 파일 또는 URL)가 허용되는지 검사한다.
# -in : path:str = '/Volumes/데이터/a.pdf' 또는 'https://example.com/a.pdf'
# -in : settings:dict = settings.yaml 전체 (SECURITY 섹션 사용)
# -out: ok:bool = True 면 허용
# -out: message:str = 막은 이유 (허용이면 "")
#------------------------------------------------------------------
def validate_source_path(path:str, settings:dict) -> Tuple[bool, str]:
    assert isinstance(settings, dict), f'settings must be dict'

    if not path or not path.strip():
        return False, "입력 경로가 비어 있습니다."

    security = settings.get("SECURITY", {})
    lower_path = path.lower()
    is_url_path = lower_path.startswith("http://") or lower_path.startswith("https://")

    #==============================================================
    # 1) URL : 내부망 주소 차단 (BLOCK_PRIVATE_URLS)
    #   주의 : 공개 주소가 내부 주소로 '리다이렉트' 하는 경우까지는 막지 못한다.
    #==============================================================
    if is_url_path:
        block_private_urls = security.get("BLOCK_PRIVATE_URLS", True)   # 기본값 : 막음
        if not block_private_urls:
            return True, ""

        hostname = urllib.parse.urlparse(path).hostname or ""   # 'https://a.com:8080/x' → 'a.com'
        if not hostname:
            return False, f"URL 에서 호스트 이름을 찾을 수 없습니다: {path}"

        is_private, reason = is_private_host(hostname)
        if is_private:
            return False, f"내부망 · localhost 주소는 허용되지 않습니다 ({reason})"
        return True, ""

    #==============================================================
    # 2) 로컬 파일 : 허용 폴더 아래인지 확인 (ALLOWED_LOCAL_DIRS)
    #   realpath 로 '..' 과 심볼릭 링크를 풀어서 비교한다 (예: /Volumes/데이터/../../etc/passwd 차단)
    #==============================================================
    allowed_dirs = security.get("ALLOWED_LOCAL_DIRS", [])   # 빈 목록이면 제한 없음
    if not allowed_dirs:
        return True, ""

    real_path = os.path.realpath(path)   # 상대 경로는 서버 실행 폴더 기준으로 풀림
    for allowed_dir in allowed_dirs:
        real_allowed_dir = os.path.realpath(allowed_dir)
        is_same_dir = real_path == real_allowed_dir
        is_inside_dir = real_path.startswith(real_allowed_dir + os.sep)   # '/a/bc' 가 '/a/b' 로 통과하지 않도록 구분자까지 비교
        if is_same_dir or is_inside_dir:
            return True, ""

    return False, f"허용되지 않은 폴더의 파일입니다: {path} (허용 폴더: {', '.join(allowed_dirs)})"


#------------------------------------------------------------------
# 요청 헤더의 API 키가 맞는지 확인한다.
# -in : given_key:str = 요청 헤더 X-API-Key 값 (없으면 "")
# -in : settings:dict = settings.yaml 전체 (SECURITY.API_KEY 사용)
# -out: ok:bool = True 면 통과 (API_KEY 설정이 비어 있으면 항상 True)
#------------------------------------------------------------------
def is_api_key_valid(given_key:str, settings:dict) -> bool:
    expected_key = settings.get("SECURITY", {}).get("API_KEY", "")
    if not expected_key:
        return True   # 키를 설정하지 않았으면 검사하지 않음

    # 같은 길이 비교 시간을 일정하게 해서 키를 한 글자씩 맞혀 보는 공격(타이밍 공격)을 막음
    import hmac
    return hmac.compare_digest(str(given_key or ""), str(expected_key))


#------------------------------------------------------------------
# 비동기 분류 콜백 주소(callback_url)가 허용되는지 검사한다.
# [bong][2026-12-16] 새로 추가 (MD-001)
#   => 콜백은 서버가 '남이 알려 준 주소'로 직접 요청을 보내는 것이라 SSRF 통로가 될 수 있다.
#   => 그래서 BLOCK_PRIVATE_URLS 처럼 '내부망이면 막기'가 아니라,
#      ASYNC.CALLBACK_ALLOW_HOSTS 에 적힌 호스트만 허용한다 (문서중앙화는 보통 사내 주소라 목록 방식이 맞다).
#   => 목록이 비어 있으면 모든 콜백을 막는다.
# -in : callback_url:str = 'https://dms.local/moai/callback'
# -in : settings:dict = settings.yaml 전체 (ASYNC 섹션 사용)
# -out: ok:bool = True 면 허용
# -out: message:str = 막은 이유 (허용이면 "")
#------------------------------------------------------------------
def is_callback_url_allowed(callback_url:str, settings:dict) -> Tuple[bool, str]:
    assert isinstance(settings, dict), f'settings must be dict'

    if not callback_url or not callback_url.strip():
        return False, "callback_url 이 비어 있습니다."

    # 1) http · https 만 허용 (file:// · ftp:// 등 막음)
    parsed_url = urllib.parse.urlparse(callback_url.strip())
    scheme = (parsed_url.scheme or "").lower()
    if scheme not in ["http", "https"]:
        return False, f"callback_url 은 http 또는 https 만 허용합니다: {callback_url}"

    # 2) 호스트 이름 꺼내기 ('https://DMS.local:8443/cb' → 'dms.local', urlparse 가 소문자로 바꿔 줌)
    hostname = parsed_url.hostname or ""
    if not hostname:
        return False, f"callback_url 에서 호스트 이름을 찾을 수 없습니다: {callback_url}"

    # 3) 허용 목록 비교 (대소문자 무시, 포트는 보지 않음)
    allow_hosts = settings.get("ASYNC", {}).get("CALLBACK_ALLOW_HOSTS", []) or []
    if not allow_hosts:
        return False, "콜백 허용 호스트(ASYNC.CALLBACK_ALLOW_HOSTS)가 비어 있어 콜백을 보낼 수 없습니다."

    for allow_host in allow_hosts:
        if str(allow_host).strip().lower() == hostname.lower():
            return True, ""

    return False, f"허용되지 않은 콜백 호스트입니다: {hostname} (허용: {', '.join(str(host) for host in allow_hosts)})"


#------------------------------------------------------------------
# 출력 폴더(등급 라벨 사본을 쓸 곳)가 허용되는지 검사한다.
# [bong][2026-12-16] 새로 추가 (MD-002 POST /label/apply)
#   => 서버가 '파일을 쓰는' 곳이라 읽기와 같은 SECURITY.ALLOWED_LOCAL_DIRS 규칙을 적용한다 (URL 은 안 됨).
# -in : output_dir:str = '/Volumes/데이터/라벨사본' 또는 'data/label_out'(서버 실행 폴더 기준)
# -in : settings:dict = settings.yaml 전체
# -out: ok:bool = True 면 허용
# -out: message:str = 막은 이유 (허용이면 "")
#------------------------------------------------------------------
def is_output_dir_allowed(output_dir:str, settings:dict) -> Tuple[bool, str]:
    assert isinstance(settings, dict), f'settings must be dict'

    if not output_dir or not output_dir.strip():
        return False, "출력 폴더가 비어 있습니다."

    lower_dir = output_dir.lower()
    if lower_dir.startswith("http://") or lower_dir.startswith("https://"):
        return False, f"출력 폴더는 로컬 경로여야 합니다: {output_dir}"

    # 입력 경로와 같은 규칙(허용 폴더 아래인지, '..' · 링크 풀어서 비교)
    ok, message = validate_source_path(path=output_dir, settings=settings)
    if not ok:
        return False, message.replace("허용되지 않은 폴더의 파일입니다", "허용되지 않은 출력 폴더입니다")
    return True, ""


#######################################################################################################
# [bong][2026-12-16] MD-011 압축파일 · 이메일 재귀 분류 : 컨테이너 작업 폴더 경로 검사
#   => 압축을 푼 하위 항목은 서버의 요청별 작업 폴더(CONTAINER.TMP_DIR 아래)에 생긴다.
#      이 경로는 ALLOWED_LOCAL_DIRS 밖일 수 있으므로, 서버 내부 하위 분류에서는 validate_source_path 대신
#      '이 요청의 작업 폴더 안인지' 를 is_path_inside_dir 로 확인한다 (plan Constitution Check).
#   => 바깥 요청(/classify)이 작업 폴더 경로를 직접 넣는 것은 여전히 ALLOWED_LOCAL_DIRS 규칙으로 막는다
#      (다른 요청의 푼 파일을 읽어 가지 못하게 — 작업 폴더를 허용 목록에 넣지 않음).
#######################################################################################################

#------------------------------------------------------------------
# 경로가 기준 폴더 안인지 확인한다. (realpath 로 '..' · 심볼릭 링크를 풀어서 비교)
# -in : path:str = '/tmp/moai_decide/container/abc/0001.docx'
# -in : base_dir:str = '/tmp/moai_decide/container/abc'
# -out: is_inside:bool = True 면 기준 폴더 안 (기준 폴더 자신은 False)
#------------------------------------------------------------------
def is_path_inside_dir(path:str, base_dir:str) -> bool:
    assert path, f'path is empty'
    assert base_dir, f'base_dir is empty'

    real_path = os.path.realpath(path)
    real_base_dir = os.path.realpath(base_dir)
    return real_path.startswith(real_base_dir + os.sep)   # '/a/bc' 가 '/a/b' 로 통과하지 않도록 구분자까지 비교


#------------------------------------------------------------------
# 압축 항목 이름이 안전한지 확인한다. (zip slip 방어 — 풀면 작업 폴더 밖을 가리키는 이름을 거부)
#   => 거부 : 절대 경로('/etc/passwd'), 드라이브 문자('C:\\x'), 상위 폴더('..'), 빈 이름, NUL 문자
#   => 실제로 풀 때는 이름을 쓰지 않고 '0001.docx' 같은 새 이름을 쓰지만, 스펙대로 이런 항목은 건너뛰고 경고한다.
# -in : name:str = '../../etc/passwd'
# -out: is_safe:bool = True 면 안전
# -out: reason:str = 거부 이유 (안전하면 "")
#------------------------------------------------------------------
def is_safe_archive_member(name:str) -> Tuple[bool, str]:
    if not name or not name.strip():
        return False, "빈 이름"
    if "\x00" in name:
        return False, "NUL 문자"

    normalized_name = name.replace("\\", "/")   # 윈도우 구분자도 같은 규칙으로
    if normalized_name.startswith("/"):
        return False, "절대 경로"

    has_drive_letter = len(normalized_name) >= 2 and normalized_name[1] == ":" and normalized_name[0].isalpha()
    if has_drive_letter:
        return False, "드라이브 문자 경로"

    path_parts = normalized_name.split("/")
    if ".." in path_parts:
        return False, "상위 폴더('..') 포함"

    return True, ""


#------------------------------------------------------------------
# [bong][2026-12-17] MD-014 : 텍스트 판정 요청의 본문을 검사한다. (모델 호출 전, 경로 검사 validate_source_path 대신)
# => 순서 : 길이 초과(가장 싸고, 긴 글을 더 다루지 않게) → NUL 문자 → 정규화 후 빈 글 · 최소 길이
# => 오류 메시지에는 원문을 넣지 않는다 (길이 · 허용값만, FR-007)
# -in : text:str = 요청 본문
# -in : settings:dict = settings.yaml 전체 (TEXT_API.MIN_CHARS · MAX_INPUT_CHARS 사용)
# -out: ok:bool = True 면 통과
# -out: code:str = 'TEXT_TOO_LONG' | 'TEXT_INVALID' | 'TEXT_EMPTY' (통과면 "")
# -out: message:str = 사람이 읽을 설명 (통과면 "")
#------------------------------------------------------------------
def validate_text_input(text:str, settings:dict) -> Tuple[bool, str, str]:
    assert isinstance(settings, dict), f'settings must be dict'
    text_settings = merge_text_api_settings(settings)
    max_input_chars = int(text_settings["MAX_INPUT_CHARS"])   # 이보다 길면 거부
    min_chars = int(text_settings["MIN_CHARS"])               # 정규화 후 이보다 짧으면 거부

    if text is None:
        text = ""

    # 1) 허용 길이 초과 (원문 글자 수 기준)
    if len(text) > max_input_chars:
        return False, "TEXT_TOO_LONG", f"텍스트가 너무 깁니다 ({len(text)}자 > 허용 {max_input_chars}자)."

    # 2) NUL 문자 : 이진 자료를 글로 잘못 보낸 경우가 대부분이라 판정하지 않음
    if "\x00" in text:
        return False, "TEXT_INVALID", "텍스트에 NUL 문자(\\x00)가 있어 판정하지 않았습니다."

    # 3) 정규화 후 빈 글 · 최소 길이
    normalized_length = len(normalize_text(text))
    if normalized_length == 0:
        return False, "TEXT_EMPTY", "판정할 텍스트가 비어 있습니다 (공백 · 제어 문자만 있음)."
    if normalized_length < min_chars:
        return False, "TEXT_EMPTY", f"텍스트가 너무 짧습니다 ({normalized_length}자 < 최소 {min_chars}자)."

    return True, "", ""


#------------------------------------------------------------------
# [bong][2026-12-23] MD-029 : /classify/text 의 agent 칸을 검사한다. (에이전트 가드 기록에 남는 값)
# => 이름 칸에 원문을 넣어 기록에 남기는 것을 막으려고 글자 종류 · 길이를 좁게 둔다.
# => 없는 값 · 빈 값은 통과 (기록할 때 'unknown'). 메시지에는 받은 값을 넣지 않는다.
# -in : agent:dict = {'name': 'deepagent', 'tool_name': 'mpower_save', 'direction': 'save'}
# -out: ok:bool = True 면 통과, code:str = 'AGENT_INVALID' | "", message:str
#------------------------------------------------------------------
AGENT_NAME_PATTERN = re.compile(r"[A-Za-z0-9_\-.:/]{1,64}")
AGENT_DIRECTIONS = ("prompt", "tool_input", "tool_output", "save", "other")

def validate_agent_context(agent:dict) -> Tuple[bool, str, str]:
    # 1) 이름 두 칸
    for field_name in ["name", "tool_name"]:
        value = agent.get(field_name)
        if value and not AGENT_NAME_PATTERN.fullmatch(value):   # fullmatch : 끝의 줄바꿈도 걸림
            return False, "AGENT_INVALID", f"agent.{field_name} 은 영문 · 숫자 · _ - . : / 만 1~64자로 보내세요."

    # 2) 방향
    direction = agent.get("direction")
    if direction and direction not in AGENT_DIRECTIONS:
        return False, "AGENT_INVALID", f"agent.direction 은 {' | '.join(AGENT_DIRECTIONS)} 중 하나여야 합니다."
    return True, "", ""


#------------------------------------------------------------------
# [bong][2026-12-23] MD-029 : 가드 기록 · 로그에 남겨도 되는 추적 ID 인지 본다.
# => client_ref 는 128자까지 아무 글이나 받으므로 원문이 들어올 수 있다. 식별자 모양이 아니면 남기지 않는다.
# -in : client_ref:str = 'run_20261223_0001'
# -out: safe_ref:Optional[str] = 그대로, 식별자 모양이 아니면 None
#------------------------------------------------------------------
def safe_client_ref(client_ref:Optional[str]) -> Optional[str]:
    if client_ref and re.fullmatch(r"[A-Za-z0-9_\-.:/]{1,128}", client_ref):
        return client_ref
    return None


#######################################################################################################
# [bong][2026-12-23] MD-031 공유폴더 스캔 루트 검사
#   => 스캔은 폴더를 통째로 읽으므로, 요청이 준 경로를 그대로 쓰지 않고 설정에 등록한 루트만 받는다.
#######################################################################################################

#------------------------------------------------------------------
# 설정에 등록한 스캔 루트 목록을 같은 모양으로 정리한다.
# -in : settings:dict = REPO_SCAN.ROOTS 가 든 서버 설정
# -out: roots:list = [{root_id, name, path, system_id, repository}]  (path 는 끝 '/' 를 뗀 절대 경로)
#------------------------------------------------------------------
def list_scan_roots(settings:dict) -> list:
    roots:list = []
    for entry in (settings.get("REPO_SCAN") or {}).get("ROOTS") or []:
        path = os.path.abspath(str(entry["path"]))
        root_id = hashlib.sha1(unicodedata.normalize("NFC", path).encode("utf-8")).hexdigest()[:12]   # 식별용 (보안 용도 아님)
        roots.append({"root_id": root_id, "name": str(entry.get("name") or os.path.basename(path)), "path": path,
                      "system_id": entry.get("system_id") or None, "repository": entry.get("repository") or None})
    return roots


#------------------------------------------------------------------
# 요청한 루트가 등록돼 있고 허용 폴더 아래인지 확인한다.
# -in : root_text:str = 등록한 이름('설계팀') 또는 경로('/Volumes/nas/설계팀')
# -in : settings:dict = 서버 설정
# -out: ok:bool, root:dict (실패면 {}), code:str = ROOT_NOT_REGISTERED | PATH_NOT_ALLOWED, message:str
#------------------------------------------------------------------
def validate_scan_root(root_text:str, settings:dict) -> Tuple[bool, dict, str, str]:
    assert isinstance(settings, dict), f'settings must be dict'

    # 1) 등록된 루트에서 찾기 (이름 또는 정리한 경로가 같은 것)
    wanted_name = unicodedata.normalize("NFC", root_text or "").strip()
    found_root = None
    if wanted_name:
        wanted_path = os.path.abspath(wanted_name)   # '..' 과 끝 '/' 를 정리
        for root in list_scan_roots(settings=settings):
            is_same_name = unicodedata.normalize("NFC", root["name"]) == wanted_name
            is_same_path = unicodedata.normalize("NFC", root["path"]) == wanted_path
            if is_same_name or is_same_path:
                found_root = root
                break
    if found_root is None:
        return False, {}, "ROOT_NOT_REGISTERED", f"등록되지 않은 폴더입니다: {root_text} (settings.yaml REPO_SCAN.ROOTS 에 추가하세요)"

    # 2) 루트 자체가 심볼릭 링크면 거부 (링크를 바꿔 다른 폴더를 읽게 하는 것을 막음)
    if os.path.islink(found_root["path"]):
        return False, {}, "PATH_NOT_ALLOWED", f"심볼릭 링크는 스캔 폴더로 쓸 수 없습니다: {found_root['path']}"

    # 3) 허용 폴더 아래인지 (다른 입력 경로와 같은 규칙)
    path_ok, path_message = validate_source_path(path=found_root["path"], settings=settings)
    if not path_ok:
        return False, {}, "PATH_NOT_ALLOWED", path_message
    return True, found_root, "", ""


#------------------------------------------------------------------
# [bong][2026-12-28] MD-038 근거 가림 설정 검사 (서버 시작 때 한 번)
#   => 틀린 값이 있어도 서버는 켜진다. 실제로는 가장 강하게 가리는 값이 쓰인다 (evidence_redact.merge_redact_settings)
# -in : settings:dict = settings.yaml 전체
# -out: is_ok:bool, code:str = '' | 'REDACT_SETTINGS_INVALID', message:str = 무엇이 틀렸는지
#------------------------------------------------------------------
def validate_redact_settings(settings:dict) -> Tuple[bool, str, str]:
    from src.server.evidence_redact import merge_redact_settings   # 이 검사를 부를 때만 필요
    _redact_settings, errors = merge_redact_settings(settings)
    if errors:
        return False, "REDACT_SETTINGS_INVALID", "EVIDENCE_REDACT 설정이 틀립니다: " + " / ".join(errors)
    return True, "", ""


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : 망 등급 경보를 보낼 수 있는지 (주소가 허용 호스트인지 · 서명 비밀값이 있는지)
# -out: is_ok:bool, message:str (ALERT_URL 이 비어 있으면 True)
#------------------------------------------------------------------
def check_zone_alert_target(settings:dict) -> Tuple[bool, str]:
    alert_url = (settings.get("ZONE_CHECK") or {}).get("ALERT_URL") or ""
    if not alert_url:
        return True, ""
    is_ok, message = is_callback_url_allowed(callback_url=alert_url, settings=settings)
    if not is_ok:
        return False, f"ZONE_CHECK.ALERT_URL 로 경보를 보내지 않습니다: {message}"
    if not (settings.get("ASYNC") or {}).get("CALLBACK_SECRET"):
        return False, "ZONE_CHECK.ALERT_URL 로 경보를 보내지 않습니다: 서명 비밀값(ASYNC.CALLBACK_SECRET)이 비어 있습니다."
    return True, ""


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : 망 등급 점검 설정 검사 (서버 시작 때 한 번)
#   => 허용 등급이 틀리면 ValueError 로 시작을 막는다 (점검되는 줄 알고 지나치지 않게)
#   => 경보 주소만 틀리면 서버는 켜고 경보만 보내지 않는다 (위반 표시 · 목록은 동작)
# -out: warning:str = '' | 경보를 보내지 못하는 이유
#------------------------------------------------------------------
def validate_zone_settings(settings:dict) -> str:
    from src.server.zone_check import build_zone_rules, merge_zone_settings   # 이 검사를 부를 때만 필요
    zone_settings = merge_zone_settings(settings)
    if not zone_settings["ENABLED"]:
        return ""
    build_zone_rules(settings)
    max_per_min = zone_settings["ALERT_MAX_PER_MIN"]
    if isinstance(max_per_min, bool) or not isinstance(max_per_min, int) or max_per_min < 0:
        raise ValueError(f"ZONE_CHECK.ALERT_MAX_PER_MIN 은 0 이상의 정수여야 합니다: {max_per_min}")
    _is_ok, message = check_zone_alert_target(settings)
    return message


#######################################################################################################
# [bong][2026-12-29] MD-047 기준 관리 화면의 관리자 키
#   => 사람마다 다른 키로 누구인지 정한다 (화면에 적은 이름을 믿지 않음). 설정에는 키의 sha256 만 적는다
#   => 키는 tools/make_manager_key.py 가 만드는 256비트 무작위 글이라 짐작할 수 없으므로 느린 해시를 쓰지 않는다
#######################################################################################################
MANAGER_KEY_SHA256 = re.compile(r"^[0-9a-f]{64}$")


#------------------------------------------------------------------
# 설정의 관리자 목록 검사
# -in : settings:dict = settings.yaml 전체 (CRITERIA_ADMIN.MANAGERS = [{NAME, KEY_SHA256}, …])
# -out: managers:list = [(이름, 지문), …], error:str = '' 이면 정상 (틀리면 목록은 비움 → 기능이 꺼짐)
#------------------------------------------------------------------
def load_managers(settings:dict) -> Tuple[list, str]:
    entries = (settings.get("CRITERIA_ADMIN") or {}).get("MANAGERS") or []
    managers:list = []
    if not isinstance(entries, list):
        return [], "MANAGERS 는 목록이어야 합니다"
    for entry in entries:
        if not isinstance(entry, dict):
            return [], "MANAGERS 의 한 칸은 {NAME, KEY_SHA256} 이어야 합니다"
        name = unicodedata.normalize("NFC", str(entry.get("NAME") or "")).strip()
        key_sha256 = str(entry.get("KEY_SHA256") or "").strip().lower()
        if not name or len(name) > 40:
            return [], "관리자 이름이 비었거나 너무 깁니다"
        if not MANAGER_KEY_SHA256.match(key_sha256):
            return [], f"관리자 '{name}' 의 KEY_SHA256 이 sha256(64자)이 아닙니다"
        if any(name == other_name for other_name, _ in managers):
            return [], f"관리자 이름이 겹칩니다: {name}"
        if any(key_sha256 == other_key for _, other_key in managers):
            return [], f"관리자 '{name}' 의 키가 다른 관리자와 같습니다"
        managers.append((name, key_sha256))
    return managers, ""


#------------------------------------------------------------------
# 키 → 관리자 이름 (없으면 ''). 모든 관리자와 끝까지 견주어 걸리는 시간이 같게 함
#------------------------------------------------------------------
def manager_of_key(given_key:str, managers:list) -> str:
    import hmac
    given_sha256 = hashlib.sha256(str(given_key or "").encode("utf-8")).hexdigest()
    found = ""
    for name, key_sha256 in managers:
        if hmac.compare_digest(given_sha256, key_sha256):
            found = name
    return found


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : Word 애드인 설정 검사 (틀리면 애드인만 끔)
# -in : addin_settings:dict = 기본값을 채운 ADDIN 절, settings:dict = settings.yaml 전체
# -out: message:str = '' 이면 정상
#------------------------------------------------------------------
def validate_addin_settings(addin_settings:dict, settings:dict) -> str:
    # 1) 주소 : Office 는 HTTPS 작업창만 엶 (개발용 localhost 만 예외)
    for name in ("PUBLIC_BASE_URL", "OFFICE_JS_URL"):
        try:
            parts = urllib.parse.urlsplit(str(addin_settings[name] or ""))
            is_local = parts.hostname in ("localhost", "127.0.0.1")
            is_plain = bool(parts.hostname) and parts.username is None and not re.search(r"[\s;,'\"<>]", parts.netloc)
        except ValueError:
            return f"ADDIN.{name} 주소 형식이 틀립니다."
        if not is_plain or not (parts.scheme == "https" or (parts.scheme == "http" and is_local)):
            return f"ADDIN.{name} 은 https:// 주소여야 합니다."
        if name == "PUBLIC_BASE_URL" and (parts.path not in ("", "/") or parts.query or parts.fragment):
            return "ADDIN.PUBLIC_BASE_URL 은 'https://서버이름:포트' 까지만 적습니다."

    # 2) manifest 의 Id (GUID)
    if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", str(addin_settings["ADDIN_ID"] or "")):
        return "ADDIN.ADDIN_ID 에 GUID 를 넣어야 합니다 (python -c 'import uuid; print(uuid.uuid4())' 로 한 번 만들어 계속 씀)."

    # 3) 숫자
    for name, minimum in (("MAX_SEND_CHARS", 1), ("RECOMMENDATION_TTL_SEC", 1), ("MAX_RECOMMENDATIONS", 1), ("KEEP_DAYS", 0), ("LIST_LIMIT", 1)):
        value = addin_settings[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            return f"ADDIN.{name} 은 {minimum} 이상의 정수여야 합니다."
    max_input_chars = int((settings.get("TEXT_API") or {}).get("MAX_INPUT_CHARS", 20000))
    if addin_settings["MAX_SEND_CHARS"] > max_input_chars:
        return f"ADDIN.MAX_SEND_CHARS 는 TEXT_API.MAX_INPUT_CHARS({max_input_chars}) 이하여야 합니다."
    return ""


#------------------------------------------------------------------
# [bong][2026-12-30] MD-048 : 접속 키 없이 쓰는 방법(ADDIN.AUTH) 검사 (틀리면 애드인만 끔)
# -in : auth:dict = 기본값을 채운 ADDIN.AUTH, settings:dict = settings.yaml 전체
# -out: message:str = '' 이면 정상
#------------------------------------------------------------------
def validate_addin_auth_settings(auth:dict, settings:dict) -> str:
    from src.label.bundle import resolve_secret
    methods = auth["METHODS"]
    if not isinstance(methods, list) or any(method not in ("device", "windows") for method in methods):
        return "ADDIN.AUTH.METHODS 에는 device · windows 만 적을 수 있습니다."
    if not methods:
        return ""
    # 키가 없으면 다른 컴퓨터에서 모든 API 가 막히거나(애드인) 열려(나머지) 있어 출입증을 나누는 뜻이 없음
    if not (settings.get("SECURITY") or {}).get("API_KEY"):
        return "ADDIN.AUTH 를 쓰려면 SECURITY.API_KEY 를 먼저 정해야 합니다."
    if auth["APPROVAL"] not in ("manual", "auto"):
        return "ADDIN.AUTH.APPROVAL 은 manual 이나 auto 여야 합니다."
    networks = auth["ALLOWED_NETWORKS"]
    if not isinstance(networks, list):
        return "ADDIN.AUTH.ALLOWED_NETWORKS 는 목록이어야 합니다."
    for network in networks:
        try:
            is_everyone = ipaddress.ip_network(str(network)).prefixlen == 0
        except ValueError:
            return f"ADDIN.AUTH.ALLOWED_NETWORKS 의 주소 범위가 틀립니다: {network}"
        if is_everyone:
            return "ADDIN.AUTH.ALLOWED_NETWORKS 에 모든 주소(0.0.0.0/0)는 넣을 수 없습니다."
    if auth["APPROVAL"] == "auto" and not networks:
        return "ADDIN.AUTH.APPROVAL 이 auto 면 ALLOWED_NETWORKS 를 정해야 합니다."
    token_days = auth["TOKEN_DAYS"]
    if isinstance(token_days, bool) or not isinstance(token_days, int) or not 1 <= token_days <= 3650:
        return "ADDIN.AUTH.TOKEN_DAYS 는 1~3650 의 정수여야 합니다."
    if "windows" in methods:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", str(auth["PROXY_USER_HEADER"] or "")):
            return "ADDIN.AUTH.PROXY_USER_HEADER 이름이 틀립니다."
        if len(resolve_secret(auth["PROXY_SECRET"])) < 32:
            return "ADDIN.AUTH.PROXY_SECRET 은 32자 이상이어야 합니다 ('env:이름' 이면 그 환경변수를 확인)."
    return ""


#------------------------------------------------------------------
# [bong][2026-12-30] MD-046 : 확정 요청 검사 (앞뒤 공백을 뗀 값)
# -out: message:str = '' 이면 정상
#------------------------------------------------------------------
def validate_addin_confirm(grade:str, reason:str, author:str) -> str:
    if grade not in ("C", "S", "O"):
        return "등급은 C · S · O 중 하나여야 합니다."
    if len(reason) > 200:
        return "사유는 200자까지 적을 수 있습니다."
    if len(author) > 64:
        return "이름은 64자까지 적을 수 있습니다."
    if not (reason + author).isprintable():   # 줄바꿈 · 제어 문자 · 깨진 글자
        return "사유와 이름에 줄바꿈이나 특수 제어 문자를 넣을 수 없습니다."
    return ""
