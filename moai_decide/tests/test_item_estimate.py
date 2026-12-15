#----------------------------------------------------------------------
# 세부 호수 추정(src/classifier/item_estimator.py) 단위 시험 — VLM 없이 가짜 응답으로
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_item_estimate -v
#----------------------------------------------------------------------

import math
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.classifier import item_estimator
from src.classifier.item_estimator import ItemEstimator, apply_item_estimate
from src.policy.policy_loader import load_policy

POLICY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "cso_policy.yaml")


#------------------------------------------------------------------
# 가짜 VLM 응답 => 첫 토큰 후보표 {토큰: 확률}
#------------------------------------------------------------------
def fake_response(token_probs:dict) -> dict:
    top:list = []
    for token, prob in token_probs.items():
        top.append({"token": token, "logprob": math.log(prob)})
    return {"choices": [{"logprobs": {"content": [{"token": top[0]["token"], "top_logprobs": top}]}}]}


class ItemEstimatorTest(unittest.TestCase):

    def setUp(self):
        self.policy, error = load_policy(POLICY_PATH)
        self.assertEqual(error, 0)
        self.estimator = ItemEstimator(policy=self.policy, vlm_base_url="http://fake:8085", vlm_model="fake-model")

    def test_prompt_has_only_grade_items(self):
        prompt, numbers = self.estimator.build_prompt(grade="secure", text="협력사 단가표", kind="문서")
        self.assertEqual(numbers, ["5", "6", "7", "8"])
        self.assertIn("7: 법인·단체·개인의 경영상·영업상 비밀", prompt)
        self.assertNotIn("\n2: ", prompt)                        # C 의 호는 보기에 없음
        self.assertTrue(prompt.endswith("Answer with one number (5/6/7/8):"))
        prompt, numbers = self.estimator.build_prompt(grade="critical", text="x", kind="문서")
        self.assertEqual(numbers, ["1", "2", "3", "4"])

    def test_long_text_is_cut(self):
        self.estimator.max_text_chars = 10
        prompt, _ = self.estimator.build_prompt(grade="secure", text="가" * 50, kind="문서")
        self.assertIn("가" * 10 + " …(뒤 생략)", prompt)
        self.assertNotIn("가" * 11, prompt)

    def test_open_is_skipped(self):
        self.assertEqual(self.estimator.estimate(grade="open", text="x", kind="문서")["status"], "skipped")

    def test_estimate_merges_variants_and_summarizes(self):
        # '7' 과 ' 7' 은 같은 답 → 합침. 6 은 0.04 라 요약에서 빠짐(최소 0.15)
        # 8 은 후보표에 없어서 후보표의 가장 낮은 값(A 의 0.001)으로 채워짐 (등급 판정 score() 와 같은 규칙)
        response = fake_response({"7": 0.6, " 7": 0.2, "5": 0.15, "6": 0.04, "A": 0.001})
        with mock.patch.object(item_estimator, "_post", return_value=response) as fake_post:
            estimate = self.estimator.estimate(grade="secure", text="단가표", kind="문서", image_b64="AAAA")
        self.assertEqual(estimate["status"], "success")
        self.assertEqual(estimate["top_item"], "7")
        self.assertAlmostEqual(estimate["items"][0]["prob"], 0.8 / 0.991, places=3)
        self.assertEqual(estimate["summary"], "7호 81% · 5호 15%")
        self.assertIn("8", estimate["missing"])                   # 후보표에 없던 호
        body = fake_post.call_args[0][1]
        self.assertEqual(body["max_tokens"], 1)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["messages"][1]["content"][1]["type"], "image_url")   # 그림이 함께 감

    def test_estimate_error_is_reported(self):
        with mock.patch.object(item_estimator, "_post", side_effect=RuntimeError("연결 안 됨")):
            estimate = self.estimator.estimate(grade="secure", text="x", kind="문서")
        self.assertEqual(estimate["status"], "error")
        self.assertIn("연결 안 됨", estimate["error"])


class ApplyItemEstimateTest(unittest.TestCase):

    def test_replaces_not_estimated_phrase(self):
        primary = "secure 등급 — 제9조 5~8호 범위 (세부 호수는 판정하지 않음)"
        estimate = {"status": "success", "summary": "7호 82%", "top_item": "7", "items": [{"item": "7", "prob": 0.82}]}
        new_primary, detail, top, items = apply_item_estimate(primary_reason=primary, detail="근거", estimate=estimate)
        self.assertEqual(new_primary, "secure 등급 — 제9조 5~8호 범위 (세부 호수 추정: 7호 82% — 참고용, 등급 판정과 별개)")
        self.assertEqual(detail, "근거")
        self.assertEqual(top, "7")
        self.assertEqual(items, [{"item": "7", "prob": 0.82}])

    def test_appends_when_phrase_missing(self):
        estimate = {"status": "success", "summary": "2호 99%", "top_item": "2", "items": []}
        primary, detail, top, _ = apply_item_estimate(primary_reason="이미지 분석: 전차", detail="근거", estimate=estimate)
        self.assertEqual(primary, "이미지 분석: 전차")
        self.assertEqual(detail, "근거 | 세부 호수 추정(참고용): 2호 99%")

    def test_error_and_none(self):
        primary, detail, top, items = apply_item_estimate("p", "d", {"status": "error", "error": "세부 호수 추정 실패: x"})
        self.assertEqual((primary, detail, top, items), ("p", "d | 세부 호수 추정 실패: x", "", []))
        self.assertEqual(apply_item_estimate("p", "d", None), ("p", "d", "", []))
        self.assertEqual(apply_item_estimate("p", "d", {"status": "skipped"}), ("p", "d", "", []))


class ServerWiringTest(unittest.TestCase):

    def test_video_material(self):
        import src.server.app as app_module
        material = app_module.build_video_material(
            video_title="훈련 영상", mosaic_description="전차 여러 대",
            scene_details=[{"description": "포 사격"}, {"description": ""}],
            transcript=[{"text": "사격 개시"}, {"text": "명중"}],
        )
        self.assertEqual(material, "[제목] 훈련 영상\n[전체 장면] 전차 여러 대\n[장면 1] 포 사격\n[대사] 사격 개시 명중")

    def test_run_item_estimate_skips_open_and_disabled(self):
        import src.server.app as app_module
        fake = mock.Mock()
        fake.estimate.return_value = {"status": "success"}
        with mock.patch.object(app_module, "_g_item_estimator", fake):
            self.assertIsNone(app_module._run_item_estimate(grade="open", text="x", kind="문서"))
            self.assertEqual(app_module._run_item_estimate(grade="secure", text="x", kind="문서"), {"status": "success"})
        with mock.patch.object(app_module, "_g_item_estimator", None):
            self.assertIsNone(app_module._run_item_estimate(grade="secure", text="x", kind="문서"))


if __name__ == "__main__":
    unittest.main()
