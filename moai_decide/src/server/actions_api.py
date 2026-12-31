#----------------------------------------------------------------------
# 등급별 보호 조치 API (MD-050) — /actions/*
# - 실행 : app.py 끝에서 register_action_routes(fastapi_app=app, service=…) (API 키 검사는 앱 전역 그대로)
# - 설정 : GRADE_ACTIONS.ENABLED 가 false 면 모두 404
#----------------------------------------------------------------------
# 켜는 순서 :
#   POST /actions/dry-run {}                      → 몇 건에 무엇이 걸릴지 확인
#   POST /actions/activate {"dry_run_id": "…"}    → 이제부터 판정하는 문서에 조치 시작
#   POST /actions/reapply/plan {"dry_run_id": …}  → 이미 판정한 문서 가운데 걸어야 할 것
#   POST /actions/reapply {"plan_id": "…"}        → 보내기 (진행은 GET /actions/runs/{plan_id})
#----------------------------------------------------------------------

import re
from typing import Callable, Optional

from fastapi import FastAPI, Header, HTTPException, Query  # pip install fastapi
from pydantic import BaseModel, Field  # pip install pydantic

from src.server.actions.dispatcher import ActionService
from src.server.actions.dry_run import KIND_MANUAL, report_markdown
from src.server.actions.local_encrypt import DEMO_NOTE
from src.server.actions.rules import TYPE_LOCAL_ENCRYPT
from src.server.actions.store import LOG_STATUSES

# 사전 시험할 수 있는 파일은 config 폴더의 grade_actions*.yaml 뿐 (다른 파일을 읽지 못하게)
ACTIONS_FILE_PATTERN = re.compile(r"grade_actions[A-Za-z0-9_\-]{0,60}\.yaml")


class DryRunRequest(BaseModel):
    actions_file:str = Field(default="", max_length=100, description="config 폴더의 grade_actions*.yaml (비우면 지금 규칙표)")
    system_id:str = Field(default="", max_length=200, description="이 정보시스템 문서만")
    repository:str = Field(default="", max_length=200, description="이 저장소 문서만")


class DryRunIdRequest(BaseModel):
    dry_run_id:str = Field(min_length=1, max_length=64)
    actor:str = Field(default="", max_length=64, description="누가 (또는 X-Reviewer 헤더)")


class PlanRequest(BaseModel):
    dry_run_id:str = Field(min_length=1, max_length=64)


class ReapplyRequest(BaseModel):
    plan_id:str = Field(min_length=1, max_length=64)


class ReleasedRequest(BaseModel):
    doc_id:str = Field(min_length=1, max_length=300, description="보호를 푼 문서 (doc_id 가 없는 문서는 기록의 doc_key)")
    actor:str = Field(default="", max_length=64, description="누가 (또는 X-Reviewer 헤더)")


