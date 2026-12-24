#----------------------------------------------------------------------
# 글 임베딩 클라이언트 (MD-013) — 기관 내부 OpenAI 호환 임베딩 서버(/v1/embeddings, bge-m3 계열)를 부른다
# - 설치 : pip install requests
# - 실행 : from src.classifier.text_embedder import TextEmbedder
# - 출처 : specs/MD-013-similar-doc-clusters (spec FR-002 · Assumptions, Clarifications 1)
#----------------------------------------------------------------------
# 지키는 것 :
#   1) 주소는 이 컴퓨터(loopback) 또는 사설망만. 이름이면 풀어 본 IP 가 '모두' 내부여야 한다. 못 풀면 거부.
#      => 판정에 쓴 글이 그대로 나가므로 '모르면 막음'. 환경변수 프록시 · 리다이렉트로 밖에 나가는 길도 막는다.
#   2) embed() 는 예외를 던지지 않는다. 서버가 꺼져 있거나 답이 이상하면 None (분류는 계속, 그 결과는 unembedded).
#   3) 연달아 실패하면 잠시 부르지 않는다. => 대량 분류 때 문서마다 제한 시간을 기다리지 않게.
#   4) 글은 로그 · DB 어디에도 남기지 않는다.
#----------------------------------------------------------------------
# 호출 예시
# embedder = TextEmbedder(base_url='http://127.0.0.1:8090/v1', model='bge-m3')
# vector = embedder.embed('주간 공정회의록 …')      # array('f') 길이 1024 (크기 1 로 맞춤) 또는 None
# print(embedder.check())                            # {'ok': True, 'dim': 1024, 'message': '…'}
#----------------------------------------------------------------------

import ipaddress
import math
import socket
import threading
import time
from array import array
from typing import Optional, Tuple
from urllib.parse import urlsplit

import requests  # pip install requests

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_TIMEOUT_SEC = 5.0       # 임베딩 요청 1건 최대 시간 (초)
FAIL_LIMIT = 3                  # 이 횟수만큼 연달아 실패하면 잠시 쉼
COOLDOWN_SEC = 30.0             # 쉬는 시간 (초) — 지나면 다시 한 번 불러 봄
CHECK_TEXT = "임베딩 서버 점검 문장입니다."   # check() 가 보내는 글 (고객 문서 아님)

# 허용하는 IP 대역. ipaddress 의 is_private 은 문서용 · 링크 로컬(169.254, 클라우드 메타데이터) 대역까지
# '사설'로 보므로 쓰지 않고, 기관 내부망으로 쓰는 대역만 직접 적는다.
ALLOWED_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
]


#------------------------------------------------------------------
# IP 하나가 이 컴퓨터 또는 사설망인지
# -in : ip_text:str = '10.0.0.5'
# -out: allowed:bool
#------------------------------------------------------------------
def is_internal_ip(ip_text:str) -> bool:
    try:
        address = ipaddress.ip_address(ip_text.split("%")[0])   # 'fe80::1%en0' 처럼 붙는 장치 이름은 뺌
    except ValueError:
        return False

    # ::ffff:8.8.8.8 처럼 IPv6 로 감싼 IPv4 는 안쪽 주소로 봄
    mapped_address = getattr(address, "ipv4_mapped", None)
    if mapped_address is not None:
        address = mapped_address

    for network in ALLOWED_NETWORKS:
        if address.version == network.version and address in network:
            return True
    return False


