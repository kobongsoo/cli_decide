#----------------------------------------------------------------------
# 직원 PC 문서 에이전트용 API (MD-040) — /agent/*
# - 설정 : config/settings.yaml 의 PC_AGENT (기본 꺼짐), PC 쪽 프로그램은 agent/
# - 실행 : app.py 끝에서 register_pc_agent_routes(fastapi_app=app, service=…)
# - 출처 : specs/MD-040-pc-endpoint-agent
#----------------------------------------------------------------------
# 흐름 :
#   POST /agent/enroll            등록 코드 → 이 PC(윈도우 사용자)의 출입증
#   GET  /agent/session           쓸 수 있는지 · 서버의 한도(크기 · 확장자 · 이름을 보낼지)
#   POST /agent/grades/by-hash    본문 해시 → 이미 판정한 등급
#   POST /agent/upload            처음 보는 본문만 올림 (본문은 파일 그대로, 나머지는 머리글)
#   GET  /agent/jobs/{job_id}     이 PC 가 맡긴 판정의 결과
#   POST /agent/inventory         스캔이 끝날 때마다 목록 요약
# 지키는 것 :
#   => 출입증으로 열리는 주소는 이것뿐. 접속 키로는 이 주소들을 쓰지 않음 (누구 PC 인지 알 수 없어서)
#   => 파일 이름 · 경로를 받지 않음 (REPORT_FILE_NAMES 일 때만 이름)
#   => 해시는 서버가 받은 본문으로 다시 계산 (틀린 해시로 남의 문서 등급을 바꾸지 못하게)
#   => 올린 파일은 판정이 끝나면 성공 · 실패와 상관없이 지움. 갑자기 꺼졌으면 다음에 켤 때
#----------------------------------------------------------------------

import hashlib
import mmap
import os
import re
import shutil
import threading
import zipfile
from datetime import datetime, timezone
from typing import Callable, Optional
from uuid import uuid4

import olefile  # pip install olefile
from fastapi import FastAPI, HTTPException, Request  # pip install fastapi
from pydantic import AwareDatetime, BaseModel, Field  # pip install pydantic
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from src.server.addin_auth import DEFAULT_AUTH_SETTINGS, METHOD_DEVICE, SCOPE_PC_AGENT, STATUS_ACTIVE, AddinAuth, check_number
from src.server.file_kind import decide_kind, extension_groups, kind_of_extension
from src.server.grades import PENDING_REVIEW_STATUSES, effective_grade
from src.server.job_queue import JOB_DONE, JOB_ERROR
from src.server.pc_agent_store import PcAgentStore
from src.server.security import is_path_inside_dir, validate_addin_auth_settings, validate_source_path
from src.server.web_ui import is_process_alive

# 전역 변수들 선언
#----------------------------------------------------------------------
SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # moai_decide
AGENT_ENROLL_PATH:str = "/agent/enroll"
AGENT_SESSION_PATH:str = "/agent/session"
AGENT_DEVICE_PATHS:tuple = (
    ("GET", re.compile(r"/agent/session")), ("POST", re.compile(r"/agent/grades/by-hash")), ("POST", re.compile(r"/agent/upload")),
    ("GET", re.compile(r"/agent/jobs/j_[0-9a-f]{32}")), ("POST", re.compile(r"/agent/inventory")))