#------------------------------------------------------------------
# 라우트를 앱에 붙인다.
# -in : service:ActionService, actor_fn(body_value, header_value, field_name) = 사람 이름 정하기 (없으면 400)
#------------------------------------------------------------------
def register_action_routes(fastapi_app:FastAPI, service:ActionService, actor_fn:Callable):

    def require_enabled():
        if not service.is_enabled() or service.table is None:
            raise HTTPException(status_code=404, detail="Not Found")

    def require_table():
        require_enabled()
        if service.table.error:
            raise HTTPException(status_code=409, detail=f"규칙표가 틀립니다: {service.table.error}")

    # 사전 시험 확인. 규칙표가 바뀌었거나 일부만 본 시험이면 409
    def require_dry_run(dry_run_id:str):
        require_table()
        problem = service.dry_run_problem(dry_run_id)
        if problem:
            raise HTTPException(status_code=409, detail=problem)

    def view_plan(plan:dict) -> dict:
        limit = int(service.settings()["LIST_LIMIT"])
        counts:dict = {}
        by_status:dict = {}
        for item in plan["items"]:
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
            if item["kind"] != KIND_MANUAL:
                by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        keys = ("doc_key", "doc_id", "request_id", "kind", "target", "action", "params", "grade", "status", "error")
        # 실패 · 사람 확인이 필요한 것을 앞에
        ordered = sorted(plan["items"], key=lambda item: (item["status"] != "failed", item["kind"] != KIND_MANUAL, item["seq"]))
        return {**{key: plan[key] for key in ("plan_id", "status", "actions_version", "created_at", "started_at", "finished_at")},
                "total": len(plan["items"]), "counts": counts, "progress": by_status,
                "items": [{key: item[key] for key in keys} for item in ordered[:limit]], "is_truncated": len(ordered) > limit}

    @fastapi_app.get("/actions/rules")
    def get_action_rules():
        require_enabled()
        view = {**service.table.view(), "is_sending": service.is_live()}
        if any(target["type"] == TYPE_LOCAL_ENCRYPT for target in service.table.targets.values()):
            view["note"] = f"local_encrypt: {DEMO_NOTE}"
        return view

    @fastapi_app.get("/actions/log")
    def get_action_log(doc_id:str = "", status:str = "", limit:int = Query(default=100, ge=1, le=500)):
        require_enabled()
        if status and status not in LOG_STATUSES:
            raise HTTPException(status_code=400, detail=f"status 는 {' · '.join(LOG_STATUSES)} 중 하나여야 합니다.")
        items = service.get_store().list_log(doc_id=doc_id, status=status, limit=limit)
        return {"count": len(items), "items": items}

    @fastapi_app.post("/actions/dry-run")
    def post_dry_run(request:DryRunRequest):
        require_enabled()
        table = service.table
        if request.actions_file:
            if not ACTIONS_FILE_PATTERN.fullmatch(request.actions_file):
                raise HTTPException(status_code=400, detail="actions_file 은 config 폴더의 grade_actions*.yaml 이름만 됩니다.")
            table = service.load(file_name="config/" + request.actions_file)
        if table.error:
            raise HTTPException(status_code=409, detail=f"규칙표가 틀립니다: {table.error}")
        scope = {name: value for name, value in (("system_id", request.system_id), ("repository", request.repository)) if value}
        report = service.dry_run(table=table, scope=scope)
        return {**report, "rejected": table.rejected, "report_md": report_markdown(report=report, table=table)}

    @fastapi_app.post("/actions/activate")
    def post_activate(request:DryRunIdRequest, x_reviewer:Optional[str] = Header(default=None)):
        require_dry_run(request.dry_run_id)
        actor = actor_fn(body_value=request.actor, header_value=x_reviewer, field_name="actor")
        service.get_store().activate(actions_version=service.table.version, dry_run_id=request.dry_run_id, actor=actor)
        service.print_status()
        return {"is_sending": service.is_live(), "actions_version": service.table.version, "actor": actor}

    @fastapi_app.post("/actions/reapply/plan")
    def post_reapply_plan(request:PlanRequest):
        require_dry_run(request.dry_run_id)
        return view_plan(service.make_plan(dry_run_id=request.dry_run_id))

    @fastapi_app.post("/actions/reapply", status_code=202)
    def post_reapply(request:ReapplyRequest):
        require_table()
        plan = service.get_store().get_plan(request.plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="계획을 찾을 수 없습니다.")
        if plan["actions_version"] != service.table.version:
            raise HTTPException(status_code=409, detail="계획을 만든 뒤 규칙표가 바뀌었습니다. 사전 시험부터 다시 해 주세요.")
        if not service.start_plan(plan):
            raise HTTPException(status_code=409, detail="이미 시작했거나 끝난 계획입니다. 새 계획을 만드세요.")
        return view_plan(service.get_store().get_plan(request.plan_id))

    @fastapi_app.get("/actions/runs/{plan_id}")
    def get_action_run(plan_id:str):
        require_enabled()
        plan = service.get_store().get_plan(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="계획을 찾을 수 없습니다.")
        return view_plan(plan)

    # 사람이 보호를 푼 뒤 알려 줌 → 등급이 다시 올라가면 조치가 새로 나감
    @fastapi_app.post("/actions/released")
    def post_released(request:ReleasedRequest, x_reviewer:Optional[str] = Header(default=None)):
        require_enabled()
        actor = actor_fn(body_value=request.actor, header_value=x_reviewer, field_name="actor")
        ended = service.get_store().release(doc_key=request.doc_id, actor=actor)
        if ended == 0:
            raise HTTPException(status_code=404, detail="이 문서에 걸려 있는 조치가 없습니다.")
        return {"doc_id": request.doc_id, "ended": ended}
