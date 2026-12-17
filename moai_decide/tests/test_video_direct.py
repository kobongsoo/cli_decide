#----------------------------------------------------------------------
# 동영상 VLM 직접 판정 시험 (VIDEO.JUDGE_MODE — vlm_direct 기본 · scene_text 예전 방식)
# - 실행 : .venv/bin/python -m unittest tests.test_video_direct -v
# - 실제 VLM · 워커 없이 가짜 VLM 분류기 · 가짜 추출 결과로 확인한다.
#----------------------------------------------------------------------

import copy
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module                                         # noqa: E402
from src.classifier.video_direct import (                                   # noqa: E402
    classify_video_direct, merge_video_judge_settings, build_image_note,
    JUDGE_MODE_DIRECT, JUDGE_MODE_SCENE_TEXT, ERROR_NO_MOSAIC, ERROR_VLM_FAILED, TRANSCRIPT_HEADER,
)
from src.server.schemas import ClassifyRequest, Status                      # noqa: E402

# 1x1 PNG (모자이크 대신 쓰는 작은 그림)
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)

PROBS_BY_CODE = {
    "C": {"critical": 0.9, "secure": 0.05, "open": 0.05},
    "S": {"critical": 0.1, "secure": 0.8, "open": 0.1},
    "O": {"critical": 0.02, "secure": 0.03, "open": 0.95},
}
LABEL_BY_CODE = {"C": "critical", "S": "secure", "O": "open"}


#######################################################################################################
# 가짜 VLM 분류기 — 대사에 '대외비' 가 있으면 C, '주민번호' 가 있으면 S, 그 밖은 O
#######################################################################################################
class FakeVlm:

    def __init__(self, fail:bool=False):
        self.calls:list = []      # [{'context_text', 'image_note', 'mime_type'}]
        self.fail = fail          # True 면 실패 응답

    def classify_image_with_rules(self, image_b64, mime_type, context_text="", rules_override=None,
                                  rules_title="이미지 판단 규칙", extra_images=None, image_note=""):
        self.calls.append({"context_text": context_text, "image_note": image_note, "mime_type": mime_type})
        if self.fail:
            return {"status": "error", "error": "가짜 실패"}

        code = "O"
        if "대외비" in context_text:
            code = "C"
        elif "주민번호" in context_text:
            code = "S"
        probs = PROBS_BY_CODE[code]
        return {"status": "success", "code": code, "label": LABEL_BY_CODE[code],
                "confidence": probs[LABEL_BY_CODE[code]], "probs": dict(probs)}


#------------------------------------------------------------------
# 시험용 추출 결과 (모자이크 파일은 임시 폴더에)
#------------------------------------------------------------------
def make_extract(work_dir:str, transcript:list, with_mosaic:bool=True) -> dict:
    mosaic_path = ""
    if with_mosaic:
        mosaic_path = os.path.join(work_dir, "mosaic.png")
        with open(mosaic_path, "wb") as image_file:
            image_file.write(TINY_PNG)
    return {
        "status": "success",
        "work_dir": "",            # 서버가 지우지 않게 (TMP_DIR 밖)
        "mosaic_path": mosaic_path,
        "scenes": [{"index": 0}, {"index": 1}, {"index": 2}],
        "transcript": transcript,
        "video": {"title": ""},
    }


#######################################################################################################
# 설정 합치기
#######################################################################################################
class JudgeSettingsTest(unittest.TestCase):

    def test_default_is_vlm_direct(self):
        self.assertEqual(merge_video_judge_settings(None)["JUDGE_MODE"], JUDGE_MODE_DIRECT)
        self.assertEqual(merge_video_judge_settings({})["DIRECT_CHUNK_CHARS"], 4000)

    def test_scene_text_kept_and_case_ignored(self):
        self.assertEqual(merge_video_judge_settings({"JUDGE_MODE": " Scene_Text "})["JUDGE_MODE"], JUDGE_MODE_SCENE_TEXT)

    def test_unknown_mode_falls_back_to_direct(self):
        self.assertEqual(merge_video_judge_settings({"JUDGE_MODE": "llm_only"})["JUDGE_MODE"], JUDGE_MODE_DIRECT)

    def test_server_settings_default(self):   # 운영 settings.yaml 기본이 vlm_direct
        settings = app_module._load_settings()
        self.assertEqual(merge_video_judge_settings(settings.get("VIDEO"))["JUDGE_MODE"], JUDGE_MODE_DIRECT)

    def test_image_note(self):
        self.assertIn("소리(대사)가 없다", build_image_note(has_transcript=False))
        self.assertIn("2번째 구간", build_image_note(has_transcript=True, chunk_index=1, chunk_count=3))


