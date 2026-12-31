#----------------------------------------------------------------------
# 웹훅 조치 (MD-050) — 서명 · 재전송은 콜백(MD-001)과 같은 함수
#----------------------------------------------------------------------
# 받는 쪽과의 약속 :
#   POST <target.url>   X-Moai-Signature: sha256=<HMAC(비밀값, 본문 바이트)>   X-Moai-Action-Key: act-…
#   2xx = 성공. 같은 X-Moai-Action-Key 가 다시 오면 처리하지 않고 2xx 로 답한다
#   본문에는 등급 · 호수 · 규칙 · 문서 ID 만 있다 (근거 글 · 파일 경로 없음, FR-010)
#----------------------------------------------------------------------

import os
import time
from datetime import datetime
from typing import Callable

from src.server.actions.rules import is_action_url_allowed
from src.server.callback import send_callback

ACTION_KEY_HEADER:str = "X-Moai-Action-Key"


def build_body(facts:dict, action:dict, actions_version:str) -> dict:
    return {"doc_id": facts["doc_id"], "request_id": facts["request_id"], "grade": facts["grade"], "item_no": facts["item_no"],
            "action": action["action"], "params": action["params"], "rule_id": action["rule_id"], "policy_version": facts["policy_version"],
            "actions_version": actions_version, "sent_at": datetime.now().astimezone().isoformat(timespec="seconds")}


#------------------------------------------------------------------
# 조치 하나를 보낸다.
# -out: is_ok:bool, tries:int = 보낸 횟수, error:str
#------------------------------------------------------------------
def send_webhook(target:dict, body:dict, action_key:str, action_settings:dict, settings:dict, sleep_func:Callable = time.sleep) -> tuple:
    # 보내기 직전에 한 번 더 (시작 뒤에 허용 목록 · 비밀값이 바뀌었을 수 있음)
    is_ok, message = is_action_url_allowed(url=target["url"], settings=settings)
    if not is_ok:
        return False, 0, message
    secret = os.environ.get(target["secret_env"], "")
    if not secret:
        return False, 0, "서명 비밀값이 없습니다."
    return send_callback(callback_url=target["url"], payload=body, secret=secret, max_tries=max(1, int(action_settings["RETRIES"])),
                         backoff_sec=float(action_settings["BACKOFF_SEC"]), timeout_sec=float(action_settings["TIMEOUT_SEC"]),
                         sleep_func=sleep_func, extra_headers={ACTION_KEY_HEADER: action_key})
