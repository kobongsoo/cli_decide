#----------------------------------------------------------------------
# 기준 관리 화면의 서버 쪽 (MD-047) — /ui 의 [기준] 탭
# - 설치 : 없음 (FastAPI 만 씀)
# - 켜기 : settings.yaml 의 WEB_UI.ENABLED · CRITERIA_ADMIN.ENABLED 를 true 로, 관리자 키는 tools/make_manager_key.py
# - 하는 일 : 기준 문서 받기 → 종류 확인 → 초안(뒤에서 하나씩) → 줄 고치기 → 다른 관리자 승인 → 바로 적용 · 되돌리기
#     초안 규칙은 새로 만들지 않는다 (MD-030 build.py · MD-032 retention_draft.py · MD-033 policy_diff.py 와 같은 함수)
# - 지키는 것
#   1) settings.yaml · cso_policy.yaml · 원래 있던 기준 파일을 고치는 코드가 없다. 승인한 내용은 늘 새 '판' 으로 쓴다
#   2) 만든 사람 · 고친 사람 · 승인을 요청한 사람은 승인할 수 없다. 이 규칙을 끄는 설정은 두지 않는다
#   3) 적용하다 하나라도 실패하면 전 기준을 그대로 쓴다
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시 (app.py 끝부분)
# service = CriteriaAdminService(settings_fn=…, base_dir=…, apply_fn=…, info_fn=…, outdated_fn=…)
# register_criteria_admin_routes(fastapi_app=app, service=service, web_service=_g_web_ui)
#--------------------------------------------------------------------------------

import csv
import dataclasses
import hashlib
import io
import json
import os
import queue
import shutil
import tempfile
import threading
import time
import traceback
import urllib.parse
from collections import Counter, defaultdict
from uuid import uuid4

import yaml   # pip install PyYAML
from fastapi import Body, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from starlette.requests import ClientDisconnect

from src.policy import active_criteria, policy_diff, retention_draft
from src.policy.active_criteria import ActiveCriteriaError, MODE_OFF, MODE_SETTINGS, MODE_VERSION
from src.policy.agency_criteria import DEFAULT_MAX_CHOICES
from src.policy.criteria_draft import build, writer
from src.policy.criteria_draft.llm import LocalModel, ModelError
from src.policy.criteria_draft.writer import ReviewError
from src.policy.criteria_kind import KIND_AGENCY, KIND_GUIDELINE, KIND_RETENTION, KINDS, guess_kind
from src.policy.retention_rules import DEFAULT_ALLOWED_PERIODS, DEFAULT_DISPOSITIONS, normalize_period
from src.policy.rule_lookup import normalize_folder
from src.server.criteria_admin_store import CriteriaAdminStore, RevisionConflict
from src.server.security import is_output_dir_allowed, load_managers, manager_of_key
from src.server.web_ui import NAME_HEADER, UI_HEADER, check_access, safe_file_name

# 전역 변수들 선언
#----------------------------------------------------------------------
KEY_HEADER:str = "X-Moai-Manager-Key"
EXTENSIONS:tuple = (".pdf", ".hwp", ".hwpx", ".docx", ".xlsx", ".txt")
MAX_KEY_FAILS, FAIL_WINDOW_SEC = 5, 60         # 1분에 5번 틀리면 잠시 막음
MIN_MANAGERS_TO_APPLY:int = 2
PAGE_SIZE:int = 50
MAX_DIFF_LINES:int = 200                       # 달라지는 점 화면에 보낼 최대 줄 수 (건수는 모두 셈)
MAX_CSV_BYTES:int = 20 * 1024 * 1024

# 초안 상태 : received(종류를 고르기 전) → queued → building → editing → submitted → applied,  또는 stopped(멈춤) · cancelled
OPEN_STATES:tuple = ("received", "queued", "building", "stopped", "editing", "submitted")

# 사람이 고칠 수 있는 칸과 최대 글자 수 (원문 글 · 쪽수는 여기에 없으므로 고칠 수 없음)
ITEM_FIELDS:dict = {"name": 100, "description": 500, "grade": 1, "action": 4}
ROW_FIELDS:dict = {"item_id": 10, "example": 200, "action": 4}
RETENTION_FIELDS:dict = {"business_code": 100, "dc_id": 100, "folder": 500, "name": 300, "period": 10, "disposition": 10, "action": 4}


class BuildCancelled(Exception):
    """초안을 만드는 도중에 취소함"""


def refuse(status:int, message:str):
    raise HTTPException(status_code=status, detail=message)


# None · 숫자를 검토표와 같은 글로 (csv 로 읽은 것과 같은 모양이어야 승인 함수가 같은 결과를 냄)
def text_values(values:dict) -> dict:
    return {key: "" if value is None else str(value) for key, value in values.items() if not key.startswith("_")}


def is_dropped(values:dict) -> bool:
    return values["action"].strip().lower() == "drop"


