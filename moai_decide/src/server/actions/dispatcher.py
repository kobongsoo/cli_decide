#----------------------------------------------------------------------
# 등급별 보호 조치 실행 (MD-050) — 판정 저장 · 사람 확정 뒤에 불려, 뒤 스레드에서 규칙을 찾아 보냄
# - 설정 : config/settings.yaml 의 GRADE_ACTIONS (기본 꺼짐)
# - 출처 : specs/MD-050-grade-protection-actions
#----------------------------------------------------------------------
# 흐름 :
#   1) on_result_saved · on_review_confirmed : 줄에 요청 번호만 넣고 바로 돌아옴 (판정 응답을 늦추지 않게)
#   2) 일꾼 스레드 : 저장된 결과를 읽어 규칙을 찾고 → 기록에 '보내는 중' → 웹훅 또는 데모 사본 → 결과 기록
#   3) 규칙표를 처음 쓰거나 바꾸면, 같은 규칙표의 사전 시험 뒤 POST /actions/activate 를 불러야 보내기 시작
#   => 그 전에 저장된 문서와 실패한 조치는 다시 적용 계획(POST /actions/reapply/plan)에 나온다
# 같은 문서의 조치는 늘 같은 일꾼이 차례로 보낸다 (옛 조치가 새 조치보다 늦게 도착하지 않게)
#----------------------------------------------------------------------

import itertools
import os
import queue
import threading
import time
import traceback
import zlib
from typing import Callable, Optional

from src.loader.doc_loader import is_url
from src.server.actions.dry_run import KIND_MANUAL, applicable, build_plan_items, run_dry_run
from src.server.actions.facts import facts_of_request, latest_facts
from src.server.actions.local_encrypt import LocalEncryptError, encrypt_copy, output_dir_of, read_key
from src.server.actions.rules import (TYPE_WEBHOOK, ActionTable, canonical, load_table, merge_action_settings)
from src.server.actions.store import STATUS_FAILED, STATUS_SENT, STATUS_SKIPPED, ActionStore
from src.server.actions.webhook import build_body, send_webhook
from src.server.security import is_path_inside_dir, validate_source_path

# 전역 변수들 선언
#----------------------------------------------------------------------
PRIORITY_LIVE, PRIORITY_REAPPLY = 0, 1         # 방금 판정한 문서가 다시 적용보다 먼저
TEMP_SECTIONS:tuple = ("WEB_UI", "PC_AGENT")   # 올린 파일을 잠시 두는 폴더(TMP_DIR). 곧 지우기로 한 파일이라 사본을 만들지 않음
DEFAULT_TEMP_DIRS:dict = {"WEB_UI": "data/ui_uploads", "PC_AGENT": "data/pc_agent_uploads"}


