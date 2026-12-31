#----------------------------------------------------------------------
# 관리자용 PC별 리포트 (MD-040 US5) — GET /agent/report (JSON · CSV)
# - 화면 : /ui/agents (src/web/agents.html · agent_report.js)
# - 권한 : 접속 키(SECURITY.API_KEY)만. PC 출입증으로는 볼 수 없음 (앱 전역 키 검사)
#----------------------------------------------------------------------
# 등급은 PC 가 마지막 스캔에서 알려 준 것 (PC 목록 화면과 같은 값). 파일 이름은 REPORT_FILE_NAMES 일 때만
#----------------------------------------------------------------------

import csv
import io
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Query, Request  # pip install fastapi
from fastapi.responses import Response

from src.server.addin_auth import SCOPE_PC_AGENT, STATUS_REVOKED
from src.server.pc_agent_api import PcAgentService
from src.server.report_n2sf import _csv_value

# 전역 변수들 선언
#----------------------------------------------------------------------
GRADES:tuple = ("C", "S", "O")
SHOWN_GRADES:tuple = ("C", "S")                       # 목록에 싣는 등급 (O 는 건수만)
LIST_LIMIT:int = 500                                  # 화면 · JSON 에서 PC 한 대에 보일 문서 수 (CSV 는 전부)
CSV_LIMIT:int = 1000000
STATE_TEXTS:dict = {"ok": "", "stale": "스캔 멈춤", "never": "아직 스캔 없음", "revoked": "막은 PC", "pending": "승인 대기"}
CSV_HEADER:tuple = ("PC", "확인 번호", "사용자", "마지막 스캔", "상태", "문서 번호", "확장자", "등급", "호수", "판정 시각", "파일 이름")


#------------------------------------------------------------------
# PC별 리포트
# -in : device:str = 확인 번호나 device_id ('' 이면 모두), grade:str = 'C' | 'S' | '' (목록만 거름, 건수는 그대로)
#------------------------------------------------------------------
def build_report(service:PcAgentService, device:str, grade:str, limit:int) -> list:
    store = service.get_store()
    counts:dict = {}
    for row in store.counts():
        # 판정이 끝나지 않았거나 못 한 것은 '판정 전 · 불가' 로
        name = row["grade"] if row["status"] == "done" and row["grade"] in GRADES else "unknown"
        by_grade = counts.setdefault(row["device_id"], {**dict.fromkeys(GRADES, 0), "unknown": 0})
        by_grade[name] += row["count"]
    stale_before = datetime.now(timezone.utc) - timedelta(days=int(service.settings()["STALE_DAYS"]))
    report:list = []
    for item in service.auth.get_store().list_devices():
        if item["scope"] != SCOPE_PC_AGENT or (device and device.upper() != item["check_number"] and device != item["device_id"]):
            continue
        scan = store.get_scan(item["device_id"])
        # 멈췄는지는 서버가 받은 시각으로 (PC 시계가 틀릴 수 있음)
        state = item["status"] if item["status"] in ("pending", STATUS_REVOKED) else "ok"
        if state == "ok" and scan is None:
            state = "never"
        elif state == "ok" and datetime.fromisoformat(scan["received_at"]) < stale_before:
            state = "stale"
        documents = store.list_items(device_id=item["device_id"], grades=[grade] if grade else list(SHOWN_GRADES), limit=limit + 1)
        report.append({"device_id": item["device_id"], "check_number": item["check_number"], "pc_name": item["pc_name"], "user_name": item["user_name"],
                       "state": state, "last_scan": scan["received_at"] if scan else None, "pc_scanned_at": scan["scanned_at"] if scan else None,
                       "counts": counts.get(item["device_id"], {**dict.fromkeys(GRADES, 0), "unknown": 0}),
                       "items": documents[:limit], "is_truncated": len(documents) > limit})
    return report


# 저장된 시각(UTC) → 서버 시각 '2026-12-31 09:37'
def local_text(text) -> str:
    return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M") if text else ""


def report_csv(report:list) -> str:
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for pc in report:
        head = [pc["pc_name"], pc["check_number"], pc["user_name"], local_text(pc["last_scan"]), STATE_TEXTS[pc["state"]]]
        # 문서가 없는 PC 도 한 줄은 남김 (빠진 PC 로 보이지 않게)
        for item in pc["items"] or [dict.fromkeys(("doc_key", "ext", "grade", "item_no", "classified_at", "file_name"))]:
            row = head + [(item["doc_key"] or "")[:8], item["ext"], item["grade"], item["item_no"], local_text(item["classified_at"]), item["file_name"]]
            writer.writerow([_csv_value(value) for value in row])
    return "\ufeff" + output.getvalue()                # 엑셀에서 한글이 깨지지 않게 BOM


def register_pc_agent_report_routes(fastapi_app:FastAPI, service:PcAgentService):

    @fastapi_app.get("/agent/report")
    def agent_report(request:Request, device:str = Query(default="", max_length=64), grade:str = "", format:str = "json"):
        if not service.is_enabled():
            raise HTTPException(status_code=404, detail="Not Found")
        if grade not in ("", *SHOWN_GRADES) or format not in ("json", "csv"):
            raise HTTPException(status_code=400, detail="grade 는 C · S, format 은 json · csv 만 됩니다.")
        report = build_report(service=service, device=device, grade=grade, limit=CSV_LIMIT if format == "csv" else LIST_LIMIT)
        if format == "csv":
            return Response(content=report_csv(report).encode("utf-8"), media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="pc_report.csv"', "Cache-Control": "no-store"})
        return {"devices": report, "stale_days": int(service.settings()["STALE_DAYS"]), "has_file_names": service.settings()["REPORT_FILE_NAMES"] is True}
