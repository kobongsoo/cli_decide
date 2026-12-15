#----------------------------------------------------------------------
# CAD 미리보기 뷰어 (로컬 웹) — 판정에 쓰는 것과 같은 미리보기 그림 · 뽑은 글을 파일마다 바로 만들어 보여 준다
# - 설치 : 따로 없음 (파이썬 표준 라이브러리만). 그림 변환은 판정과 같은 .venv_cad 워커(src/cad/cad_worker.py)를 부른다
# - 실행 : /usr/bin/python3 tools/cad_viewer.py            → 브라우저로 http://127.0.0.1:9200
#          /usr/bin/python3 tools/cad_viewer.py --root /Volumes/데이터/dataset/캐드 --port 9200
# - 화면 : 왼쪽 = 폴더 · CAD 파일 목록 (--root 아래만), 오른쪽 = 고른 파일의 미리보기 PNG · 뽑은 글 · 작성 정보
#          '판정' 버튼 = 운영 분류 서버(--classify-url, 기본 9100) 의 POST /classify 로 보내 C/S/O 를 받아 보여 줌
# - 주의 : 127.0.0.1 에만 열린다 (같은 망의 다른 컴퓨터에서는 못 봄). 판정 버튼을 누르면 9100 결과 DB 에 기록이 남는다.
#          9100 에 SECURITY.API_KEY 를 넣었으면 --api-key 또는 환경변수 MOAI_API_KEY 로 같은 값을 준다.
# - 출처 : http.server — https://docs.python.org/3/library/http.server.html
#----------------------------------------------------------------------
# 호출 예시 (API — 화면이 쓰는 것과 같음)
#   curl 'http://127.0.0.1:9200/api/list?dir=c_군사'
#   curl 'http://127.0.0.1:9200/api/preview?path=c_군사/C01_유도탄발사포대_배치도.dxf'
#   curl -X POST -d '{"path":"c_군사/C01_유도탄발사포대_배치도.dxf"}' http://127.0.0.1:9200/api/classify
#   => path · dir 은 --root 기준 상대 경로. --root 밖(../ 등)은 403
#----------------------------------------------------------------------

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

#----------------------------------------------------------------------
# 전역 상수 선언
#----------------------------------------------------------------------
PROJECT_DIR:str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # moai_decide 폴더
CAD_EXTENSIONS:set = {".dxf", ".dwg", ".step", ".stp", ".iges", ".igs", ".stl", ".fcstd",
                      ".sldprt", ".ipt", ".catpart", ".prt", ".slddrw", ".idw", ".catdrawing",
                      ".sldasm", ".iam", ".catproduct", ".asm", ".par", ".psm", ".3dm", ".f3d", ".rvt", ".rfa", ".dgn"}   # 판정(cad_extractor.py)과 같은 형식 ([bong][2026-12-15] FreeCAD · 상용 부품 원본 추가)


#------------------------------------------------------------------
# [bong][2026-12-15] 파일 이름에서 CAD 확장자를 뽑는다 (Creo 'part.prt.5' → '.prt')
# -in : name = 'nist_ctc_01.prt.5'
# -out: extension:str = '.prt'
#------------------------------------------------------------------
def file_cad_extension(name:str) -> str:
    extension = os.path.splitext(name)[1].lower()
    is_creo_version = extension[1:].isdigit()   # '.5' 처럼 숫자만이면 Creo 판 번호
    if is_creo_version:
        extension = os.path.splitext(os.path.splitext(name)[0])[1].lower()
    return extension
RESULT_JSON_PREFIX:str = "*RESULT_JSON:"   # 워커가 표준출력에 찍는 결과 경로 접두사
CACHE_MAX_ITEMS:int = 64                    # 미리보기 결과를 기억해 둘 최대 파일 수 (다시 누르면 바로 보임)
VLM_CONTEXT_CHARS:int = 1500                # combined 판정 때 VLM 에 함께 가는 글 길이 (settings.yaml LIMITS.MAX_DOC_CHARS)

