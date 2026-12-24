#----------------------------------------------------------------------
# MD-026 평가셋 생성기 · 측정 도구 시험 (실제 LLM 없이 — 심은 글을 알아보는 가짜 분류기)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_measure_doc_chunks -v
# - 출처 : cli_decide/specs/MD-026-long-doc-chunk-judge/tasks.md (T003 · T017)
#----------------------------------------------------------------------

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "tests"))
sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))

import make_long_doc_samples as sample_maker             # noqa: E402
import measure_doc_chunks as measure_tool                # noqa: E402
from src.classifier.text_chunk_judge import merge_doc_chunk_settings   # noqa: E402


#------------------------------------------------------------------
# 심은 글의 첫 줄이 들어 있으면 그 등급을 내는 가짜 분류기
#------------------------------------------------------------------
class PlantDetector:

    def classify_with_rationale(self, text:str):
        code = "O"
        for expected, plant_text in sample_maker.PLANTS.values():
            if plant_text.split("\n")[0] in text:
                code = expected
        label = {"C": "critical", "S": "secure", "O": "open"}[code]
        probs = {"critical": 0.0, "secure": 0.0, "open": 0.0}
        probs[label] = 1.0
        return {"grade": label, "code": code, "confidence": 1.0, "probs": probs, "rationale": {}}, 0


class MeasureDocChunksTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.work_dir = tempfile.mkdtemp(prefix="md026_measure_")
        cls.data_dir = os.path.join(cls.work_dir, "data")
        cls.rows = sample_maker.make_dataset(out_dir=cls.data_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work_dir, ignore_errors=True)

    def test_dataset_shape(self):
        long_rows = [row for row in self.rows if row["kind"] == "long"]
        short_rows = [row for row in self.rows if row["kind"] == "short"]
        self.assertEqual((len(long_rows), len(short_rows)), (50, 50))
        self.assertTrue(all(row["chars"] <= 1500 for row in short_rows))     # SC-002 대상
        for row in long_rows:
            #-------------------------------------------------------------------
            if row["position"] == "front":
                self.assertLess(row["plant_end"], 1500)
            #-------------------------------------------------------------------
            elif row["position"] != "none":
                self.assertGreaterEqual(row["plant_start"], 1500, row["id"])

    def test_same_dataset_every_time(self):
        second = sample_maker.make_dataset(out_dir=os.path.join(self.work_dir, "second"))
        self.assertEqual(second, self.rows)

    #------------------------------------------------------------------
    # 저장소에 넣어 둔 manifest 와 지금 생성기가 만드는 글이 같아야 함 (측정을 다시 할 때 같은 글인지)
    #------------------------------------------------------------------
    def test_committed_manifest_matches(self):
        with open(os.path.join(sample_maker.DEFAULT_OUT_DIR, "manifest.jsonl"), encoding="utf-8") as manifest_file:
            committed = [json.loads(line) for line in manifest_file]
        self.assertEqual(committed, self.rows)

    def test_measure_with_fake_classifier(self):
        settings = measure_tool.server_app._load_settings()
        samples = measure_tool.load_samples(data_dir=self.data_dir, kinds=["long", "short"])
        detector = PlantDetector()

        def make_judge(chunk_settings):
            return lambda path: measure_tool.judge_direct(path=path, settings=settings, classifier=detector, chunk_settings=chunk_settings)

        conditions = [("끔", make_judge(None)),
                      ("600자", make_judge(merge_doc_chunk_settings({"ENABLED": True, "CHUNK_CHARS": 600, "MAX_CHUNKS": 0})))]
        out_dir = os.path.join(self.work_dir, "out")
        with contextlib.redirect_stdout(io.StringIO()):
            summaries = measure_tool.measure(conditions=conditions, samples=samples, out_dir=out_dir, caps=[10, 1000])

        off, on = summaries["끔"], summaries["600자"]
        self.assertEqual((off["planted"]["exact"], off["after_limit"]["exact"]), (10, 0))   # 끔 = 앞에 심은 것만
        self.assertEqual((on["planted"]["exact"], on["after_limit"]["exact"], on["located"]), (40, 20, 40))
        self.assertEqual((on["false_positives"], on["public_count"]), (0, 10))
        self.assertEqual((on["short_same"]["same"], on["short_same"]["n"]), (50, 50))
        self.assertEqual(on["vs_off_after_limit"]["verdict"], "좋아짐")
        self.assertEqual(on["by_cap"]["1000"]["planted"]["exact"], 40)
        self.assertLess(on["by_cap"]["10"]["planted"]["exact"], 40)          # 상한 10 이면 긴 문서 뒤쪽을 놓침
        with open(os.path.join(out_dir, "results.jsonl"), encoding="utf-8") as results_file:
            saved_text = results_file.read()
        self.assertEqual(len(saved_text.splitlines()), 200)
        self.assertNotIn("시민공원", saved_text)                              # 글 내용은 남기지 않음

        # 이어서 재기 : 모두 끝났으면 한 번도 부르지 않음
        def must_not_call(path):
            raise AssertionError("다시 판정하면 안 됨")
        with contextlib.redirect_stdout(io.StringIO()):
            again = measure_tool.measure(conditions=[("끔", must_not_call), ("600자", must_not_call)], samples=samples,
                                         out_dir=out_dir, caps=[10, 1000], resume=True)
        self.assertEqual(again["600자"]["planted"], on["planted"])

    def test_statistics(self):
        self.assertEqual(measure_tool.percentile([3, 1, 2, 4], 0.5), 2)
        self.assertEqual(measure_tool.percentile([1, 2, 3, 4], 0.95), 4)

        def rows(codes):
            return [{"id": str(index), "code": code, "expected": "S"} for index, code in enumerate(codes)]
        compared = measure_tool.compare_hits(base_rows=rows("OOOOSS"), new_rows=rows("SSSSSS"))
        self.assertAlmostEqual(compared["diff"], 4 / 6)
        self.assertAlmostEqual(compared["p"], 2 / 2 ** 4)
        self.assertEqual(measure_tool.compare_hits(rows("SO"), rows("OS"))["verdict"], "차이 없음")


if __name__ == "__main__":
    unittest.main()
