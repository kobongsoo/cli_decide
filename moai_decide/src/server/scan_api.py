#----------------------------------------------------------------------
# MD-031 공유폴더 스캔 API — POST /scans · GET /scans · GET /scans/{scan_id}
# - 설치 : pip install fastapi pydantic (서버와 같음)
# - 실행 : app.py 끝에서 register_scan_routes(fastapi_app=app, service=…) 로 붙인다 (API 키 검사는 앱 전역 그대로)
# - 출처 : specs/MD-031-repo-incremental-scan/plan.md (API 계약), 본체 : src/server/repo_scanner.py
#----------------------------------------------------------------------
# 호출 예시
# curl -s -X POST http://127.0.0.1:9100/scans -H 'Content-Type: application/json' -d '{"root": "설계팀"}'
# curl -s http://127.0.0.1:9100/scans/s_…
#----------------------------------------------------------------------

from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query  # pip install fastapi
from pydantic import BaseModel, Field  # pip install pydantic

from src.server.security import validate_scan_root
from src.server.repo_scanner import SCAN_STATUS_VALUES, RepoScanService

# 시작 실패 코드 → HTTP 상태
START_ERROR_HTTP_STATUS = {
    "ROOT_NOT_REGISTERED": 400, "PATH_NOT_ALLOWED": 400,
    "SCAN_RUNNING": 409, "OUT_OF_WINDOW": 409,
    "BAD_SETTINGS": 503,
}


class ScanStartRequest(BaseModel):
    """POST /scans 요청 본문"""
    root:str = Field(min_length=1, max_length=4096, description="REPO_SCAN.ROOTS 에 등록한 이름 또는 경로")
    force:bool = Field(default=False, description="true 면 시간 창(WINDOW) 밖에서도 실행")
    retry_failed:bool = Field(default=False, description="true 면 지난번에 판정이 실패한 파일도 다시 넣음")


class ScanErrorItem(BaseModel):
    path:str
    reason:str


class ScanRunResponse(BaseModel):
    """스캔 한 번의 상태와 건수"""
    scan_id:str
    root:str
    status:str = Field(description="running / paused / done / error / interrupted")
    message:str = Field(default="", description="오류로 끝난 이유")
    started_at:Optional[str] = None
    finished_at:Optional[str] = None
    seen:int = Field(description="본 파일 (건너뛴 파일 제외)")
    new:int = Field(description="새 파일 (지워졌다 다시 나타난 파일 포함)")
    changed:int = Field(description="수정시각 · 크기가 바뀐 파일")
    removed:int = Field(description="지난번에 있었는데 없어진 파일")
    queued:int = Field(description="판정 대기열에 새로 넣은 파일")
    reused:int = Field(description="이미 있는 판정을 다시 쓴 파일")
    skipped:int = Field(description="건너뛴 항목 (제외 폴더는 통째로 1건)")
    skipped_detail:dict = Field(default_factory=dict, description="건너뛴 이유별 건수")
    hashed:int = Field(description="내용을 읽은(해시한) 파일")
    error_count:int = 0
    errors:List[ScanErrorItem] = Field(default_factory=list, description="오류 앞 100건")
    waiting_queue:bool = Field(default=False, description="대기열이 차서 기다리는 중")
    policy_version:Optional[str] = None
    classify:Optional[dict] = Field(default=None, description="이 폴더 파일들의 지금 판정 상태 {waiting, done, error} (GET /scans/{id} 만)")


class ScanListResponse(BaseModel):
    total:int
    scans:List[ScanRunResponse]


#------------------------------------------------------------------
# 스캔 라우트를 앱에 붙인다.
# -in : fastapi_app:FastAPI = app.py 의 app, service:RepoScanService
#------------------------------------------------------------------
def register_scan_routes(fastapi_app:FastAPI, service:RepoScanService):
    assert fastapi_app is not None, f'fastapi_app is empty'
    assert service is not None, f'service is empty'

    # 꺼져 있으면 503
    def require_enabled():
        reason = service.unavailable_reason()
        if reason:
            raise HTTPException(status_code=503, detail=reason)

    #------------------------------------------------------------------
    # POST /scans — 스캔 시작 (바로 202, 뒤에서 돎)
    #------------------------------------------------------------------
    @fastapi_app.post("/scans", response_model=ScanRunResponse, status_code=202)
    def start_scan(request:ScanStartRequest):
        require_enabled()
        run, code, message, extra = service.start_scan(root_text=request.root, force=request.force, retry_failed=request.retry_failed)
        if code:
            detail = {"code": code, "message": message}
            detail.update(extra)
            raise HTTPException(status_code=START_ERROR_HTTP_STATUS[code], detail=detail)
        return ScanRunResponse(**run)

    #------------------------------------------------------------------
    # GET /scans — 최근 스캔 목록 (root = 이름 또는 경로, status = 상태)
    #------------------------------------------------------------------
    @fastapi_app.get("/scans", response_model=ScanListResponse)
    def list_scans(root:str="", status:str="", limit:int=Query(default=50, ge=1, le=500), offset:int=Query(default=0, ge=0)):
        require_enabled()
        if status and status not in SCAN_STATUS_VALUES:
            raise HTTPException(status_code=400, detail=f"status 는 {', '.join(SCAN_STATUS_VALUES)} 중 하나여야 합니다: {status}")
        root_id = ""
        if root:
            ok, root_info, code, message = validate_scan_root(root_text=root, settings=service.settings_fn() or {})
            if not ok:
                raise HTTPException(status_code=400, detail={"code": code, "message": message})
            root_id = root_info["root_id"]
        runs, total = service.list_scans(root_id=root_id, status=status, limit=limit, offset=offset)
        return ScanListResponse(total=total, scans=[ScanRunResponse(**run) for run in runs])

    #------------------------------------------------------------------
    # GET /scans/{scan_id} — 스캔 하나의 진행 · 결과
    #------------------------------------------------------------------
    @fastapi_app.get("/scans/{scan_id}", response_model=ScanRunResponse)
    def get_scan(scan_id:str):
        require_enabled()
        run = service.get_scan(scan_id=scan_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"스캔을 찾을 수 없습니다: {scan_id}")
        return ScanRunResponse(**run)
