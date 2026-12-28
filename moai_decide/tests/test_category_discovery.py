#----------------------------------------------------------------------
# MD-035 새 문서 범주 찾기 시험 — 모델 · 임베딩 서버 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_category_discovery
#----------------------------------------------------------------------

import hashlib
import json
import os
import sqlite3
import sys
import unittest
from array import array
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from fastapi import HTTPException                                                              # noqa: E402

import src.server.app as app_module                                                            # noqa: E402
import src.server.category_discovery as discovery_module                                       # noqa: E402
from src.policy.criteria_draft.llm import LocalModel, ModelError                               # noqa: E402
from src.server.category_discovery import clean_draft_text, is_unassigned, merge_discovery_settings, parse_draft   # noqa: E402
from src.server.detectors import file_fingerprint                                              # noqa: E402
from src.server.schemas import DiscoveryRunRequest, ProposalFeedbackRequest, ProposalRegisterRequest   # noqa: E402
from tests.make_discovery_samples import make_records, score_proposals                         # noqa: E402
from tests.test_detectors import DetectorTestBase, spread                                      # noqa: E402

LABEL_OF = {"C": "critical", "S": "secure", "O": "open"}
SECRET_LINE = "원문에만 있는 문장 가나다라"      # 응답 · DB 에 나오면 안 되는 글


def taxonomy_result(unassigned:bool = True, prob:float = 0.9, name:str = "custom") -> dict:
    chosen = "NONE" if unassigned else "det_900"
    return {"status": "success", "taxonomy": name, "unassigned": unassigned, "levels": [{"chosen": chosen, "probs": {chosen: prob}}]}


