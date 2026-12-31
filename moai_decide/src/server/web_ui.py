#----------------------------------------------------------------------
# 최소 웹 화면 /ui (MD-037) — 판정 탭 · 검토 탭
# - 설치 : 없음 (FastAPI 만 씀. 화면 파일은 src/web/ 에 있고 인터넷에서 받는 것이 없음)
# - 켜기 : config/settings.yaml 의 WEB_UI.ENABLED 를 true 로 → 서버 다시 시작 → http://127.0.0.1:9100/ui
# - 하는 일 : 파일이나 주소를 받아 → 접수 번호를 바로 돌려주고 → 뒤에서 판정 → 받은 파일을 지움
#     판정 규칙은 새로 만들지 않는다 (/classify 와 같은 함수). 검토 · 승인 · 목록도 기존 API 를 화면이 직접 부른다
# - 주의 : 로그인이 없다. 검토자 이름은 화면에 적은 대로 믿는다
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시 (app.py 끝부분)
# service = WebUiService(settings_fn=…, classify_fn=…, result_store_fn=…, policy_fn=…)
# register_web_ui_routes(fastapi_app=app, service=service)
#--------------------------------------------------------------------------------

import ipaddress
import json
import os
import queue
import re
import shutil
import threading
import time
import traceback
import unicodedata
import urllib.parse
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.requests import ClientDisconnect

from src.policy.policy_loader import active_profile
from src.server.file_kind import KIND_WEB_PAGE, decide_kind, extension_groups, extension_of, kind_of_extension
from src.server.schemas import ClassifyRequest
from src.server.url_fetch import UrlFetchError, fetch_url, normalize_youtube_url, split_url

# 전역 변수들 선언
#----------------------------------------------------------------------
SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # moai_decide
WEB_DIR = os.path.join(SERVER_ROOT, "src", "web")
STATIC_FILES = {"/ui": ("index.html", "text/html"), "/ui/app.js": ("app.js", "text/javascript"),
                "/ui/criteria.js": ("criteria.js", "text/javascript"),      # [bong][2026-12-29] MD-047 [기준] 탭 (켰을 때만 화면이 부름)
                "/ui/agents": ("agents.html", "text/html"), "/ui/agent_report.js": ("agent_report.js", "text/javascript"),   # [bong][2026-12-31] MD-040 PC별 리포트
                "/ui/style.css": ("style.css", "text/css")}
PC_AGENT_FILES = ("/ui/agents", "/ui/agent_report.js")     # PC_AGENT 가 켜졌을 때만 열림
CONFIG_PATH = "/ui/config"
OPEN_PATHS = list(STATIC_FILES) + [CONFIG_PATH]     # API 키 없이 열리는 주소 (화면 틀뿐, 자료는 없음)

WEB_UI_DEFAULTS = {"ENABLED": False, "URL_INPUT": True, "TMP_DIR": "data/ui_uploads", "MAX_FILE_MB": 50, "MAX_MEDIA_MB": 500,
                   "MAX_WAITING": 20}
UI_HEADER = "X-Moai-Ui"        # 다른 웹사이트가 담당자의 브라우저로 보낸 요청에는 이 헤더가 붙을 수 없음 (브라우저가 막음)
NAME_HEADER = "X-File-Name"    # 파일 이름 (encodeURIComponent)
SLOW_KINDS = ["audio", "video"]
MAX_URL_CHARS = 4000
MAX_JSON_BYTES = 20000
MAX_NAME_BYTES = 200           # 파일 이름 최대 바이트 (파일 시스템 한도 255 보다 작게)
KEEP_JOBS_SEC = 3600           # 끝난 접수를 기억하는 시간
FAST_WORKERS = 2               # 문서 · 이미지 · CAD 와 주소 받기를 동시에 하는 수
WORK_DIR_PATTERN = re.compile(r"^ui_(\d+)_[0-9a-f]{32}$")    # ui_<프로세스 번호>_<접수 번호>
LOCAL_HOST_NAMES = ["localhost", "127.0.0.1", "::1"]
GRADE_LABELS = {"C": "기밀", "S": "민감", "O": "공개"}

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache",
}

