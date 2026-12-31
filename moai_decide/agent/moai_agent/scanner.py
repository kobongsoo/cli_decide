#----------------------------------------------------------------------
# 한 번 스캔 (MD-040)
#----------------------------------------------------------------------
# 순서 :
#   1) 지정 폴더를 훑어 새로 생기거나 바뀐 파일만 해시를 잼 (수정시각 · 크기가 같으면 열지 않음)
#   2) 등록 확인 (처음이면 등록 코드로 등록). 서버에 못 닿으면 여기까지만 하고 다음 스캔에 이어감
#   3) 등급을 모르는 해시를 서버에 물어봄 (언제나)
#   4) 서버도 모르는 본문만 올림 (정한 시간 · 크기 · 개수 안에서, 같은 본문은 한 번)
#   5) 결과를 잠시 기다림
#   6) 목록 요약을 서버에 알림
#----------------------------------------------------------------------

import contextlib
import hashlib
import json
import os
import time
from datetime import datetime
from typing import Callable
from uuid import uuid4

from .client import AgentClient, ServerDown, ServerRefused, delete_token
from .config import is_upload_time
from .snapshot import (STATUS_DONE, STATUS_ERROR, STATUS_PENDING, STATUS_SKIPPED, STATUS_UPLOADED, LocalStore, hash_file, new_row, walk_folder)

# 전역 변수들 선언
#----------------------------------------------------------------------
MAX_ATTEMPTS:int = 3                              # 판정에 실패한 본문을 다시 올려 보는 횟수 (하루에 한 번씩)
POLL_SEC:float = 5
SAVE_EVERY:int = 200                              # 해시를 재는 도중 꺼져도 다시 재지 않게 나눠 저장
NOTE_LOCKED:str = "다른 프로그램이 쓰는 중 — 다음 스캔에 다시 봄"
NOTE_CLOUD:str = "클라우드에만 있음 — 내려받지 않음"
NOTE_LARGE:str = "너무 큼"
NOTE_TYPE:str = "서버가 받지 않는 형식"
NOTE_ENCRYPTED:str = "판정 불가 (암호가 걸린 파일)"
MESSAGES:dict = {"DEVICE_PENDING": "관리자의 승인을 기다리고 있습니다.", "DEVICE_REVOKED": "이 PC 는 사용이 막혔습니다. 관리자에게 문의하세요.",
                 "ENROLL_DENIED": "등록하지 못했습니다. 관리자에게 문의하세요."}


# 스캔이 이미 돌고 있음
class AlreadyRunning(Exception):
    pass


# 한 사용자에게 스캔은 하나만 (프로그램이 꺼지면 운영체제가 풀어 줌)
@contextlib.contextmanager
def scan_lock(data_dir:str):
    with open(os.path.join(data_dir, "scan.lock"), "a+b") as lock_file:
        try:
            if os.name == "nt":
                import msvcrt
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise AlreadyRunning()
        yield