#------------------------------------------------------------------
# 임베딩 서버 주소를 써도 되는지 검사한다.
# -in : base_url:str = 'http://127.0.0.1:8090/v1'
# -out: allowed:bool = True 면 내부 주소
# -out: message:str = 거부 이유 ('' 이면 통과)
#------------------------------------------------------------------
def is_embed_url_allowed(base_url:str) -> Tuple[bool, str]:
    # 1) 주소 모양
    try:
        parts = urlsplit(str(base_url or "").strip())
        host = (parts.hostname or "").strip()
        port = parts.port
    except ValueError:
        return False, "EMBED_URL 모양이 틀렸습니다."
    if parts.scheme not in ["http", "https"] or not host:
        return False, "EMBED_URL 은 http(s)://호스트[:포트]/v1 모양이어야 합니다."

    # 2) 호스트를 IP 로 (IP 글자면 그대로 나옴)
    default_port = 80
    if parts.scheme == "https":
        default_port = 443
    try:
        address_infos = socket.getaddrinfo(host, port or default_port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False, f"EMBED_URL 호스트 이름을 풀 수 없습니다: {host}"

    # 3) 풀린 IP 가 하나라도 밖이면 거부
    for address_info in address_infos:
        ip_text = str(address_info[4][0])
        if not is_internal_ip(ip_text):
            return False, f"EMBED_URL 은 이 컴퓨터 또는 사설망 주소만 쓸 수 있습니다: {host}"
    if not address_infos:
        return False, f"EMBED_URL 호스트 이름을 풀 수 없습니다: {host}"
    return True, ""


#------------------------------------------------------------------
# 벡터를 검사하고 크기 1 로 맞춘다. => 코사인 유사도 = 내적이 되게
# -in : raw_vector:list = [0.12, -0.03, …]
# -out: vector:array('f') 또는 None (비었거나 숫자가 아니거나 크기가 0)
#------------------------------------------------------------------
def normalize_vector(raw_vector) -> Optional[array]:
    if not isinstance(raw_vector, (list, tuple, array)) or len(raw_vector) == 0:
        return None
    try:
        values:list = [float(value) for value in raw_vector]   # 숫자로 바꾼 목록
    except (TypeError, ValueError):
        return None

    length = math.sqrt(math.fsum(value * value for value in values))   # 벡터 크기
    if not math.isfinite(length) or length <= 0:
        return None
    return array("f", [value / length for value in values])            # float32 로 저장 (1,024차원 = 4KB)


#######################################################################################################
# 임베딩 클라이언트
#######################################################################################################
class TextEmbedder:

    #------------------------------------------------------------------
    # -in : base_url:str = 'http://127.0.0.1:8090/v1'
    # -in : model:str = 'bge-m3'
    # -option : timeout_sec:float = 요청 1건 최대 시간 (default=5.0)
    #------------------------------------------------------------------
    def __init__(self, base_url:str, model:str, timeout_sec:float=DEFAULT_TIMEOUT_SEC):
        assert base_url, f'base_url is empty'
        assert model, f'model is empty'
        assert timeout_sec > 0, f'timeout_sec is wrong'
        self.base_url:str = base_url.rstrip("/")   # 끝 '/' 제거
        self.model:str = model                     # 저장소에 벡터와 함께 남는 이름 (다른 모델끼리는 비교하지 않음)
        self.timeout_sec:float = float(timeout_sec)
        self._lock = threading.Lock()              # 여러 요청 스레드가 실패 횟수를 같이 씀
        self._fail_count:int = 0                   # 연달아 실패한 횟수
        self._pause_until:float = 0.0              # 이 시각(monotonic)까지 부르지 않음

    #------------------------------------------------------------------
    # 글 하나의 임베딩을 만든다. (실패하면 None, 예외 없음)
    # -in : text:str = 판정에 쓴 글
    # -out: vector:array('f') = 크기 1 벡터, 실패면 None
    #------------------------------------------------------------------
    def embed(self, text:str) -> Optional[array]:
        if not text or not text.strip():
            return None

        # 1) 쉬는 중이면 바로 포기
        with self._lock:
            if time.monotonic() < self._pause_until:
                return None

        # 2) 요청
        vector, message = self._request(text=text)

        # 3) 실패 횟수 관리
        with self._lock:
            if vector is not None:
                self._fail_count = 0
                return vector
            self._fail_count += 1
            is_paused = self._fail_count >= FAIL_LIMIT
            if is_paused:
                self._pause_until = time.monotonic() + COOLDOWN_SEC

        print(f"[warn]TextEmbedder.embed=>임베딩을 만들지 못함 (분류는 계속): {message}")
        if is_paused:
            print(f"[warn]TextEmbedder.embed=>연달아 {FAIL_LIMIT}번 이상 실패 → {COOLDOWN_SEC:.0f}초 동안 부르지 않음")
        return None

    #------------------------------------------------------------------
    # 서버 점검 : 주소 · 응답 · 차원
    # -out: status:dict = {'ok': True, 'dim': 1024, 'message': ''}
    #------------------------------------------------------------------
    def check(self) -> dict:
        vector, message = self._request(text=CHECK_TEXT)
        if vector is None:
            return {"ok": False, "dim": 0, "message": message}
        return {"ok": True, "dim": len(vector), "message": ""}

    #------------------------------------------------------------------
    # POST {base_url}/embeddings  {"model": "bge-m3", "input": ["글"]}
    # => 출력 {"data": [{"embedding": [0.1, …], "index": 0}], …}
    # -out: vector:array|None, message:str = 실패 이유 (글 내용은 넣지 않음)
    #------------------------------------------------------------------
    def _request(self, text:str):
        # 보내기 직전마다 주소 검사 (이름이 가리키는 IP 가 나중에 바뀔 수 있음)
        allowed, message = is_embed_url_allowed(self.base_url)
        if not allowed:
            return None, message

        try:
            with requests.Session() as session:
                session.trust_env = False   # HTTP_PROXY 같은 환경변수를 무시 (글이 프록시로 나가지 않게)
                response = session.post(self.base_url + "/embeddings",
                                        json={"model": self.model, "input": [text]},
                                        timeout=self.timeout_sec, allow_redirects=False)
            if response.status_code != 200:
                return None, f"HTTP {response.status_code}"
            data = response.json()
            vector = normalize_vector(data["data"][0]["embedding"])
        except Exception as e:
            # 오류 글에 주소 말고 다른 내용이 섞이지 않게 종류 이름만 남김
            return None, f"{type(e).__name__}"

        if vector is None:
            return None, "응답 벡터가 비었거나 숫자가 아님"
        return vector, ""
