#----------------------------------------------------------------------
# Word 작성 시점 등급 권고 애드인의 서버 쪽 (MD-046) — /addin/*
# - 실행 : app.py 가 AddinService 를 만들고 register_addin_routes 로 경로를 붙임
# - 설정 : config/settings.yaml 의 ADDIN (기본 꺼짐). 작업창 파일은 addin/word/
# - 출처 : cli_decide/specs/MD-046-office-grade-addin
#----------------------------------------------------------------------
# 흐름 :
#   1) GET  /addin/word/*      : 작업창 화면 · manifest 를 같은 주소에서 내보냄 (그래서 CORS 가 필요 없음)
#   2) POST /addin/classify    : /classify/text 와 같은 함수로 판정 → 근거 가림(MD-038 채널 addin) → 권고 번호
#   3) POST /addin/confirm     : 서버가 기억한 권고로만 라벨(MD-002)을 서명 → 문서에 쓸 속성 목록 + 확정 기록
# 지키는 것 :
#   => 본문은 어디에도 남기지 않는다. 문서 이름은 해시로만 남긴다
#   => 작업창이 보낸 확률 · 정책 값은 믿지 않는다 (작업창 코드는 사용자가 고칠 수 있어 위조 라벨에 서명하게 됨)
#----------------------------------------------------------------------

import hashlib
import hmac
import html
import json
import os
import threading
import time
import urllib.parse
from collections import OrderedDict
from datetime import datetime
from typing import Callable, Optional
from uuid import uuid4
from xml.sax.saxutils import escape as escape_xml

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from src.label.bundle import GRADE_CODE_TO_LABEL, build_label_bundle, load_label_keys
from src.label.reader import read_moai_properties
from src.label.writer import build_copy_properties, drop_bundle_only_properties, split_long_properties
from src.policy.policy_loader import GRADE_ITEM_RANGE, active_profile
from src.server.addin_auth import (DEFAULT_AUTH_SETTINGS, ENROLL_PATH, METHOD_DEVICE, METHOD_KEY, SESSION_PATH, STATUS_ACTIVE, STATUS_PENDING,
                                   STATUS_REVOKED, AddinAuth, check_number, hide_enroll_codes_in_access_log)   # [bong][2026-12-30] MD-048
from src.server.addin_store import CHANGES, AddinConfirmStore
from src.server.agent_guard import parse_period_time
from src.server.evidence_redact import HASH_CHARS, hash_secret, merge_redact_settings, redact_result
from src.server.schemas import (AddinClassifyRequest, AddinConfirmRequest, AddinEnrollRequest, AddinRevokeRequest, AddinVerifyRequest,
                                AddinWrittenRequest, TextClassifyRequest, TextContext)
from src.server.security import validate_addin_auth_settings, validate_addin_confirm, validate_addin_settings
from src.server.web_ui import GRADE_LABELS, check_access

# 전역 변수들 선언
#----------------------------------------------------------------------
SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # moai_decide
ADDIN_DIR = os.path.join(SERVER_ROOT, "addin", "word")
ADDIN_VERSION:str = "1.0.0.0"                # manifest 의 Version (작업창 구성이 바뀌면 올림)
HTML_PATH:str = "/addin/word/taskpane.html"
MANIFEST_PATH:str = "/addin/word/manifest.xml"
CONFIG_PATH:str = "/addin/word/config"
STATIC_FILES:dict = {
    "/addin/word/taskpane.js": ("taskpane.js", "text/javascript"), "/addin/word/grade_view.js": ("grade_view.js", "text/javascript"),
    "/addin/word/word_properties.js": ("word_properties.js", "text/javascript"),   # [bong][2026-12-30] MD-046
    "/addin/word/taskpane.css": ("taskpane.css", "text/css"), "/addin/word/icon-16.png": ("icon-16.png", "image/png"),
    "/addin/word/icon-32.png": ("icon-32.png", "image/png"), "/addin/word/icon-80.png": ("icon-80.png", "image/png")}