DEFAULT_SETTINGS:dict = {
    "ENABLED": False, "TMP_DIR": "data/pc_agent_uploads", "MAX_FILE_MB": 200, "MAX_BATCH": 200, "MAX_WAITING_PER_PC": 100, "PRIORITY": 3,
    "EXTENSIONS": [".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".txt", ".dwg", ".dxf"],
    "REPORT_FILE_NAMES": False, "STALE_DAYS": 30, "AUTH": {}}
DOC_PREFIX:str = "pc:"                                    # 결과 DB 의 문서 ID = 'pc:<PC>:<무작위 번호>'
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
DOC_KEY_PATTERN = re.compile(r"[0-9a-f]{32}")
WORK_DIR_PATTERN = re.compile(r"pc_(\d+)_[0-9a-f]{32}")   # pc_<프로세스 번호>_<무작위>
MAX_ITEMS_PER_CALL:int = 1000                             # 목록 한 묶음
ITEM_STATUSES:tuple = ("done", "pending", "uploaded", "error", "skipped")
# PC 화면에 보일 오류 글 (서버의 오류 글에는 서버 폴더가 들어 있을 수 있어 종류로만 정함)
ENCRYPTED_TEXT:str = "판정 불가 (암호가 걸린 파일)"
HWP_PASSWORD_BIT:int = 0x02                               # hwp FileHeader 의 속성(36바이트째) 비트 1 = 암호 설정
ERROR_TEXTS:dict = {"MODEL_ERROR": "판정하지 못함 (AI 모델 서버 확인 필요)"}


class EnrollRequest(BaseModel):
    code:str = Field(min_length=1, max_length=200)
    user_name:str = Field(default="", max_length=200)
    pc_name:str = Field(default="", max_length=200)


class HashRequest(BaseModel):
    sha256:list[str] = Field(description="본문 해시 목록 (소문자 64자)")


class InventoryItem(BaseModel):
    doc_key:str = Field(pattern=r"^[0-9a-f]{32}$")
    ext:str = Field(max_length=10, pattern=r"^(\.[a-z0-9]{1,9})?$")
    sha256:str = Field(default="", pattern=r"^([0-9a-f]{64})?$")
    grade:Optional[str] = Field(default=None, pattern=r"^[CSO]$")
    item_no:Optional[str] = Field(default=None, max_length=20)
    status:str = Field(max_length=20)
    classified_at:Optional[AwareDatetime] = None
    file_name:Optional[str] = Field(default=None, max_length=255)


class InventoryRequest(BaseModel):
    scan_id:str = Field(pattern=r"^[0-9a-f]{32}$")
    scanned_at:AwareDatetime
    digest:str = Field(pattern=r"^[0-9a-f]{64}$", description="목록 전체의 지문. 지난번과 같으면 목록을 보내지 않아도 됨")
    items:Optional[list[InventoryItem]] = Field(default=None, max_length=MAX_ITEMS_PER_CALL)
    is_last:bool = False


# -out: (settings, message) = message 가 '' 이면 쓸 수 있음
def merge_pc_agent_settings(all_settings:dict) -> tuple:
    settings = {**DEFAULT_SETTINGS, **{key: value for key, value in (all_settings.get("PC_AGENT") or {}).items() if value is not None}}
    settings["AUTH"] = {**DEFAULT_AUTH_SETTINGS, **(settings["AUTH"] or {}), "METHODS": [METHOD_DEVICE]}
    settings["EXTENSIONS"] = [str(extension).lower() for extension in settings["EXTENSIONS"]]
    message = validate_addin_auth_settings(settings["AUTH"], all_settings).replace("ADDIN.AUTH", "PC_AGENT.AUTH")
    if not message and not (all_settings.get("ASYNC") or {}).get("ENABLED"):
        message = "ASYNC.ENABLED 를 true 로 해야 합니다 (판정을 차례로 하는 줄을 함께 씀)."
    if not message and not validate_source_path(path=os.path.join(SERVER_ROOT, settings["TMP_DIR"]), settings=all_settings)[0]:
        message = "PC_AGENT.TMP_DIR 가 SECURITY.ALLOWED_LOCAL_DIRS 안에 있어야 합니다."
    return settings, message


#------------------------------------------------------------------
# 암호가 걸렸다는 표시가 있는지. 판정에 실패했을 때 까닭을 알려 주는 데만 씀
# => PDF 는 '인쇄 금지' 만 걸려도 같은 표시가 있고 그런 것은 판정이 되므로, 미리 거절하지 않음
#------------------------------------------------------------------
def has_password(path:str, extension:str) -> bool:
    try:
        if extension == ".pdf":
            with open(path, "rb") as pdf_file, mmap.mmap(pdf_file.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return data.find(b"/Encrypt") >= 0
        if extension == ".hwpx":
            with zipfile.ZipFile(path) as archive:
                return b"encryption-data" in archive.read("META-INF/manifest.xml")
        if extension in (".docx", ".xlsx", ".pptx", ".hwp") and olefile.isOleFile(path):
            with olefile.OleFileIO(path) as ole_file:
                if extension != ".hwp":                    # 암호를 건 오피스 문서는 zip 이 아니라 OLE 그릇에 통째로 들어감
                    return ole_file.exists("EncryptedPackage")
                header = ole_file.openstream("FileHeader").read(40)
                return len(header) == 40 and bool(header[36] & HWP_PASSWORD_BIT)
    except Exception as e:                                 # 깨진 파일 — 판정 단계에서 오류가 남
        print(f"[warn]has_password=>{type(e).__name__}")
    return False


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


#######################################################################################################
# PcAgentService 클래스
#######################################################################################################
class PcAgentService:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : settings_fn = 지금 설정, result_store_fn = 결과 DB, job_store_fn = 비동기 작업 저장소 (꺼져 있으면 None)
    # -in : policy_version_fn = 지금 정책 지문, wake_fn = 작업이 들어왔음을 일꾼에게 알림
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, result_store_fn:Callable, job_store_fn:Callable, policy_version_fn:Callable, wake_fn:Callable):
        self.settings_fn = settings_fn
        self.result_store_fn = result_store_fn
        self.job_store_fn = job_store_fn
        self.policy_version_fn = policy_version_fn
        self.wake_fn = wake_fn
        self.lock = threading.Lock()                      # 같은 본문이 동시에 와도 작업은 하나
        self.store:Optional[PcAgentStore] = None
        self.auth = AddinAuth(settings_fn=self.settings, db_path_fn=lambda: result_store_fn().db_path, scope=SCOPE_PC_AGENT,
                              device_paths=AGENT_DEVICE_PATHS, session_path=AGENT_SESSION_PATH)

    # 틀린 설정이면 이 기능만 끔
    def settings(self) -> dict:
        settings, message = merge_pc_agent_settings(self.settings_fn())
        settings["ENABLED"] = settings["ENABLED"] is True and not message
        return settings

    def is_enabled(self) -> bool:
        return self.settings()["ENABLED"]

    def tmp_dir(self) -> str:
        return os.path.join(SERVER_ROOT, self.settings()["TMP_DIR"])

    def get_store(self) -> PcAgentStore:
        db_path = self.result_store_fn().db_path
        if self.store is None or self.store.db_path != db_path:
            self.store = PcAgentStore(db_path=db_path)
        return self.store

    # 시작 : 상태를 알리고, 갑자기 꺼져서 남은 파일을 지움
    def start(self):
        given, message = merge_pc_agent_settings(self.settings_fn())
        if given["ENABLED"] is not True:
            return
        if message:
            print(f"[warn]PC 에이전트를 켜지 못했습니다 (나머지 기능은 그대로): {message}")
            return
        os.makedirs(self.tmp_dir(), mode=0o700, exist_ok=True)
        removed = self.remove_left_over()
        print(f"*PC 에이전트: /agent/* (등록 승인 {given['AUTH']['APPROVAL']}, 남은 파일 {removed}개 지움)")

    #------------------------------------------------------------------
    # 판정을 기다리지 않는 파일 지우기
    # => 이 기능이 만든 이름의 폴더만. 같은 폴더를 쓰는 다른 서버가 받는 중일 수 있어, 만든 프로세스가 살아 있으면 둠
    #------------------------------------------------------------------
    def remove_left_over(self) -> int:
        live_dirs = {os.path.basename(os.path.dirname(path)) for path in self.get_store().live_paths()}
        removed = 0
        for folder_name in os.listdir(self.tmp_dir()):
            matched = WORK_DIR_PATTERN.fullmatch(folder_name)
            if matched is None or folder_name in live_dirs:
                continue
            process_id = int(matched.group(1))
            if process_id == os.getpid() or not is_process_alive(process_id):
                shutil.rmtree(os.path.join(self.tmp_dir(), folder_name), ignore_errors=True)
                removed += 1
        return removed

    # 작업이 끝날 때마다 (모든 비동기 작업에서 불림) : 이 기능이 받은 파일이면 지움
    def on_job_finished(self, job_id:str):
        job = self.job_store_fn().get_job(job_id)
        if job is None or not job["doc_id"].startswith(DOC_PREFIX):
            return
        work_dir = os.path.dirname(job["path"])
        if WORK_DIR_PATTERN.fullmatch(os.path.basename(work_dir)) and is_path_inside_dir(path=work_dir, base_dir=self.tmp_dir()):
            shutil.rmtree(work_dir, ignore_errors=True)

    # 등급 조회 -----------------------------------------------------------

    def grades_of(self, hashes:list) -> list:
        found = self.result_store_fn().latest_by_sha256(hashes)
        policy_version = self.policy_version_fn()
        answers:list = []
        for sha256 in hashes:
            row = found.get(sha256)
            if row is None:
                answers.append({"sha256": sha256, "status": "unknown"})
                continue
            grade, item_no = effective_grade(row), str(row["estimated_item"] or row["policy_item"] or "")
            if grade == "O" or not item_no[:1].isdigit():  # 공개거나, 사람이 등급을 바꿔 호수가 맞지 않으면 비움
                item_no = None
            answers.append({"sha256": sha256, "status": "done", "grade": grade, "item_no": item_no,
                            "probability": row["confidence"], "is_review_pending": row["review_status"] in PENDING_REVIEW_STATUSES,
                            "policy_version": row["policy_version"], "is_current_policy": row["policy_version"] == policy_version,
                            "classified_at": row["created_at"]})
        return answers

    # 업로드 --------------------------------------------------------------

    # 받기 전에 볼 수 있는 것. -out: source_type
    def check_upload(self, extension:str, doc_key:str, sha256:str, declared_bytes:str) -> str:
        settings = self.settings()
        if not DOC_KEY_PATTERN.fullmatch(doc_key) or not SHA256_PATTERN.fullmatch(sha256):
            raise HTTPException(status_code=400, detail="X-Doc-Key 는 16진수 32자, X-Content-SHA256 은 64자여야 합니다.")
        kind = kind_of_extension(extension, self.groups()) if extension in settings["EXTENSIONS"] else ""
        if not kind:
            raise HTTPException(status_code=415, detail="받지 않는 형식입니다.")
        if declared_bytes.isdigit() and int(declared_bytes) > settings["MAX_FILE_MB"] * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"파일이 너무 큽니다 (최대 {settings['MAX_FILE_MB']}MB).")
        return kind

    def groups(self) -> dict:
        return extension_groups(audio_extensions=(self.settings_fn().get("AUDIO") or {}).get("EXTENSIONS") or [])

    # 올리지 않아도 되는지 · 자리가 있는지. -out: 바로 돌려줄 응답 | None = 받아야 함
    def answer_without_file(self, device_id:str, sha256:str) -> Optional[dict]:
        known = self.grades_of([sha256])[0]
        if known["status"] == "done":
            return {"job_id": None, **known}
        store = self.get_store()
        live_job_id = store.live_job_of(sha256)
        if live_job_id:                                    # 다른 PC 가 같은 본문을 이미 맡김 → 그 결과를 함께 봄
            store.add_job(job_id=live_job_id, device_id=device_id, sha256=sha256, created_at=now_text())
            return {"job_id": live_job_id, "status": "queued"}
        if store.count_live_jobs(device_id) >= self.settings()["MAX_WAITING_PER_PC"]:
            raise HTTPException(status_code=429, detail="이 PC 에서 맡긴 판정이 많이 밀려 있습니다. 다음 스캔에 다시 보내 주세요.")
        return None

    # 다 받은 파일을 판정 줄에 넣음. 파일은 넣은 뒤부터 작업의 것 (끝나면 on_job_finished 가 지움)
    def enqueue(self, device_id:str, doc_key:str, sha256:str, raw_path:str, extension:str) -> dict:
        kind, _name = decide_kind(path=raw_path, names=["document" + extension], content_type="", groups=self.groups())
        if not kind:
            raise HTTPException(status_code=415, detail="확장자와 내용이 다른 파일입니다.")
        path = os.path.join(os.path.dirname(raw_path), "document" + extension)
        os.replace(raw_path, path)
        is_locked = has_password(path=path, extension=extension)
        with self.lock:
            answer = self.answer_without_file(device_id=device_id, sha256=sha256)   # 받는 사이에 다른 PC 가 먼저 맡겼을 수 있음
            if answer is not None:
                shutil.rmtree(os.path.dirname(path), ignore_errors=True)
                return answer
            max_queue = int((self.settings_fn().get("ASYNC") or {}).get("MAX_QUEUE", 1000))
            job, _is_same, error = self.job_store_fn().enqueue(
                doc_id=f"{DOC_PREFIX}{device_id}:{doc_key}", source_type=kind, path=path, file_hash="sha256:" + sha256, options={}, callback_url=None,
                priority=int(self.settings()["PRIORITY"]), max_queue=max_queue, policy_hash=self.policy_version_fn() or "", allow_dedup=False)
            if error == 1001:
                raise HTTPException(status_code=429, detail="서버의 판정 줄이 꽉 찼습니다. 다음 스캔에 다시 보내 주세요.")
            if error:
                raise HTTPException(status_code=500, detail="판정을 맡기지 못했습니다.")
            self.get_store().add_job(job_id=job["job_id"], device_id=device_id, sha256=sha256, created_at=now_text(), is_locked=is_locked)
        self.wake_fn()
        return {"job_id": job["job_id"], "status": "queued"}

    def job_view(self, device_id:str, job_id:str) -> dict:
        sha256 = self.get_store().job_sha256(job_id=job_id, device_id=device_id)
        job = self.job_store_fn().get_job(job_id) if sha256 else None
        if job is None:
            raise HTTPException(status_code=404, detail="이 PC 가 맡긴 판정이 아닙니다.")
        if job["status"] == JOB_DONE:
            return {"job_id": job_id, **self.grades_of([sha256])[0]}
        if job["status"] == JOB_ERROR:
            code = str(job.get("error_message") or "").split(":", 1)[0]
            return {"job_id": job_id, "status": "error", "code": code, "message": ENCRYPTED_TEXT if self.get_store().is_locked_job(job_id) else ERROR_TEXTS.get(code, "판정하지 못함")}
        return {"job_id": job_id, "status": job["status"]}

    # 목록 요약 -------------------------------------------------------------

    def save_inventory(self, device_id:str, request:InventoryRequest) -> dict:
        store, received_at = self.get_store(), now_text()
        if request.items is None:                          # 먼저 지문만 : 지난번과 같으면 목록을 받지 않음
            scan = store.get_scan(device_id)
            is_same = scan is not None and scan["digest"] == request.digest
            if is_same:
                store.touch_scan(device_id=device_id, scanned_at=request.scanned_at.isoformat(), received_at=received_at)
            return {"received": 0, "need_items": not is_same}
        is_name_kept = self.settings()["REPORT_FILE_NAMES"] is True
        items:list = []
        for item in request.items:
            if item.status not in ITEM_STATUSES:
                raise HTTPException(status_code=400, detail=f"모르는 상태입니다: {item.status}")
            # 이름은 켰을 때만, 그것도 경로를 떼고
            file_name = re.split(r"[\\/]", item.file_name)[-1] if is_name_kept and item.file_name else None
            items.append({**item.model_dump(mode="json"), "file_name": file_name})
        store.add_items(device_id=device_id, scan_id=request.scan_id, items=items, is_last=request.is_last, digest=request.digest,
                        scanned_at=request.scanned_at.isoformat(), received_at=received_at)
        return {"received": len(items), "need_items": False}