#######################################################################################################
# Scanner
#######################################################################################################
class Scanner:

    # -option : now_fn = 시각 (시험에서 바꿈), sleep_fn = 기다리기
    def __init__(self, settings:dict, store:LocalStore, client:AgentClient, now_fn:Callable = datetime.now, sleep_fn:Callable = time.sleep):
        self.settings = settings
        self.store = store
        self.client = client
        self.now_fn = now_fn
        self.sleep_fn = sleep_fn
        self.rows:dict = store.load()
        self.limits:dict = {}
        self.counts:dict = {"files": 0, "hashed": 0, "asked": 0, "uploaded": 0, "inventory": 0}

    #------------------------------------------------------------------
    # -out: counts:dict = 이번에 한 일, message = 사람에게 보일 말 ('' 이면 정상)
    #------------------------------------------------------------------
    def run(self) -> dict:
        self.look_at_folders()
        message = ""
        try:
            message = self.sign_in()
            if not message:
                self.ask_grades(self.rows_to_ask())
                self.check_jobs()
                message = self.upload_unknown()
                self.wait_for_results()
                self.report()
        except ServerDown as e:
            message = f"{e} 다음 스캔에 다시 시도합니다."
        except ServerRefused as e:
            message = MESSAGES.get(e.code) or f"서버가 거절했습니다: {e}"
        finally:
            self.store.save(list(self.rows.values()))
            self.client.close()
        self.store.set_state("message", message)
        self.store.set_state("scanned_at", self.now_fn().astimezone().isoformat(timespec="seconds"))
        return {**self.counts, "message": message}

    # 1) 폴더 ---------------------------------------------------------------

    def look_at_folders(self):
        seen, unreadable, unsaved = set(), [], []
        for folder in self.settings["folders"]:
            for item in walk_folder(root=folder, extensions=self.settings["extensions"], exclude=self.settings["exclude"]):
                if item["kind"] == "unreadable":
                    unreadable.append(item["path"])
                    continue
                seen.add(item["path"])
                row = self.look_at_file(item)
                if row is not None:
                    unsaved.append(row)
                if len(unsaved) >= SAVE_EVERY:
                    self.store.save(unsaved)
                    unsaved = []
        self.store.save(unsaved)
        self.counts["files"] = len(seen)
        # 없어진 파일은 목록에서 뺌. 이번에 열지 못한 폴더 아래는 그대로 둠
        gone = [path for path in self.rows if path not in seen
                and not any(path == base or path.startswith(os.path.join(base, "")) for base in unreadable)]
        for path in gone:
            del self.rows[path]
        self.store.delete(gone)

    # 파일 하나. -out: 바뀐 줄 | None = 그대로
    def look_at_file(self, item:dict):
        row = self.rows.get(item["path"])
        is_same = row is not None and (row["mtime"], row["size"]) == (item["mtime"], item["size"])
        if is_same and (row["sha256"] or (item["is_cloud"] and row["note"] == NOTE_CLOUD)):
            return None                                       # 클라우드로 올려 보낸(자리만 남은) 파일도 받은 등급을 그대로 씀
        row = {**new_row(item["path"]), "doc_key": row["doc_key"] if row else uuid4().hex, "size": item["size"], "mtime": item["mtime"]}
        self.rows[item["path"]] = row
        if item["is_cloud"]:
            row.update(status=STATUS_SKIPPED, note=NOTE_CLOUD)
            return row
        if item["size"] > self.settings["max_file_mb"] * 1024 * 1024:
            row.update(status=STATUS_SKIPPED, note=NOTE_LARGE)          # 올리지 못할 만큼 크면 해시도 재지 않음
            row["sha256"] = "-"                                          # 바뀌지 않는 한 다시 보지 않음
            return row
        row["sha256"] = hash_file(path=item["path"], mtime=item["mtime"], size=item["size"])
        self.counts["hashed"] += 1
        if not row["sha256"]:
            row.update(status=STATUS_SKIPPED, note=NOTE_LOCKED)
        return row

    # 2) 등록 ---------------------------------------------------------------

    # -out: 사람에게 보일 말 ('' 이면 쓸 수 있음)
    def sign_in(self) -> str:
        if not self.client.token:
            if not self.settings["enroll_code"]:
                return "등록 코드가 없습니다. 관리자에게 문의하세요."
            self.client.enroll(self.settings["enroll_code"])
        try:
            session = self.client.session()
        except ServerRefused as e:
            if e.status != 401 or not self.settings["enroll_code"]:
                raise
            # 출입증 기한이 지났거나 서버가 새로 깔림 → 한 번만 다시 등록
            delete_token(self.client.data_dir)
            self.client.enroll(self.settings["enroll_code"])
            session = self.client.session()
        if session["status"] != "active":
            return MESSAGES["DEVICE_PENDING"] if session["status"] == "pending" else MESSAGES["DEVICE_REVOKED"]
        self.limits = session["limits"]
        return ""

    # 3) 등급 묻기 -------------------------------------------------------------

    def rows_to_ask(self) -> list:
        old = time.time() - self.settings["recheck_hours"] * 3600
        rows:list = []
        for row in self.rows.values():
            is_waiting = row["status"] in (STATUS_PENDING, STATUS_UPLOADED)
            is_old = row["status"] in (STATUS_DONE, STATUS_ERROR) and row["checked_at"] <= old
            if is_waiting or is_old:
                rows.append(row)
        return rows

    def ask_grades(self, rows:list):
        by_hash:dict = {}
        for row in rows:
            by_hash.setdefault(row["sha256"], []).append(row)
        hashes = list(by_hash)
        step = self.limits["max_batch"]
        for start in range(0, len(hashes), step):
            part = hashes[start:start + step]
            self.counts["asked"] += len(part)
            for answer in self.client.grades(part):
                for row in by_hash[answer["sha256"]]:
                    self.take_answer(row=row, answer=answer)

    # 서버의 답을 한 줄에 적음
    def take_answer(self, row:dict, answer:dict):
        now = time.time()
        if answer["status"] == STATUS_DONE:
            row.update(status=STATUS_DONE, grade=answer["grade"], item_no=answer["item_no"], note="", is_current_policy=int(answer["is_current_policy"]),
                       is_review_pending=int(answer["is_review_pending"]), classified_at=answer["classified_at"], checked_at=now, job_id=None, attempts=0)
        elif answer["status"] == STATUS_ERROR:
            row.update(status=STATUS_ERROR, note=answer["message"], checked_at=now, job_id=None, attempts=row["attempts"] + 1)
        elif row["status"] == STATUS_DONE:                 # 서버 기록이 지워짐 → 처음부터
            row.update(status=STATUS_PENDING, grade=None, item_no=None, classified_at=None, attempts=0)
        elif row["status"] == STATUS_ERROR:                # 하루가 지난 실패 → 암호 파일이 아니면 몇 번까지 다시
            row["checked_at"] = now
            if row["attempts"] < MAX_ATTEMPTS and row["note"] != NOTE_ENCRYPTED:
                row["status"] = STATUS_PENDING

    # 올려 둔 것 가운데 아직 등급이 없는 것 (실패했는지 봄). 같은 작업은 한 번만 물음
    def check_jobs(self):
        by_job:dict = {}
        for row in self.rows.values():
            if row["status"] == STATUS_UPLOADED:
                by_job.setdefault(row["job_id"], []).append(row)
        for job_id, rows in by_job.items():
            try:
                answer = self.client.job(job_id)
            except ServerRefused as e:
                if e.status != 404:
                    raise
                for row in rows:                           # 서버가 모르는 작업 → 다시 올림
                    row.update(status=STATUS_PENDING, job_id=None)
                continue
            if answer["status"] in (STATUS_DONE, STATUS_ERROR):
                for row in rows:
                    self.take_answer(row=row, answer=answer)

    # 4) 올리기 --------------------------------------------------------------

    # -out: 사람에게 보일 말
    def upload_unknown(self) -> str:
        if not is_upload_time(window=self.settings["upload_window"], now=self.now_fn()):
            return ""
        by_hash:dict = {}
        for row in self.rows.values():
            if row["status"] == STATUS_PENDING:
                by_hash.setdefault(row["sha256"], []).append(row)
        max_bytes = self.limits["max_file_mb"] * 1024 * 1024
        for sha256, rows in by_hash.items():
            if self.counts["uploaded"] >= self.settings["max_uploads_per_run"]:
                break
            row = rows[0]
            if row["size"] > max_bytes:
                self.skip(rows=rows, note=NOTE_LARGE)
                continue
            if os.path.splitext(row["path"])[1].lower() not in self.limits["extensions"]:
                self.skip(rows=rows, note=NOTE_TYPE)
                continue
            try:
                answer = self.client.upload(path=row["path"], size=row["size"], sha256=sha256, doc_key=row["doc_key"])
            except ServerRefused as e:
                if e.status == 429:
                    return "서버가 바빠 남은 파일은 다음 스캔에 올립니다."
                if e.status in (413, 415):
                    self.skip(rows=rows, note=NOTE_LARGE if e.status == 413 else NOTE_TYPE)
                elif e.status != 400:                      # 400 = 그 사이에 파일이 바뀜 → 다음 스캔에 다시 봄
                    raise
                continue
            self.counts["uploaded"] += 1
            for same_row in rows:
                if answer["status"] == STATUS_DONE:        # 물어본 뒤 다른 PC 의 판정이 끝남
                    self.take_answer(row=same_row, answer=answer)
                else:
                    same_row.update(status=STATUS_UPLOADED, job_id=answer["job_id"])
            self.store.save(rows)
        return ""

    def skip(self, rows:list, note:str):
        for row in rows:
            row.update(status=STATUS_SKIPPED, note=note)

    # 5) 기다리기 --------------------------------------------------------------

    def wait_for_results(self):
        until = time.monotonic() + self.settings["wait_result_sec"]
        while time.monotonic() < until:
            waiting = [row for row in self.rows.values() if row["status"] == STATUS_UPLOADED]
            if not waiting:
                return
            self.client.close()                            # 쉬는 동안 서버가 연결을 끊으므로 새로 엶
            self.sleep_fn(POLL_SEC)
            self.ask_grades(waiting)
            self.check_jobs()

    # 6) 알리기 ----------------------------------------------------------------

    def report(self):
        items:list = []
        for row in sorted(self.rows.values(), key=lambda row: row["doc_key"]):
            item = {"doc_key": row["doc_key"], "ext": os.path.splitext(row["path"])[1].lower(), "sha256": row["sha256"].strip("-"), "grade": row["grade"],
                    "item_no": row["item_no"], "status": row["status"], "classified_at": row["classified_at"]}
            if self.limits["report_file_names"]:
                item["file_name"] = os.path.basename(row["path"])
            items.append(item)
        digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode("utf-8")).hexdigest()
        scan = {"scan_id": uuid4().hex, "scanned_at": self.now_fn().astimezone().isoformat(timespec="seconds"), "digest": digest}
        self.counts["inventory"] = self.client.send_inventory(scan=scan, items=items)