#----------------------------------------------------------------------
# 전역 변수 (main 에서 채움)
#----------------------------------------------------------------------
g_config:dict = {}                   # 실행 인자 (root · worker · classify_url …)
g_cache:"OrderedDict" = OrderedDict()   # (경로, 수정시각, 크기) → 미리보기 결과
g_cache_lock = threading.Lock()      # 여러 요청이 동시에 캐시를 고칠 때 보호


#######################################################################################################
# 경로 · 목록
#######################################################################################################

#------------------------------------------------------------------
# 화면이 준 상대 경로를 --root 아래 경로로 바꾼다. => root 밖이면 거절 (../ · 링크로 빠져나가기 막음)
# -in : root:str = '/Volumes/데이터/dataset/캐드'
# -in : relative_path:str = 'c_군사/C01.dxf' (빈 값이면 root 자신)
# -out: full_path:str = root 기준 경로 (링크를 풀지 않은 사람이 아는 경로), root 밖이면 ""
# [bong][2026-12-15] 검사는 링크를 푼 실제 경로로, 돌려주는 값은 링크를 풀지 않은 경로로
#   => /Volumes/데이터/dataset 이 project/AgenticRAG/dataset 링크라서, 푼 경로를 보이면 헷갈렸다
#------------------------------------------------------------------
def resolve_under_root(root:str, relative_path:str) -> str:
    plain_root = os.path.abspath(root)
    real_root = os.path.realpath(root)
    cleaned = (relative_path or "").strip().lstrip("/")
    plain_path = os.path.normpath(os.path.join(plain_root, cleaned))
    real_path = os.path.realpath(plain_path)

    # 실제 경로가 root 자신이거나 root/ 로 시작해야 안쪽
    is_root_itself = real_path == real_root
    is_inside = real_path.startswith(real_root + os.sep)
    if is_root_itself or is_inside:
        return plain_path
    return ""


#------------------------------------------------------------------
# 폴더 안의 하위 폴더와 CAD 파일 목록을 만든다.
# -in : root:str = 뷰어 맨 위 폴더
# -in : relative_dir:str = 'c_군사' (빈 값이면 root)
# -out: listing:dict = {'dir', 'parent', 'dirs':[이름], 'files':[{'name','path','size','ext'}]}
# -out: error:str = 실패 이유 (성공이면 "")
#------------------------------------------------------------------
def list_directory(root:str, relative_dir:str):
    full_dir = resolve_under_root(root, relative_dir)
    if not full_dir:
        return {}, "root 밖의 폴더는 볼 수 없습니다"
    if not os.path.isdir(full_dir):
        return {}, f"폴더가 없습니다: {relative_dir}"

    plain_root = os.path.abspath(root)
    current = os.path.relpath(full_dir, plain_root)
    if current == ".":
        current = ""

    # 위 폴더 (root 면 없음)
    parent = None
    if current:
        parent = os.path.dirname(current)

    dirs:list = []
    files:list = []
    for name in sorted(os.listdir(full_dir)):
        if name.startswith("."):
            continue   # 숨김 파일 (.DS_Store 등)
        entry_path = os.path.join(full_dir, name)
        if os.path.isdir(entry_path):
            dirs.append(name)
            continue
        extension = file_cad_extension(name)   # [bong][2026-12-15] Creo 판 번호 처리
        if extension not in CAD_EXTENSIONS:
            continue   # CAD 가 아닌 파일 (정답.md · PDF 등)은 목록에서 뺌
        files.append({
            "name": name,
            "path": os.path.join(current, name) if current else name,
            "size": os.path.getsize(entry_path),
            "ext": extension[1:],
        })

    listing = {"root": plain_root, "dir": current, "parent": parent, "dirs": dirs, "files": files}
    return listing, ""