STATE_WAITING, STATE_WORKING, STATE_DONE, STATE_ERROR = "waiting", "working", "done", "error"


# 설정 WEB_UI 를 기본값과 합친다
def merge_web_ui_settings(settings:dict) -> dict:
    return {**WEB_UI_DEFAULTS, **(settings.get("WEB_UI") or {})}


#------------------------------------------------------------------
# 받은 파일 이름을 저장해도 안전한 이름으로 바꾼다.
# -in : name:str = '../../보고서.pdf'
# -out: safe_name:str = '보고서.pdf' (경로 · 제어 문자를 빼고, 길면 확장자를 남기고 줄임)
#------------------------------------------------------------------
def safe_file_name(name:str) -> str:
    base_name = unicodedata.normalize("NFC", name).replace("\\", "/").rsplit("/", 1)[-1]
    kept = "".join(char for char in base_name if unicodedata.category(char)[0] != "C")   # 줄바꿈 · 글자 방향 바꾸기 같은 안 보이는 글자
    kept = kept.strip().lstrip(".")
    stem, extension = os.path.splitext(kept)
    extension = extension[:20]
    room = MAX_NAME_BYTES - len(extension.encode("utf-8"))
    stem = stem.encode("utf-8")[:room].decode("utf-8", errors="ignore")
    return (stem or "파일") + extension


# 그 번호의 프로세스가 살아 있는지
def is_process_alive(process_id:int) -> bool:
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True    # 다른 사용자의 프로세스 등 — 모르면 지우지 않는 쪽
    return True