#######################################################################################################
# classify_video_direct
#######################################################################################################
class ClassifyVideoDirectTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_vdirect_")
        self.settings = merge_video_judge_settings({})

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_no_mosaic_error(self):
        extract = make_extract(self.work_dir, transcript=[], with_mosaic=False)
        outcome, error = classify_video_direct(extract_result=extract, vlm_classifier=FakeVlm(), judge_settings=self.settings)
        self.assertEqual((outcome, error), ({}, ERROR_NO_MOSAIC))

    def test_no_transcript_one_call_image_only(self):
        vlm = FakeVlm()
        extract = make_extract(self.work_dir, transcript=[])
        outcome, error = classify_video_direct(extract_result=extract, vlm_classifier=vlm, judge_settings=self.settings)
        self.assertEqual(error, 0)
        self.assertEqual(len(vlm.calls), 1)
        self.assertEqual(vlm.calls[0]["context_text"], "")
        self.assertEqual(vlm.calls[0]["mime_type"], "image/png")
        self.assertFalse(outcome["has_transcript"])
        self.assertIsNone(outcome["deciding_chunk"])
        self.assertEqual(outcome["code"], "O")
        self.assertTrue(outcome["mosaic_b64"])

    def test_short_transcript_one_call_with_text(self):
        vlm = FakeVlm()
        transcript = [{"start": 0.0, "end": 3.0, "text": "이 영상은 대외비 작전 계획입니다"}]
        outcome, error = classify_video_direct(extract_result=make_extract(self.work_dir, transcript),
                                               vlm_classifier=vlm, judge_settings=self.settings)
        self.assertEqual(error, 0)
        self.assertEqual(len(vlm.calls), 1)
        self.assertTrue(vlm.calls[0]["context_text"].startswith(TRANSCRIPT_HEADER))
        self.assertIn("대외비 작전", vlm.calls[0]["context_text"])
        self.assertEqual((outcome["code"], outcome["label"]), ("C", "critical"))
        self.assertEqual(outcome["probs"], PROBS_BY_CODE["C"])     # 구간 하나 = VLM 확률 그대로
        self.assertIsNone(outcome["combined"])
        self.assertEqual(outcome["deciding_chunk"]["range"], "00:00~00:03")

    def test_long_transcript_chunks_max_grade_noisy_or(self):
        vlm = FakeVlm()
        settings = merge_video_judge_settings({"DIRECT_CHUNK_CHARS": 30})
        transcript = [
            {"start": 0.0, "end": 5.0, "text": "안녕하세요 오늘 회의를 시작하겠습니다"},
            {"start": 5.0, "end": 10.0, "text": "첫 안건은 일정 조정입니다 확인 부탁"},
            {"start": 125.0, "end": 130.0, "text": "다음은 대외비 사항이라 공유 금지입니다"},
        ]
        outcome, error = classify_video_direct(extract_result=make_extract(self.work_dir, transcript),
                                               vlm_classifier=vlm, judge_settings=settings)
        self.assertEqual(error, 0)
        self.assertGreater(len(vlm.calls), 1)
        self.assertEqual(outcome["chunk_count"], len(vlm.calls))
        self.assertIn("구간으로 나눴고", vlm.calls[0]["image_note"])
        self.assertEqual(outcome["code"], "C")                                 # 최고 등급
        self.assertEqual(outcome["deciding_chunk"]["range"], "02:05~02:10")    # 대외비 구간
        self.assertIsNotNone(outcome["combined"])                              # noisy-OR 로 합침
        self.assertGreaterEqual(outcome["probs"]["critical"], 0.9)
        for chunk in outcome["chunks"]:
            self.assertNotIn("text", chunk)                                    # 대사 글은 요약에 없음

    def test_vlm_failure(self):
        transcript = [{"start": 0.0, "end": 3.0, "text": "평범한 안내입니다"}]
        outcome, error = classify_video_direct(extract_result=make_extract(self.work_dir, transcript),
                                               vlm_classifier=FakeVlm(fail=True), judge_settings=self.settings)
        self.assertEqual((outcome, error), ({}, ERROR_VLM_FAILED))


