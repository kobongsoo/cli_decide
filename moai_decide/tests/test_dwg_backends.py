#----------------------------------------------------------------------
# MD-008 시험 — DWG 변환 백엔드 (src/cad/dwg_backends.py) · 워커 연결 · 서버 쪽 처리
# - 실행 : cd moai_decide && python3 -m unittest tests.test_dwg_backends -v
# - 가짜 변환기 셸 스크립트로 성공 · 실패 · 시간 초과 · '출력 파일 생성 여부' 규칙을 재현한다 (실물 ODA 없이)
# - 워커 시험은 CAD 가상환경(.venv_cad)과 공개 DWG 가 있을 때만
#----------------------------------------------------------------------
# 시험하는 것 :
#   FR-001 · 002  백엔드 고르기 (libredwg · oda · preview · none), 모르는 이름은 오류
#   Edge          종료 코드가 0 이 아니어도 출력 파일이 생기면 성공, 시간 초과, ODA 는 요청마다 입력 · 출력 폴더
#   US1-2         none → UNSUPPORTED_FORMAT 'DWG 변환기 미설치(배포 구성)' (DXF 는 정상)
#   US4-1 · 3 · 5 미리보기 판정 정보(dwg_source · preview_px · preview_format), 미리보기 없음 안내, 대체(fallback)
#   US4-4         짧은 변 < PREVIEW_MIN_PX 면 트리아지 low_resolution_preview
#   FR-004        /models 의 변환기 상태
#----------------------------------------------------------------------

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.cad.dwg_backends import (get_converter, backend_status, LibreDwgConverter, OdaConverter,   # noqa: E402
                                  NONE_MESSAGE, SOURCE_LIBREDWG, SOURCE_ODA, SOURCE_PREVIEW)

WORKER_PYTHON = os.path.join(ROOT_DIR, ".venv_cad", "bin", "python")
WORKER_SCRIPT = os.path.join(ROOT_DIR, "src", "cad", "cad_worker.py")
PUBLIC_DWG = "/Volumes/데이터/dataset/캐드/2d_dwg/example_2018.dwg"
SMALL_PREVIEW_DWG = "/Volumes/데이터/dataset/캐드/2d_dwg/2000_TS1.dwg"
NO_PREVIEW_DWG = "/Volumes/데이터/dataset/캐드/c_군사/C08_방공포_진지도.dwg"
SAMPLE_DXF = "/Volumes/데이터/dataset/캐드/2d_dxf"
REAL_ODA = os.path.expanduser("~/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter")


