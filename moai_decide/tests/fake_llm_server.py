#----------------------------------------------------------------------
# 시험용 가짜 OpenAI 호환 LLM 서버 (MD-019) — vLLM · mlx_vlm 서버 흉내, 실제 모델 없이 첫 토큰 logprobs 를 돌려줌
# - 설치 : 없음 (표준 라이브러리 http.server 만 사용)
# - 실행 : 시험 파일에서 가져다 씀 (이 파일 자체는 시험이 아님 — 이름이 test 로 시작하지 않아 discover 가 건너뜀)
# - 출처 : specs/MD-019-inference-backend-vllm (plan '테스트' — 로컬 스레드 HTTP 가짜 서버로 백엔드별 본문 검사)
#----------------------------------------------------------------------
# 흉내 내는 것 :
#   GET  /v1/models            — {"data": [{"id": ...}, ...]}  (models 인자)
#   POST /tokenize             — vLLM 만 (tokenize_enabled=True). token_table 로 글자 → 번호, 표에 없는 글은 글자마다 토큰 2개
#   POST /v1/chat/completions  — 사용자 메시지 마지막 'Input:' 부분을 answer_fn 에 넣어 나온 A/B/C 확률로 top_logprobs 를 만듦
#                                 top_logprobs > max_logprobs 면 400 (vLLM --max-logprobs, mlx_vlm 11 상한 흉내)
#                                 chat_template_kwargs.enable_thinking 이 False 가 아니면 첫 토큰 '<think>' (템플릿 인자 무시 흉내)
#   받은 요청은 모두 self.requests 에 (경로, 원본 바이트, JSON) 로 남김 → 시험이 본문을 바이트까지 비교
#----------------------------------------------------------------------
# 호출 예시
# server = FakeLlmServer(models=["/models/Qwen3.5-4B", "mc"], tokenize_enabled=True)
# server.start()             # server.base_url = 'http://127.0.0.1:54321'
# ...
# server.stop()
#----------------------------------------------------------------------

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional

# Qwen 토크나이저 흉내 번호 (실제 번호와 상관없음 — 로컬 vocab.json 과 맞추거나 일부러 틀리게 쓰려고)
DEFAULT_TOKEN_TABLE:Dict[str, int] = {"A": 32, " A": 362, "B": 33, " B": 425, "C": 34, " C": 356}


#------------------------------------------------------------------
# 기본 답 규칙 : 점검 문장 · 시험 문서 글에 든 낱말로 등급을 정한다 (LoRA 가 붙은 모델 흉내)
# -in : input_text:str = 사용자 메시지의 'Input:' 뒤 글
# -out: probs:dict = {'A': 0.999, 'B': 0.0005, 'C': 0.0005}
#------------------------------------------------------------------
def default_answer(input_text:str) -> dict:
    if "작전" in input_text or "미사일" in input_text:
        return {"A": 0.9990, "B": 0.0007, "C": 0.0003}
    is_bid_evaluation = "입찰" in input_text and "평가" in input_text   # 낙찰 전 입찰 평가 자료
    if "낙찰자 결정 전" in input_text or is_bid_evaluation:
        return {"A": 0.0004, "B": 0.9992, "C": 0.0004}
    return {"A": 0.0002, "B": 0.0008, "C": 0.9990}


#------------------------------------------------------------------
# LoRA 가 안 붙은 원본 모델 흉내 : 늘 B 쪽으로 기울고 확신이 낮다 (자가 점검이 떨어져야 함)
#------------------------------------------------------------------
def base_model_answer(input_text:str) -> dict:
    return {"A": 0.30, "B": 0.60, "C": 0.10}