#######################################################################################################
# 미리보기 (판정과 같은 워커)
#######################################################################################################

#------------------------------------------------------------------
# 워커를 돌려 미리보기 그림 · 뽑은 글을 만든다. => 판정(cad_extractor.extract_cad)과 같은 명령 · 인자
# -in : full_path:str = CAD 파일 실제 경로
# -out: preview:dict = 워커 결과 + {'image_base64', 'worker_sec', 'vlm_text', 'vlm_text_truncated'}
# -out: error:str = 실패 이유 (성공이면 "")
#------------------------------------------------------------------
def run_worker(full_path:str):
    work_dir = tempfile.mkdtemp(prefix="view_", dir=g_config["tmp_dir"])
    start_time = time.time()
    try:
        # 1) 워커 실행 (-I = 격리 모드, 판정과 같음)
        command = [
            g_config["worker_python"], "-I", g_config["worker_script"],
            "--input", full_path, "--out-dir", work_dir,
            "--dwg2dxf", g_config["dwg2dxf"],
            "--max-texts", str(g_config["max_texts"]),
            "--render", "1",
            "--dpi", str(g_config["dpi"]),
            "--max-faces", str(g_config["max_faces"]),
        ]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, errors="replace",
                                       timeout=g_config["timeout"])
        except subprocess.TimeoutExpired:
            return {}, f"워커가 {g_config['timeout']}초 안에 끝나지 않았습니다"

        # 2) 결과 JSON 경로 찾기
        json_path = ""
        for line in completed.stdout.splitlines():
            if line.startswith(RESULT_JSON_PREFIX):
                json_path = line[len(RESULT_JSON_PREFIX):].strip()
        if not json_path or not os.path.exists(json_path):
            tail = (completed.stderr or completed.stdout)[-400:]
            return {}, f"워커 결과가 없습니다 (종료 코드 {completed.returncode}): {tail}"

        with open(json_path, "r", encoding="utf-8") as f:
            preview = json.load(f)

        # 3) 그림을 base64 로 (작업 폴더는 곧 지우므로)
        preview["image_base64"] = ""
        image_path = preview.get("image_path", "")
        if image_path and os.path.exists(image_path):
            with open(image_path, "rb") as f:
                preview["image_base64"] = base64.b64encode(f.read()).decode("ascii")

        # 4) combined 판정 때 VLM 에 실제로 가는 글 (앞 1500자)
        llm_text = preview.get("llm_text", "")
        preview["vlm_text_truncated"] = len(llm_text) > VLM_CONTEXT_CHARS
        preview["worker_sec"] = round(time.time() - start_time, 2)
        return preview, ""
    finally:
        # 작업 폴더는 tmp_dir 아래일 때만 지움 (엉뚱한 곳을 지우지 않게)
        if os.path.realpath(work_dir).startswith(os.path.realpath(g_config["tmp_dir"]) + os.sep):
            shutil.rmtree(work_dir, ignore_errors=True)


#------------------------------------------------------------------
# 미리보기를 캐시에서 찾고, 없거나 파일이 바뀌었으면 새로 만든다.
# -in : full_path:str
# -option : refresh:bool = True 면 캐시를 무시하고 다시 만듦 (default=False)
# -out: preview:dict, error:str, from_cache:bool
#------------------------------------------------------------------
def get_preview(full_path:str, refresh:bool=False):
    stat = os.stat(full_path)
    cache_key = (full_path, stat.st_mtime, stat.st_size)   # 파일이 바뀌면 키가 달라짐

    if not refresh:
        with g_cache_lock:
            if cache_key in g_cache:
                g_cache.move_to_end(cache_key)   # 최근에 본 것으로
                return g_cache[cache_key], "", True

    preview, error = run_worker(full_path)
    if error:
        return {}, error, False

    with g_cache_lock:
        g_cache[cache_key] = preview
        while len(g_cache) > CACHE_MAX_ITEMS:
            g_cache.popitem(last=False)   # 가장 오래 안 본 것부터 버림
    return preview, "", False