#######################################################################################################
# 접수 · 판정 · 상태
#######################################################################################################
class WebUiService:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : settings_fn = settings.yaml 전체를 주는 함수
    # -in : classify_fn = ClassifyRequest → ClassifyResponse (판정하고 결과 DB 에 저장까지)
    # -in : result_store_fn = 결과 DB, policy_fn = 지금 정책 (등급 이름)
    # -option : redact_fn = 결과 한 줄의 근거를 가리는 함수 (default=None → 그대로)  [bong][2026-12-28] MD-038
    #------------------------------------------------------------------
    def __init__(self, settings_fn, classify_fn, result_store_fn, policy_fn, redact_fn=None):
        self.settings_fn = settings_fn
        self.classify_fn = classify_fn
        self.result_store_fn = result_store_fn
        self.policy_fn = policy_fn
        self.redact_fn = redact_fn
        self.criteria_admin_fn = None          # [bong][2026-12-29] MD-047 : [기준] 탭을 보일지 (criteria_admin.py 가 넣음)
        self.pc_agent_fn = None                # [bong][2026-12-31] MD-040 : PC별 리포트 화면을 열지 (app.py 가 넣음)
        self.lock = threading.Lock()
        self.jobs:dict = {}                    # 접수 번호 → 접수 (파이썬 dict 는 넣은 순서를 지킴)
        self.fast_queue = queue.Queue()        # 주소 받기 · 문서 · 이미지 · CAD
        self.slow_queue = queue.Queue()        # 음성 · 동영상 (한 번에 하나)
        self.has_workers = False

    # 설정 -----------------------------------------------------------
    def settings(self) -> dict:
        return merge_web_ui_settings(self.settings_fn())

    def groups(self) -> dict:
        audio_extensions = (self.settings_fn().get("AUDIO") or {}).get("EXTENSIONS") or []
        return extension_groups(audio_extensions=audio_extensions, documents_only=active_profile(self.policy_fn()) is not None)

    def tmp_dir(self) -> str:
        return os.path.join(SERVER_ROOT, self.settings()["TMP_DIR"])    # 절대 경로를 적으면 그대로 쓰임

    def max_bytes(self, kind:str) -> int:
        key = "MAX_MEDIA_MB" if kind in SLOW_KINDS else "MAX_FILE_MB"
        return int(self.settings()[key]) * 1024 * 1024

    # 화면이 처음에 읽는 값 (자료 없음)
    def config(self) -> dict:
        settings = self.settings()
        profile = active_profile(self.policy_fn())
        kinds = {}
        for kind, extensions in self.groups().items():
            kinds[kind] = {"extensions": extensions, "max_mb": self.max_bytes(kind) // (1024 * 1024)}
        # [bong][2026-12-29] MD-047 : 켰을 때만 칸을 더함 (끄면 응답이 전과 같음)
        extra = {"criteria_admin": True} if self.criteria_admin_fn is not None and self.criteria_admin_fn() else {}
        return {**extra, "kinds": kinds, "url_input": bool(settings["URL_INPUT"]),
                "youtube": profile is None, "needs_key": bool(self.api_key()),
                # [bong][2026-12-29] MD-042 : 구간 띠 · 사본 단추를 보일지
                "section_view": bool((self.settings_fn().get("SECTION_VIEW") or {}).get("ENABLED")),
                "labels": dict(profile.display_labels) if profile else GRADE_LABELS,
                "video_audio_min": int((self.settings_fn().get("LIMITS") or {}).get("MAX_AUDIO_SEC", 1200)) // 60}

    def api_key(self) -> str:
        return str((self.settings_fn().get("SECURITY") or {}).get("API_KEY") or "")

    #------------------------------------------------------------------
    # 시작할 때 : 갑자기 꺼져서 남은 파일을 지운다.
    # => 이 화면이 만든 이름의 폴더만, 그것도 만든 프로세스가 이미 없을 때만 지움 (같은 폴더를 쓰는 다른 서버를 건드리지 않게)
    #------------------------------------------------------------------
    def start(self):
        if not self.settings()["ENABLED"]:
            return
        tmp_dir = self.tmp_dir()
        os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
        for folder_name in os.listdir(tmp_dir):
            matched = WORK_DIR_PATTERN.match(folder_name)
            if not matched:
                continue
            process_id = int(matched.group(1))
            is_left_over = process_id == os.getpid() or not is_process_alive(process_id)
            if is_left_over:
                shutil.rmtree(os.path.join(tmp_dir, folder_name), ignore_errors=True)
        print(f"*웹 화면: /ui (주소 입력 {'켬' if self.settings()['URL_INPUT'] else '끔'}, 임시 폴더 {tmp_dir})")

    # 접수 -----------------------------------------------------------
    # 자리가 있는지 보고 접수 하나를 만든다. 꽉 찼으면 429
    def new_job(self, name:str) -> dict:
        with self.lock:
            now = time.time()
            for job_id in [job_id for job_id, job in self.jobs.items() if job["ended"] and now - job["ended"] > KEEP_JOBS_SEC]:
                del self.jobs[job_id]
            waiting_count = sum(1 for job in self.jobs.values() if not job["ended"])
            if waiting_count >= int(self.settings()["MAX_WAITING"]):
                raise HTTPException(status_code=429, detail="기다리는 판정이 많습니다. 잠시 뒤에 다시 해 주세요.")
            job_id = uuid4().hex
            job = {"id": job_id, "name": name, "kind": "", "state": STATE_WAITING, "created": now, "ended": None,
                   "work_dir": os.path.join(self.tmp_dir(), f"ui_{os.getpid()}_{job_id}"), "url": "", "path": "",
                   "is_youtube": False, "is_slow": False, "row": None, "message": ""}
            self.jobs[job_id] = job
        return job

    # 접수를 없던 일로 (올리다가 실패했을 때)
    def drop_job(self, job:dict):
        with self.lock:
            self.jobs.pop(job["id"], None)
        shutil.rmtree(job["work_dir"], ignore_errors=True)

    # 일꾼 줄에 넣는다. 일꾼은 처음 쓸 때 띄움
    def enqueue(self, job:dict):
        with self.lock:
            if not self.has_workers:
                self.has_workers = True
                for work_queue in [self.slow_queue] + [self.fast_queue] * FAST_WORKERS:
                    threading.Thread(target=self.work_loop, args=(work_queue,), daemon=True, name="web-ui").start()
            job["is_slow"] = job["kind"] in SLOW_KINDS
        (self.slow_queue if job["is_slow"] else self.fast_queue).put(job)

    #------------------------------------------------------------------
    # 화면에 돌려줄 접수 상태
    # -out: {'id', 'state', 'name', 'kind', 'elapsed_sec', 'is_queued', 'row'(결과 DB 한 줄), 'message'(오류 글)}
    #------------------------------------------------------------------
    def view(self, job_id:str) -> dict:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="접수를 찾을 수 없습니다. 서버가 다시 시작됐을 수 있습니다. 다시 넣어 주세요.")
            elapsed_sec = int((job["ended"] or time.time()) - job["created"])
            row = job["row"]
            if row is not None and self.redact_fn is not None:
                row = self.redact_fn(row)      # [bong][2026-12-28] MD-038 근거 가림 (CHANNELS.web_ui)
            return {"id": job_id, "state": job["state"], "name": job["name"], "kind": job["kind"], "elapsed_sec": elapsed_sec,
                    "is_queued": job["state"] == STATE_WAITING and job["is_slow"], "row": row, "message": job["message"]}

    # 판정 -----------------------------------------------------------
    def work_loop(self, work_queue):
        while True:
            self.run_job(work_queue.get())

    #------------------------------------------------------------------
    # 접수 하나를 처리한다. 어떤 경우에도 받은 파일을 지우고 끝낸다.
    #------------------------------------------------------------------
    def run_job(self, job:dict):
        is_moved = False
        state, row, message = STATE_ERROR, None, "판정하지 못했습니다. 다시 해 보고, 또 안 되면 관리자에게 알려 주세요."
        try:
            job["state"] = STATE_WORKING
            if job["url"] and not job["path"]:
                self.receive_url(job)
                if job["kind"] in SLOW_KINDS:
                    is_moved = True              # 받아 보니 음성 · 동영상 → 오래 걸리는 줄로
                    job["state"] = STATE_WAITING
                    self.enqueue(job)
                    return
            response = self.classify_fn(ClassifyRequest(source_type=job["kind"], path=job["path"]))
            if response.status.value == "success":
                row = self.result_store_fn().get_result(response.request_id)
                if row is not None:
                    state, message = STATE_DONE, ""
                else:
                    message = "판정은 했지만 결과를 저장하지 못했습니다. 관리자에게 알려 주세요."
            else:
                message = self.friendly_error(job=job, code=response.error.code, message=response.error.message)
        except UrlFetchError as e:
            message = str(e)
        except Exception as e:
            print(f"[error]web_ui.run_job=>{type(e).__name__}")
            traceback.print_exc()
        finally:
            if not is_moved:
                shutil.rmtree(job["work_dir"], ignore_errors=True)
                with self.lock:
                    job.update(state=state, row=row, message=message, ended=time.time(), url="")

    #------------------------------------------------------------------
    # 주소에서 파일을 받아 '올린 파일' 과 같은 모양으로 만든다.
    #------------------------------------------------------------------
    def receive_url(self, job:dict):
        os.makedirs(job["work_dir"], mode=0o700)
        raw_path = os.path.join(job["work_dir"], "raw")
        block_private = bool((self.settings_fn().get("SECURITY") or {}).get("BLOCK_PRIVATE_URLS", True))
        largest = max(self.max_bytes(kind) for kind in self.groups())
        fetched = fetch_url(url=job["url"], save_path=raw_path, max_bytes=largest, block_private=block_private)
        self.settle_file(job=job, raw_path=raw_path, names=fetched["names"], content_type=fetched["content_type"], site=fetched["host"])

    #------------------------------------------------------------------
    # 받은 파일의 종류를 정하고, 원래 이름으로 자리를 잡는다.
    # => 주소로 받은 것은 폴더 이름에 사이트를 남겨, 검토 목록에서도 어디서 왔는지 보이게 함
    # -에러: 종류를 모르거나 너무 크면 UrlFetchError (글은 화면에 그대로 보임)
    #------------------------------------------------------------------
    def settle_file(self, job:dict, raw_path:str, names:list, content_type:str = "", site:str = ""):
        kind, name = decide_kind(path=raw_path, names=names, content_type=content_type, groups=self.groups(), from_url=bool(site))
        if kind == KIND_WEB_PAGE:
            raise UrlFetchError("파일로 바로 가는 주소가 아닙니다. 파일을 내려받아 올려 주세요.")
        if not kind and site:
            raise UrlFetchError("어떤 파일인지 알 수 없거나 판정할 수 없는 형식입니다. 파일로 올려 주세요.")
        if not kind:
            raise UrlFetchError("판정할 수 없는 형식입니다. 이름과 내용이 다른 파일일 수 있습니다.")
        if os.path.getsize(raw_path) > self.max_bytes(kind):
            raise UrlFetchError(f"파일이 너무 큽니다 (이 형식은 최대 {self.max_bytes(kind) // (1024 * 1024)}MB).")

        # 'raw' 와 겹치지 않게 늘 하위 폴더에 둠. 올린 파일은 'file', 주소는 '@사이트'
        safe_name = safe_file_name(name)
        folder = os.path.join(job["work_dir"], "@" + re.sub(r"[^A-Za-z0-9.-]", "_", site)[:100] if site else "file")
        os.makedirs(folder, mode=0o700)
        job["path"] = os.path.join(folder, safe_name)
        os.replace(raw_path, job["path"])
        job["kind"] = kind
        job["name"] = f"{site} / {safe_name}" if site else safe_name

    #------------------------------------------------------------------
    # 판정 오류를 담당자가 알아들을 글로 바꾼다. (서버 폴더 경로는 보이지 않게)
    #------------------------------------------------------------------
    def friendly_error(self, job:dict, code:str, message:str) -> str:
        if code == "MODEL_ERROR":
            return "판정하지 못했습니다. AI 모델 서버가 켜져 있는지 관리자에게 확인해 주세요."
        if job["is_youtube"] and code in ("DL_ERROR", "EXTRACTION_ERROR", "PATH_NOT_ALLOWED"):
            return "영상을 받지 못했습니다. 비공개 영상이거나 서버의 인터넷이 막혀 있을 수 있습니다. 동영상 파일로 올려 주세요."
        if code == "PATH_NOT_ALLOWED":
            return "서버 설정 때문에 판정하지 못했습니다. 관리자에게 알려 주세요 (WEB_UI.TMP_DIR 가 SECURITY.ALLOWED_LOCAL_DIRS 밖에 있음)."
        clean_message = message.replace(os.path.dirname(job["path"]) + os.sep, "") if job["path"] else message
        return f"판정하지 못했습니다. {clean_message}"


#######################################################################################################
# 라우트
#######################################################################################################

#------------------------------------------------------------------
# 이 요청을 받아도 되는지 확인한다. (FR-007 · FR-009)
# => 꺼져 있으면 404. API 키가 없는 서버면 같은 컴퓨터에서 연 화면만 받음
#    (이름만 이 컴퓨터로 돌려놓은 바깥 사이트가 부르는 것도 Host 로 막음)
#------------------------------------------------------------------
def check_access(request:Request, service:WebUiService):
    if not service.settings()["ENABLED"]:
        raise HTTPException(status_code=404, detail="Not Found")
    if service.api_key():
        return    # 키 검사는 앱 전역 의존성이 함
    client_host = request.client.host if request.client else ""
    try:
        client_ip = ipaddress.ip_address(client_host)
        is_local_client = (getattr(client_ip, "ipv4_mapped", None) or client_ip).is_loopback
    except ValueError:
        is_local_client = False
    is_local_name = (request.url.hostname or "") in LOCAL_HOST_NAMES
    if not is_local_client or not is_local_name:
        raise HTTPException(status_code=403, detail="이 화면은 서버와 같은 컴퓨터에서 http://127.0.0.1 로만 열 수 있습니다. "
                                                    "다른 컴퓨터에서 쓰려면 관리자가 SECURITY.API_KEY 를 정해야 합니다.")


# 주소 접수 : 유튜브면 바로 동영상으로, 아니면 뒤에서 받아 종류를 정함
def accept_url(service:WebUiService, url:str) -> dict:
    if not service.settings()["URL_INPUT"]:
        raise HTTPException(status_code=403, detail="이 서버는 주소를 받지 않습니다. 파일로 올려 주세요.")
    if len(url) > MAX_URL_CHARS:
        raise HTTPException(status_code=400, detail="주소가 너무 깁니다.")
    try:
        youtube_url = normalize_youtube_url(url)
        host = split_url(url).hostname
    except UrlFetchError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if youtube_url and "video" not in service.groups():
        raise HTTPException(status_code=400, detail="지금 정책은 동영상을 판정하지 않습니다.")

    job = service.new_job(name=host)
    job["url"] = url
    if youtube_url:
        job.update(is_youtube=True, kind="video", path=youtube_url, name="유튜브 " + youtube_url.rsplit("=", 1)[-1])
    service.enqueue(job)
    return service.view(job["id"])


#------------------------------------------------------------------
# 파일 접수 : 본문을 디스크에 바로 적으면서 크기를 잰다. (메모리에 다 올리지 않음)
#------------------------------------------------------------------
async def accept_file(service:WebUiService, request:Request) -> dict:
    name = safe_file_name(urllib.parse.unquote(request.headers.get(NAME_HEADER, "")))
    kind = kind_of_extension(extension_of(name), service.groups())
    if not kind:
        raise HTTPException(status_code=415, detail="판정할 수 없는 형식입니다.")
    max_bytes = service.max_bytes(kind)
    too_big = HTTPException(status_code=413, detail=f"파일이 너무 큽니다 (이 형식은 최대 {max_bytes // (1024 * 1024)}MB).")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise too_big

    job = service.new_job(name=name)
    try:
        os.makedirs(job["work_dir"], mode=0o700)
        raw_path = os.path.join(job["work_dir"], "raw")
        size = 0
        with open(raw_path, "wb") as raw_file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    raise too_big
                raw_file.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="빈 파일입니다.")
        service.settle_file(job=job, raw_path=raw_path, names=[name])
        service.enqueue(job)
        return service.view(job["id"])
    except UrlFetchError as e:
        service.drop_job(job)
        raise HTTPException(status_code=415, detail=str(e))
    except ClientDisconnect:
        service.drop_job(job)
        raise HTTPException(status_code=400, detail="올리다가 끊겼습니다.")
    except BaseException:
        service.drop_job(job)
        raise