#######################################################################################################
# ActionService 클래스
#######################################################################################################
class ActionService:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : settings_fn = 지금 설정, db_path_fn = 결과 DB 경로, base_dir = moai_decide 폴더
    # -option : sleep_func = 재전송 대기 함수 (시험용)
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, db_path_fn:Callable, base_dir:str, sleep_func:Callable = time.sleep):
        self.settings_fn = settings_fn
        self.db_path_fn = db_path_fn
        self.base_dir = base_dir
        self.sleep_func = sleep_func
        self.table:Optional[ActionTable] = None
        self.store:Optional[ActionStore] = None
        self.queues:list = []
        self.sequence = itertools.count()      # 같은 우선순위면 먼저 넣은 것 먼저
        self.lock = threading.Lock()

    def settings(self) -> dict:
        return merge_action_settings(self.settings_fn())

    def is_enabled(self) -> bool:
        return self.settings()["ENABLED"] is True

    def get_store(self) -> ActionStore:
        db_path = self.db_path_fn()
        with self.lock:
            if self.store is None or self.store.db_path != db_path:
                self.store = ActionStore(db_path=db_path)
            return self.store

    def load(self, file_name:str = "") -> ActionTable:
        path = file_name or str(self.settings()["ACTIONS_FILE"])
        return load_table(path=os.path.join(self.base_dir, path), settings=self.settings_fn(), base_dir=self.base_dir)

    #------------------------------------------------------------------
    # 서버 시작 : 규칙표를 읽고 상태를 알림 (틀려도 서버는 켜고 조치만 하지 않음)
    #------------------------------------------------------------------
    def start(self):
        if not self.is_enabled():
            return
        self.get_store().recover()
        self.table = self.load()
        self.print_status()

    def print_status(self):
        if self.table.error:
            print(f"[warn]보호 조치: 규칙표가 틀려 아무 조치도 하지 않습니다 — {self.table.error}")
            return
        for item in self.table.rejected:
            print(f"[warn]보호 조치: 규칙 '{item['id']}' 을 쓰지 않습니다 — {item['reason']}")
        state = "보내는 중" if self.is_live() else "보내지 않음 (사전 시험 뒤 POST /actions/activate)"
        print(f"*보호 조치: 규칙 {len(self.table.rules)}개 · {state}")

    # 규칙표 다시 읽기 (POST /policy/reload). 틀리면 쓰던 표를 그대로 둠. -out: error:str
    def reload(self) -> str:
        if not self.is_enabled():
            return ""
        table = self.load()
        if table.error and self.table is not None and not self.table.error:
            return table.error
        self.table = table
        self.print_status()
        return table.error

    # 지금 규칙표로 조치를 보내도 되는지
    def is_live(self) -> bool:
        if not self.is_enabled() or self.table is None or self.table.error:
            return False
        if self.settings()["REQUIRE_DRY_RUN"] is False:
            return True
        return self.get_store().active_version() == self.table.version

    # 줄에 넣기 ----------------------------------------------------------

    # 판정이 저장된 뒤 (doc_key 는 같은 문서를 같은 일꾼에게 보내는 데만 씀)
    def on_result_saved(self, request_id:str, doc_key:str):
        if self.is_enabled():
            self._put(PRIORITY_LIVE, doc_key, ("live", request_id, None))

    on_review_confirmed = on_result_saved      # 사람이 확정한 뒤에도 같은 일 (확정 등급으로 다시 찾음)

    def _put(self, priority:int, doc_key:str, task:tuple):
        with self.lock:
            if not self.queues:
                for index in range(max(1, int(self.settings()["WORKERS"]))):
                    work_queue = queue.PriorityQueue()
                    self.queues.append(work_queue)
                    threading.Thread(target=self._work_loop, args=(work_queue,), daemon=True, name=f"grade-action-{index}").start()
        work_queue = self.queues[zlib.crc32(doc_key.encode("utf-8")) % len(self.queues)]
        work_queue.put((priority, next(self.sequence), task))

    # 넣은 일이 모두 끝날 때까지 기다림 (시험 · 측정용)
    def wait_idle(self):
        for work_queue in list(self.queues):
            work_queue.join()

    def _work_loop(self, work_queue):
        while True:
            _priority, _sequence, (kind, first, item) = work_queue.get()
            try:
                if kind == "live":
                    self._run_live(request_id=first)
                else:
                    self._run_plan_item(plan_id=first, item=item)
            except Exception as e:             # 하나가 실패해도 일꾼은 계속
                print(f"[error]grade_actions=>{type(e).__name__}: {e}")
                traceback.print_exc()
            finally:
                work_queue.task_done()

    # 실행 --------------------------------------------------------------

    def _run_live(self, request_id:str):
        if not self.is_live():
            return
        table = self.table
        facts = facts_of_request(db_path=self.db_path_fn(), request_id=request_id)
        if facts is None:
            return                             # 판정 실패이거나 더 새 결과가 있음
        for action in table.resolve(facts)[0]:
            if action["type"] == TYPE_WEBHOOK and not facts["doc_id"]:
                continue                       # 문서중앙화 문서가 아님
            self._execute(facts=facts, action=action, table=table)

    #------------------------------------------------------------------
    # 조치 하나 : 기록 → 보내기 → 결과 기록
    # -out: status:str, error:str
    #------------------------------------------------------------------
    def _execute(self, facts:dict, action:dict, table:ActionTable) -> tuple:
        store = self.get_store()
        action_key = store.reserve(facts=facts, action=action, actions_version=table.version)
        if action_key is None:
            return STATUS_SKIPPED, "이미 걸려 있습니다"
        status, tries, error = STATUS_FAILED, 0, ""
        try:
            if action["type"] == TYPE_WEBHOOK:
                is_ok, tries, error = send_webhook(target=table.targets[action["target"]], body=build_body(facts, action, table.version), action_key=action_key,
                                                   action_settings=self.settings(), settings=self.settings_fn(), sleep_func=self.sleep_func)
                status = STATUS_SENT if is_ok else STATUS_FAILED
            else:
                status, tries, error = self._encrypt(facts=facts, action=action)
        except Exception as e:
            error = f"조치하다 오류가 났습니다 ({type(e).__name__})"     # 예외 글에는 경로가 들어 있을 수 있어 종류만
        store.finish(action_key=action_key, status=status, attempts=tries, error=error)
        return status, error

    # 데모 사본
    def _encrypt(self, facts:dict, action:dict) -> tuple:
        reason = self.encrypt_block_reason(facts)
        if reason:
            return STATUS_SKIPPED, 0, reason
        demo_settings = self.settings()["LOCAL_ENCRYPT"]
        key, message = read_key(demo_settings["KEY_ENV"])
        if key is None:
            return STATUS_FAILED, 0, message
        try:
            encrypt_copy(path=facts["path"], output_dir=output_dir_of(demo_settings, self.base_dir), key=key, grade=facts["grade"],
                         rule_id=action["rule_id"], expected_sha256=facts["content_sha256"], max_file_mb=int(demo_settings["MAX_FILE_MB"]))
        except LocalEncryptError as e:
            return STATUS_FAILED, 1, str(e)
        return STATUS_SENT, 1, ""

    # 사본을 만들 수 없는 까닭 ('' 이면 만들 수 있음)
    def encrypt_block_reason(self, facts:dict) -> str:
        path, settings = facts["path"], self.settings_fn()
        if not path or is_url(path) or not os.path.isfile(path):
            return "서버가 읽을 수 있는 로컬 파일이 아닙니다"
        if not validate_source_path(path=path, settings=settings)[0]:
            return "허용된 폴더의 파일이 아닙니다"
        for section in TEMP_SECTIONS:
            temp_dir = (settings.get(section) or {}).get("TMP_DIR") or DEFAULT_TEMP_DIRS[section]
            if is_path_inside_dir(path=path, base_dir=os.path.join(self.base_dir, temp_dir)):
                return "올려서 판정한 임시 파일입니다"
        return ""

    # 사전 시험 · 다시 적용 -------------------------------------------------

    def dry_run(self, table:ActionTable, scope:dict) -> dict:
        rows = latest_facts(db_path=self.db_path_fn(), scope=scope)
        report = run_dry_run(rows=rows, table=table, list_limit=int(self.settings()["LIST_LIMIT"]), encrypt_block_fn=self.encrypt_block_reason)
        dry_run_id = self.get_store().add_dry_run(actions_version=table.version, scope=scope, counts=report["counts"])
        return {"dry_run_id": dry_run_id, "actions_version": table.version, **report}

    # 사전 시험이 지금 규칙표로 전체 문서를 본 것인지. -out: 안 되는 까닭 ('' 이면 됨)
    def dry_run_problem(self, dry_run_id:str) -> str:
        dry_run = self.get_store().get_dry_run(dry_run_id)
        if dry_run is None:
            return "사전 시험을 찾을 수 없습니다."
        if self.table is None or self.table.error or dry_run["actions_version"] != self.table.version:
            return "사전 시험 뒤에 규칙표가 바뀌었습니다. 지금 규칙표로 다시 사전 시험을 해 주세요."
        if dry_run["scope"]:
            return "일부 문서만 본 사전 시험입니다. 전체 문서로 다시 사전 시험을 해 주세요."
        return ""

    def make_plan(self, dry_run_id:str) -> dict:
        store = self.get_store()
        items = build_plan_items(rows=latest_facts(db_path=self.db_path_fn()), table=self.table, applied=store.applied(),
                                 encrypt_block_fn=self.encrypt_block_reason)
        plan_id = store.add_plan(dry_run_id=dry_run_id, actions_version=self.table.version, items=items)
        return store.get_plan(plan_id)

    # 승인된 계획 시작. -out: False = 이미 시작했거나 끝난 계획
    def start_plan(self, plan:dict) -> bool:
        store = self.get_store()
        if not store.start_plan(plan["plan_id"]):
            return False
        waiting = [item for item in plan["items"] if item["kind"] != KIND_MANUAL]
        for item in waiting:
            self._put(PRIORITY_REAPPLY, item["doc_id"] or item["doc_key"], ("plan", plan["plan_id"], {**item, "actions_version": plan["actions_version"]}))
        if not waiting:
            store.finish_plan_item(plan_id=plan["plan_id"], seq=-1, status=STATUS_SKIPPED, error="")     # 보낼 것이 없으면 바로 끝
        return True

    # 계획을 만든 뒤 등급 · 규칙이 바뀌었을 수 있어, 보내기 직전에 다시 확인
    def _run_plan_item(self, plan_id:str, item:dict):
        table, status, error = self.table, STATUS_SKIPPED, "계획을 만든 뒤 등급이나 규칙표가 바뀌었습니다"
        try:
            if self.is_enabled() and not table.error and table.version == item["actions_version"]:
                facts = facts_of_request(db_path=self.db_path_fn(), request_id=item["request_id"])
                for action in applicable(table.resolve(facts)[0], facts, self.encrypt_block_reason) if facts else []:
                    if (action["target"], action["action"], canonical(action["params"])) == (item["target"], item["action"], item["params_json"]):
                        status, error = self._execute(facts=facts, action=action, table=table)
        except Exception:
            status, error = STATUS_FAILED, "내부 오류"
            raise
        finally:
            self.get_store().finish_plan_item(plan_id=plan_id, seq=item["seq"], status=status, error=error)