NATIVE_HTML_PATH:str = "/addin/word/native.html"        # [bong][2026-12-30] MD-049 망분리용 설치 프로그램이 여는 화면 (office.js 대신 연결 파일)
NATIVE_JS_PATH:str = "/addin/word/office_bridge.js"
ADDIN_OPEN_PATHS:list = [HTML_PATH, MANIFEST_PATH, CONFIG_PATH, NATIVE_HTML_PATH, NATIVE_JS_PATH] + list(STATIC_FILES)   # API 키 없이 열리는 주소 (화면 틀뿐, 자료 없음)
ADDIN_HEADER:str = "X-Moai-Addin"            # 다른 웹사이트가 작성자의 브라우저로 보낸 요청에는 붙을 수 없음
GRADE_RANK:dict = {"C": 3, "S": 2, "O": 1}
HOST_WORD:str = "word"
DEFAULT_SETTINGS:dict = {
    "ENABLED": False, "PUBLIC_BASE_URL": "", "ADDIN_ID": "", "OFFICE_JS_URL": "https://appsforoffice.microsoft.com/lib/1/hosted/office.js",
    "MAX_SEND_CHARS": 20000, "RECOMMENDATION_TTL_SEC": 1800, "MAX_RECOMMENDATIONS": 5000, "REQUIRE_SIGNATURE": True,
    "DOWNGRADE_REASON_REQUIRED": True, "RECHECK_CHANGE_RATIO": 0.3, "KEEP_DAYS": 365, "LIST_LIMIT": 1000, "NATIVE_ENABLED": False, "AUTH": DEFAULT_AUTH_SETTINGS,
}


#------------------------------------------------------------------
# [bong][2026-12-30] MD-048 : 기본값을 채운 ADDIN 설정과 틀린 까닭
# -out: (settings, message) = message 가 '' 이면 정상
#------------------------------------------------------------------
def merge_addin_settings(all_settings:dict) -> tuple:
    settings = {**DEFAULT_SETTINGS, **(all_settings.get("ADDIN") or {})}
    settings["AUTH"] = {**DEFAULT_AUTH_SETTINGS, **(settings["AUTH"] or {})}
    message = validate_addin_settings(settings, all_settings) or validate_addin_auth_settings(settings["AUTH"], all_settings)
    return settings, message


#------------------------------------------------------------------
# [bong][2026-12-30] MD-048 : manifest 글
# -option: enroll_code = 관리자 도구가 배포 파일을 만들 때만. 누구나 받는 /addin/word/manifest.xml 에는 넣지 않음
#------------------------------------------------------------------
def build_manifest(settings:dict, enroll_code:str="") -> str:
    with open(os.path.join(ADDIN_DIR, "manifest.template.xml"), encoding="utf-8") as template_file:
        text = template_file.read()
    if enroll_code:
        text = text.replace("/addin/word/taskpane.html", f"/addin/word/taskpane.html?enroll={enroll_code}")
    for name, value in (("BASE_URL", settings["PUBLIC_BASE_URL"].rstrip("/")), ("ADDIN_ID", settings["ADDIN_ID"]), ("VERSION", ADDIN_VERSION)):
        text = text.replace("{{" + name + "}}", escape_xml(value, {'"': "&quot;"}))
    return text