#######################################################################################################
# CriteriaAdminService 클래스
#######################################################################################################
class CriteriaAdminService:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : settings_fn = 메모리 설정 전체를 주는 함수, base_dir:str = moai_decide 폴더
    # -in : apply_fn(kind, section) → 오류 글 = 설정 절을 바꾸고 기준을 다시 읽음 (실패하면 전 상태로 되돌린 뒤 까닭을 줌)
    # -in : info_fn() → {'item_estimate': bool, 'policy_path': str, 'agency': {...}|None, 'retention': {...}|None} = 지금 쓰는 기준
    # -in : outdated_fn() → int = 지금과 다른 기준으로 판정된 결과 수
    # -option : parse_fn(path) → (doc, error) = 문서 읽기, model_fn(section, cache_path) = 모델 만들기 (시험에서 가짜로 바꿈)
    #------------------------------------------------------------------
    def __init__(self, settings_fn, base_dir:str, apply_fn, info_fn, outdated_fn, parse_fn=None, model_fn=None):
        self.settings_fn = settings_fn
        self.base_dir = base_dir
        self.apply_fn = apply_fn
        self.info_fn = info_fn
        self.outdated_fn = outdated_fn
        self.parse_fn = parse_fn or self._parse
        self.model_fn = model_fn or self._make_model
        self.apply_lock = threading.Lock()           # 적용 · 되돌리기는 한 번에 하나씩
        self.lock = threading.Lock()                 # 아래 값들
        self.queue = queue.Queue()
        self.has_worker = False
        self.progress:dict = {}                      # 초안 번호 → {stage, done, total, started}
        self.cancelled:set = set()
        self.key_fails:dict = defaultdict(list)      # 접속한 주소 → 틀린 시각들
        self._store = None

    # 설정 -----------------------------------------------------------
    def settings(self) -> dict:
        return active_criteria.merge_admin_settings(self.settings_fn())

    def root(self) -> str:
        return active_criteria.admin_dir(self.settings_fn(), self.base_dir)

    #------------------------------------------------------------------
    # 이 기능을 쓸 수 있는지 (탭을 보일지)
    # -out: problem:str = '' 이면 쓸 수 있음. 꺼져 있으면 'off', 설정이 틀렸으면 까닭
    #------------------------------------------------------------------
    def problem(self) -> str:
        settings = self.settings_fn()
        if not self.settings()["ENABLED"] or not (settings.get("WEB_UI") or {}).get("ENABLED"):
            return "off"
        if str((settings.get("POLICY") or {}).get("PROFILE") or "").strip():
            return "off"                             # 영업비밀 정책에는 공공 기준이 없음
        managers, error = load_managers(settings)
        if error:
            return error
        if not managers:
            return "등록된 관리자가 없습니다 (CRITERIA_ADMIN.MANAGERS)"
        is_allowed, message = is_output_dir_allowed(output_dir=self.root(), settings=settings)
        return "" if is_allowed else message

    def store(self) -> CriteriaAdminStore:
        db_path = os.path.join(self.root(), "admin.db")
        with self.lock:
            if self._store is None or self._store.db_path != db_path:
                self._store = CriteriaAdminStore(db_path=db_path)
            return self._store

    def upload_dir(self, draft_id:str) -> str:
        return os.path.join(self.root(), "uploads", f"ca_{draft_id}")

    def periods(self) -> list:
        retention = self.settings_fn().get("RETENTION") or {}
        return [normalize_period(value) for value in retention.get("ALLOWED_PERIODS") or DEFAULT_ALLOWED_PERIODS]

    def dispositions(self) -> list:
        return list((self.settings_fn().get("RETENTION") or {}).get("DISPOSITIONS") or DEFAULT_DISPOSITIONS)

    def max_choices(self) -> int:
        return int((self.settings_fn().get("AGENCY_CRITERIA") or {}).get("MAX_CHOICES", DEFAULT_MAX_CHOICES))

    def _parse(self, path:str):
        from src.extractor.doc_parser import parse_document
        return parse_document(path, self.settings_fn()["DOCPARSER"]["LIB_DIR"])

    def _make_model(self, section:dict, cache_path:str):
        return LocalModel(base_url=section["LLM_BASE_URL"], model=section["LLM_MODEL"], timeout_sec=float(section["TIMEOUT_SEC"]), cache_path=cache_path)

    #------------------------------------------------------------------
    # 서버를 켤 때 : 설정 검사 글 · 도중에 꺼진 작업 정리
    #   => 만들던 초안은 '멈춤' 으로 (이어서 할 수 있게 원본을 둠), 종류를 고르지 않은 것은 취소하고 원본을 지움
    #------------------------------------------------------------------
    def start(self):
        problem = self.problem()
        if problem:
            if problem != "off":
                print(f"[error]기준 관리 화면을 껐습니다 => {problem}")
            return
        store = self.store()
        for draft in store.list_drafts(states=("queued", "building")):
            store.move_state(draft["id"], ("queued", "building"), "stopped", message="서버가 꺼져 멈췄습니다. 이어서 만들 수 있습니다.")
        for draft in store.list_drafts(states=("received",)):
            store.move_state(draft["id"], ("received",), "cancelled", message="종류를 고르기 전에 서버가 다시 시작됐습니다")
        keep = {self.upload_dir(draft["id"]) for draft in store.list_drafts(states=("stopped",))}
        upload_root = os.path.join(self.root(), "uploads")
        for folder_name in os.listdir(upload_root) if os.path.isdir(upload_root) else []:
            folder = os.path.join(upload_root, folder_name)
            if folder_name.startswith("ca_") and folder not in keep:
                shutil.rmtree(folder, ignore_errors=True)
        managers, _ = load_managers(self.settings_fn())
        print(f"*기준 관리 화면: 관리자 {len(managers)}명" + ("" if len(managers) >= MIN_MANAGERS_TO_APPLY else " — 적용하려면 2명 이상이어야 합니다"))

    #------------------------------------------------------------------
    # 관리자 확인. 1분에 5번 틀리면 그 주소를 잠시 막음 (키 원문은 어디에도 남기지 않음)
    # -out: manager:str = 이름
    #------------------------------------------------------------------
    def manager(self, given_key:str, client:str) -> str:
        now = time.time()
        with self.lock:
            self.key_fails[client] = [at for at in self.key_fails[client] if now - at < FAIL_WINDOW_SEC]
            if len(self.key_fails[client]) >= MAX_KEY_FAILS:
                refuse(429, "관리자 키를 여러 번 틀렸습니다. 1분 뒤에 다시 해 주세요.")
            managers, _ = load_managers(self.settings_fn())
            name = manager_of_key(given_key=given_key, managers=managers)
            if not name:
                self.key_fails[client].append(now)
        if not name:
            print("[warn]기준 관리 => 관리자 키가 틀림")
            refuse(401, "관리자 키가 맞지 않습니다.")
        return name

    def draft(self, draft_id:str, kinds:tuple=KINDS + ("",)) -> dict:
        draft = self.store().get_draft(draft_id)
        if draft is None or draft["kind"] not in kinds:
            refuse(404, "초안을 찾을 수 없습니다.")
        return draft

    #######################################################################################################
    # 1. 첫 화면
    #######################################################################################################

    #------------------------------------------------------------------
    # 지금 쓰는 기준 한 칸
    # -out: {'mode', 'enabled', 'name', 'edition', 'count', 'key', 'version', 'error'}
    #------------------------------------------------------------------
    def active_entry(self, kind:str) -> dict:
        settings = self.settings_fn()
        error = (settings.get(active_criteria.ERROR_KEY) or {}).get(kind, "")
        try:
            entry = active_criteria.read_active(self.root())[kind]
        except ActiveCriteriaError as e:
            entry, error = {"mode": MODE_SETTINGS}, str(e)
        info = self.info_fn()[kind] or {}
        return {"mode": entry["mode"], "key": entry.get("key", ""), "version": entry.get("version", 0), "error": error,
                "enabled": bool((settings.get(active_criteria.SECTIONS[kind]) or {}).get("ENABLED")) and bool(info),
                "name": info.get("name", ""), "edition": info.get("edition", ""), "count": info.get("count", 0)}

    def overview(self, manager:str) -> dict:
        store = self.store()
        managers, _ = load_managers(self.settings_fn())
        drafts = [self.brief(draft, manager) for draft in store.list_drafts(states=OPEN_STATES)]
        return {"me": manager, "manager_count": len(managers), "can_apply": len(managers) >= MIN_MANAGERS_TO_APPLY,
                "active": {kind: self.active_entry(kind) for kind in active_criteria.SECTIONS},
                "drafts": [draft for draft in drafts if draft["kind"] != KIND_GUIDELINE or draft["state"] != "editing"],
                "guidelines": [draft for draft in drafts if draft["kind"] == KIND_GUIDELINE and draft["state"] == "editing"],
                "max_mb": int(self.settings()["MAX_FILE_MB"]), "extensions": list(EXTENSIONS),
                "periods": self.periods(), "dispositions": self.dispositions()}

    #------------------------------------------------------------------
    # 초안 한 줄 요약 (목록 · 상태). 문서에서 뽑은 긴 글은 넣지 않음
    #------------------------------------------------------------------
    def brief(self, draft:dict, manager:str) -> dict:
        info = {key: value for key, value in draft["info"].items() if key != "units"}
        result = {key: draft[key] for key in ("id", "kind", "name", "edition", "file_name", "state", "created_by", "submitted_by", "revision", "message",
                                              "created_at", "updated_at")}
        editors = self.store().editors(draft["id"])
        result.update(info=info, editors=editors, can_approve=manager not in {draft["created_by"], draft["submitted_by"], *editors})
        with self.lock:
            progress = self.progress.get(draft["id"])
        if progress:
            result["progress"] = {**progress, "elapsed_sec": int(time.time() - progress["started"])}
        if draft["state"] in ("editing", "submitted"):
            result["counts"] = self.counts(draft, self.annotated(draft))
        return result

    #######################################################################################################
    # 2. 문서 받기 · 종류 확인 · 초안 만들기
    #######################################################################################################

    #------------------------------------------------------------------
    # 받아 둔 문서를 읽어 종류를 추정한다. (아직 초안을 만들지 않음)
    #------------------------------------------------------------------
    def receive(self, draft_id:str, path:str, manager:str) -> dict:
        file_name = os.path.basename(path)
        try:
            doc, error = self.parse_fn(path)
            guess = {"is_empty": True, "reason": "문서를 읽지 못했습니다. 암호가 걸렸거나 손상된 파일일 수 있습니다."} if error else \
                guess_kind(doc=doc, periods=self.periods(), dispositions=self.dispositions())
            if guess["is_empty"]:
                refuse(422, guess["reason"])
            self.store().add_draft({"id": draft_id, "kind": "", "file_name": file_name, "source_sha256": active_criteria.file_sha256(path),
                                    "state": "received", "created_by": manager,
                                    "info_json": json.dumps({"guess": guess["kind"], "reason": guess["reason"]}, ensure_ascii=False)})
        except BaseException:
            shutil.rmtree(self.upload_dir(draft_id), ignore_errors=True)
            raise
        self.store().add_audit(manager=manager, action="문서 넣기", target=file_name, detail={"draft": draft_id})
        return self.brief(self.draft(draft_id), manager)

    #------------------------------------------------------------------
    # 종류 · 이름 · 판을 정해 초안 만들기를 줄에 세운다.
    #------------------------------------------------------------------
    def request_build(self, draft_id:str, manager:str, kind:str, name:str, edition:str) -> dict:
        if kind not in KINDS:
            refuse(400, "문서 종류를 골라 주세요.")
        name, edition = " ".join(str(name).split()), " ".join(str(edition).split())
        if not name or len(name) > 100 or len(edition) > 50:
            refuse(400, "지침 이름을 적어 주세요 (100자까지)." if kind == KIND_GUIDELINE else "기관 이름을 적어 주세요 (100자까지).")
        self.draft(draft_id)
        if not self.store().move_state(draft_id, ("received",), "queued", kind=kind, name=name, edition=edition,
                                       agency_key=self.key_for(kind, name), message=""):
            refuse(409, "이미 만들고 있거나 끝난 초안입니다.")
        self.store().add_audit(manager=manager, action="초안 만들기", kind=kind, target=name, detail={"draft": draft_id, "edition": edition})
        self.enqueue(draft_id)
        return self.brief(self.draft(draft_id), manager)

    #------------------------------------------------------------------
    # 기관 이름 → 판 폴더 · 정책 지문에 쓸 짧은 영문 이름 (담당자에게 묻지 않음)
    #   => 지금 쓰는 기준이나 전에 승인한 판과 이름이 같으면 그 이름을 이어 씀. 아니면 이름의 지문으로 만듦
    #------------------------------------------------------------------
    def key_for(self, kind:str, name:str) -> str:
        if kind == KIND_GUIDELINE:
            return ""
        info = self.info_fn()[kind] or {}
        if info.get("name") == name and active_criteria.KEY_PATTERN.match(info.get("key") or ""):
            return info["key"]
        for version in self.store().list_versions(kind):
            if version["name"] == name:
                return version["key"]
        return "org_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]

    def resume(self, draft_id:str, manager:str) -> dict:
        draft = self.draft(draft_id)
        if not os.path.isfile(os.path.join(self.upload_dir(draft_id), draft["file_name"])):
            refuse(409, "올린 문서가 남아 있지 않습니다. 문서를 다시 넣어 주세요.")
        if not self.store().move_state(draft_id, ("stopped",), "queued", message=""):
            refuse(409, "멈춘 초안이 아닙니다.")
        self.store().add_audit(manager=manager, action="이어서 만들기", kind=draft["kind"], target=draft["name"], detail={"draft": draft_id})
        self.enqueue(draft_id)
        return self.brief(self.draft(draft_id), manager)

    # 취소 : 원본과 뽑은 글을 지우고 파일 이름 · 지문만 남김
    def cancel(self, draft_id:str, manager:str) -> dict:
        draft = self.draft(draft_id)
        with self.apply_lock:                                    # 승인하는 도중에 취소하지 않게
            if not self.store().move_state(draft_id, OPEN_STATES, "cancelled", message="취소함", draft_yaml="", info_json="{}"):
                refuse(409, "이미 끝난 초안입니다.")
        with self.lock:
            if draft_id in self.progress:
                self.cancelled.add(draft_id)
        self.store().set_rows(draft_id, [])
        shutil.rmtree(self.upload_dir(draft_id), ignore_errors=True)
        self.store().add_audit(manager=manager, action="취소", kind=draft["kind"], target=draft["name"] or draft["file_name"], detail={"draft": draft_id})
        return {"id": draft_id, "state": "cancelled"}

    def enqueue(self, draft_id:str):
        with self.lock:
            if not self.has_worker:
                self.has_worker = True
                threading.Thread(target=self.work_loop, daemon=True, name="criteria-admin").start()
        self.queue.put(draft_id)

    def work_loop(self):
        while True:
            draft_id = self.queue.get()
            try:
                self.run_build(draft_id)
            except Exception as e:                               # 일꾼이 죽으면 다음 초안을 못 만듦
                print(f"[error]criteria_admin.work_loop=>{type(e).__name__}")
                traceback.print_exc()

    #------------------------------------------------------------------
    # 초안 하나를 만든다. (일꾼 하나가 차례로)
    #------------------------------------------------------------------
    def run_build(self, draft_id:str):
        store = self.store()
        if not store.move_state(draft_id, ("queued",), "building"):
            return                                               # 기다리는 사이에 취소함
        draft = store.get_draft(draft_id)
        with self.lock:
            self.cancelled.discard(draft_id)
            self.progress[draft_id] = {"stage": "read", "done": 0, "total": 0, "started": time.time()}
        path = os.path.join(self.upload_dir(draft_id), draft["file_name"])
        state, message = "stopped", "초안을 만들다 문제가 생겼습니다. 이어서 만들어 보고, 또 안 되면 관리자에게 알려 주세요."
        try:
            doc, error = self.parse_fn(path)
            if error:
                raise ReviewError("문서를 읽지 못했습니다.")
            makers = {KIND_AGENCY: self.make_agency, KIND_RETENTION: self.make_retention, KIND_GUIDELINE: self.make_guideline}
            rows, draft_yaml, info = makers[draft["kind"]](draft, doc)
            self.report(draft_id, "save", 0, 0)
            store.set_rows(draft_id, rows)
            started = self.progress[draft_id]["started"]
            info.update(guess=draft["info"].get("guess", ""), reason=draft["info"].get("reason", ""), seconds=round(time.time() - started, 1))
            if store.move_state(draft_id, ("building",), "editing", draft_yaml=draft_yaml, info_json=json.dumps(info, ensure_ascii=False), message=""):
                state, message = "", ""
            else:
                store.set_rows(draft_id, [])                     # 저장하는 사이에 취소함
        except BuildCancelled:
            state = ""
        except ModelError as e:
            message = f"모델 서버가 답하지 않아 멈췄습니다 ({e}). 모델 서버를 확인한 뒤 이어서 만들 수 있습니다."
        except ReviewError as e:
            state, message = "received", f"초안을 만들지 못했습니다. {e}"       # 종류를 잘못 골랐을 수 있으므로 다시 고르게 함
        except Exception as e:
            print(f"[error]criteria_admin.run_build=>{type(e).__name__}")
            traceback.print_exc()
        finally:
            if state:
                store.move_state(draft_id, ("building",), state, message=message)
            else:
                shutil.rmtree(self.upload_dir(draft_id), ignore_errors=True)
            with self.lock:
                self.progress.pop(draft_id, None)
                self.cancelled.discard(draft_id)

    # 진행 상황을 적고, 취소했으면 멈춤
    def report(self, draft_id:str, stage:str, done:int, total:int):
        with self.lock:
            if draft_id in self.cancelled:
                raise BuildCancelled()
            self.progress[draft_id].update(stage=stage, done=done, total=total)

    def draft_section(self) -> dict:
        return {**build.DEFAULT_DRAFT_SETTINGS, **(self.settings_fn().get("CRITERIA_DRAFT") or {})}

    def policy_file(self):
        path = self.info_fn()["policy_path"]
        with open(path, encoding="utf-8") as policy_file:
            return path, policy_file.read()

    #------------------------------------------------------------------
    # 종류별 초안 : (저장할 줄들, 초안 yaml, 화면에 보일 정보)
    #------------------------------------------------------------------
    def make_agency(self, draft:dict, doc:dict):
        section = self.draft_section()
        model = None
        if section["ASSIGN_MODE"] == "rule_then_llm":
            model = self.model_fn(section, os.path.join(self.upload_dir(draft["id"]), "work.jsonl"))
        info = {"agency": draft["agency_key"], "name": draft["name"], "source": os.path.splitext(draft["file_name"])[0],
                "source_version": draft["edition"], "source_file": draft["file_name"], "source_sha256": draft["source_sha256"]}
        options = {"max_choices": self.max_choices(), "max_examples": section["MAX_EXAMPLES"], "min_prob": section["ASSIGN_MIN_PROB"],
                   "item_texts": build.read_item_texts(self.info_fn()["policy_path"])}
        self.report(draft["id"], "assign", 0, 0)                 # 첫 줄이 끝나기 전에도 '문서를 읽는 중' 으로 남지 않게
        result = build.build_draft(doc=doc, info=info, options=options, model=model,
                                   progress=lambda stage, done, total: self.report(draft["id"], stage, done, total))
        if result.error:
            raise ReviewError(result.error)
        rows:list = []
        empty = dict.fromkeys(writer.REVIEW_COLUMNS, "")
        for values in writer.review_rows(items=result.items, candidates=result.candidates, draft_sha256=self.sha256_of(result.yaml_text)):
            is_item = values["kind"] == "item"
            is_model = model is not None if is_item else values["method"] == "llm"
            origin = "model" if is_model else "source"
            rows.append({"values": {**empty, **text_values(values)}, "origins": {"name" if is_item else "item_id": origin}})
        return rows, result.yaml_text, {"format": result.doc_format, "model": os.path.basename(model.model.rstrip("/")) if model else ""}

    def make_retention(self, draft:dict, doc:dict):
        info = {"name": draft["name"], "edition": draft["edition"], "source_file": draft["file_name"], "source_sha256": draft["source_sha256"]}
        result = retention_draft.build_draft(doc=doc, info=info, periods=self.periods(), dispositions=self.dispositions())
        if result["error"]:
            raise ReviewError(result["error"])
        values_list = [text_values(values) for values in retention_draft.review_rows(rows=result["rows"], draft_sha256=self.sha256_of(result["yaml_text"]))]
        rows = [{"values": {**values, "_source_code": values["business_code"]}, "origins": {}} for values in values_list]
        draft_info = {"columns": result["stats"]["columns"], "unread": result["stats"]["unread"]}

        # 지난 판이 있으면 달라진 줄을 표시하고, 이름과 기간이 같은 줄은 채운 값을 이어받음
        previous = self.previous_rows()
        if previous:
            draft_info["previous"] = previous["label"]
            draft_info["carried"] = self.fill_carried(rows, previous["rows"])
            draft_info["removed"] = self.mark_changes(rows, previous["rows"])
        return rows, result["yaml_text"], draft_info

    def make_guideline(self, draft:dict, doc:dict):
        units, stats = policy_diff.units_of(doc=doc)
        if not units:
            raise ReviewError("문서에서 비교할 글을 찾지 못했습니다.")
        policy_path, policy_text = self.policy_file()
        section = self.draft_section()
        model = self.model_fn(section, "") if section["LLM_BASE_URL"] and section["ASSIGN_MODE"] == "rule_then_llm" else None
        self.report(draft["id"], "compare", 0, 0)
        result, model_line, _ = policy_diff.run_compare(units=units, stats=stats, policy=yaml.safe_load(policy_text), policy_text=policy_text, model=model)
        # 뜻을 바꿀 수 있는 낱말이 다른 줄 → 나머지 다른 줄 → 잇지 못한 조항 → 같은 줄
        ordered = sorted(result["rows"], key=lambda row: (not row.needs_review(), row.kind == policy_diff.KIND_UNMAPPED, not row.flags))
        rows = [{"values": {**dataclasses.asdict(row), "needs_review": row.needs_review(), "kind_name": policy_diff.KIND_NAMES[row.kind]}} for row in ordered]
        info = {"mode": result["mode"], "others": result["others"], "tables": stats["tables"], "model_line": model_line, "format": stats["format"],
                "policy_sha256": active_criteria.file_sha256(policy_path)}
        if stats["format"] == "article":
            info["units"] = [[unit.label, unit.text] for unit in units]      # 다음 판과 견줄 때 씀 (원본은 지우므로)
        return rows, "", info

    @staticmethod
    def sha256_of(text:str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    #######################################################################################################
    # 3. 줄 보기 · 확인할 것
    #######################################################################################################

    #------------------------------------------------------------------
    # 줄마다 확인할 까닭을 붙인다. (저장하지 않고 볼 때마다 지금 값으로 셈)
    #   flags    : 화면에 보일 까닭 코드
    #   todo     : '확인할 것' 목록에 나오는지
    #   blocking : 정하거나 빼기 전에는 승인을 요청할 수 없는지
    #------------------------------------------------------------------
    def annotated(self, draft:dict) -> list:
        rows = self.store().get_rows(draft["id"])
        if draft["kind"] == KIND_AGENCY:
            self.annotate_agency(draft, rows)
        elif draft["kind"] == KIND_RETENTION:
            self.annotate_retention(rows)
        else:
            decisions = self.store().decisions(draft["id"])
            for row in rows:
                row.update(decision=decisions.get(row["no"]), flags=row["values"]["flags"], blocking=False)
                row["todo"] = row["values"]["needs_review"] and row["decision"] is None
        return rows

    def annotate_agency(self, draft:dict, rows:list):
        dropped_items = {row["values"]["item_id"] for row in rows if row["values"]["kind"] == "item" and is_dropped(row["values"])}
        live_items = {row["values"]["item_id"] for row in rows if row["values"]["kind"] == "row" and not is_dropped(row["values"])} - dropped_items
        for row in rows:
            values, flags = row["values"], []
            is_item = values["kind"] == "item"
            row["dropped"] = is_dropped(values) or (values["item_id"] in dropped_items if not is_item else values["item_id"] not in live_items)
            if is_item:
                if row["origins"].get("name") == "model":
                    flags.append("model_name")
            else:
                if not values["item_id"]:
                    flags.append("no_number")
                if row["origins"].get("item_id") == "model":
                    flags.append("model_number")
                if values["method"].startswith("loose"):
                    flags.append("loose")
                if draft["info"].get("format") == "article":
                    flags.append("article")
            row["flags"] = flags
            is_open = "no_number" in flags or (bool(flags) and not row["confirmed_by"])
            row["todo"] = row["blocking"] = is_open and not row["dropped"]

    def annotate_retention(self, rows:list):
        groups_by_name, groups_by_code = defaultdict(set), defaultdict(set)
        for row in rows:
            values = row["values"]
            row["dropped"] = is_dropped(values)
            row["unread"] = retention_draft.STATUS_UNREAD in values["status"].split()
            if not row["dropped"] and not row["unread"]:
                result = (values["period"] or values["source_period"], values["disposition"])
                groups_by_name["".join(values["name"].split())].add(result)
                for column in retention_draft.KEY_COLUMNS:
                    if values[column].strip():
                        groups_by_code[(column, values[column].strip())].add(result)
        for row in rows:
            values, flags = row["values"], []
            keys = [(column, values[column].strip()) for column in retention_draft.KEY_COLUMNS if values[column].strip()]
            row["has_key"] = bool(keys)
            has_key_conflict = any(len(groups_by_code[key]) > 1 for key in keys)
            if row["unread"]:
                flags.append("unread")
            elif len(groups_by_name["".join(values["name"].split())]) > 1 or has_key_conflict:
                flags.append("key_conflict" if has_key_conflict else "conflict")
            if not values["period"]:
                flags.append("bad_period")
            if values.get("_source_code") and values["_source_code"] != values["business_code"]:
                flags.append("code_changed")
            if not keys:
                flags.append("need_key")
            if not values["disposition"]:
                flags.append("need_disposition")
            must_fix = {"key_conflict", "bad_period", "need_disposition"} & set(flags)
            can_confirm = {"conflict", "code_changed", "unread"} & set(flags)
            row["flags"] = flags
            row["blocking"] = not row["dropped"] and row["has_key"] and bool(must_fix or (can_confirm and not row["confirmed_by"]))
            row["todo"] = row["blocking"] or (not row["dropped"] and not row["confirmed_by"] and bool(({"bad_period"} | can_confirm) & set(flags)))

    # 화면 맨 위에 보일 건수
    def counts(self, draft:dict, rows:list) -> dict:
        counts = {"total": len(rows), "todo": sum(1 for row in rows if row["todo"]), "blocking": sum(1 for row in rows if row["blocking"])}
        if draft["kind"] == KIND_AGENCY:
            live = [row for row in rows if not row["dropped"]]
            counts["items"] = sum(1 for row in live if row["values"]["kind"] == "item")
            counts["total"] = sum(1 for row in rows if row["values"]["kind"] == "row")
        elif draft["kind"] == KIND_RETENTION:
            live = [row for row in rows if not row["dropped"]]
            counts["no_key"] = sum(1 for row in live if not row["has_key"])
            counts["no_disposition"] = sum(1 for row in live if "need_disposition" in row["flags"])
            counts["usable"] = sum(1 for row in live if row["has_key"] and not row["blocking"])
            counts["shorter"] = sum(1 for row in live if (row["values"].get("_change") or {}).get("kind") == "짧아짐")
        else:
            counts["same"] = sum(1 for row in rows if not row["values"]["needs_review"])
        return counts

    #------------------------------------------------------------------
    # 줄 목록 한 쪽
    # -in : filter:str = 'todo'(확인할 것) | 'all' | 'empty'(비어 있는 것) | 'changed'(지난 판과 다른 것)
    #------------------------------------------------------------------
    def rows_page(self, draft_id:str, filter_name:str, offset:int, manager:str) -> dict:
        draft = self.draft(draft_id, KINDS)
        rows = self.annotated(draft)
        conditions = {"todo": lambda row: row["todo"], "all": lambda row: True,
                      "empty": lambda row: not row.get("dropped") and bool({"need_key", "need_disposition"} & set(row["flags"])),
                      "changed": lambda row: bool(row["values"].get("_change"))}
        if filter_name not in conditions:
            refuse(400, "모르는 목록입니다.")
        shown = [row for row in rows if conditions[filter_name](row)]
        if draft["kind"] == KIND_RETENTION:                      # 보존기간이 짧아진 줄이 맨 위
            shown.sort(key=lambda row: (row["values"].get("_change") or {}).get("kind") != "짧아짐")
        items = [{"id": row["values"]["item_id"], "name": row["values"]["name"]} for row in rows
                 if draft["kind"] == KIND_AGENCY and row["values"]["kind"] == "item" and not is_dropped(row["values"])]
        offset = max(offset, 0)
        for row in shown[offset:offset + PAGE_SIZE]:             # 세부항목 줄에는 딸린 원문 몇 개를 함께 (원문을 보고 이름을 확인하게)
            if draft["kind"] == KIND_AGENCY and row["values"]["kind"] == "item":
                members = [other["values"] for other in rows if other["values"]["kind"] == "row" and other["values"]["item_id"] == row["values"]["item_id"]]
                row["quote_count"] = len(members)
                row["quotes"] = [{"page": values["page"], "text": max(values["quote"], values["target_text"], key=len)} for values in members[:3]]
        return {"draft": self.brief(draft, manager), "items": items, "total": len(shown), "rows": shown[offset:offset + PAGE_SIZE]}

    #######################################################################################################
    # 4. 줄 고치기 · 채우기 · 엑셀
    #######################################################################################################

    # 고칠 수 있는 초안인지 (지침 비교는 줄을 고치지 않음)
    def editable_draft(self, draft_id:str, kinds:tuple=(KIND_AGENCY, KIND_RETENTION)) -> dict:
        draft = self.draft(draft_id, kinds)
        if draft["state"] not in ("editing", "submitted"):
            refuse(409, "지금은 고칠 수 없는 초안입니다.")
        return draft

    # 저장 + 겹침 알림 (겹치면 아무것도 저장되지 않음)
    def save(self, draft:dict, manager:str, changed:list, added:list=()):
        try:
            self.store().save_rows(draft["id"], manager, changed=changed, added=added)
        except RevisionConflict as e:
            refuse(409, str(e))

    #------------------------------------------------------------------
    # 고친 값 검사. 모르는 칸 · 허용되지 않은 값은 거부한다.
    # -out: cleaned:dict
    #------------------------------------------------------------------
    def clean_values(self, kind:str, row_values:dict, values:dict) -> dict:
        fields = RETENTION_FIELDS if kind == KIND_RETENTION else ITEM_FIELDS if row_values["kind"] == "item" else ROW_FIELDS
        cleaned:dict = {}
        for column, value in values.items():
            if column not in fields or not isinstance(value, str):
                refuse(400, f"고칠 수 없는 칸입니다: {column}")
            text = " ".join(value.split())
            if len(text) > fields[column]:
                refuse(400, f"글이 너무 깁니다 ({fields[column]}자까지).")
            cleaned[column] = text
        if cleaned.get("action", "") not in ("", "drop"):
            refuse(400, "빼기는 켜거나 끄기만 할 수 있습니다.")
        if cleaned.get("grade", "") not in ("", "C", "S", "O"):
            refuse(400, "기본 등급은 C · S · O 가운데 하나이거나 비워야 합니다.")
        if "name" in cleaned and not cleaned["name"]:
            refuse(400, "이름을 비울 수 없습니다.")
        if cleaned.get("period"):
            cleaned["period"] = normalize_period(cleaned["period"])
            if cleaned["period"] not in self.periods():
                refuse(400, f"보존기간은 {' · '.join(self.periods())} 가운데 하나여야 합니다.")
        if cleaned.get("disposition") and cleaned["disposition"] not in self.dispositions():
            refuse(400, f"처리는 {' · '.join(self.dispositions())} 가운데 하나여야 합니다.")
        if cleaned.get("folder"):
            cleaned["folder"] = normalize_folder(cleaned["folder"])
            if not cleaned["folder"].strip("/"):
                refuse(400, "폴더를 전체('/')로 적을 수 없습니다.")
        return cleaned

    #------------------------------------------------------------------
    # 줄 하나 고치기 · 확인
    # -in : revision:int = 화면이 읽었을 때의 줄 번호표, values:dict = 고칠 칸
    # -option : number = '7' → 원문 줄이면 제7호에 새 세부항목을 만들어 넣고, 세부항목이면 제7호로 옮김
    # -option : confirm = True 확인함 / False 확인 취소
    #------------------------------------------------------------------
    def edit_row(self, draft_id:str, row_no:int, manager:str, revision:int, values:dict, number:str="", confirm=None) -> dict:
        draft = self.editable_draft(draft_id)
        rows = self.store().get_rows(draft_id)
        row = next((row for row in rows if row["no"] == row_no), None)
        if row is None:
            refuse(404, "줄을 찾을 수 없습니다.")
        row["revision"] = revision                               # 저장할 때 DB 의 번호와 견줌
        cleaned = self.clean_values(draft["kind"], row["values"], values)
        changed, added = [row], []

        # 1) 세부항목 · 근거 호 옮기기
        if draft["kind"] == KIND_AGENCY:
            item_ids = [other["values"]["item_id"] for other in rows if other["values"]["kind"] == "item"]
            if cleaned.get("item_id") and cleaned["item_id"] not in item_ids:
                refuse(400, "없는 세부항목입니다.")
            if number:
                if str(number) not in list("12345678"):
                    refuse(400, "근거 호는 제1호부터 제8호까지입니다.")
                used = [int(item_id.split("-")[1]) for item_id in item_ids if item_id.startswith(f"{number}-")]
                new_id = f"{number}-{max(used, default=0) + 1:02d}"
                if row["values"]["kind"] == "item":
                    for member in rows:                          # 딸린 원문 줄도 함께 옮김
                        if member["values"]["kind"] == "row" and member["values"]["item_id"] == row["values"]["item_id"]:
                            member["values"]["item_id"] = new_id
                            changed.append(member)
                    row["values"].update(item_id=new_id, numbers=str(number))
                else:
                    name = (row["values"]["example"] or row["values"]["target_text"])[:ITEM_FIELDS["name"]]
                    item_values = {**dict.fromkeys(writer.REVIEW_COLUMNS, ""), "kind": "item", "item_id": new_id, "name": name, "numbers": str(number),
                                   "draft_sha12": row["values"]["draft_sha12"]}
                    added.append({"values": item_values, "origins": {"name": "source"}, "confirmed_by": manager})
                    cleaned["item_id"] = new_id
        elif number:
            refuse(400, "보존기간 줄에는 근거 호가 없습니다.")

        # 2) 값 바꾸기 (바뀐 칸은 '사람이 넣음')
        real_changes = {column: value for column, value in cleaned.items() if row["values"][column] != value}
        row["values"].update(real_changes)
        row["origins"].update({column: "human" for column in real_changes if column != "action"})
        if real_changes or number:
            row["confirmed_by"] = manager
        if confirm is not None:
            row["confirmed_by"] = manager if confirm else ""
        self.save(draft, manager, changed=changed, added=added)
        return self.after_edit(draft_id, [row_no], manager)

    # 고친 뒤 화면이 다시 그릴 줄과 건수
    def after_edit(self, draft_id:str, numbers:list, manager:str) -> dict:
        draft = self.draft(draft_id)
        rows = self.annotated(draft)
        return {"draft": self.brief(draft, manager), "rows": [row for row in rows if row["no"] in numbers]}

    #------------------------------------------------------------------
    # 여러 줄을 한 번에 확인 (화면에 보이는 줄만 보낼 수 있게 한 쪽 분량까지)
    # -in : lines:list = [[줄 번호, 번호표], …]
    #------------------------------------------------------------------
    def confirm_rows(self, draft_id:str, manager:str, lines:list) -> dict:
        draft = self.editable_draft(draft_id)
        if not lines or len(lines) > PAGE_SIZE:
            refuse(400, f"한 번에 {PAGE_SIZE}줄까지 확인할 수 있습니다.")
        revisions = {int(row_no): int(revision) for row_no, revision in lines}
        changed = [{**row, "revision": revisions[row["no"]], "confirmed_by": manager} for row in self.store().get_rows(draft_id) if row["no"] in revisions]
        self.save(draft, manager, changed=changed)
        self.store().add_audit(manager=manager, action="여러 줄 확인", kind=draft["kind"], target=draft["name"], detail={"draft": draft_id, "rows": len(changed)})
        return self.after_edit(draft_id, list(revisions), manager)

    #------------------------------------------------------------------
    # 보존기간 빈칸 한꺼번에 채우기
    # -in : method:str = 'rule'(30년 이상 이관) | 'carry'(지난 판) | 'codes'(업무 코드 표)
    # -option : pairs:list = codes 일 때 [(업무 이름, 코드), …]
    #------------------------------------------------------------------
    def fill(self, draft_id:str, manager:str, method:str, pairs:list=()) -> dict:
        draft = self.editable_draft(draft_id, (KIND_RETENTION,))
        rows = self.store().get_rows(draft_id)
        before = [json.dumps(row, sort_keys=True) for row in rows]
        if method == "rule":
            changes = retention_draft.fill_by_rule([row["values"] for row in rows])
            self.put_changes(rows, changes, "rule")
            counts = {"filled": len(changes)}
        elif method == "codes":
            changes, counts = retention_draft.fill_by_codes([row["values"] for row in rows], pairs)
            self.put_changes(rows, changes, "codes")
        elif method == "carry":
            previous = self.previous_rows()
            if not previous:
                refuse(409, "이어받을 지난 판이 없습니다.")
            counts = self.fill_carried(rows, previous["rows"])
        else:
            refuse(400, "모르는 채우기 방법입니다.")
        changed = [row for row, old in zip(rows, before) if json.dumps(row, sort_keys=True) != old]
        if changed:
            self.save(draft, manager, changed=changed)
        self.store().add_audit(manager=manager, action="한꺼번에 채우기", kind=draft["kind"], target=draft["name"],
                               detail={"draft": draft_id, "method": method, **counts})
        return {"counts": counts, "draft": self.brief(self.draft(draft_id), manager)}

    @staticmethod
    def put_changes(rows:list, changes:dict, origin:str):
        for index, values in changes.items():
            rows[index]["values"].update(values)
            rows[index]["origins"].update({column: origin for column in values})

    # 지난 판에서 이어받기. 원칙으로 채웠던 처리는 그 사실도 이어받음 (승인본 머리말에 적기 위해)
    def fill_carried(self, rows:list, old_rows:list) -> dict:
        changes, counts = retention_draft.fill_by_carry([row["values"] for row in rows], [row["values"] for row in old_rows])
        self.put_changes(rows, changes, "carried")
        has_rule = any(row["origins"].get("disposition") in ("rule", "carried_rule") for row in old_rows)
        for index, values in changes.items():
            if has_rule and "disposition" in values:
                rows[index]["origins"]["disposition"] = "carried_rule"
        return counts

    #------------------------------------------------------------------
    # 견줄 지난 판 : 지금 쓰는 판, 없으면 가장 최근에 승인한 판
    # -out: {'label': '2022', 'rows': [...]} 또는 None
    #------------------------------------------------------------------
    def previous_rows(self):
        try:
            entry = active_criteria.read_active(self.root())[KIND_RETENTION]
        except ActiveCriteriaError:
            entry = {"mode": MODE_SETTINGS}
        store = self.store()
        version = store.get_version(KIND_RETENTION, entry["key"], entry["version"]) if entry["mode"] == MODE_VERSION else None
        version = version or next(iter(store.list_versions(KIND_RETENTION)), None)
        rows = store.get_rows(version["draft_id"]) if version else []
        return {"label": f"{version['name']} {version['edition']}".strip(), "rows": rows} if rows else None

    # 지난 판과 달라진 줄에 표시를 붙임. -out: 없어진 업무 이름들
    @staticmethod
    def mark_changes(rows:list, old_rows:list) -> list:
        changes = retention_draft.compare_editions(old_entries=retention_draft.entries_of_rows([row["values"] for row in old_rows]),
                                                   new_entries=retention_draft.entries_of_rows([row["values"] for row in rows]))
        by_name:dict = defaultdict(list)
        for change in changes:
            by_name[change["name"]].append(change)
        for row in rows:
            dept = "".join(row["values"]["dept"].split())
            for change in by_name.get(row["values"]["name"], []):
                if change["kind"] != "삭제" and change["dept"] == dept and "_change" not in row["values"]:
                    row["values"]["_change"] = {"kind": change["kind"], "old_period": change["old_period"], "old_name": change["old_name"]}
        return [change["name"] for change in changes if change["kind"] == "삭제"]

    # 엑셀 검토표 -------------------------------------------------------
    def review_csv(self, draft_id:str) -> bytes:
        draft = self.draft(draft_id, (KIND_AGENCY, KIND_RETENTION))
        rows = [row["values"] for row in self.store().get_rows(draft_id)]
        if not rows:
            refuse(409, "아직 내려받을 내용이 없습니다.")
        text = io.StringIO(newline="")
        module = writer if draft["kind"] == KIND_AGENCY else retention_draft
        module.write_review_rows(review_file=text, rows=rows)
        return text.getvalue().encode("utf-8-sig")

    #------------------------------------------------------------------
    # 고친 검토표 올리기
    #   => 사람이 고칠 수 있는 칸만 받는다. 원문 글 · 쪽수 칸은 고쳐도 무시함
    #   => 다른 초안의 표이거나 줄이 빠졌으면 하나도 받지 않음
    #------------------------------------------------------------------
    def import_csv(self, draft_id:str, manager:str, data:bytes) -> dict:
        draft = self.editable_draft(draft_id)
        is_agency = draft["kind"] == KIND_AGENCY
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "review.csv")
            with open(path, "wb") as review_file:
                review_file.write(data)
            try:
                lines = (writer if is_agency else retention_draft).read_review(path)
            except (ReviewError, csv.Error) as e:
                refuse(400, str(e))
        rows = self.store().get_rows(draft_id)
        if any(line.get("draft_sha12") != self.sha256_of(draft["draft_yaml"])[:12] for line in lines):
            refuse(409, "이 초안에서 내려받은 표가 아닙니다.")

        # 1) 표의 줄 ↔ 초안의 줄 (세부항목은 번호로, 원문 줄은 줄 이름표로. 두 호에 걸친 줄은 나온 차례로)
        def identity(values:dict) -> tuple:
            is_item = is_agency and values["kind"] == "item"
            return ("item", values["item_id"]) if is_item else ("row", values["cid"])

        waiting:dict = defaultdict(list)
        for row in rows:
            waiting[identity(row["values"])].append(row)
        changed, added = [], []
        for line_number, line in enumerate(lines, start=2):
            fields = RETENTION_FIELDS if not is_agency else ITEM_FIELDS if line["kind"] == "item" else ROW_FIELDS
            values = {column: line.get(column) or "" for column in fields}
            values["action"] = values["action"].strip().lower()
            matched = waiting[identity(line)]
            try:
                if matched:
                    row = matched.pop(0)
                    cleaned = self.clean_values(draft["kind"], row["values"], {key: value for key, value in values.items() if value != row["values"][key]})
                    cleaned = {column: value for column, value in cleaned.items() if row["values"][column] != value}
                    if cleaned:
                        row["values"].update(cleaned)
                        row["origins"].update({column: "human" for column in cleaned if column != "action"})
                        row["confirmed_by"] = manager
                        changed.append(row)
                elif is_agency and line["kind"] == "item" and line["item_id"][:2] in [f"{number}-" for number in range(1, 9)] and line["item_id"][2:].isdigit():
                    cleaned = self.clean_values(draft["kind"], line, values)
                    added.append({"values": {**dict.fromkeys(writer.REVIEW_COLUMNS, ""), **cleaned, "kind": "item", "item_id": line["item_id"],
                                             "numbers": line["item_id"][0], "draft_sha12": line["draft_sha12"]}, "origins": {"name": "human"}, "confirmed_by": manager})
                else:
                    refuse(400, "이 초안에 없는 줄입니다.")
            except HTTPException as e:
                refuse(e.status_code, f"{line_number}번째 줄: {e.detail}")
        missing_count = sum(len(left) for left in waiting.values())
        if missing_count:
            refuse(400, f"표에서 줄이 {missing_count}개 지워졌습니다. 뺄 줄은 지우지 말고 action 칸에 drop 을 적어 주세요.")
        if is_agency:
            item_ids = {row["values"]["item_id"] for row in rows + added if row["values"]["kind"] == "item"}
            if any(row["values"]["item_id"] and row["values"]["item_id"] not in item_ids for row in rows):
                refuse(400, "item_id 칸에 없는 세부항목 번호가 있습니다.")

        # 2) 한 번에 저장
        if changed or added:
            self.save(draft, manager, changed=changed, added=added)
        self.store().add_audit(manager=manager, action="검토표 올리기", kind=draft["kind"], target=draft["name"],
                               detail={"draft": draft_id, "changed": len(changed), "added": len(added)})
        return {"counts": {"changed": len(changed), "added": len(added)}, "draft": self.brief(self.draft(draft_id), manager)}

    #######################################################################################################
    # 5. 달라지는 점 · 승인 · 적용
    #######################################################################################################

    #------------------------------------------------------------------
    # 지금 줄들을 승인본 글로 굳혀 본다. (파일을 쓰지 않음)
    # -out: {'yaml_text', 'summary'(적용되는 수를 한 줄로)}. 안 되면 409 와 까닭
    #------------------------------------------------------------------
    def freeze(self, draft:dict, rows:list) -> dict:
        lines = [text_values(row["values"]) for row in rows]
        draft_sha256 = self.sha256_of(draft["draft_yaml"])
        try:
            if draft["kind"] == KIND_AGENCY:
                yaml_text, counts, error = build.build_approved(rows=lines, draft_yaml=draft["draft_yaml"], draft_sha256=draft_sha256,
                                                                agency=draft["agency_key"], draft_name=draft["file_name"], max_choices=self.max_choices())
                summary = f"세부항목 {counts['items']}개"
            else:
                has_rule = any(row["origins"].get("disposition") in ("rule", "carried_rule") for row in rows)
                result = retention_draft.build_approved(rows=lines, draft_yaml=draft["draft_yaml"], draft_sha256=draft_sha256, draft_name=draft["file_name"],
                                                        periods=self.periods(), dispositions=self.dispositions(), has_rule_values=has_rule)
                yaml_text, error, summary = result["yaml_text"], result["error"], f"보존기간 규칙 {result['counts']['rules']}개"
        except ReviewError as e:
            refuse(409, str(e))
        if error:
            refuse(409, f"이대로는 적용할 수 없습니다: {error}")
        return {"yaml_text": yaml_text, "summary": summary}

    # 승인자가 본 내용과 적용할 내용이 같은지 견줄 지문 (값이 한 글자라도 바뀌면 달라짐)
    def content_sha256(self, draft:dict, rows:list) -> str:
        content = [draft["kind"], draft["agency_key"], draft["name"], draft["edition"], draft["draft_yaml"], [row["values"] for row in rows],
                   [row["origins"] for row in rows]]
        return self.sha256_of(json.dumps(content, ensure_ascii=False, sort_keys=True))

    def active_token(self, kind:str) -> str:
        entry = active_criteria.read_active(self.root())[kind]
        return self.sha256_of(json.dumps([entry, (self.info_fn()[kind] or {}).get("sha256", "")], sort_keys=True))

    # 기준 yaml → 견줄 칸들 {(호, 이름): 값} 또는 {(열쇠 종류, 열쇠): 값}
    @staticmethod
    def comparable(kind:str, yaml_text:str) -> dict:
        data = yaml.safe_load(yaml_text) or {} if yaml_text else {}
        result:dict = {}
        if kind == KIND_AGENCY:
            for number, items in (data.get("ITEMS") or {}).items():
                for item in items or []:
                    result[(f"제{number}호", str(item.get("NAME")))] = {"설명": item.get("DESCRIPTION") or "", "예시": " · ".join(map(str, item.get("EXAMPLES") or [])),
                                                                      "기본 등급": item.get("DEFAULT_GRADE") or ""}
            return result
        groups = [("업무 코드", key, rule) for key, rule in (data.get("BY_CODE") or {}).items()]
        groups += [("문서 분류", key, rule) for key, rule in (data.get("BY_DC_ID") or {}).items()]
        groups += [("폴더", rule.get("prefix"), rule) for rule in data.get("BY_FOLDER") or []]
        for name, key, rule in groups:
            result[(f"{name} {key}", str(rule.get("name") or ""))] = {"보존기간": str(rule.get("period")), "처리": str(rule.get("disposition"))}
        return result

    #------------------------------------------------------------------
    # 지금 쓰는 기준과 달라지는 점
    #------------------------------------------------------------------
    def diff(self, draft_id:str) -> dict:
        draft = self.draft(draft_id, (KIND_AGENCY, KIND_RETENTION))
        kind = draft["kind"]
        rows = self.annotated(draft)
        frozen = self.freeze(draft, rows)
        info = self.info_fn()
        current = info[kind]
        current_text = ""
        if current:
            with open(current["path"], encoding="utf-8") as current_file:
                current_text = current_file.read()
        old, new = self.comparable(kind, current_text), self.comparable(kind, frozen["yaml_text"])

        added = [{"where": key[0], "name": key[1], "now": new[key]} for key in new if key not in old]
        removed = [{"where": key[0], "name": key[1], "was": old[key]} for key in old if key not in new]
        changed = [{"where": key[0], "name": key[1], "was": old[key], "now": new[key]} for key in new if key in old and new[key] != old[key]]
        notes:list = []
        if not current:
            notes.append(f"적용하면 {'세부기준' if kind == KIND_AGENCY else '보존기간'} 기능이 켜집니다 (지금은 꺼짐).")
        elif current["name"] != draft["name"]:
            notes.append(f"기관이 바뀝니다: {current['name']} → {draft['name']}")
        if kind == KIND_AGENCY and not info["item_estimate"]:
            notes.append("세부 호수 추정이 꺼져 있어(ITEM_ESTIMATE.ENABLED) 적용해도 판정 근거에 세부항목이 붙지 않습니다.")
        skipped = self.counts(draft, rows).get("no_key", 0)
        if skipped:
            notes.append(f"업무 코드 · 분류 · 폴더가 모두 빈 {skipped}줄은 빠집니다.")
        notes.append("C/S/O 등급과 확률은 바뀌지 않습니다. 이미 판정한 결과도 그대로입니다.")
        return {"summary": frozen["summary"], "counts": {"added": len(added), "removed": len(removed), "changed": len(changed),
                                                         "same": len(new) - len(added) - len(changed)},
                "added": added[:MAX_DIFF_LINES], "removed": removed[:MAX_DIFF_LINES], "changed": changed[:MAX_DIFF_LINES], "notes": notes,
                "content_sha256": self.content_sha256(draft, rows), "active_token": self.active_token(kind)}

    #------------------------------------------------------------------
    # 승인 요청
    # -in : accept_skipped:int = 화면이 알린 '빠지는 줄 수' (보존기간. 그 수가 지금과 다르면 다시 알림)
    #------------------------------------------------------------------
    def submit(self, draft_id:str, manager:str, accept_skipped:int=0) -> dict:
        draft = self.editable_draft(draft_id)
        if draft["state"] != "editing":
            refuse(409, "이미 승인을 요청했습니다.")
        rows = self.annotated(draft)
        counts = self.counts(draft, rows)
        if counts["blocking"]:
            refuse(409, f"확인할 것이 {counts['blocking']}건 남았습니다. 정하거나 빼 주세요.")
        if draft["kind"] == KIND_RETENTION and counts["usable"] == 0:
            refuse(409, "쓸 수 있는 줄이 없습니다. 업무 코드 · 분류 · 폴더 가운데 하나를 채워 주세요.")
        skipped = counts.get("no_key", 0)
        if skipped and accept_skipped != skipped:
            refuse(409, f"업무 코드 · 분류 · 폴더가 모두 빈 {skipped}줄은 빠지고 {counts['usable']}줄만 적용됩니다. 확인한 뒤 다시 요청해 주세요.")
        self.freeze(draft, rows)
        # 화면이 읽은 뒤 바뀐 것이 있으면 그 내용으로 요청되지 않게, 지금 줄의 지문을 함께 적어 둠
        if not self.store().move_state(draft_id, ("editing",), "submitted", submitted_by=manager, content_sha256=self.content_sha256(draft, rows)):
            refuse(409, "그사이 초안이 바뀌었습니다. 화면을 새로 열어 주세요.")
        self.store().add_audit(manager=manager, action="승인 요청", kind=draft["kind"], target=draft["name"], detail={"draft": draft_id, "skipped": skipped})
        return self.brief(self.draft(draft_id), manager)

    def give_back(self, draft_id:str, manager:str, reason:str) -> dict:
        draft = self.draft(draft_id)
        reason = self.clean_reason(reason)
        if not self.store().move_state(draft_id, ("submitted",), "editing", submitted_by="", content_sha256="", message=f"{manager} 님이 돌려보냄: {reason}"):
            refuse(409, "승인을 기다리는 초안이 아닙니다.")
        self.store().add_audit(manager=manager, action="돌려보내기", kind=draft["kind"], target=draft["name"], reason=reason, detail={"draft": draft_id})
        return self.brief(self.draft(draft_id), manager)

    @staticmethod
    def clean_reason(reason) -> str:
        text = " ".join(str(reason or "").split())
        if not text or len(text) > 300:
            refuse(400, "사유를 적어 주세요 (300자까지).")
        return text

    #------------------------------------------------------------------
    # 승인하고 적용
    # -in : content_sha256 · active_token = 승인자가 '달라지는 점' 화면에서 본 값
    #------------------------------------------------------------------
    def approve(self, draft_id:str, manager:str, content_sha256:str, active_token:str) -> dict:
        with self.apply_lock:
            # 1) 승인할 수 있는 사람 · 내용인지
            store = self.store()
            draft = self.draft(draft_id, (KIND_AGENCY, KIND_RETENTION))
            kind, key = draft["kind"], draft["agency_key"]
            if draft["state"] != "submitted":
                refuse(409, "승인을 기다리는 초안이 아닙니다.")
            if len(load_managers(self.settings_fn())[0]) < MIN_MANAGERS_TO_APPLY:
                refuse(403, "관리자가 2명 이상이어야 적용할 수 있습니다.")
            if manager in {draft["created_by"], draft["submitted_by"], *store.editors(draft_id)}:
                refuse(403, "이 초안을 만들거나 고친 사람은 승인할 수 없습니다. 다른 관리자가 승인해야 합니다.")
            rows = self.annotated(draft)
            if not content_sha256 or not content_sha256 == draft["content_sha256"] == self.content_sha256(draft, rows):
                refuse(409, "보신 뒤에 내용이 바뀌었습니다. 달라지는 점을 다시 확인해 주세요.")
            if active_token != self.active_token(kind):
                refuse(409, "그사이 지금 쓰는 기준이 바뀌었습니다. 달라지는 점을 다시 확인해 주세요.")

            # 2) 굳히기 → 새 판
            frozen = self.freeze(draft, rows)
            root = self.root()
            version, sha256 = active_criteria.write_version(root=root, kind=kind, key=key, text=frozen["yaml_text"])
            try:
                store.add_version({"kind": kind, "key": key, "version": version, "sha256": sha256, "draft_id": draft_id, "name": draft["name"],
                                   "edition": draft["edition"], "summary": frozen["summary"], "created_by": draft["created_by"], "approved_by": manager})
                if not store.move_state(draft_id, ("submitted",), "applied", message=""):
                    refuse(409, "그사이 초안이 바뀌었습니다. 화면을 새로 열어 주세요.")
                # 3) 적용. 실패하면 판 · 상태를 없던 일로
                self.switch(kind, {"mode": MODE_VERSION, "key": key, "version": version, "sha256": sha256})
            except BaseException:
                store.move_state(draft_id, ("applied",), "submitted")
                store.remove_version(kind, key, version)
                active_criteria.discard_version(root=root, kind=kind, key=key, version=version)
                raise
            store.add_audit(manager=manager, action="승인하고 적용", kind=kind, target=f"{draft['name']} {draft['edition']}".strip(),
                            detail={"draft": draft_id, "key": key, "version": version, "sha256": sha256, "created_by": draft["created_by"]})
        return {"active": self.active_entry(kind), "outdated": self.outdated_count()}

    #------------------------------------------------------------------
    # 지금 쓰는 판 바꾸기 : 메모리에 적용 → active.json. 하나라도 실패하면 전으로 (apply_lock 을 잡고 부를 것)
    #------------------------------------------------------------------
    def switch(self, kind:str, entry:dict):
        settings, root = self.settings_fn(), self.root()
        section_name = active_criteria.SECTIONS[kind]
        previous_section = settings.get(section_name) or {}
        base = (settings.get(active_criteria.BASE_KEY) or {}).get(kind, {})
        try:
            active = active_criteria.read_active(root)
            section = active_criteria.section_for(root=root, kind=kind, base=base, entry=entry)
            error = self.apply_fn(kind, section)
            if error:
                raise ActiveCriteriaError(error)
            try:
                active_criteria.write_active(root, {**active, kind: entry})
            except OSError as e:
                self.apply_fn(kind, previous_section)
                raise ActiveCriteriaError(f"지금 쓰는 판을 저장하지 못했습니다 ({type(e).__name__})")
        except ActiveCriteriaError as e:
            print(f"[error]criteria_admin.switch=>{e}")
            refuse(500, f"적용하지 못해 전 기준을 그대로 씁니다. {str(e).replace(root + os.sep, '')}")
        (settings.get(active_criteria.ERROR_KEY) or {}).pop(kind, None)

    def outdated_count(self) -> int:
        try:
            return self.outdated_fn()
        except Exception as e:                                   # 건수를 못 세도 적용은 이미 끝난 것
            print(f"[warn]criteria_admin.outdated_count=>{type(e).__name__}")
            return 0

    #------------------------------------------------------------------
    # 되돌리기 · 쓰지 않기 · 설정 파일 값으로 (사유 필수. 이미 승인된 판으로만 가므로 한 사람이 할 수 있음)
    #------------------------------------------------------------------
    def activate(self, manager:str, kind:str, mode:str, key:str, version:int, reason:str) -> dict:
        reason = self.clean_reason(reason)
        if kind not in active_criteria.SECTIONS or mode not in (MODE_VERSION, MODE_SETTINGS, MODE_OFF):
            refuse(400, "모르는 요청입니다.")
        entry, target = {"mode": mode}, "쓰지 않기" if mode == MODE_OFF else "설정 파일에 적힌 대로"
        if mode == MODE_VERSION:
            saved = self.store().get_version(kind, str(key), version) if isinstance(version, int) else None
            if saved is None:
                refuse(404, "승인한 적이 없는 판입니다.")
            entry.update(key=saved["key"], version=saved["version"], sha256=saved["sha256"])
            target = f"{saved['name']} {saved['edition']} ({saved['version']}판)"
        with self.apply_lock:
            self.switch(kind, entry)
            self.store().add_audit(manager=manager, action="바꾸기", kind=kind, target=target, reason=reason, detail=entry)
        return {"active": self.active_entry(kind), "outdated": self.outdated_count()}

    def history(self, kind:str) -> dict:
        if kind not in KINDS:
            refuse(400, "모르는 종류입니다.")
        versions = self.store().list_versions(kind)
        active = self.active_entry(kind) if kind in active_criteria.SECTIONS else None
        for version in versions:
            version["in_use"] = active["mode"] == MODE_VERSION and (version["key"], version["version"]) == (active["key"], active["version"])
        return {"active": active, "versions": versions, "audit": self.store().list_audit(kind)}

    #######################################################################################################
    # 6. 법 · 지침 (기준을 바꾸지 않음 — 결정과 요청서만)
    #######################################################################################################
    def decide(self, draft_id:str, row_no:int, manager:str, decision:str, memo:str) -> dict:
        draft = self.editable_draft(draft_id, (KIND_GUIDELINE,))
        memo = " ".join(str(memo or "").split())
        if decision not in policy_diff.DECISION_NAMES or len(memo) > 500:
            refuse(400, "결정을 골라 주세요 (메모는 500자까지).")
        if row_no not in [row["no"] for row in self.store().get_rows(draft_id)]:
            refuse(404, "줄을 찾을 수 없습니다.")
        self.store().set_decision(draft_id, row_no, decision, memo, manager)
        self.store().add_audit(manager=manager, action="지침 결정", kind=KIND_GUIDELINE, target=draft["name"],
                               detail={"draft": draft_id, "row": row_no, "decision": decision})
        return self.after_edit(draft_id, [row_no], manager)

    def change_request(self, draft_id:str) -> str:
        draft = self.editable_draft(draft_id, (KIND_GUIDELINE,))
        rows = [{**row["values"], **(row["decision"] or {})} for row in self.annotated(draft)]
        head = [f"지침: {draft['name']} {draft['edition']}".strip(), f"문서: {draft['file_name']} (sha256 {draft['source_sha256']})",
                f"견준 판정 기준의 지문: {draft['info']['policy_sha256']}", f"견준 때: {draft['created_at']} · 문서를 넣은 사람: {draft['created_by']}"]
        if draft["info"]["policy_sha256"] != active_criteria.file_sha256(self.info_fn()["policy_path"]):
            head.append("[주의] 견준 뒤에 판정 기준이 바뀌었습니다. 다시 견주어 주세요")
        return policy_diff.render_change_request(rows=rows, head=head)

    #------------------------------------------------------------------
    # 같은 지침의 지난 판과 견주기 (이름이 같고 '제n조' 로 된 것만)
    #------------------------------------------------------------------
    def editions(self, draft_id:str) -> dict:
        new = self.editable_draft(draft_id, (KIND_GUIDELINE,))
        others = [draft for draft in self.store().list_drafts(states=("editing",), kind=KIND_GUIDELINE)
                  if draft["id"] != draft_id and draft["name"] == new["name"] and draft["info"].get("units") and draft["created_at"] <= new["created_at"]]
        if not others or not new["info"].get("units"):
            return {"old": None, "changes": []}
        old = max(others, key=lambda draft: draft["created_at"])
        _, policy_text = self.policy_file()

        def units(draft:dict) -> list:
            return [policy_diff.Unit(label=label, text=text) for label, text in draft["info"]["units"]]

        changes = policy_diff.compare_editions(old_units=units(old), new_units=units(new), policy=yaml.safe_load(policy_text))
        return {"old": {"name": old["name"], "edition": old["edition"], "created_at": old["created_at"]}, "changes": changes[:MAX_DIFF_LINES],
                "counts": dict(Counter(change["kind"] for change in changes))}