#------------------------------------------------------------------
# 가짜 변환기 스크립트 만들기 (실행 권한)
#------------------------------------------------------------------
def write_script(folder:str, name:str, body:str) -> str:
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as script_file:
        script_file.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class BackendTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_dwg_backend_")
        self.out_dir = os.path.join(self.temp_dir, "work")
        os.makedirs(self.out_dir)
        self.dwg_path = os.path.join(self.temp_dir, "도면.dwg")
        with open(self.dwg_path, "wb") as dwg_file:
            dwg_file.write(b"AC1032" + b"\x00" * 64)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_get_converter(self):   # FR-002
        self.assertEqual(get_converter("libredwg").name, "libredwg")
        self.assertEqual(get_converter("ODA").kind, "dxf")
        self.assertEqual(get_converter("preview").kind, "image")
        self.assertEqual(get_converter("none").kind, "none")
        self.assertEqual(get_converter("").name, "libredwg")   # 기본값 = 예전과 같음
        with self.assertRaises(ValueError):
            get_converter("teigha")

    #------------------------------------------------------------------
    # libredwg : 성공 · 경고 종료 코드인데 파일 있음 · 실패 · 시간 초과 · 변환기 없음
    #------------------------------------------------------------------
    def test_libredwg_rules(self):
        # 인자 : -y -o <출력> <입력> → $3 이 출력
        success = write_script(self.temp_dir, "ok.sh", 'echo "0\\nSECTION" > "$3"')
        warn_exit = write_script(self.temp_dir, "warn.sh", 'echo "0\\nSECTION" > "$3"; echo "경고" >&2; exit 1')
        fail = write_script(self.temp_dir, "fail.sh", 'echo "읽기 실패" >&2; exit 2')
        slow = write_script(self.temp_dir, "slow.sh", "sleep 5")

        dxf_path, error = LibreDwgConverter(success).convert(self.dwg_path, self.out_dir)
        self.assertEqual((error, os.path.basename(dxf_path)), ("", "converted_from_dwg.dxf"))
        dxf_path, error = LibreDwgConverter(warn_exit).convert(self.dwg_path, self.out_dir)
        self.assertEqual(error, "")   # 종료 코드보다 출력 파일 기준
        os.remove(dxf_path)
        dxf_path, error = LibreDwgConverter(fail).convert(self.dwg_path, self.out_dir)
        self.assertEqual(dxf_path, "")
        self.assertIn("code=2", error)
        self.assertIn("읽기 실패", error)
        _dxf, error = LibreDwgConverter(slow).convert(self.dwg_path, self.out_dir, timeout_sec=1)
        self.assertIn("시간 초과", error)
        _dxf, error = LibreDwgConverter(os.path.join(self.temp_dir, "없음")).convert(self.dwg_path, self.out_dir)
        self.assertIn("변환기가 없습니다", error)

    #------------------------------------------------------------------
    # oda : 입력 폴더에 사본만, 출력 폴더의 DXF 를 작업 폴더로 옮김, 인자 형식
    #------------------------------------------------------------------
    def test_oda_rules(self):
        args_log = os.path.join(self.temp_dir, "args.txt")
        # 인자 : <in_dir> <out_dir> <판> DXF 0 1 <거르개> → 입력 폴더의 파일마다 출력 폴더에 .dxf
        oda = write_script(self.temp_dir, "oda.sh",
                           f'echo "$@" > "{args_log}"; for f in "$1"/*.dwg; do b=$(basename "$f" .dwg); echo DXF > "$2/$b.dxf"; done')
        converter = OdaConverter(converter_path=oda)
        dxf_path, error = converter.convert(self.dwg_path, self.out_dir)
        self.assertEqual(error, "")
        self.assertEqual(dxf_path, os.path.join(self.out_dir, "converted_from_dwg.dxf"))
        with open(args_log, encoding="utf-8") as log_file:
            logged = log_file.read().split()
        self.assertEqual(logged[2:], ["ACAD2018", "DXF", "0", "1", "*.DWG"])
        self.assertEqual(os.listdir(os.path.join(self.out_dir, "oda_in")), ["input.dwg"])   # 원본 폴더를 통째로 넘기지 않음

        no_output = write_script(self.temp_dir, "oda_fail.sh", 'echo "bad file" ; exit 0')
        _dxf, error = OdaConverter(converter_path=no_output).convert(self.dwg_path, os.path.join(self.temp_dir, "w2"))
        self.assertIn("ODA", error)
        _dxf, error = OdaConverter(converter_path="").convert(self.dwg_path, self.out_dir)
        self.assertIn("ODA_CONVERTER 비어 있음", error)

    def test_none(self):   # US1-2
        dxf_path, error = get_converter("none").convert(self.dwg_path, self.out_dir)
        self.assertEqual((dxf_path, error), ("", NONE_MESSAGE))
        self.assertIn("DWG 변환기 미설치(배포 구성)", error)

    def test_backend_status(self):   # FR-004 · US1-3
        status = backend_status({"CAD": {"DWG_BACKEND": "oda", "ODA_CONVERTER": ""}})
        self.assertEqual((status["backend"], status["available"], status["gpl"]), ("oda", False, False))
        status = backend_status({"CAD": {"DWG_BACKEND": "libredwg", "DWG2DXF": "/없음/dwg2dxf"}})
        self.assertEqual((status["available"], status["gpl"], status["tool_path"]), (False, True, "/없음/dwg2dxf"))
        status = backend_status({"CAD": {"DWG_BACKEND": "preview", "DWG_FALLBACK": "preview"}})
        self.assertEqual((status["available"], status["error"]), (True, ""))
        status = backend_status({"CAD": {"DWG_BACKEND": "teigha", "DWG_FALLBACK": "x"}})
        self.assertIn("알 수 없는 CAD.DWG_BACKEND", status["error"])
        self.assertIn("DWG_FALLBACK", status["error"])
        self.assertEqual(backend_status({})["backend"], "libredwg")