# 오류 응답 {"code", "message"}
def addin_error(status_code:int, code:str, message:str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


#######################################################################################################
# AddinService 클래스
#######################################################################################################
class AddinService:

    #------------------------------------------------------------------
    # 클래스 초기화 (app 의 전역은 시험에서 바뀌므로 함수로 받음)
    # -in : settings_fn = 지금 설정, classify_text_fn(TextClassifyRequest) = POST /classify/text 와 같은 함수 (JSONResponse)
    # -in : db_path_fn = 결과 DB 경로, policy_fn = 지금 정책, engine_version_fn = 판정 엔진 이름
    # -in : lexicon_fn = 근거 가림에 쓰는 사전 낱말
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, classify_text_fn:Callable, db_path_fn:Callable, policy_fn:Callable, engine_version_fn:Callable, lexicon_fn:Callable):
        self.settings_fn = settings_fn
        self.classify_text_fn = classify_text_fn
        self.db_path_fn = db_path_fn
        self.policy_fn = policy_fn
        self.engine_version_fn = engine_version_fn
        self.lexicon_fn = lexicon_fn
        self.lock = threading.Lock()
        self.recommendations:OrderedDict = OrderedDict()   # {권고 번호: 권고} 오래된 것이 앞. 본문 없음
        self.store:Optional[AddinConfirmStore] = None
        self.auth = AddinAuth(settings_fn=self.settings, db_path_fn=db_path_fn)   # [bong][2026-12-30] MD-048

    # 설정. 틀린 값이 있으면 애드인만 끔 (서버는 그대로 뜸)
    def settings(self) -> dict:
        settings, message = merge_addin_settings(self.settings_fn())
        if message:
            settings["ENABLED"] = False
        return settings

    def api_key(self) -> str:
        return str((self.settings_fn().get("SECURITY") or {}).get("API_KEY") or "")

    # 시작 로그 한 줄
    def start(self):
        given, message = merge_addin_settings(self.settings_fn())
        if not given["ENABLED"]:
            return
        if message:
            print(f"[warn]Word 애드인을 켜지 못했습니다 (나머지 기능은 그대로): {message}")
            return
        print(f"*Word 애드인: {given['PUBLIC_BASE_URL']}{MANIFEST_PATH}")
        if given["AUTH"]["METHODS"]:
            print(f"*Word 애드인: 접속 키 없이 쓰기 {given['AUTH']['METHODS']} · 등록 승인 {given['AUTH']['APPROVAL']}")
        if given["REQUIRE_SIGNATURE"] and not self.signing_key()[1]:
            print("[warn]Word 애드인: LABEL.KEYS 에 서명 키가 없어 등급 확정을 받지 않습니다 (권고는 됨)")

    # 서명 키  -out: (key_id, secret) = 없으면 secret 이 ''
    def signing_key(self) -> tuple:
        label_settings = self.settings_fn().get("LABEL") or {}
        key_id = str(label_settings.get("ACTIVE_KEY_ID") or "")
        return key_id, load_label_keys(label_settings).get(key_id, "")

    def get_store(self) -> AddinConfirmStore:
        db_path = self.db_path_fn()
        with self.lock:
            if self.store is None or self.store.db_path != db_path:
                self.store = AddinConfirmStore(db_path=db_path, keep_days=int(self.settings()["KEEP_DAYS"]))
            return self.store

    #------------------------------------------------------------------
    # 화면 틀
    #------------------------------------------------------------------
    # 작업창 보안 헤더 : office.js 를 받는 곳만 더 엶. frame-ancestors 는 넣지 않음 (Office 가 작업창을 틀 안에 띄움)
    def security_headers(self) -> dict:
        parts = urllib.parse.urlsplit(self.settings()["OFFICE_JS_URL"])
        office_origin = f"{parts.scheme}://{parts.netloc}"
        policy = (f"default-src 'none'; script-src 'self' {office_origin}; style-src 'self'; connect-src 'self' {office_origin}; "
                  f"img-src 'self' data:; base-uri 'none'; form-action 'none'")
        return {"Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache"}

    def _template(self, file_name:str) -> str:
        with open(os.path.join(ADDIN_DIR, file_name), encoding="utf-8") as template_file:
            return template_file.read()

    def page_html(self) -> str:
        return self._template("taskpane.html").replace("{{OFFICE_JS_URL}}", html.escape(self.settings()["OFFICE_JS_URL"], quote=True))

    def manifest_xml(self) -> str:
        return build_manifest(settings=self.settings())

    # [bong][2026-12-30] MD-049 : 같은 화면에 연결 파일만 바꿔 넣음. 바깥 주소는 하나도 없음
    def native_page_html(self) -> str:
        return self._template("taskpane.html").replace("{{OFFICE_JS_URL}}", "office_bridge.js")

    def native_security_headers(self) -> dict:
        policy = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
                  "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        return {**self.security_headers(), "Content-Security-Policy": policy}

    # 화면이 처음 읽는 값
    def config(self) -> dict:
        settings = self.settings()
        profile = active_profile(self.policy_fn())
        can_confirm = bool(self.signing_key()[1]) or not settings["REQUIRE_SIGNATURE"]
        auth_methods = {"auth_methods": settings["AUTH"]["METHODS"]} if settings["AUTH"]["METHODS"] else {}   # [bong][2026-12-30] MD-048
        return {**auth_methods, "needs_key": bool(self.api_key()), "max_send_chars": settings["MAX_SEND_CHARS"], "recheck_change_ratio": settings["RECHECK_CHANGE_RATIO"],
                "downgrade_reason_required": settings["DOWNGRADE_REASON_REQUIRED"], "can_confirm": can_confirm,
                "labels": dict(profile.display_labels) if profile else GRADE_LABELS}

    #------------------------------------------------------------------
    # 권고 기억 (메모리에만, TTL · 최대 개수)
    #------------------------------------------------------------------
    def remember(self, recommendation:dict) -> str:
        settings = self.settings()
        recommendation_id = "rec-" + uuid4().hex
        now = time.time()
        with self.lock:
            self.recommendations[recommendation_id] = {**recommendation, "created_at": now}
            while self.recommendations:
                oldest = next(iter(self.recommendations.values()))
                is_expired = now - oldest["created_at"] > settings["RECOMMENDATION_TTL_SEC"]
                if not is_expired and len(self.recommendations) <= settings["MAX_RECOMMENDATIONS"]:
                    break
                self.recommendations.popitem(last=False)
        return recommendation_id

    def recall(self, recommendation_id:str) -> dict:
        with self.lock:
            recommendation = self.recommendations.get(recommendation_id)
        if recommendation is None or time.time() - recommendation["created_at"] > self.settings()["RECOMMENDATION_TTL_SEC"]:
            raise addin_error(410, "RECOMMENDATION_EXPIRED", "권고가 오래됐습니다. 다시 확인한 뒤 확정해 주세요.")
        return recommendation

    # 문서 이름 → 해시 앞 12자 (이름 자체는 남기지 않음)
    def doc_name_hash(self, doc_name:str) -> Optional[str]:
        if not doc_name:
            return None
        secret = hash_secret(merge_redact_settings(self.settings_fn())[0])[0]
        return hmac.new(secret.encode("utf-8"), doc_name.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:HASH_CHARS]

    #------------------------------------------------------------------
    # POST /addin/classify
    # => 판정 · 캐시 · 동시 한도 · 제한 시간 · 비밀값 탐지 · 지표 · 로그는 모두 /classify/text 그대로
    #------------------------------------------------------------------
    def classify(self, request:AddinClassifyRequest) -> JSONResponse:
        settings = self.settings()
        if len(request.text) > settings["MAX_SEND_CHARS"]:
            raise addin_error(413, "TEXT_TOO_LONG", f"본문은 {settings['MAX_SEND_CHARS']}자까지 보낼 수 있습니다.")
        response = self.classify_text_fn(TextClassifyRequest(text=request.text, context=TextContext.OFFICE, include_spans=False))
        body = json.loads(response.body)
        if body["status"] != "success":
            headers = {"Retry-After": response.headers["Retry-After"]} if "Retry-After" in response.headers else {}
            error = {"code": body["error"]["code"], "message": body["error"]["message"]}
            return JSONResponse(status_code=response.status_code, content={"detail": error}, headers=headers)

        # 근거 가림 : 가림 함수가 받는 모양(rationale)으로 옮겼다가 되돌림
        result = body["result"]
        final_grade = result.get("final_grade")
        redacted = redact_result(body={"code": result["code"], "final_grade": final_grade,
                                       "rationale": {name: result[name] for name in ("primary_reason", "detail", "keywords")}},
                                 channel="addin", settings=self.settings_fn(), lexicon=self.lexicon_fn())
        rationale = redacted["rationale"]
        recommendation_id = self.remember({"code": result["code"], "final_grade": final_grade, "probs": result["probs"], "policy_item": result["policy_item"],
                                           "policy_version": body["policy_version"], "engine_version": self.engine_version_fn(),
                                           "doc_name_hash": self.doc_name_hash(request.doc_name)})
        content = {"recommendation_id": recommendation_id, "request_id": body["request_id"], "code": result["code"], "final_grade": final_grade,
                   "probs": result["probs"], "confidence": result["confidence"], "primary_reason": rationale["primary_reason"], "detail": rationale["detail"],
                   "keywords": rationale["keywords"], "policy_item": result["policy_item"], "truncated": result["truncated"], "judged_chars": result["judged_chars"],
                   "sent_truncated": request.body_chars > request.sent_chars, "secrets": result.get("secrets") or [], "secrets_note": result.get("secrets_note"),
                   "display": result.get("display"), "redaction": rationale.get("redaction"), "policy_version": body["policy_version"],
                   "cached": body["cached"], "elapsed_ms": body["elapsed_ms"]}
        return JSONResponse(content=content)

    #------------------------------------------------------------------
    # POST /addin/confirm : 기억한 권고 + 작성자가 고른 등급 → 서명한 라벨 속성 + 확정 기록
    #------------------------------------------------------------------
    # -in : owner = 누가 어떻게 들어왔는지 {auth_method, verified_user, device_id} (MD-048)
    def confirm(self, request:AddinConfirmRequest, owner:dict) -> dict:
        settings = self.settings()
        reason = request.reason.strip()
        author = request.author.strip()
        message = validate_addin_confirm(grade=request.confirmed_grade, reason=reason, author=author)
        if message:
            raise addin_error(422, "CONFIRM_INVALID", message)
        recommendation = self.recall(request.recommendation_id)

        # 1) 권고와 견줌
        confirmed_grade = request.confirmed_grade
        recommended_grade = recommendation["final_grade"] or recommendation["code"]
        change = "same"
        if GRADE_RANK[confirmed_grade] > GRADE_RANK[recommended_grade]:
            change = "up"
        elif GRADE_RANK[confirmed_grade] < GRADE_RANK[recommended_grade]:
            change = "down"
        if change == "down" and settings["DOWNGRADE_REASON_REQUIRED"] and not reason:
            raise addin_error(422, "REASON_REQUIRED", "권고보다 낮은 등급으로 확정하려면 사유를 적어 주세요.")
        key_id, secret = self.signing_key()
        if not secret and settings["REQUIRE_SIGNATURE"]:
            raise addin_error(503, "LABEL_KEY_MISSING", "서버에 서명 키가 없어 확정할 수 없습니다. 관리자에게 문의하세요.")

        # 2) 문서에 쓸 속성
        confirm_id = "cfm-" + uuid4().hex
        decided_at = datetime.now().astimezone().isoformat(timespec="seconds")
        policy_item = recommendation["policy_item"]
        if confirmed_grade != recommendation["code"]:
            # 등급을 바꿨으면 그 등급의 호수 범위 (영업비밀 등 정책 프로파일에는 공공 조항이 없어 비움)
            policy_item = "" if active_profile(self.policy_fn()) else GRADE_ITEM_RANGE[GRADE_CODE_TO_LABEL[confirmed_grade]]
        if secret:
            bundle = build_label_bundle(result={
                "status": "success", "request_id": confirm_id, "doc_id": None, "content_sha256": None, "code": recommendation["code"],
                "final_grade": confirmed_grade, "probs": recommendation["probs"], "rationale": {"policy_item": policy_item},
                "policy_version": recommendation["policy_version"], "engine_version": recommendation["engine_version"], "created_at": decided_at,
                "review_status": "author_confirmed"}, key_id=key_id, secret=secret)
            properties = split_long_properties(drop_bundle_only_properties(build_copy_properties(bundle)))   # [bong][2026-12-30] Word 가 날짜로 바꾸는 값은 묶음에만
        else:
            properties = {"MoaiGrade": confirmed_grade, "MoaiLabel": GRADE_CODE_TO_LABEL[confirmed_grade]}

        # 3) 확정 기록
        self.get_store().add({"confirm_id": confirm_id, "recommendation_id": request.recommendation_id, "host": HOST_WORD,
                              "recommended_grade": recommended_grade, "recommended_probs": recommendation["probs"], "confirmed_grade": confirmed_grade,
                              "change": change, "reason": reason or None, "author": author or None, "doc_name_hash": recommendation["doc_name_hash"],
                              "policy_version": recommendation["policy_version"], "signed": bool(secret), **owner})
        if owner["device_id"] and author:
            self.auth.get_store().set_user_name(device_id=owner["device_id"], user_name=author)
        print(f"*[addin] confirm_id={confirm_id} {recommended_grade}>{confirmed_grade} signed={bool(secret)}")
        return {"confirm_id": confirm_id, "change": change, "signed": bool(secret), "properties": properties}

    # POST /addin/label/verify : 문서에서 읽은 Moai* 속성의 서명 확인
    def verify(self, properties:dict) -> dict:
        keys = load_label_keys(self.settings_fn().get("LABEL") or {})
        label = read_moai_properties(properties=properties, label_keys=keys)
        signature = label["signature"]
        if not properties.get("MoaiLabelJson") and not properties.get("MoaiLabelSig"):
            signature = "none"                    # 서명 없이 쓴 속성 (REQUIRE_SIGNATURE: false)
        return {"grade": label["grade"], "decided_at": label["decided_at"] or properties.get("MoaiDecidedAt") or None, "signature": signature}