#######################################################################################################
# 라우트 (화면 전용 — API 문서에는 넣지 않음)
#######################################################################################################

#------------------------------------------------------------------
# 요청 본문을 파일로 받는다. 크기를 재며 디스크에 바로 적음
#------------------------------------------------------------------
async def receive_body(request:Request, path:str, max_bytes:int):
    size = 0
    try:
        with open(path, "wb") as body_file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    refuse(413, f"파일이 너무 큽니다 (최대 {max_bytes // (1024 * 1024)}MB).")
                body_file.write(chunk)
    except ClientDisconnect:
        refuse(400, "올리다가 끊겼습니다.")
    if size == 0:
        refuse(400, "빈 파일입니다.")


def register_criteria_admin_routes(fastapi_app, service:CriteriaAdminService, web_service):
    web_service.criteria_admin_fn = lambda: service.problem() == ""      # /ui/config 에 탭을 보일지 알림

    # 이 요청을 받아도 되는지 → 관리자 이름
    def allow(request:Request) -> str:
        check_access(request=request, service=web_service)
        if service.problem():
            refuse(404, "Not Found")
        if request.headers.get(UI_HEADER) != "1":
            refuse(403, "이 화면에서 보낸 요청이 아닙니다.")
        return service.manager(given_key=request.headers.get(KEY_HEADER, ""), client=request.client.host if request.client else "")

    def add(method:str, path:str, handler):
        fastapi_app.add_api_route("/ui/criteria" + path, handler, methods=[method], include_in_schema=False)

    def int_of(value, default:int=0) -> int:
        return value if isinstance(value, int) and not isinstance(value, bool) else default

    # 첫 화면 · 이력 ---------------------------------------------------
    def get_overview(request:Request):
        return service.overview(allow(request))

    def get_versions(request:Request, kind:str=""):
        allow(request)
        return service.history(kind)

    def post_active(request:Request, body:dict=Body(...)):
        return service.activate(manager=allow(request), kind=body.get("kind"), mode=body.get("mode"), key=body.get("key"), version=body.get("version"),
                                reason=body.get("reason"))

    # 문서 --------------------------------------------------------------
    async def post_file(request:Request):
        manager = allow(request)
        name = safe_file_name(urllib.parse.unquote(request.headers.get(NAME_HEADER, "")))
        if os.path.splitext(name)[1].lower() not in EXTENSIONS:
            refuse(415, f"받을 수 없는 형식입니다. {' · '.join(extension[1:] for extension in EXTENSIONS)} 문서를 넣어 주세요.")
        draft_id = uuid4().hex
        folder = service.upload_dir(draft_id)
        os.makedirs(folder, mode=0o700)
        path = os.path.join(folder, name)
        try:
            await receive_body(request, path, int(service.settings()["MAX_FILE_MB"]) * 1024 * 1024)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return await run_in_threadpool(service.receive, draft_id, path, manager)

    def post_build(draft_id:str, request:Request, body:dict=Body(...)):
        return service.request_build(draft_id=draft_id, manager=allow(request), kind=body.get("kind"), name=body.get("name") or "", edition=body.get("edition") or "")

    def get_draft(draft_id:str, request:Request):
        manager = allow(request)
        return service.brief(service.draft(draft_id), manager)

    def get_rows(draft_id:str, request:Request, filter:str="todo", offset:int=0):
        return service.rows_page(draft_id=draft_id, filter_name=filter, offset=offset, manager=allow(request))

    def patch_row(draft_id:str, row_no:int, request:Request, body:dict=Body(...)):
        manager = allow(request)
        values = body.get("values") or {}
        if not isinstance(values, dict):
            refuse(400, "고친 값이 잘못됐습니다.")
        confirm = body.get("confirm") if isinstance(body.get("confirm"), bool) else None
        return service.edit_row(draft_id=draft_id, row_no=row_no, manager=manager, revision=int_of(body.get("revision")), values=values,
                                number=str(body.get("number") or ""), confirm=confirm)

    def post_confirm(draft_id:str, request:Request, body:dict=Body(...)):
        manager = allow(request)
        lines = body.get("rows")
        if not isinstance(lines, list) or not all(isinstance(line, list) and len(line) == 2 and all(int_of(value) for value in line) for line in lines):
            refuse(400, "확인할 줄이 잘못됐습니다.")
        return service.confirm_rows(draft_id=draft_id, manager=manager, lines=lines)

    # 채우기 : JSON 이면 원칙 · 지난 판, 파일이면 업무 코드 표
    async def post_fill(draft_id:str, request:Request):
        manager = allow(request)
        with tempfile.TemporaryDirectory() as folder:
            is_json = request.headers.get("content-type", "").startswith("application/json")
            name = "body.json" if is_json else safe_file_name(urllib.parse.unquote(request.headers.get(NAME_HEADER, "")))
            path = os.path.join(folder, name)
            await receive_body(request, path, MAX_CSV_BYTES)
            if is_json:
                try:
                    with open(path, encoding="utf-8") as body_file:
                        method = json.load(body_file)["method"]
                except (ValueError, KeyError, TypeError):
                    refuse(400, "채우는 방법을 골라 주세요.")
                if method == "codes":
                    refuse(400, "업무 코드 표 파일을 넣어 주세요.")
                return await run_in_threadpool(service.fill, draft_id, manager, method)
            pairs = await run_in_threadpool(read_code_file, service, path)
            return await run_in_threadpool(service.fill, draft_id, manager, "codes", pairs)

    # 엑셀 --------------------------------------------------------------
    def get_csv(draft_id:str, request:Request):
        allow(request)
        return Response(content=service.review_csv(draft_id), media_type="text/csv; charset=utf-8")

    async def post_csv(draft_id:str, request:Request):
        manager = allow(request)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "review.csv")
            await receive_body(request, path, MAX_CSV_BYTES)
            with open(path, "rb") as review_file:
                data = review_file.read()
        return await run_in_threadpool(service.import_csv, draft_id, manager, data)

    # 승인 --------------------------------------------------------------
    def get_diff(draft_id:str, request:Request):
        allow(request)
        return service.diff(draft_id)

    def post_submit(draft_id:str, request:Request, body:dict=Body(...)):
        return service.submit(draft_id=draft_id, manager=allow(request), accept_skipped=int_of(body.get("accept_skipped")))

    def post_return(draft_id:str, request:Request, body:dict=Body(...)):
        return service.give_back(draft_id=draft_id, manager=allow(request), reason=body.get("reason"))

    def post_approve(draft_id:str, request:Request, body:dict=Body(...)):
        return service.approve(draft_id=draft_id, manager=allow(request), content_sha256=str(body.get("content_sha256") or ""),
                               active_token=str(body.get("active_token") or ""))

    def post_cancel(draft_id:str, request:Request):
        return service.cancel(draft_id=draft_id, manager=allow(request))

    def post_resume(draft_id:str, request:Request):
        return service.resume(draft_id=draft_id, manager=allow(request))

    # 법 · 지침 ----------------------------------------------------------
    def put_decision(draft_id:str, row_no:int, request:Request, body:dict=Body(...)):
        return service.decide(draft_id=draft_id, row_no=row_no, manager=allow(request), decision=body.get("decision"), memo=body.get("memo"))

    def get_request(draft_id:str, request:Request):
        allow(request)
        return Response(content=service.change_request(draft_id), media_type="text/markdown; charset=utf-8")

    def get_editions(draft_id:str, request:Request):
        allow(request)
        return service.editions(draft_id)

    add("GET", "", get_overview)
    add("GET", "/versions", get_versions)
    add("POST", "/active", post_active)
    add("POST", "/files", post_file)
    add("GET", "/drafts/{draft_id}", get_draft)
    add("POST", "/drafts/{draft_id}/build", post_build)
    add("GET", "/drafts/{draft_id}/rows", get_rows)
    add("PATCH", "/drafts/{draft_id}/rows/{row_no}", patch_row)
    add("POST", "/drafts/{draft_id}/confirm", post_confirm)
    add("POST", "/drafts/{draft_id}/fill", post_fill)
    add("GET", "/drafts/{draft_id}/review.csv", get_csv)
    add("POST", "/drafts/{draft_id}/review.csv", post_csv)
    add("GET", "/drafts/{draft_id}/diff", get_diff)
    add("POST", "/drafts/{draft_id}/submit", post_submit)
    add("POST", "/drafts/{draft_id}/return", post_return)
    add("POST", "/drafts/{draft_id}/approve", post_approve)
    add("POST", "/drafts/{draft_id}/cancel", post_cancel)
    add("POST", "/drafts/{draft_id}/resume", post_resume)
    add("PUT", "/drafts/{draft_id}/decisions/{row_no}", put_decision)
    add("GET", "/drafts/{draft_id}/request.md", get_request)
    add("GET", "/drafts/{draft_id}/editions", get_editions)


#------------------------------------------------------------------
# 업무 코드 표(csv · xlsx) → [(업무 이름, 코드), …]
#------------------------------------------------------------------
def read_code_file(service:CriteriaAdminService, path:str) -> list:
    extension = os.path.splitext(path)[1].lower()
    if extension == ".csv":
        with open(path, "rb") as code_file:
            data = code_file.read()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp949", errors="replace")        # 한글 엑셀이 그냥 'CSV' 로 저장한 것
        tables = [list(csv.reader(io.StringIO(text)))]
    elif extension == ".xlsx":
        doc, error = service.parse_fn(path)
        if error:
            refuse(422, "업무 코드 표를 읽지 못했습니다.")
        tables = [block.get("rows") or [] for block in doc.get("blocks") or [] if block.get("type") == "table"]
    else:
        refuse(415, "업무 코드 표는 csv 나 xlsx 로 넣어 주세요.")
    try:
        return retention_draft.read_code_pairs(tables)
    except ReviewError as e:
        refuse(400, str(e))
