#----------------------------------------------------------------------
# 웹 화면에 넣은 주소(URL)에서 파일을 안전하게 받는다 (MD-037)
# - 설치 : 없음 (표준 라이브러리만)
# - 왜 따로 있나 : doc_loader.download_url 은 '처음 주소' 만 검사해서, 바깥 주소가 사내 주소로 넘겨 보내면(리다이렉트) 따라간다.
#     여기서는 1) 넘어갈 때마다 다시 검사하고 2) 검사한 바로 그 IP 로만 접속한다 (검사 뒤 DNS 답이 바뀌는 속임수 방지)
# - 회사 프록시 환경변수(http_proxy)는 쓰지 않는다 (프록시를 거치면 어느 IP 로 가는지 확인할 수 없음)
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# from src.server.url_fetch import fetch_url, normalize_youtube_url, UrlFetchError
# normalize_youtube_url("https://youtu.be/abcdefghijk?si=x")   # => 'https://www.youtube.com/watch?v=abcdefghijk'
# fetched = fetch_url(url="https://a.go.kr/notice.pdf", save_path="/tmp/x/raw", max_bytes=50*1024*1024, block_private=True)
#--------------------------------------------------------------------------------

import http.client
import ipaddress
import re
import socket
import ssl
import time
import urllib.parse
from email.message import Message