#------------------------------------------------------------------
# 경로 붙이기
#------------------------------------------------------------------
def register_addin_routes(fastapi_app, service:AddinService):
    hide_enroll_codes_in_access_log()                     # [bong][2026-12-30] MD-048

    # [bong][2026-12-30] MD-048 : 앱 전역 검사(_verify_api_key)가 붙여 둔 신원 → 확정 기록 칸
    def owner_of(request:Request) -> dict:
        identity = getattr(request.state, "addin_identity", None)
        if identity is None:
            method = METHOD_KEY if service.auth.methods() else None        # 키 입력만 쓰는 서버는 전과 같게 비움
            return {"auth_method": method, "verified_user": None, "device_id": None}
        return {"auth_method": identity["method"], "verified_user": identity["verified_user"], "device_id": identity["device_id"]}

    # 자료가 오가는 요청 : 켜짐 · 같은 컴퓨터 규칙(키가 없을 때) + 애드인 표시 헤더 (API 키는 앱 전역 검사)
    def check_request(request:Request):
        check_access(request=request, service=service)
        if request.headers.get(ADDIN_HEADER) != "1":
            raise HTTPException(status_code=403, detail="Word 작업창에서 보낸 요청이 아닙니다.")

    def addin_static(request:Request):
        check_access(request=request, service=service)
        file_name, media_type = STATIC_FILES[request.url.path]
        return FileResponse(os.path.join(ADDIN_DIR, file_name), media_type=media_type, headers=service.security_headers())

    for static_path in STATIC_FILES:
        fastapi_app.add_api_route(static_path, addin_static, methods=["GET"], include_in_schema=False)

    @fastapi_app.get(HTML_PATH, include_in_schema=False)
    def addin_page(request:Request):
        check_access(request=request, service=service)
        return Response(service.page_html(), media_type="text/html; charset=utf-8", headers=service.security_headers())

    # [bong][2026-12-30] MD-049 망분리용 설치 프로그램의 화면
    def check_native(request:Request):
        check_access(request=request, service=service)
        if not service.settings()["NATIVE_ENABLED"]:
            raise HTTPException(status_code=404, detail="Not Found")

    @fastapi_app.get(NATIVE_HTML_PATH, include_in_schema=False)
    def addin_native_page(request:Request):
        check_native(request)
        return Response(service.native_page_html(), media_type="text/html; charset=utf-8", headers=service.native_security_headers())

    @fastapi_app.get(NATIVE_JS_PATH, include_in_schema=False)
    def addin_native_bridge(request:Request):
        check_native(request)
        return FileResponse(os.path.join(ADDIN_DIR, "office_bridge.js"), media_type="text/javascript", headers=service.native_security_headers())

    @fastapi_app.get(MANIFEST_PATH, include_in_schema=False)
    def addin_manifest(request:Request):
        check_access(request=request, service=service)
        return Response(service.manifest_xml(), media_type="application/xml; charset=utf-8", headers={"Cache-Control": "no-cache"})

    @fastapi_app.get(CONFIG_PATH, include_in_schema=False)
    def addin_config(request:Request):
        check_access(request=request, service=service)
        return service.config()

    @fastapi_app.post("/addin/classify")
    def addin_classify(body:AddinClassifyRequest, request:Request):
        check_request(request)
        return service.classify(body)

    @fastapi_app.post("/addin/confirm")
    def addin_confirm(body:AddinConfirmRequest, request:Request):
        check_request(request)
        return service.confirm(body, owner=owner_of(request))

    @fastapi_app.post("/addin/confirm/{confirm_id}/written")
    def addin_written(confirm_id:str, body:AddinWrittenRequest, request:Request):
        check_request(request)
        has_identity = getattr(request.state, "addin_identity", None) is not None   # [bong][2026-12-30] MD-048 : 출입증이면 자기 확정만 고침
        if not service.get_store().set_written(confirm_id=confirm_id, is_written=body.written, owner=owner_of(request) if has_identity else None):
            raise HTTPException(status_code=404, detail="그 확정 기록이 없습니다.")
        return {"confirm_id": confirm_id, "written": body.written}

    @fastapi_app.post("/addin/label/verify")
    def addin_verify(body:AddinVerifyRequest, request:Request):
        check_request(request)
        return service.verify(body.properties)

    #==============================================================
    # [bong][2026-12-30] MD-048 : 접속 키 없이 쓰기 (방법을 켜지 않았으면 모두 404)
    #==============================================================
    def check_auth_enabled(request:Request, method:str = ""):
        check_request(request)
        methods = service.auth.methods()
        if not methods or (method and method not in methods):
            raise HTTPException(status_code=404, detail="Not Found")

    # 작업창이 첫 화면을 정할 때 (윈도우 로그인 · 출입증 · 접속 키 가운데 무엇으로 들어왔는지)
    @fastapi_app.get(SESSION_PATH)
    def addin_session(request:Request):
        check_auth_enabled(request)
        identity = getattr(request.state, "addin_identity", None) or {"method": METHOD_KEY, "status": STATUS_ACTIVE, "device_id": None, "verified_user": None}
        number = {"check_number": check_number(identity["device_id"])} if identity["device_id"] else {}
        return {"method": identity["method"], "status": identity["status"], "verified_user": identity["verified_user"], **number}

    @fastapi_app.post(ENROLL_PATH)
    def addin_enroll(body:AddinEnrollRequest, request:Request):
        check_auth_enabled(request, METHOD_DEVICE)
        client_ip = request.client.host if request.client else ""
        return service.auth.enroll(code=body.code, user_name=body.user_name, pc_name=body.pc_name, client_ip=client_ip)

    # 아래 셋은 관리자용 (접속 키로만 열림)
    @fastapi_app.get("/addin/devices")
    def addin_devices(request:Request, status:Optional[str]=None):
        check_auth_enabled(request, METHOD_DEVICE)
        if status and status not in (STATUS_PENDING, STATUS_ACTIVE, STATUS_REVOKED):
            raise HTTPException(status_code=400, detail="status 는 pending | active | revoked 중 하나여야 합니다.")
        items = service.auth.get_store().list_devices(status=status)
        return {"count": len(items), "items": items}

    @fastapi_app.post("/addin/devices/{device_id}/approve")
    def addin_device_approve(device_id:str, request:Request):
        check_auth_enabled(request, METHOD_DEVICE)
        if not service.auth.get_store().approve(device_id=device_id):
            raise HTTPException(status_code=404, detail="승인을 기다리는 그 PC 가 없습니다.")
        return {"device_id": device_id, "status": STATUS_ACTIVE}

    @fastapi_app.post("/addin/devices/{device_id}/revoke")
    def addin_device_revoke(device_id:str, body:AddinRevokeRequest, request:Request):
        check_auth_enabled(request, METHOD_DEVICE)
        if not service.auth.get_store().revoke(device_id=device_id, is_code_closed=body.close_code):
            raise HTTPException(status_code=404, detail="그 PC 가 없습니다.")
        return {"device_id": device_id, "status": STATUS_REVOKED, "code_closed": body.close_code}

    # 조회 공통 : 기간 글 → 시각
    def period(since:Optional[str], until:Optional[str]) -> tuple:
        try:
            return parse_period_time(text=since, is_until=False), parse_period_time(text=until, is_until=True)
        except ValueError:
            raise HTTPException(status_code=400, detail="since · until 은 '2026-12-30' 또는 ISO 8601 시각이어야 합니다.")

    @fastapi_app.get("/addin/confirmations")
    def addin_confirmations(request:Request, since:Optional[str]=None, until:Optional[str]=None, change:Optional[str]=None,
                            author:Optional[str]=None, limit:Optional[int]=None):
        check_request(request)
        if change and change not in CHANGES:
            raise HTTPException(status_code=400, detail=f"change 는 {' | '.join(CHANGES)} 중 하나여야 합니다.")
        since_time, until_time = period(since, until)
        max_limit = service.settings()["LIST_LIMIT"]
        limit = max_limit if limit is None else max(1, min(limit, max_limit))
        items = service.get_store().list_rows(limit=limit, since=since_time, until=until_time, change=change, author=author)
        return {"count": len(items), "items": items}

    @fastapi_app.get("/addin/confirmations/stats")
    def addin_confirmation_stats(request:Request, since:Optional[str]=None, until:Optional[str]=None):
        check_request(request)
        since_time, until_time = period(since, until)
        return service.get_store().stats(since=since_time, until=until_time)