#######################################################################################################
# 판정 (운영 분류 서버로 보냄)
#######################################################################################################

#------------------------------------------------------------------
# 분류 서버(9100) 의 POST /classify 로 보내 결과를 받는다.
# -in : full_path:str = CAD 파일 실제 경로 (분류 서버의 ALLOWED_LOCAL_DIRS 안이어야 함)
# -out: response:dict = 분류 서버 응답 JSON (status · result · error)
# -out: error:str = 연결 실패 등 (성공이면 "")
#------------------------------------------------------------------
def classify_with_server(full_path:str):
    url = g_config["classify_url"].rstrip("/") + "/classify"
    body = json.dumps({"source_type": "cad", "path": full_path}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if g_config["api_key"]:
        headers["X-API-Key"] = g_config["api_key"]

    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=g_config["classify_timeout"]) as response:
            return json.loads(response.read().decode("utf-8")), ""
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        return {}, f"분류 서버 오류 {e.code}: {detail}"
    except Exception as e:
        return {}, f"분류 서버({url})에 연결하지 못했습니다: {e}"


#######################################################################################################
# HTTP 처리
#######################################################################################################
class ViewerHandler(BaseHTTPRequestHandler):

    #------------------------------------------------------------------
    # JSON 응답 보내기
    #------------------------------------------------------------------
    def send_json(self, status_code:int, payload:dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    #------------------------------------------------------------------
    # 요청마다 찍히는 기본 로그를 짧게 (그림 요청이 많아 시끄러움)
    #------------------------------------------------------------------
    def log_message(self, format, *args):
        print(f"*{self.address_string()} {format % args}", flush=True)   # nohup 으로 돌려도 바로 로그에 보이게

    #------------------------------------------------------------------
    # GET : 화면 · 목록 · 미리보기
    #------------------------------------------------------------------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        #-------------------------------------------------------------------
        if parsed.path == "/":
            body = PAGE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        #-------------------------------------------------------------------
        elif parsed.path == "/api/list":
            relative_dir = query.get("dir", [""])[0]
            listing, error = list_directory(g_config["root"], relative_dir)
            if error:
                self.send_json(403 if "root 밖" in error else 404, {"error": error})
                return
            self.send_json(200, listing)
        #-------------------------------------------------------------------
        elif parsed.path == "/api/preview":
            relative_path = query.get("path", [""])[0]
            refresh = query.get("refresh", ["0"])[0] == "1"
            full_path = resolve_under_root(g_config["root"], relative_path)
            if not full_path:
                self.send_json(403, {"error": "root 밖의 파일은 볼 수 없습니다"})
                return
            is_cad = file_cad_extension(full_path) in CAD_EXTENSIONS   # [bong][2026-12-15]
            if not os.path.isfile(full_path) or not is_cad:
                self.send_json(404, {"error": f"CAD 파일이 아닙니다: {relative_path}"})
                return
            preview, error, from_cache = get_preview(full_path, refresh=refresh)
            if error:
                self.send_json(500, {"error": error})
                return
            payload = dict(preview)
            payload["from_cache"] = from_cache
            payload["path"] = relative_path
            payload.pop("image_path", None)   # 지운 작업 폴더 경로라 화면에 필요 없음
            self.send_json(200, payload)
        #-------------------------------------------------------------------
        else:
            self.send_json(404, {"error": "없는 주소"})

    #------------------------------------------------------------------
    # POST : 판정
    #------------------------------------------------------------------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/classify":
            self.send_json(404, {"error": "없는 주소"})
            return

        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            request_body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            self.send_json(400, {"error": "요청 본문이 JSON 이 아닙니다"})
            return

        full_path = resolve_under_root(g_config["root"], request_body.get("path", ""))
        if not full_path or not os.path.isfile(full_path):
            self.send_json(403, {"error": "root 안의 파일만 판정할 수 있습니다"})
            return

        start_time = time.time()
        response, error = classify_with_server(full_path)
        if error:
            self.send_json(502, {"error": error})
            return
        response["viewer_sec"] = round(time.time() - start_time, 2)
        self.send_json(200, response)


#######################################################################################################
# 화면 (한 장짜리 HTML)
#######################################################################################################
PAGE_HTML:str = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>CAD 미리보기 뷰어</title>
<style>
  :root { --line:#d9dce1; --muted:#666; --bg:#f6f7f9; --accent:#2457c5; }
  * { box-sizing:border-box; }
  body { margin:0; font:14px -apple-system, "Apple SD Gothic Neo", sans-serif; color:#1d1f23; height:100vh; display:flex; }
  #side { width:320px; border-right:1px solid var(--line); display:flex; flex-direction:column; background:var(--bg); }
  #side header { padding:12px 14px; border-bottom:1px solid var(--line); }
  #side h1 { font-size:15px; margin:0 0 6px; }
  #crumb { font-size:12px; color:var(--muted); word-break:break-all; }
  #list { overflow:auto; flex:1; padding:4px 0; }
  .item { padding:6px 14px; cursor:pointer; display:flex; justify-content:space-between; gap:8px; }
  .item:hover { background:#e8ebf0; }
  .item.active { background:#dbe5fb; }
  .item .ext { font-size:11px; color:var(--muted); text-transform:uppercase; }
  .dir { font-weight:600; }
  #main { flex:1; overflow:auto; padding:16px 20px; }
  #title { font-size:16px; font-weight:600; margin:0 0 4px; word-break:break-all; }
  #sub { color:var(--muted); font-size:12px; margin-bottom:10px; }
  .bar { display:flex; gap:8px; margin-bottom:12px; align-items:center; flex-wrap:wrap; }
  button { font:inherit; padding:5px 12px; border:1px solid var(--line); border-radius:6px; background:#fff; cursor:pointer; }
  button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
  button:disabled { opacity:.5; cursor:default; }
  #image { max-width:100%; border:1px solid var(--line); background:#fff; display:block; }
  #verdict { padding:10px 12px; border-radius:8px; border:1px solid var(--line); margin-bottom:12px; display:none; }
  .grade { font-weight:700; font-size:15px; }
  .C { color:#b3261e; } .S { color:#a15c00; } .O { color:#1b7f3b; }
  .cols { display:grid; grid-template-columns: minmax(0,1fr) 360px; gap:16px; align-items:start; }
  pre { white-space:pre-wrap; word-break:break-all; background:var(--bg); border:1px solid var(--line); border-radius:6px; padding:10px; font-size:12px; margin:0; max-height:70vh; overflow:auto; }
  table { border-collapse:collapse; width:100%; font-size:12px; margin-bottom:12px; }
  td { border-top:1px solid var(--line); padding:4px 6px; vertical-align:top; word-break:break-all; }
  td:first-child { color:var(--muted); width:38%; }
  h3 { font-size:13px; margin:12px 0 6px; }
  #empty { color:var(--muted); margin-top:40px; text-align:center; }
  @media (max-width: 1100px) { .cols { grid-template-columns: minmax(0,1fr); } }   /* 좁은 창은 그림 아래로 글 */
  .error { color:#b3261e; }
</style>
</head>
<body>
<div id="side">
  <header><h1>CAD 미리보기 뷰어</h1><div id="crumb"></div></header>
  <div id="list"></div>
</div>
<div id="main">
  <div id="empty">왼쪽에서 CAD 파일을 고르세요. ↑ ↓ 키로 다음 파일로 움직일 수 있습니다.</div>
  <div id="view" style="display:none">
    <div id="title"></div>
    <div id="sub"></div>
    <div class="bar">
      <button id="btnClassify" class="primary">판정 (분류 서버)</button>
      <button id="btnRefresh">다시 변환</button>
      <span id="status" style="color:var(--muted)"></span>
    </div>
    <div id="verdict"></div>
    <div class="cols">
      <div><img id="image" alt="미리보기"><div id="renderError" class="error"></div></div>
      <div>
        <table id="meta"></table>
        <h3 id="textTitle">VLM 에 함께 가는 글</h3>
        <pre id="text"></pre>
      </div>
    </div>
  </div>
</div>
<script>
let currentDir = "";
let currentPath = "";
let files = [];

function el(id) { return document.getElementById(id); }
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function kb(n) { return n >= 1048576 ? (n/1048576).toFixed(1)+" MB" : Math.max(1, Math.round(n/1024))+" KB"; }

async function loadDir(dir) {
  const r = await fetch("/api/list?dir=" + encodeURIComponent(dir));
  const data = await r.json();
  if (!r.ok) { el("list").innerHTML = '<div class="item error">' + esc(data.error) + '</div>'; return; }
  currentDir = data.dir; files = data.files;
  el("crumb").textContent = data.root + (data.dir ? "/" + data.dir : "");
  let html = "";
  if (data.parent !== null) html += '<div class="item dir" data-dir="' + esc(data.parent) + '">⬆︎ 위 폴더</div>';
  for (const d of data.dirs) html += '<div class="item dir" data-dir="' + esc(data.dir ? data.dir + "/" + d : d) + '">📁 ' + esc(d) + '</div>';
  for (const f of data.files) html += '<div class="item file" data-path="' + esc(f.path) + '"><span>' + esc(f.name) + '</span><span class="ext">' + esc(f.ext) + " · " + kb(f.size) + '</span></div>';
  if (!data.dirs.length && !data.files.length) html += '<div class="item" style="color:var(--muted)">CAD 파일 없음</div>';
  el("list").innerHTML = html;
  for (const node of el("list").querySelectorAll(".dir")) node.onclick = () => loadDir(node.dataset.dir);
  for (const node of el("list").querySelectorAll(".file")) node.onclick = () => openFile(node.dataset.path);
  markActive();
}

function markActive() {
  for (const node of el("list").querySelectorAll(".file")) node.classList.toggle("active", node.dataset.path === currentPath);
}

async function openFile(path, refresh) {
  currentPath = path; markActive();
  el("empty").style.display = "none"; el("view").style.display = "";
  el("title").textContent = path.split("/").pop();
  el("status").textContent = "변환 중…";
  el("verdict").style.display = "none";
  el("btnClassify").disabled = true;
  const r = await fetch("/api/preview?path=" + encodeURIComponent(path) + (refresh ? "&refresh=1" : ""));
  const data = await r.json();
  if (path !== currentPath) return;   // 그 사이 다른 파일을 골랐으면 버림
  el("btnClassify").disabled = false;
  if (!r.ok) { el("status").innerHTML = '<span class="error">' + esc(data.error) + '</span>'; el("image").removeAttribute("src"); el("text").textContent = ""; el("meta").innerHTML = ""; return; }
  el("status").textContent = data.from_cache ? "기억해 둔 결과 (다시 변환하려면 오른쪽 버튼)" : "변환 " + data.worker_sec + "초";
  el("sub").textContent = (data.format || "").toUpperCase() + " · " + (data.kind || "").toUpperCase() + " · 뽑은 글 " + data.content_chars + "자 · 워커 " + data.elapsed_sec + "초";
  if (data.image_base64) { el("image").src = "data:image/png;base64," + data.image_base64; el("image").style.display = ""; }
  else { el("image").removeAttribute("src"); el("image").style.display = "none"; }
  el("renderError").textContent = data.render_error ? "그림 실패: " + data.render_error : (data.image_base64 ? "" : "그림 없음 (VLM 대신 LLM 으로 판정됨)");
  const text = data.llm_text || "";
  el("textTitle").textContent = data.vlm_text_truncated ? "VLM 에 함께 가는 글 (" + text.length + "자 중 앞 1500자만 감)" : "VLM 에 함께 가는 글 (" + text.length + "자)";
  el("text").textContent = text;
  let rows = "";
  const meta = data.meta || {};
  for (const key of Object.keys(meta)) {
    let value = meta[key];
    if (Array.isArray(value)) value = value.join(", ");
    else if (value && typeof value === "object") value = JSON.stringify(value);
    if (value === "" || value === null || value === undefined) continue;
    rows += "<tr><td>" + esc(key) + "</td><td>" + esc(value) + "</td></tr>";
  }
  el("meta").innerHTML = rows;
}

async function classify() {
  if (!currentPath) return;
  const path = currentPath;
  el("btnClassify").disabled = true;
  el("verdict").style.display = "block"; el("verdict").innerHTML = "판정 중… (첫 호출은 15초쯤)";
  const r = await fetch("/api/classify", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({path})});
  const data = await r.json();
  el("btnClassify").disabled = false;
  if (path !== currentPath) return;
  if (!r.ok) { el("verdict").innerHTML = '<span class="error">' + esc(data.error) + '</span>'; return; }
  if (data.status !== "success" || !data.result) { el("verdict").innerHTML = '<span class="error">판정 실패: ' + esc(JSON.stringify(data.error)) + '</span>'; return; }
  const res = data.result;
  const probs = Object.entries(res.probs || {}).map(([k, v]) => k + " " + (v * 100).toFixed(1) + "%").join(" · ");
  el("verdict").innerHTML = '<span class="grade ' + esc(res.code) + '">' + esc(res.code) + " (" + esc(res.label) + ")</span> " +
    esc(probs) + " · " + (data.elapsed_ms / 1000).toFixed(1) + "초<br>" +
    '<span style="color:var(--muted)">' + esc(res.rationale.primary_reason) + "</span><br>" +
    '<span style="font-size:12px">' + esc(res.rationale.detail) + "</span>";
}

document.addEventListener("keydown", (event) => {
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  if (!files.length) return;
  event.preventDefault();
  let index = files.findIndex(f => f.path === currentPath);
  index = event.key === "ArrowDown" ? Math.min(files.length - 1, index + 1) : Math.max(0, index - 1);
  openFile(files[index].path);
  const node = el("list").querySelector('.file[data-path="' + CSS.escape(files[index].path) + '"]');
  if (node) node.scrollIntoView({block:"nearest"});
});
el("btnClassify").onclick = classify;
el("btnRefresh").onclick = () => currentPath && openFile(currentPath, true);
loadDir("");
</script>
</body>
</html>
"""


#######################################################################################################
# 진입점
#######################################################################################################

#------------------------------------------------------------------
# 실행 인자를 읽어 설정 dict 를 만든다.
# -in : argv:list = 명령줄 인자 (None 이면 sys.argv)
# -out: config:dict
#------------------------------------------------------------------
def build_config(argv=None) -> dict:
    parser = argparse.ArgumentParser(description="CAD 미리보기 뷰어 (판정과 같은 워커로 그림 · 글을 만들어 보여 줌)")
    parser.add_argument("--root", default="/Volumes/데이터/dataset/캐드", help="목록 맨 위 폴더 (이 아래만 보임)")
    parser.add_argument("--host", default="127.0.0.1", help="열 주소 (기본은 이 맥에서만)")
    parser.add_argument("--port", type=int, default=9200, help="포트")
    parser.add_argument("--worker-python", default=os.path.join(PROJECT_DIR, ".venv_cad", "bin", "python"), help="워커 파이썬")
    parser.add_argument("--worker-script", default=os.path.join(PROJECT_DIR, "src", "cad", "cad_worker.py"), help="워커 스크립트")
    parser.add_argument("--dwg2dxf", default="/opt/homebrew/bin/dwg2dxf", help="DWG → DXF 변환기")
    parser.add_argument("--dpi", type=int, default=120, help="그림 해상도 (판정 기본 120 → 1200px)")
    parser.add_argument("--max-faces", type=int, default=60000, help="3D 최대 삼각형 수 (판정 기본과 같음)")
    parser.add_argument("--max-texts", type=int, default=300, help="뽑을 글 최대 개수 (판정 기본과 같음)")
    parser.add_argument("--timeout", type=int, default=180, help="워커 최대 시간(초)")
    parser.add_argument("--tmp-dir", default="/tmp/moai_cad_viewer", help="작업 폴더 (변환마다 만들고 지움)")
    parser.add_argument("--classify-url", default="http://127.0.0.1:9100", help="'판정' 버튼이 보낼 분류 서버")
    parser.add_argument("--classify-timeout", type=int, default=300, help="판정 최대 시간(초)")
    parser.add_argument("--api-key", default=os.environ.get("MOAI_API_KEY", ""), help="분류 서버 X-API-Key (없으면 비움)")
    args = parser.parse_args(argv)

    config = {
        "root": os.path.abspath(args.root),   # [bong][2026-12-15] 링크를 풀지 않음 (화면 · 판정 요청에 사람이 아는 경로)
        "host": args.host,
        "port": args.port,
        "worker_python": args.worker_python,
        "worker_script": args.worker_script,
        "dwg2dxf": args.dwg2dxf,
        "dpi": args.dpi,
        "max_faces": args.max_faces,
        "max_texts": args.max_texts,
        "timeout": args.timeout,
        "tmp_dir": args.tmp_dir,
        "classify_url": args.classify_url,
        "classify_timeout": args.classify_timeout,
        "api_key": args.api_key,
    }
    return config


def main(argv=None) -> int:
    global g_config
    g_config = build_config(argv)

    # 입력 확인
    assert os.path.isdir(g_config["root"]), f'root 폴더가 없습니다: {g_config["root"]}'
    assert os.path.exists(g_config["worker_python"]), f'워커 파이썬이 없습니다 (.venv_cad 설치 필요): {g_config["worker_python"]}'
    assert os.path.exists(g_config["worker_script"]), f'워커 스크립트가 없습니다: {g_config["worker_script"]}'
    os.makedirs(g_config["tmp_dir"], exist_ok=True)

    #==============================================================
    # [bong][2026-12-15] 포트를 이미 쓰고 있으면 긴 오류 대신 한국어 안내 (뷰어가 이미 켜져 있는 경우가 많음)
    #==============================================================
    try:
        server = ThreadingHTTPServer((g_config["host"], g_config["port"]), ViewerHandler)
    except OSError as e:
        if e.errno != 48 and e.errno != 98:   # 48 = macOS, 98 = 리눅스 'Address already in use'
            raise
        print(f"[error]포트 {g_config['port']} 를 이미 쓰고 있습니다. 뷰어가 이미 켜져 있으면 http://{g_config['host']}:{g_config['port']} 을 여세요.")
        print(f"\t- 누가 쓰는지 보기 : lsof -nP -iTCP:{g_config['port']} -sTCP:LISTEN")
        print(f"\t- 다른 포트로 켜기 : /usr/bin/python3 tools/cad_viewer.py --port {g_config['port'] + 1}")
        return 1
    #==============================================================
    sys.stdout.reconfigure(line_buffering=True)   # nohup 으로 돌려도 줄마다 바로 로그에 씀
    print("=" * 80)
    print(f"*CAD 미리보기 뷰어: http://{g_config['host']}:{g_config['port']}")
    print(f"*root: {g_config['root']}")
    print(f"*판정 버튼 → {g_config['classify_url']}/classify")
    print("=" * 80)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("*종료")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
