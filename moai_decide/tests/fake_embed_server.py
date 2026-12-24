#----------------------------------------------------------------------
# 시험용 가짜 OpenAI 호환 임베딩 서버 (MD-013) — 실제 모델 없이 낱말 해시로 벡터를 만든다
# - 설치 : 없음 (표준 라이브러리 http.server)
# - 실행 : 시험 파일에서 가져다 씀. 따로 띄우려면 python tests/fake_embed_server.py 18090
# - 출처 : specs/MD-013-similar-doc-clusters/plan.md (테스트 — 글 낱말 해시로 벡터)
#----------------------------------------------------------------------
# 벡터 규칙 : 낱말마다 정해진 난수 벡터를 더해 크기 1 로 맞춤 → 같은 낱말이 많을수록 유사도가 높음
#   => bge-m3 가 아니므로 이 서버로 잰 순도 · 유사도는 실제 성능이 아니다 (흐름 확인용)
#----------------------------------------------------------------------
# 호출 예시
# server = FakeEmbedServer()
# server.start()             # server.base_url = 'http://127.0.0.1:54321/v1'
# server.stop()
#----------------------------------------------------------------------

import json
import math
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_DIM = 256   # 가짜 벡터 차원


#------------------------------------------------------------------
# 글 → 벡터 (같은 글이면 늘 같은 값)
# -in : text:str = '주간 공정회의록 …', word_cache:dict = {낱말: 벡터} (빠르게 하려고 다시 씀)
#------------------------------------------------------------------
def text_to_vector(text:str, dim:int=DEFAULT_DIM, word_cache:dict=None) -> list:
    if word_cache is None:
        word_cache = {}
    total:list = [0.0] * dim
    for word in text.split():
        if word not in word_cache:
            generator = random.Random(word)   # 글자열 씨앗은 실행마다 같은 값
            word_cache[word] = [generator.gauss(0, 1) for _ in range(dim)]
        total = [a + b for a, b in zip(total, word_cache[word])]   # 낱말 벡터를 더함
    length = math.sqrt(sum(value * value for value in total))
    if length == 0:
        return total
    return [value / length for value in total]


#######################################################################################################
class FakeEmbedServer:

    #------------------------------------------------------------------
    # -option : status:int = 200 이 아니면 그 오류를 돌려줌, delay_sec:float = 답하기 전 기다림
    #------------------------------------------------------------------
    def __init__(self, dim:int=DEFAULT_DIM, status:int=200, delay_sec:float=0.0):
        self.dim:int = dim
        self.status:int = status
        self.delay_sec:float = delay_sec
        self.requests:list = []       # 받은 요청 본문
        self.base_url:str = ""
        self._word_cache:dict = {}
        self._httpd = None

    def start(self, port:int=0):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):   # 시험 출력 조용히
                return

            def do_POST(self):
                raw_body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw_body.decode("utf-8"))
                owner.requests.append(body)
                time.sleep(owner.delay_sec)
                payload = {"error": "fake"}
                status = owner.status
                if self.path != "/v1/embeddings":
                    status = 404
                if status == 200:
                    data:list = []
                    for index, text in enumerate(body["input"]):
                        vector = text_to_vector(text=text, dim=owner.dim, word_cache=owner._word_cache)
                        data.append({"index": index, "embedding": vector})
                    payload = {"object": "list", "model": body["model"], "data": data}
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


if __name__ == "__main__":
    listen_port = 18090
    if len(sys.argv) > 1:
        listen_port = int(sys.argv[1])
    server = FakeEmbedServer()
    server.start(port=listen_port)
    print(f"*가짜 임베딩 서버:{server.base_url} (Ctrl+C 로 끝냄)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop()