#######################################################################################################
# 워커 연결 (실제 CAD 가상환경으로 실행)
#######################################################################################################
@unittest.skipUnless(os.path.exists(WORKER_PYTHON) and os.path.exists(PUBLIC_DWG), "CAD 가상환경 또는 공개 DWG 없음")
class WorkerTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_dwg_worker_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def run_worker(self, input_path:str, name:str, *extra) -> dict:
        out_dir = os.path.join(self.temp_dir, name)
        command = [WORKER_PYTHON, "-I", WORKER_SCRIPT, "--input", input_path, "--out-dir", out_dir, *extra]
        subprocess.run(command, capture_output=True, text=True, timeout=180)
        with open(os.path.join(out_dir, "cad_result.json"), encoding="utf-8") as result_file:
            return json.load(result_file)

    def test_libredwg_unchanged(self):   # US1-1 (기본값 = 인자 없이 예전과 같음)
        default_result = self.run_worker(PUBLIC_DWG, "default")
        libredwg_result = self.run_worker(PUBLIC_DWG, "libredwg", "--dwg-backend", "libredwg")
        if default_result["status"] != "success":
            self.skipTest(f"dwg2dxf 없음: {default_result['error']}")
        self.assertEqual(default_result["texts"], libredwg_result["texts"])
        self.assertEqual(default_result["content_chars"], libredwg_result["content_chars"])
        self.assertEqual(libredwg_result["meta"]["dwg_source"], SOURCE_LIBREDWG)

    def test_none_and_dxf_still_ok(self):   # US1-2
        result = self.run_worker(PUBLIC_DWG, "none", "--dwg-backend", "none")
        self.assertEqual((result["status"], result["error_code"]), ("error", "UNSUPPORTED_FORMAT"))
        self.assertIn("DWG 변환기 미설치(배포 구성)", result["error"])
        dxf_files = sorted(name for name in os.listdir(SAMPLE_DXF) if name.lower().endswith(".dxf")) if os.path.isdir(SAMPLE_DXF) else []
        if dxf_files:
            dxf_result = self.run_worker(os.path.join(SAMPLE_DXF, dxf_files[0]), "dxf", "--dwg-backend", "none")
            self.assertEqual(dxf_result["status"], "success")   # DXF 는 백엔드와 상관없음

    def test_preview(self):   # US4-1 · 3
        result = self.run_worker(PUBLIC_DWG, "preview", "--dwg-backend", "preview")
        self.assertEqual(result["status"], "success")
        meta = result["meta"]
        self.assertEqual((meta["dwg_source"], meta["preview_px"], meta["preview_format"], meta["dwg_version"]),
                         (SOURCE_PREVIEW, [852, 448], "PNG", "AC1032"))
        self.assertTrue(result["image_path"].endswith("dwg_preview.png"))
        if os.path.exists(NO_PREVIEW_DWG):
            missing = self.run_worker(NO_PREVIEW_DWG, "no_preview", "--dwg-backend", "preview")
            self.assertEqual(missing["error_code"], "UNSUPPORTED_FORMAT")
            self.assertIn("미리보기 없음 — DXF(.dxf)로 내보내 다시 보내 주세요", missing["error"])

    @unittest.skipUnless(os.path.exists(REAL_ODA), "ODA File Converter 실물 없음")
    def test_real_oda(self):   # US2 — 실물 ODA (2026-12-16 macOS arm64 27.11)
        result = self.run_worker(SMALL_PREVIEW_DWG, "real_oda", "--dwg-backend", "oda", "--oda-converter", REAL_ODA)
        libre = self.run_worker(SMALL_PREVIEW_DWG, "real_libre", "--dwg-backend", "libredwg")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["meta"]["dwg_source"], SOURCE_ODA)
        self.assertEqual(set(result["texts"]), set(libre["texts"]))      # 뽑은 글은 libredwg 와 같음
        self.assertEqual(result["meta"]["last_saved_by"], "")             # ODA 가 덮어쓴 서버 계정 이름은 버림
        self.assertEqual(result["meta"]["version"], "AutoCAD 2000")       # 원본 머리 AC1015 (ODA 출력판 2018 아님)

    def test_fallback_to_preview(self):   # US4-5
        fake_oda = write_script(self.temp_dir, "oda_fail.sh", "exit 3")
        result = self.run_worker(PUBLIC_DWG, "fallback", "--dwg-backend", "oda", "--oda-converter", fake_oda,
                                 "--dwg-fallback", "preview")
        self.assertEqual(result["status"], "success")
        self.assertEqual((result["meta"]["dwg_backend"], result["meta"]["dwg_source"]), ("oda", SOURCE_PREVIEW))
        self.assertIn("oda 변환 실패", result["meta"]["fallback_reason"])
        # 대체 없이 실패하면 추출 오류
        failed = self.run_worker(PUBLIC_DWG, "no_fallback", "--dwg-backend", "oda", "--oda-converter", fake_oda)
        self.assertEqual((failed["status"], failed["error_code"]), ("error", ""))