# 전역 변수들 선언
#----------------------------------------------------------------------
YOUTUBE_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com"]
YOUTUBE_SHORT_HOST = "youtu.be"
YOUTUBE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")        # 영상 번호는 늘 11글자
REDIRECT_CODES = [301, 302, 303, 307, 308]
MAX_REDIRECTS = 5             # 넘겨 보내기를 따라가는 최대 횟수
CONNECT_TIMEOUT_SEC = 10      # 접속 · 읽기 한 번의 최대 시간
TOTAL_TIMEOUT_SEC = 300       # 파일 하나를 받는 최대 시간 (조금씩 흘려보내며 붙잡는 서버 방지)
CHUNK_BYTES = 256 * 1024
# 바깥 주소처럼 보이지만 안쪽 IPv4 를 품을 수 있는 IPv6 대역 (NAT64 · 6to4)
TUNNEL_NETWORKS = [ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16")]

MSG_BAD_URL = "주소를 https:// 부터 정확히 넣어 주세요."
MSG_PRIVATE = "사내 주소는 받을 수 없습니다. 파일로 올려 주세요."
MSG_FETCH = "주소에서 받지 못했습니다. 주소를 확인하거나 파일로 올려 주세요."


# 화면에 그대로 보일 오류 글을 담는 예외
class UrlFetchError(Exception):
    pass


#------------------------------------------------------------------
# 주소를 나눠 보고, 쓸 수 없는 모양이면 거부한다.
# -in : url:str = 'https://a.go.kr/notice.pdf'
# -out: parts:SplitResult
#------------------------------------------------------------------
def split_url(url:str) -> urllib.parse.SplitResult:
    try:
        parts = urllib.parse.urlsplit(url.strip())
        parts.port                                   # 숫자가 아니면 여기서 ValueError
        has_host = bool(parts.hostname)
    except ValueError:
        raise UrlFetchError(MSG_BAD_URL)
    if parts.scheme not in ("http", "https") or not has_host:
        raise UrlFetchError(MSG_BAD_URL)
    if parts.username is not None or parts.password is not None:
        raise UrlFetchError("아이디나 비밀번호가 든 주소는 받을 수 없습니다. 파일로 올려 주세요.")
    return parts


#------------------------------------------------------------------
# 유튜브 영상 주소면 표준 모양으로 바꾼다.
# => 호스트 이름을 정확히 견준다 ('https://나쁜곳/?youtube.com' 은 유튜브가 아님)
# -in : url:str = 'https://www.youtube.com/shorts/abcdefghijk?feature=share'
# -out: watch_url:str = 'https://www.youtube.com/watch?v=abcdefghijk', 유튜브가 아니면 ''
# -에러: 유튜브인데 영상 하나의 주소가 아니면 UrlFetchError
#------------------------------------------------------------------
def normalize_youtube_url(url:str) -> str:
    parts = split_url(url)
    host = parts.hostname.lower()
    path_parts = [part for part in parts.path.split("/") if part]

    video_id = ""
    if host == YOUTUBE_SHORT_HOST:
        if path_parts:
            video_id = path_parts[0]
    elif host in YOUTUBE_HOSTS:
        if path_parts and path_parts[0] == "shorts" and len(path_parts) > 1:
            video_id = path_parts[1]
        else:
            video_id = urllib.parse.parse_qs(parts.query).get("v", [""])[0]
    else:
        return ""

    if not YOUTUBE_ID_PATTERN.match(video_id):
        raise UrlFetchError("유튜브 영상 하나의 주소를 넣어 주세요.")
    return f"https://www.youtube.com/watch?v={video_id}"


# 바깥 인터넷 주소인지 (사설 · 루프백 · 링크로컬 · 예약 대역이면 False)
def is_public_ip(ip_text:str) -> bool:
    ip = ipaddress.ip_address(ip_text.split("%")[0])
    mapped = getattr(ip, "ipv4_mapped", None)        # '::ffff:10.0.0.1' → 10.0.0.1
    if mapped is not None:
        ip = mapped
    for network in TUNNEL_NETWORKS:
        if ip.version == network.version and ip in network:
            return False
    return ip.is_global and not ip.is_multicast


#------------------------------------------------------------------
# 호스트 이름을 IP 로 바꾸고, 하나라도 사내 주소면 거부한다.
# -in : host:str = 'a.go.kr', port:int = 443, block_private:bool = SECURITY.BLOCK_PRIVATE_URLS
# -out: ip_text:str = 접속할 IP
#------------------------------------------------------------------
def resolve_host(host:str, port:int, block_private:bool) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise UrlFetchError(MSG_FETCH)
    ip_texts = [info[4][0] for info in infos]
    if not ip_texts:
        raise UrlFetchError(MSG_FETCH)
    if block_private:
        for ip_text in ip_texts:
            if not is_public_ip(ip_text):
                raise UrlFetchError(MSG_PRIVATE)
    return ip_texts[0]


#------------------------------------------------------------------
# 검사한 IP 로만 접속하는 연결을 만든다. (인증서와 Host 는 원래 이름으로 확인)
#------------------------------------------------------------------
def open_connection(parts:urllib.parse.SplitResult, block_private:bool) -> http.client.HTTPConnection:
    is_https = parts.scheme == "https"
    port = parts.port or (443 if is_https else 80)
    ip_text = resolve_host(host=parts.hostname, port=port, block_private=block_private)
    raw_socket = socket.create_connection((ip_text, port), timeout=CONNECT_TIMEOUT_SEC)
    if is_https:
        try:
            raw_socket = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=parts.hostname)
        except BaseException:
            raw_socket.close()
            raise
    connection = http.client.HTTPConnection(parts.hostname, port, timeout=CONNECT_TIMEOUT_SEC)
    connection.sock = raw_socket                     # 이미 연결했으므로 다시 이름을 풀지 않음
    return connection


# 요청 줄에 쓸 경로 (한글 · 빈칸은 %XX 로)
def request_target(parts:urllib.parse.SplitResult) -> str:
    safe_chars = "/%:@!$&'()*+,;=~-._"
    target = urllib.parse.quote(parts.path or "/", safe=safe_chars)
    if parts.query:
        target += "?" + urllib.parse.quote(parts.query, safe=safe_chars + "?")
    return target


#------------------------------------------------------------------
# 서버가 알려 준 파일 이름을 꺼낸다.
# -in : disposition:str = "attachment; filename*=UTF-8''%EA%B3%B5.pdf"
# -out: file_name:str = '공.pdf' (없으면 '')
#------------------------------------------------------------------
def name_from_disposition(disposition:str) -> str:
    if not disposition:
        return ""
    message = Message()
    message["Content-Disposition"] = disposition
    file_name = message.get_filename() or ""
    try:
        # 한국 사이트는 이름을 UTF-8 바이트 그대로 보내는 일이 많다 (http.client 는 latin-1 로 읽음)
        file_name = file_name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return urllib.parse.unquote(file_name)