#######################################################################################################
# 서버 _classify_video — 판정 방식 분기
#######################################################################################################
class ServerVideoModeTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_vserver_")
        self.saved = (app_module.extract_video, app_module._g_vlm_classifier, app_module._g_video_classifier,
                      app_module._g_item_estimator, app_module._g_llm_selfcheck)
        app_module._g_item_estimator = None     # 세부 호수 추정은 끔 (VLM 서버 없이)
        app_module._g_llm_selfcheck = None

    def tearDown(self):
        (app_module.extract_video, app_module._g_vlm_classifier, app_module._g_video_classifier,
         app_module._g_item_estimator, app_module._g_llm_selfcheck) = self.saved
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _settings_with_mode(self, mode:str) -> dict:
        settings = copy.deepcopy(app_module._load_settings())
        settings.setdefault("VIDEO", {})["JUDGE_MODE"] = mode
        return settings

    def _run(self, settings:dict, transcript:list):
        extract = make_extract(self.work_dir, transcript)
        app_module.extract_video = lambda source, settings, skip_stt=0: (extract, 0)
        request = ClassifyRequest(source_type="video", path="/tmp/none.mp4")
        with mock.patch.object(app_module, "_load_settings", return_value=settings):
            return app_module._classify_video(request, "rid", 0.0)

    def test_direct_mode_response(self):
        vlm = FakeVlm()
        app_module._g_vlm_classifier = vlm
        app_module._g_video_classifier = None    # 예전 분류기가 없어도 됨
        transcript = [{"start": 0.0, "end": 4.0, "text": "고객 주민번호 목록을 불러드리겠습니다"}]
        response = self._run(self._settings_with_mode("vlm_direct"), transcript)
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(response.result.code, "S")
        self.assertEqual(len(vlm.calls), 1)
        video_info = response.result.processing.video
        self.assertEqual(video_info["judge_mode"], JUDGE_MODE_DIRECT)
        self.assertEqual(video_info["scene_count"], 3)
        self.assertNotIn("text", video_info["deciding_chunk"])
        self.assertIn("판정 방식: VLM 직접 (장면 모자이크 + 대사)", response.result.rationale.detail)
        self.assertEqual(response.result.processing.frames_analyzed, 3)
        names = app_module._used_component_names(response=response, review=None, business_used=False)
        self.assertIn("video_settings", names)

    def test_direct_mode_needs_vlm(self):
        app_module._g_vlm_classifier = None
        response = self._run(self._settings_with_mode("vlm_direct"), [])
        self.assertEqual(response.status, Status.ERROR)
        self.assertEqual(response.error.code, "MODEL_ERROR")
        self.assertIn("VLM", response.error.message)

    def test_scene_text_mode_uses_old_classifier(self):
        app_module._g_vlm_classifier = FakeVlm()
        old_classifier = mock.Mock()
        old_classifier.classify_video.return_value = {
            "status": "success", "final_grade": "secure", "final_code": "S", "final_confidence": 0.8,
            "final_probs": PROBS_BY_CODE["S"], "scene_descriptions": [], "mosaic_description": "",
            "visual": {"grade": "secure"}, "audio": {"grade": "open"}, "integrated": {"grade": "secure"},
            "final_source": "integrated",
        }
        app_module._g_video_classifier = old_classifier
        response = self._run(self._settings_with_mode("scene_text"), [])
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(old_classifier.classify_video.call_count, 1)
        self.assertEqual(len(app_module._g_vlm_classifier.calls), 0)       # 직접 판정은 부르지 않음
        self.assertEqual(response.result.processing.video["judge_mode"], JUDGE_MODE_SCENE_TEXT)
        self.assertIn("화면만", response.result.rationale.detail)


if __name__ == "__main__":
    unittest.main()