#######################################################################################################
# 라우트
#######################################################################################################
def register_pc_agent_routes(fastapi_app:FastAPI, service:PcAgentService):

    # 출입증을 확인한 PC (앱 전역 키 검사가 넣어 둠). 접속 키만 가지고 온 요청은 받지 않음
    def require_device(request:Request) -> dict:
        if not service.is_enabled():
            raise HTTPException(status_code=404, detail="Not Found")
        identity = getattr(request.state, "agent_identity", None)
        if identity is None:
            raise HTTPException(status_code=401, detail="등록된 PC 의 출입증(X-Moai-Device)이 필요합니다.")
        return identity

    @fastapi_app.post(AGENT_ENROLL_PATH)
    def agent_enroll(body:EnrollRequest, request:Request):
        if not service.is_enabled():
            raise HTTPException(status_code=404, detail="Not Found")
        return service.auth.enroll(code=body.code, user_name=body.user_name, pc_name=body.pc_name, client_ip=request.client.host if request.client else "")

    @fastapi_app.get(AGENT_SESSION_PATH)
    def agent_session(request:Request):
        identity = require_device(request)
        answer = {"status": identity["status"], "check_number": check_number(identity["device_id"])}
        if identity["status"] == STATUS_ACTIVE:
            settings = service.settings()
            answer["limits"] = {"extensions": settings["EXTENSIONS"], "max_file_mb": settings["MAX_FILE_MB"], "max_batch": settings["MAX_BATCH"],
                                "report_file_names": settings["REPORT_FILE_NAMES"] is True}
        return answer

    @fastapi_app.post("/agent/grades/by-hash")
    def agent_grades(body:HashRequest, request:Request):
        require_device(request)
        max_batch = int(service.settings()["MAX_BATCH"])
        if not body.sha256 or len(body.sha256) > max_batch:
            raise HTTPException(status_code=422, detail=f"한 번에 1~{max_batch}개를 물을 수 있습니다.")
        if not all(SHA256_PATTERN.fullmatch(sha256) for sha256 in body.sha256):
            raise HTTPException(status_code=422, detail="해시는 소문자 16진수 64자여야 합니다.")
        return service.grades_of(list(dict.fromkeys(body.sha256)))

    #------------------------------------------------------------------
    # 본문을 디스크에 바로 적으면서 크기와 해시를 잰다. (메모리에 다 올리지 않음)
    # => 머리글 : X-Doc-Key(무작위 번호) · X-Doc-Ext('.hwp') · X-Content-SHA256
    #------------------------------------------------------------------
    @fastapi_app.post("/agent/upload", status_code=202)
    async def agent_upload(request:Request):
        identity = require_device(request)
        extension = request.headers.get("X-Doc-Ext", "").lower()
        doc_key, sha256 = request.headers.get("X-Doc-Key", ""), request.headers.get("X-Content-SHA256", "")
        service.check_upload(extension=extension, doc_key=doc_key, sha256=sha256, declared_bytes=request.headers.get("content-length", ""))
        answer = await run_in_threadpool(service.answer_without_file, identity["device_id"], sha256)
        if answer is not None:
            return answer
        max_bytes = service.settings()["MAX_FILE_MB"] * 1024 * 1024
        work_dir = os.path.join(service.tmp_dir(), f"pc_{os.getpid()}_{uuid4().hex}")
        try:
            os.makedirs(work_dir, mode=0o700)
            raw_path = os.path.join(work_dir, "raw")
            digest, size = hashlib.sha256(), 0
            with open(raw_path, "wb") as raw_file:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(status_code=413, detail=f"파일이 너무 큽니다 (최대 {max_bytes // (1024 * 1024)}MB).")
                    digest.update(chunk)
                    raw_file.write(chunk)
            if size == 0 or digest.hexdigest() != sha256:
                raise HTTPException(status_code=400, detail="받은 본문이 해시와 다릅니다. 보내는 사이에 파일이 바뀌었을 수 있습니다.")
            return await run_in_threadpool(service.enqueue, identity["device_id"], doc_key, sha256, raw_path, extension)
        except BaseException as e:
            shutil.rmtree(work_dir, ignore_errors=True)
            if isinstance(e, ClientDisconnect):
                raise HTTPException(status_code=400, detail="올리다가 끊겼습니다.")
            raise

    @fastapi_app.get("/agent/jobs/{job_id}")
    def agent_job(job_id:str, request:Request):
        return service.job_view(device_id=require_device(request)["device_id"], job_id=job_id)

    @fastapi_app.post("/agent/inventory")
    def agent_inventory(body:InventoryRequest, request:Request):
        return service.save_inventory(device_id=require_device(request)["device_id"], request=body)
