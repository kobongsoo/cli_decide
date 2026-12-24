#----------------------------------------------------------------------
# 내부망 생성 모델 호출 (MD-030 FR-003 · FR-004 · FR-011)
# - 원칙 : 이 컴퓨터 · 사설망 주소만. 환경변수 프록시와 리다이렉트로 규정 원문이 밖에 나가는 길도 막음
# - 중간 파일(이어서 하기) : 질문은 해시만, 답(숫자 · 확률 · 묶음 이름)만 남김 → 원문이 들어가지 않음
#----------------------------------------------------------------------
# 호출 예시
# model = LocalModel(base_url='http://127.0.0.1:8085')
# model.choose_number(prompt='…', numbers=['0','1','2'])   # ('2', 0.93)
# model.generate_json(prompt='…')                           # [{'name': '…'}, …] 또는 None
#----------------------------------------------------------------------

import hashlib
import json
import os
import re
import urllib.request
from typing import Optional

from src.classifier.logits import label_variants, loaded_model, score
from src.classifier.text_embedder import is_embed_url_allowed

DEFAULT_TIMEOUT_SEC:float = 60.0


class ModelError(Exception):
    """모델 서버에 연결할 수 없거나 답이 이상함 (종료 코드 3)"""


#------------------------------------------------------------------
# 리다이렉트를 따라가지 않음 (원문이 다른 주소로 나가지 않게)
#------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *arguments, **options):
        return None


#------------------------------------------------------------------
# 모델 답에서 JSON 목록을 꺼낸다. (앞뒤 설명 · 코드 블록 표시는 무시, 형식이 틀리면 None)
#------------------------------------------------------------------
def parse_json_list(text:str) -> Optional[list]:
    match = re.search(r"\[.*\]", text or "", flags=re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, list) else None


class LocalModel:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : base_url:str = 'http://127.0.0.1:8085'
    # -option : model:str = 모델 이름 (비면 서버에 올라간 모델), timeout_sec:float = 60
    # -option : cache_path:str = 이어서 하기용 중간 파일 (비면 안 씀)
    # -에러 : 공인 주소 · 잘못된 주소면 ValueError
    #------------------------------------------------------------------
    def __init__(self, base_url:str, model:str="", timeout_sec:float=DEFAULT_TIMEOUT_SEC, cache_path:str=""):
        is_allowed, reason = is_embed_url_allowed(base_url)   # 이 컴퓨터 · 사설망 http(s) 주소인지 (MD-013 과 같은 검사)
        if not is_allowed:
            reason = reason.replace("EMBED_URL", "LLM_BASE_URL")   # 검사 함수가 MD-013 것이라 설정 이름만 바꿔 보여 줌
            raise ValueError(f"CRITERIA_DRAFT 설정을 쓸 수 없습니다: {reason}")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_sec = timeout_sec
        self.cache_path = cache_path
        self.cache:dict = {}
        self.call_count:int = 0      # 실제로 서버를 부른 횟수
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        if cache_path and os.path.exists(cache_path):
            self._read_cache()

    #------------------------------------------------------------------
    # 중간 파일 읽기 (마지막 줄이 쓰다 만 줄이면 버림)
    #------------------------------------------------------------------
    def _read_cache(self):
        with open(self.cache_path, encoding="utf-8") as cache_file:
            for line in cache_file:
                try:
                    entry = json.loads(line)
                    self.cache[entry["key"]] = entry["value"]
                except (json.JSONDecodeError, KeyError):
                    continue

    def _cache_key(self, kind:str, prompt:str, extra:str) -> str:
        return hashlib.sha256("\x00".join([self.model, kind, extra, prompt]).encode("utf-8")).hexdigest()

    def _remember(self, key:str, value):
        self.cache[key] = value
        if self.cache_path:
            with open(self.cache_path, "a", encoding="utf-8") as cache_file:
                cache_file.write(json.dumps({"key": key, "value": value}, ensure_ascii=False) + "\n")

    #------------------------------------------------------------------
    # 모델 이름 확인 (비어 있으면 서버에 올라간 모델)
    #------------------------------------------------------------------
    def ensure_model(self):
        if self.model:
            return
        try:
            self.model = loaded_model(self.base_url)
        except Exception as e:
            raise ModelError(f"모델 서버에 연결할 수 없습니다 ({type(e).__name__})") from e

    def _post(self, body:dict) -> dict:
        request = urllib.request.Request(self.base_url + "/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with self._opener.open(request, timeout=self.timeout_sec) as response:
            return json.load(response)

    #------------------------------------------------------------------
    # 요청 보내기 (오류 글에 원문이 섞이지 않게 예외 종류만 알림)
    #------------------------------------------------------------------
    def _chat(self, prompt:str, system:str, extra:dict) -> dict:
        body = {"model": self.model, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        body.update(extra)
        self.call_count += 1
        try:
            return self._post(body)["choices"][0]
        except Exception as e:
            raise ModelError(f"모델 요청 실패 ({type(e).__name__})") from e

    #------------------------------------------------------------------
    # 보기 번호 하나를 고르게 하고 그 확률을 받는다. (첫 토큰 확률, 1토큰만 생성)
    # -in : prompt:str, numbers:list = ['0','1',…] (한 자리 숫자)
    # -out: (number:str, probability:float) = ('5', 0.93)
    #------------------------------------------------------------------
    def choose_number(self, prompt:str, numbers:list):
        self.ensure_model()
        key = self._cache_key(kind="choose", prompt=prompt, extra="/".join(numbers))
        if key not in self.cache:
            choice = self._chat(prompt=prompt, system="You are a strict classifier. Answer with only one number.",
                                extra={"max_tokens": 1, "logprobs": True, "top_logprobs": 20})
            try:
                top_pairs = [(entry["token"], entry["logprob"]) for entry in choice["logprobs"]["content"][0]["top_logprobs"]]
                if not top_pairs:      # 서버가 확률을 안 주면 모든 보기가 같은 확률로 보여 0번으로 쏠림 → 오류로 알림
                    raise ValueError("top_logprobs is empty")
                scores = score(top_pairs, {number: label_variants(number, cases=False) for number in numbers})
                best = scores.best()
                value = [best, float(scores.probs[best])]
            except Exception as e:
                raise ModelError("모델 답에 확률(top_logprobs)이 없습니다. 모델 서버의 top_logprobs 설정을 확인하세요") from e
            self._remember(key=key, value=value)
        number, probability = self.cache[key]
        return number, probability

    #------------------------------------------------------------------
    # JSON 목록을 만들게 한다. (형식이 틀리면 한 번 더, 그래도 틀리면 None)
    #------------------------------------------------------------------
    def generate_json(self, prompt:str, max_tokens:int=1500):
        self.ensure_model()
        key = self._cache_key(kind="json", prompt=prompt, extra=str(max_tokens))
        if key in self.cache:
            return self.cache[key]
        for attempt in range(2):
            retry_note = "" if attempt == 0 else "\n\nJSON 배열만 출력하라. 다른 글은 쓰지 마라."
            choice = self._chat(prompt=prompt + retry_note, system="You output only valid JSON.", extra={"max_tokens": max_tokens})
            parsed = parse_json_list((choice.get("message") or {}).get("content") or "")
            if parsed is not None:
                self._remember(key=key, value=parsed)
                return parsed
        return None