#######################################################################################################
# 서버 쪽 (오류 코드 · 근거 · processing.cad · 트리아지)
#######################################################################################################
class ServerSideTest(unittest.TestCase):

    def test_worker_error_code_passed(self):   # US1-2 · US4-3
        from src.cad.cad_classifier import map_extract_error
        from src.cad.cad_extractor import ERROR_WORKER_FAILED, ERROR_WORKER_TIMEOUT
        code, message = map_extract_error(ERROR_WORKER_FAILED, {"error": NONE_MESSAGE, "error_code": "UNSUPPORTED_FORMAT"})
        self.assertEqual((code, message), ("UNSUPPORTED_FORMAT", NONE_MESSAGE))
        code, _ = map_extract_error(ERROR_WORKER_FAILED, {"error": "DWG 변환 실패", "error_code": ""})
        self.assertEqual(code, "EXTRACTION_ERROR")
        code, _ = map_extract_error(ERROR_WORKER_TIMEOUT, {"error": "시간 초과", "error_code": "UNSUPPORTED_FORMAT"})
        self.assertEqual(code, "EXTRACTION_ERROR")

    def test_build_cad_config_passes_backend(self):   # FR-003
        from src.cad.cad_extractor import build_cad_config
        cad_cfg = build_cad_config({"CAD": {"DWG_BACKEND": "Preview", "DWG_FALLBACK": "preview", "ODA_CONVERTER": "/x/oda",
                                            "PREVIEW_MIN_PX": 256}})
        self.assertEqual((cad_cfg["dwg_backend"], cad_cfg["dwg_fallback"], cad_cfg["oda_converter"], cad_cfg["preview_min_px"]),
                         ("preview", "preview", "/x/oda", 256))
        self.assertEqual(build_cad_config({})["dwg_backend"], "libredwg")

    def test_preview_detail_and_processing(self):   # US4-1 · US4-5 근거 문구
        import src.cad.cad_classifier as classifier_module
        cad_result = {"status": "success", "format": "dwg", "kind": "2d", "texts": [], "content_chars": 0,
                      "llm_text": "[CAD 도면]", "image_path": __file__, "work_dir": "",
                      "meta": {"dwg_backend": "oda", "dwg_source": SOURCE_PREVIEW, "preview_px": [180, 90],
                               "preview_format": "BMP", "fallback_reason": "oda 변환 실패: 없음"}}
        seen_text:list = []

        def fake_combined(vlm_classifier, image_path, llm_text, max_chars):
            seen_text.append(llm_text)
            return {"source": "vlm_combined", "grade": "secure", "code": "S", "confidence": 0.9,
                    "probs": {"critical": 0.05, "secure": 0.9, "open": 0.05}, "primary_reason": "r", "detail": "d",
                    "keywords": []}, ""

        saved = (classifier_module.extract_cad, classifier_module.judge_with_vlm_combined, classifier_module.remove_cad_work_dir)
        classifier_module.extract_cad = lambda path, settings: (cad_result, 0)
        classifier_module.judge_with_vlm_combined = fake_combined
        classifier_module.remove_cad_work_dir = lambda cad_result, settings: None
        try:
            outcome, error_code, _ = classifier_module.classify_cad(
                path="/a/도면.dwg", settings={"CAD": {"VLM_MODE": "combined"}}, llm_classifier=None, vlm_classifier=object())
        finally:
            classifier_module.extract_cad, classifier_module.judge_with_vlm_combined, classifier_module.remove_cad_work_dir = saved
        self.assertEqual(error_code, "")
        self.assertIn("DWG 내장 미리보기(저해상도 180×90px BMP)로 판정 — 도각 세부는 확인 못 함", outcome["detail"])
        self.assertIn("DWG 변환기 대신 미리보기 사용 (oda 변환 실패", outcome["detail"])
        self.assertEqual(outcome["cad"]["dwg_source"], SOURCE_PREVIEW)
        self.assertEqual(outcome["cad"]["preview_px"], [180, 90])
        self.assertTrue(seen_text[0].startswith("[알림] 이 그림은 DWG 파일 안에 저장된 저해상도 미리보기(180×90px)"))

    def test_low_resolution_triage(self):   # US4-4
        from src.server.triage import decide_review_status, REASON_LOW_RES_PREVIEW
        sure = {"critical": 0.01, "secure": 0.98, "open": 0.01}
        review = decide_review_status(code="S", probs=sure, request_id="r1", triage_settings={"SAMPLE_RATE": 0.0},
                                      low_resolution=True)
        self.assertEqual((review["review_status"], review["review_reason"]), ("needs_review", REASON_LOW_RES_PREVIEW))
        review = decide_review_status(code="S", probs=sure, request_id="r1", triage_settings={"SAMPLE_RATE": 0.0})
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_is_low_resolution_preview(self):
        import src.server.app as app_module
        from src.server.schemas import ClassifyResponse, ClassifyResult, ProcessingInfo, Rationale, Status
        saved_loader = app_module._load_settings
        app_module._load_settings = lambda: {"CAD": {"PREVIEW_MIN_PX": 300}}
        try:
            def make(cad_info):
                return ClassifyResponse(request_id="r", source_type="cad", input_path="/a.dwg", status=Status.SUCCESS,
                                        result=ClassifyResult(label="secure", code="S", confidence=0.9,
                                                              probs={"critical": 0.05, "secure": 0.9, "open": 0.05},
                                                              rationale=Rationale(primary_reason="r"),
                                                              processing=ProcessingInfo(cad=cad_info)),
                                        error=None, elapsed_ms=1)
            self.assertTrue(app_module._is_low_resolution_preview(make({"dwg_source": SOURCE_PREVIEW, "preview_px": [852, 280]})))
            self.assertFalse(app_module._is_low_resolution_preview(make({"dwg_source": SOURCE_PREVIEW, "preview_px": [852, 448]})))
            self.assertFalse(app_module._is_low_resolution_preview(make({"dwg_source": SOURCE_LIBREDWG})))
            self.assertFalse(app_module._is_low_resolution_preview(make(None)))
        finally:
            app_module._load_settings = saved_loader

    def test_models_has_converter_status(self):   # FR-004 · US1-3
        import src.server.app as app_module
        saved_loader = app_module._load_settings
        settings = dict(saved_loader())
        settings["CAD"] = dict(settings.get("CAD") or {}, DWG_BACKEND="oda", ODA_CONVERTER="")
        app_module._load_settings = lambda: settings
        try:
            app_module.urllib.request.urlopen = _refuse   # 모델 서버에 실제로 묻지 않게
            response = app_module.models()
        finally:
            app_module._load_settings = saved_loader
            app_module.urllib.request.urlopen = _REAL_URLOPEN
        self.assertEqual((response.cad_dwg_converter["backend"], response.cad_dwg_converter["available"]), ("oda", False))


import urllib.request   # noqa: E402
_REAL_URLOPEN = urllib.request.urlopen


def _refuse(*args, **kwargs):
    raise OSError("시험: 모델 서버 연결 안 함")


if __name__ == "__main__":
    unittest.main()