class DiscoveryTest(DetectorTestBase):

    def setUp(self):
        super().setUp()
        self.db_path = os.path.join(self.temp_dir, "cluster.db")
        self.settings["CLUSTER"] = {"DB_PATH": self.db_path, "SIM_THRESHOLD": 0.7, "MIN_SIZE": 5, "EMBED_MODEL": "m"}
        self.settings["DISCOVERY"] = {"ENABLED": True}
        self.service = app_module._g_discovery
        self.prompts:list = []
        self.answer = lambda prompt: [{"name": self.name_of(prompt), "description": "설명", "keywords": ["가", "나"], "exclude": ["다"]}]

        def fake_generate(_model, prompt:str, max_tokens:int = 0):
            self.prompts.append(prompt)
            return self.answer(prompt)
        patcher = mock.patch.object(LocalModel, "generate_json", fake_generate)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.count = 0

    # 대표 글의 첫 낱말로 이름을 짓는 가짜 모델
    def name_of(self, prompt:str) -> str:
        return prompt.split("[문서 1]\n", 1)[1].split()[0] + " 문서"

    # 판정 결과 하나를 파일 · 결과 DB · 벡터로 넣는다. topic 이 같으면 벡터가 가깝다
    def add(self, topic:int, word:str, grade:str = "S", taxonomy:dict = None, embed:bool = True, doc_id:str = None, noise:float = 0.1, **extra) -> str:
        self.count += 1
        path = os.path.join(self.temp_dir, f"문서_{self.count}.txt")
        text = f"{word} {SECRET_LINE} 번호 {self.count} 이 글은 시험에 쓰는 지어낸 글입니다."
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(text)
        request_id = f"r{self.count}"
        result = {"grade": LABEL_OF[grade], "code": grade, "label": LABEL_OF[grade], "confidence": 0.9, "probs": {}, "rationale": {},
                  "taxonomy_result": taxonomy_result() if taxonomy is None else taxonomy}
        self.store.save_result({"request_id": request_id, "source_type": "document", "input_path": path, "status": "success", "result": result, "processing": {}},
                               batch_id="b1", doc_id=doc_id, content_sha256=hashlib.sha256(text.encode()).hexdigest(), **extra)
        if embed:
            vector = array("f", [0.0] * 40)
            vector[topic] = 1.0
            vector[10 + self.count % 30] = noise
            length = sum(value * value for value in vector) ** 0.5
            app_module._g_cluster.store().save_embedding(request_id=request_id, model="m", vector=array("f", [value / length for value in vector]))
        return request_id

    def add_group(self, topic:int, word:str, count:int = 6, **values) -> list:
        return [self.add(topic, word, **values) for _ in range(count)]

    def run_discovery(self, **values) -> dict:
        return self.service.run(request=DiscoveryRunRequest(**{"taxonomy": "custom", "batch_id": "b1", **values}), actor="kim")

    def error_code(self, func, *args, **kwargs) -> int:
        with self.assertRaises(HTTPException) as context:
            func(*args, **kwargs)
        return context.exception.status_code

    # 결과 DB 의 모든 줄 (바뀌지 않았는지 견주려고)
    def result_rows(self) -> list:
        connection = sqlite3.connect(self.store.db_path)
        rows = connection.execute("SELECT * FROM classify_results ORDER BY id").fetchall()
        connection.close()
        return rows

    #==============================================================
    # 설정 · 대상 고르기
    #==============================================================
    def test_settings_follow_others(self):
        merged = merge_discovery_settings({"TAXONOMY": {"MIN_PROB": 0.4}, "CLUSTER": {"SIM_THRESHOLD": 0.6, "MIN_SIZE": 7}, "DISCOVERY": {"LOW_PROB": None}})
        self.assertEqual((0.4, 0.6, 7, False), (merged["LOW_PROB"], merged["SIM_THRESHOLD"], merged["MIN_SIZE"], merged["ENABLED"]))
        self.assertEqual(0.5, merge_discovery_settings({"DISCOVERY": {"LOW_PROB": 0.5}})["LOW_PROB"])

    def test_is_unassigned(self):
        self.assertTrue(is_unassigned(taxonomy_result(), "custom", 0.35))
        self.assertFalse(is_unassigned(taxonomy_result(unassigned=False, prob=0.45), "custom", 0.35))
        self.assertTrue(is_unassigned(taxonomy_result(unassigned=False, prob=0.45), "custom", 0.5))
        for value in [None, {}, {"status": "error", "taxonomy": "custom"}, taxonomy_result(name="다른것")]:
            self.assertFalse(is_unassigned(value, "custom", 0.35))

    def test_targets_use_latest_result(self):
        self.add_group(0, "점검")
        self.add(0, "점검", taxonomy=taxonomy_result(unassigned=False))       # 분류된 문서
        self.add(0, "점검", taxonomy={})                                       # 등급 판정만 한 문서
        self.add(0, "점검", doc_id="d1")
        self.add(0, "점검", doc_id="d1", taxonomy=taxonomy_result(unassigned=False))   # 다시 판정해 분류됨
        self.assertEqual(6, self.run_discovery()["target_count"])

    #==============================================================
    # US1
    #==============================================================
    def test_run_and_read_again(self):
        self.add_group(0, "점검", 7)
        self.add_group(1, "출장", 6, grade="O")
        self.add(2, "외톨이")
        before = self.result_rows()
        run = self.run_discovery()
        self.assertEqual((14, 0, 1, []), (run["target_count"], run["missing_embedding"], run["leftover_count"], run["warnings"]))
        self.assertEqual([("점검 문서", 7, "S", {"S": 7}), ("출장 문서", 6, "O", {"O": 6})],
                         [(item["name"], item["size"], item["suggested_grade"], item["grade_counts"]) for item in run["proposals"]])
        self.assertEqual(3, len(run["proposals"][0]["representatives"]))
        self.assertEqual(run, self.service.get_run(run["run_id"]))
        self.assertEqual(before, self.result_rows())                           # SC-003
        # 글이 응답 · DB 어디에도 없음 (모델에 보낸 글에는 있음)
        self.assertIn(SECRET_LINE, self.prompts[0])
        self.assertNotIn(SECRET_LINE, json.dumps(run, ensure_ascii=False))
        with open(self.db_path, "rb") as db_file:
            self.assertNotIn(SECRET_LINE.encode("utf-8"), db_file.read())

    def test_representatives_are_nearest_to_center(self):
        far_ids = [self.add(0, "먼것", noise=0.6) for _ in range(3)]
        near_ids = [self.add(0, "가까운것", noise=0.01) for _ in range(4)]
        proposal = self.run_discovery()["proposals"][0]
        self.assertTrue(set(proposal["representative_ids"]) <= set(near_ids))
        self.assertEqual(set(far_ids), set(proposal["member_ids"][-3:]))

    def test_nothing_similar(self):
        for topic in range(6):
            self.add(topic, "글")
        run = self.run_discovery()
        self.assertEqual(([], "묶일 만큼 비슷한 문서가 없습니다."), (run["proposals"], run["message"]))
        self.assertIn("없습니다", self.run_discovery(batch_id="없는것")["message"])

    def test_critical_text_is_not_sent(self):
        self.add_group(0, "극비", 4, grade="C")
        self.add_group(0, "일반", 3)
        proposal = self.run_discovery()["proposals"][0]
        self.assertNotIn("극비", self.prompts[0])
        self.assertEqual((["HAS_C_MEMBERS"], "C"), (proposal["warnings"], proposal["suggested_grade"]))

    def test_all_critical_has_no_name(self):
        self.add_group(0, "극비", 6, grade="C")
        proposal = self.run_discovery()["proposals"][0]
        self.assertEqual([], self.prompts)
        self.assertEqual(("", {"HAS_C_MEMBERS", "FEW_SAMPLES", "NAMING_FAILED"}), (proposal["name"], set(proposal["warnings"])))
        self.assertEqual(3, len(proposal["representative_ids"]))               # 사람이 열어 볼 문서는 알려 줌
        self.assertEqual(400, self.error_code(self.service.register, proposal["proposal_id"], ProposalRegisterRequest(), "kim"))

    def test_naming_failures_do_not_stop_run(self):
        self.add_group(0, "점검")

        def raise_error(_prompt):
            raise ModelError("모델 요청 실패")
        for answer in [lambda _prompt: None, lambda _prompt: ["글"], lambda _prompt: [{"name": ""}], raise_error]:
            self.answer = answer
            self.assertEqual(["NAMING_FAILED"], self.run_discovery()["proposals"][0]["warnings"])

    def test_draft_has_no_personal_values(self):
        self.assertEqual("연락처 ○○ 로", clean_draft_text("연락처 010-1234-5678\n로", 100))
        self.assertIsNone(parse_draft([{"name": "010-1234-5678 기록"}]))
        draft = parse_draft([{"name": "가" * 50, "keywords": ["가", "가", 3, "010-1234-5678"] + [str(n) for n in range(20)], "exclude": "글"}])
        self.assertEqual((20, 8, []), (len(draft["name"]), len(draft["keywords"]), draft["exclude"]))

    def test_duplicate_name(self):
        self.add_group(0, "점검", 7)
        self.add_group(1, "점검", 6)
        self.assertEqual([[], ["DUPLICATE_NAME"]], [item["warnings"] for item in self.run_discovery()["proposals"]])
        self.register(name="점검 문서")
        self.assertEqual(["DUPLICATE_NAME"], self.run_discovery()["proposals"][0]["warnings"])

    def test_changed_or_missing_original_is_skipped(self):
        ids = self.add_group(0, "점검", 5)
        paths = {request_id: self.store.get_result(request_id)["input_path"] for request_id in ids}
        os.remove(paths[ids[0]])
        with open(paths[ids[1]], "w", encoding="utf-8") as text_file:
            text_file.write("바뀐글 " * 20)
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.temp_dir]
        proposal = self.run_discovery()["proposals"][0]
        self.assertEqual(set(ids[2:]), set(proposal["representative_ids"]))
        self.assertNotIn("바뀐글", self.prompts[0])
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = ["/없는폴더"]            # 허용 폴더 밖이면 읽지 않음
        self.assertIn("NAMING_FAILED", self.run_discovery()["proposals"][0]["warnings"])

    def test_missing_embedding_and_backfill(self):
        self.add_group(0, "점검", 6, embed=False)
        run = self.run_discovery()
        self.assertEqual((6, ["MISSING_EMBEDDING"], []), (run["missing_embedding"], run["warnings"], run["proposals"]))
        self.assertIn("backfill", run["message"])
        embedder = mock.Mock()
        embedder.embed.side_effect = lambda text: array("f", [1.0, 0.0])
        with mock.patch.object(app_module._g_cluster, "embedder", return_value=embedder):
            run = self.run_discovery(backfill=True)
        self.assertEqual((0, 1), (run["missing_embedding"], len(run["proposals"])))

    def test_refusals(self):
        self.assertEqual(400, self.error_code(self.service.run, DiscoveryRunRequest(taxonomy="custom"), "kim"))
        for values in [{"taxonomy": " "}, {"since": "어제"}, {"threshold": 0}, {"threshold": 1.5}]:
            self.assertEqual(400, self.error_code(self.run_discovery, **values))
        self.assertEqual(404, self.error_code(self.service.get_run, "없음"))
        self.add_group(0, "점검")
        self.settings["DISCOVERY"]["LLM_BASE_URL"] = "http://8.8.8.8/v1"        # FR-004 공인 주소
        self.assertEqual(400, self.error_code(self.run_discovery))
        self.assertEqual([], self.prompts)
        self.settings["DISCOVERY"] = {"ENABLED": False}
        for func, args in [(self.run_discovery, ()), (self.service.get_run, ("x",)), (self.service.register, ("x", ProposalRegisterRequest(), "kim")),
                           (self.service.feedback, ("x", ProposalFeedbackRequest(verdict="useful"), "kim"))]:
            self.assertEqual(503, self.error_code(func, *args))

    def test_one_run_at_a_time(self):
        with self.service._run_lock:
            self.assertEqual(409, self.error_code(self.run_discovery))

    #==============================================================
    # US2 · US3
    #==============================================================
    def two_proposals(self) -> list:
        self.add_group(0, "점검", 7)
        self.add_group(1, "출장", 6, grade="O")
        self.rule = lambda titles, material: spread(titles, {"점검 문서": 0.9} if "점검" in material and "점검 문서" in titles else {"해당 없음": 0.9})
        return self.run_discovery()["proposals"]

    def test_register_makes_draft_only(self):
        first, _second = self.two_proposals()
        before = (self.result_rows(), file_fingerprint(self.custom_path))
        response = self.service.register(first["proposal_id"], ProposalRegisterRequest(), "kim")
        self.assertEqual(("draft", "S", []), (response["status"], response["default_grade"], response["test"]["warnings"]))
        self.assertEqual((3, 1), (len(response["test"]["positives"]), len(response["test"]["negatives"])))
        self.assertEqual(before, (self.result_rows(), file_fingerprint(self.custom_path)))      # SC-003 : 승인도 등급 변경도 없음
        saved = self.service.store().get_proposal(first["proposal_id"])
        self.assertEqual((response["detector_id"], "kim"), (saved["detector_id"], saved["registered_by"]))
        self.assertEqual(409, self.error_code(self.service.register, first["proposal_id"], ProposalRegisterRequest(), "kim"))

    def test_human_values_win(self):
        _first, second = self.two_proposals()
        request = ProposalRegisterRequest(name="출장 복명서", description="출장 뒤 쓰는 보고", keywords=[], default_grade="S")
        response = self.service.register(second["proposal_id"], request, "kim")
        detector = app_module._detector_store().get(response["detector_id"])
        self.assertEqual(("출장 복명서", "출장 뒤 쓰는 보고", "S"), (detector["name"], detector["description"], detector["default_grade"]))

    def test_over_limit_and_detectors_off(self):
        first, second = self.two_proposals()
        self.settings["TAXONOMY"]["MAX_CHOICES"] = 1
        self.assertEqual(["OVER_LIMIT"], self.service.register(first["proposal_id"], ProposalRegisterRequest(), "kim")["test"]["warnings"])
        self.settings["DETECTORS"]["ENABLED"] = False
        self.assertEqual(503, self.error_code(self.service.register, second["proposal_id"], ProposalRegisterRequest(), "kim"))

    def test_same_name_as_detector_is_409_and_can_retry(self):
        first, _second = self.two_proposals()
        self.register(name="점검 문서")
        self.assertEqual(409, self.error_code(self.service.register, first["proposal_id"], ProposalRegisterRequest(), "kim"))
        self.assertEqual("draft", self.service.register(first["proposal_id"], ProposalRegisterRequest(name="점검 일지"), "kim")["status"])

    def test_feedback(self):
        first, _second = self.two_proposals()
        self.service.feedback(first["proposal_id"], ProposalFeedbackRequest(verdict="mixed"), "lee")
        saved = self.service.get_run(first["run_id"])["proposals"][0]
        self.assertEqual(("mixed", "lee"), (saved["feedback"], saved["feedback_by"]))
        self.assertEqual(400, self.error_code(self.service.feedback, first["proposal_id"], ProposalFeedbackRequest(verdict="좋음"), "lee"))
        self.assertEqual(404, self.error_code(self.service.feedback, "없음", ProposalFeedbackRequest(verdict="useful"), "lee"))

    def test_score(self):
        self.assertEqual(90, len(make_records()))
        report = score_proposals([{"member_ids": ["a", "b", "c", "d"], "name": "n", "size": 4, "warnings": []}], {"a": "가", "b": "가", "c": "가", "d": "", "e": "나"})
        self.assertEqual((0.75, 2, 1, 1), (report["purity_median"], report["categories"], report["found"], report["found_as_one"]))


if __name__ == "__main__":
    unittest.main()