#######################################################################################################
class FakeLlmServer:

    #------------------------------------------------------------------
    # -option : models:list = /v1/models 에 보일 id (default=['fake-model'])
    # -option : tokenize_enabled:bool = True 면 /tokenize 있음 (vLLM), False 면 404 (mlx_vlm)
    # -option : token_table:dict = /tokenize 가 돌려줄 번호표
    # -option : max_logprobs:int = top_logprobs 상한 (넘으면 400)
    # -option : answer_fn = 글 → {'A','B','C'} 확률 함수
    #------------------------------------------------------------------
    def __init__(self, models:Optional[List[str]]=None, tokenize_enabled:bool=True,
                 token_table:Optional[Dict[str, int]]=None, max_logprobs:int=20,
                 answer_fn:Optional[Callable[[str], dict]]=None):
        self.models:List[str] = list(models or ["fake-model"])
        self.tokenize_enabled:bool = tokenize_enabled
        # 빈 표({})도 '번호 없음' 으로 그대로 쓴다 (None 일 때만 기본표)
        if token_table is None:
            token_table = DEFAULT_TOKEN_TABLE
        self.token_table:Dict[str, int] = dict(token_table)
        self.max_logprobs:int = max_logprobs
        self.answer_fn = answer_fn or default_answer
        self.requests:list = []      # [(path, raw_bytes, json_dict), ...]
        self._httpd = None
        self._thread = None
        self.base_url:str = ""

    #------------------------------------------------------------------
    # 서버 시작 (빈 포트를 골라 스레드로 띄움)
    #------------------------------------------------------------------
    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):   # 시험 출력 조용히
                return

            def _send_json(self, status:int, payload:dict):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/v1/models":
                    data = []
                    for model_id in owner.models:
                        data.append({"id": model_id, "object": "model"})
                    self._send_json(200, {"object": "list", "data": data})
                    return
                self._send_json(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length)
                body = json.loads(raw_body.decode("utf-8") or "{}")
                owner.requests.append((self.path, raw_body, body))

                #-------------------------------------------------------------------
                if self.path == "/tokenize":
                    if not owner.tokenize_enabled:
                        self._send_json(404, {"detail": "Not Found"})
                        return
                    self._send_json(200, owner._tokenize(body))
                #-------------------------------------------------------------------
                elif self.path == "/v1/chat/completions":
                    status, payload = owner._chat(body)
                    self._send_json(status, payload)
                #-------------------------------------------------------------------
                else:
                    self._send_json(404, {"detail": "Not Found"})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        # poll_interval 을 짧게 : 기본 0.5초면 stop() 마다 0.5초씩 기다려 시험이 느려짐
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()
        return self

    #------------------------------------------------------------------
    # 서버 멈춤
    #------------------------------------------------------------------
    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    #------------------------------------------------------------------
    # 경로별로 받은 요청 JSON 목록
    #------------------------------------------------------------------
    def bodies(self, path:str) -> list:
        found:list = []
        for request_path, _, body in self.requests:
            if request_path == path:
                found.append(body)
        return found

    def raw_bodies(self, path:str) -> list:
        found:list = []
        for request_path, raw_body, _ in self.requests:
            if request_path == path:
                found.append(raw_body)
        return found

    #------------------------------------------------------------------
    # /tokenize : 표에 있으면 번호 하나, 없으면 여러 토큰
    #------------------------------------------------------------------
    def _tokenize(self, body:dict) -> dict:
        prompt = str(body.get("prompt") or "")
        if prompt in self.token_table:
            tokens = [self.token_table[prompt]]
        else:
            # 표에 없는 글은 글자마다 바이트 토큰 2개로 쪼갠다 (한 글자짜리도 '여러 토큰' 이 되게)
            tokens = []
            for index, _ in enumerate(prompt):
                tokens.append(1000 + index * 2)
                tokens.append(1001 + index * 2)
        return {"count": len(tokens), "max_model_len": 32768, "tokens": tokens}

    #------------------------------------------------------------------
    # /v1/chat/completions : 첫 토큰 logprobs 응답 (OpenAI 형식)
    #------------------------------------------------------------------
    def _chat(self, body:dict):
        top_count = int(body.get("top_logprobs") or 0)
        if top_count > self.max_logprobs:
            return 400, {"object": "error", "message": f"top_logprobs {top_count} > max_logprobs {self.max_logprobs}"}

        # 사용자 메시지에서 'Input:' 뒤만 뽑음 (보기 설명 낱말에 끌려가지 않도록)
        user_text = ""
        for message in body.get("messages") or []:
            if message.get("role") == "user":
                user_text = str(message.get("content") or "")
        input_text = user_text
        if "Input:" in user_text:
            input_text = user_text.split("Input:", 1)[1]

        # 템플릿 인자로 thinking 을 끄지 않으면 첫 토큰이 <think>
        template_kwargs = body.get("chat_template_kwargs") or {}
        thinking_off = template_kwargs.get("enable_thinking") is False
        if not thinking_off:
            top = [{"token": "<think>", "logprob": -0.001}, {"token": "A", "logprob": -8.0}]
            first = {"token": "<think>", "logprob": -0.001, "top_logprobs": top[:max(1, top_count)]}
            return 200, self._wrap(first)

        # A/B/C 확률 → 후보표 (라벨 + 앞 공백 모양 + 잡토큰), 확률 높은 순
        probs = self.answer_fn(input_text)
        candidates:list = []
        for letter, prob in probs.items():
            candidates.append((letter, math.log(max(prob, 1e-12))))
            candidates.append((" " + letter, math.log(max(prob * 0.001, 1e-12))))
        for index in range(20):
            candidates.append((f"tok{index}", -12.0 - index))
        candidates.sort(key=lambda pair: -pair[1])
        top = []
        for token, logprob in candidates[:top_count]:
            top.append({"token": token, "logprob": logprob})
        first = {"token": candidates[0][0], "logprob": candidates[0][1], "top_logprobs": top}
        return 200, self._wrap(first)

    def _wrap(self, first:dict) -> dict:
        return {
            "id": "chatcmpl-fake", "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": first["token"]},
                         "logprobs": {"content": [first]}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 1, "total_tokens": 101},
        }
#######################################################################################################