#------------------------------------------------------------------
# 주소에서 파일 하나를 받아 save_path 에 저장한다.
# -in : url:str, save_path:str, max_bytes:int = 이보다 크면 그만 받음, block_private:bool
# -out: fetched:dict = {'host': 처음 주소의 사이트, 'names': [이름 후보 …], 'content_type': 'application/pdf', 'size': 1234}
# -에러: UrlFetchError (글은 화면에 그대로 보임 — 주소의 '?' 뒤는 넣지 않음)
#------------------------------------------------------------------
def fetch_url(url:str, save_path:str, max_bytes:int, block_private:bool) -> dict:
    assert save_path, f'save_path is empty'
    assert max_bytes > 0, f'max_bytes is wrong'
    deadline = time.monotonic() + TOTAL_TIMEOUT_SEC
    first_host = split_url(url).hostname
    current_url = url.strip()
    url_names:list = []

    for _hop in range(MAX_REDIRECTS + 1):
        parts = split_url(current_url)
        url_names.insert(0, urllib.parse.unquote(parts.path.rsplit("/", 1)[-1]))   # 나중 주소의 이름을 먼저 봄
        connection = None
        try:
            connection = open_connection(parts=parts, block_private=block_private)
            connection.request("GET", request_target(parts),
                               headers={"User-Agent": "moai_decide/0.1", "Accept": "*/*", "Accept-Encoding": "identity"})
            response = connection.getresponse()

            # 1) 다른 주소로 넘겨 보내면 처음부터 다시 검사
            if response.status in REDIRECT_CODES and response.getheader("Location"):
                current_url = urllib.parse.urljoin(current_url, response.getheader("Location"))
                continue
            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                print(f"[error]fetch_url=>{first_host} : HTTP {response.status}")   # 429 = 그 사이트가 요청이 많다며 거절
                raise UrlFetchError(MSG_FETCH)

            # 2) 크기를 재면서 저장
            size = save_body(response=response, save_path=save_path, max_bytes=max_bytes, deadline=deadline)
            names = [name_from_disposition(response.getheader("Content-Disposition", ""))] + url_names
            content_type = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            return {"host": first_host, "names": [name for name in names if name], "content_type": content_type, "size": size}
        except (OSError, http.client.HTTPException, ValueError) as e:
            print(f"[error]fetch_url=>{first_host} : {type(e).__name__}")   # 주소 전체는 남기지 않음 (접속 열쇠가 들어 있을 수 있음)
            raise UrlFetchError(MSG_FETCH)
        finally:
            if connection is not None:
                connection.close()
    raise UrlFetchError(MSG_FETCH)


#------------------------------------------------------------------
# 응답 본문을 조금씩 저장한다. 크기 · 시간 한도를 넘거나 중간에 끊기면 거부
#------------------------------------------------------------------
def save_body(response, save_path:str, max_bytes:int, deadline:float) -> int:
    too_big_message = f"파일이 너무 큽니다 (최대 {max_bytes // (1024 * 1024)}MB)."
    expected = response.length                       # Content-Length (모르면 None)
    if expected is not None and expected > max_bytes:
        raise UrlFetchError(too_big_message)
    size = 0
    with open(save_path, "wb") as save_file:
        while True:
            chunk = response.read1(CHUNK_BYTES)      # 온 만큼만 읽음 => 느리게 흘려보내도 시간 한도를 볼 수 있음
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise UrlFetchError(too_big_message)
            if time.monotonic() > deadline:
                raise UrlFetchError("받는 데 너무 오래 걸려 그만두었습니다. 파일로 올려 주세요.")
            save_file.write(chunk)
    is_cut = expected is not None and size < expected   # 앞부분만 받고 판정하면 뒤의 민감한 글을 놓침
    if is_cut or size == 0:
        raise UrlFetchError(MSG_FETCH)
    return size