#------------------------------------------------------------------
# /ui 라우트를 붙인다. (API 문서에는 넣지 않음 — 화면 전용)
#------------------------------------------------------------------
def register_web_ui_routes(fastapi_app, service:WebUiService):

    # 화면 파일 (/ui · /ui/app.js · /ui/style.css)
    def web_ui_static(request:Request):
        check_access(request=request, service=service)
        if request.url.path in PC_AGENT_FILES and not (service.pc_agent_fn is not None and service.pc_agent_fn()):   # [bong][2026-12-31] MD-040
            raise HTTPException(status_code=404, detail="Not Found")
        file_name, media_type = STATIC_FILES[request.url.path]
        return FileResponse(os.path.join(WEB_DIR, file_name), media_type=media_type, headers=SECURITY_HEADERS)

    for static_path in STATIC_FILES:
        fastapi_app.add_api_route(static_path, web_ui_static, methods=["GET"], include_in_schema=False)

    @fastapi_app.get(CONFIG_PATH, include_in_schema=False)
    def web_ui_config(request:Request):
        check_access(request=request, service=service)
        return service.config()

    # 판정 접수 : 본문이 JSON 이면 {"url": "…"}, 아니면 파일 그대로
    @fastapi_app.post("/ui/classify", status_code=202, include_in_schema=False)
    async def web_ui_classify(request:Request):
        check_access(request=request, service=service)
        if request.headers.get(UI_HEADER) != "1":
            raise HTTPException(status_code=403, detail="이 화면에서 보낸 요청이 아닙니다.")
        if request.headers.get("content-type", "").startswith("application/json"):
            body = b""
            async for chunk in request.stream():
                body += chunk
                if len(body) > MAX_JSON_BYTES:
                    raise HTTPException(status_code=413, detail="주소가 너무 깁니다.")
            try:
                url = json.loads(body)["url"]
            except (ValueError, KeyError, TypeError):
                url = None
            if not isinstance(url, str) or not url.strip():
                raise HTTPException(status_code=400, detail="주소를 넣어 주세요.")
            return accept_url(service=service, url=url.strip())
        return await accept_file(service=service, request=request)

    @fastapi_app.get("/ui/classify/{job_id}", include_in_schema=False)
    def web_ui_job(job_id:str, request:Request):
        check_access(request=request, service=service)
        return service.view(job_id)
