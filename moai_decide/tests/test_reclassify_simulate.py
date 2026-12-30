#----------------------------------------------------------------------
# MD-045 시험 — 정책 · 모델 변경 영향 시뮬레이션 (표본 · 집계 · 저장 없음 · API · 우선순위 · 누출 · 승인)
# - 실행 : cd moai_decide && python3 -m unittest tests.test_reclassify_simulate -v
# - 모델 서버 없이 돈다 (자료 · 정답표 · 가짜 판정기는 make_simulate_samples.py)
#----------------------------------------------------------------------

import copy
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from fastapi import HTTPException                                                              # noqa: E402

from src.policy.policy_loader import load_policy                                                # noqa: E402
from src.policy.policy_version import PolicyRegistry, bundle_version                            # noqa: E402
from src.server import reclassify_simulate as simulate                                          # noqa: E402
from src.server.job_queue import JobStore, JobWorker                                            # noqa: E402
from src.server.result_store import ResultStore                                                 # noqa: E402
from src.server.schemas import ReclassifyRequest, SimulateRequest                               # noqa: E402
from src.server.simulate_store import SimulationStore                                           # noqa: E402
from tests.make_simulate_samples import SECRET_TEXT, FakeSimClassifier, make_samples, truth_of, write_candidate   # noqa: E402

POLICY_PATH = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
RANK = {"C": 3, "S": 2, "O": 1}


def make_row(index:int, grade:str="S", code:str="", ext:str="txt") -> dict:
    return {"request_id": f"r{index:04d}", "grade": grade, "options": {"business_code": code}, "input_path": f"/a/{index}.{ext}"}


#######################################################################################################
# 계산만 (T004 · T006)
#######################################################################################################
class SampleTest(unittest.TestCase):

    def test_proportional_with_minimum(self):
        rows = [make_row(i, "O") for i in range(900)] + [make_row(1000 + i, "S", "A1") for i in range(95)] + [make_row(2000 + i, "C") for i in range(5)]
        sample, strata = simulate.draw_stratified_sample(rows=rows, size=100, min_per_stratum=3, seed=7)
        counts = {stratum["grade"]: stratum["sample"] for stratum in strata}
        self.assertEqual(sum(counts.values()), 100)
        self.assertEqual(len(sample), 100)
        self.assertEqual(counts["C"], 3)                       # 비율로는 0.5건인데 최소 3건
        self.assertAlmostEqual(counts["O"], 88, delta=2)
        again, _ = simulate.draw_stratified_sample(rows=list(reversed(rows)), size=100, min_per_stratum=3, seed=7)
        self.assertEqual([row["request_id"] for row in sample], [row["request_id"] for row in again])   # 행 순서와 상관없음
        other, _ = simulate.draw_stratified_sample(rows=rows, size=100, min_per_stratum=3, seed=8)
        self.assertNotEqual([row["request_id"] for row in sample], [row["request_id"] for row in other])

    def test_small_population_takes_all(self):
        rows = [make_row(i, grade) for i, grade in enumerate("CSO")]
        sample, _ = simulate.draw_stratified_sample(rows=rows, size=10, min_per_stratum=3, seed=1)
        self.assertEqual(len(sample), 3)

    def test_too_many_strata(self):   # 층마다 3건이면 넘침 → 줄이되 높은 등급은 지킴
        rows = []
        for index in range(60):
            grade = "C" if index < 6 else "O"
            rows += [make_row(index * 10 + k, grade, f"B{index}") for k in range(5)]
        sample, strata = simulate.draw_stratified_sample(rows=rows, size=50, min_per_stratum=3, seed=1)
        self.assertEqual(len(sample), 50)
        self.assertTrue(all(stratum["sample"] >= 1 for stratum in strata if stratum["grade"] == "C"))

    def test_unsupported(self):
        self.assertEqual(simulate.unsupported_reason({"source_type": "text", "input_path": ""}), "unsupported_source")
        self.assertEqual(simulate.unsupported_reason({"source_type": "document", "input_path": "HTTPS://a/b.pdf"}), "unsupported_source")
        self.assertEqual(simulate.unsupported_reason({"source_type": "cad", "input_path": "/a.dwg"}), "unsupported_type")
        self.assertEqual(simulate.unsupported_reason({"source_type": "document", "input_path": "/a.txt"}), "")


class CandidateTest(unittest.TestCase):

    def setUp(self):
        self.folder = os.path.realpath(tempfile.mkdtemp(prefix="moai_sim_candidate_"))
        self.candidates = write_candidate(self.folder)
        self.addCleanup(shutil.rmtree, self.folder, True)

    def load(self, name:str, profile:str=""):
        return simulate.load_candidate_policy(name, self.candidates, profile)

    def test_ok_and_version(self):
        policy, sha256, message = self.load("cso_policy_test.yaml")
        self.assertEqual(message, "")
        self.assertIsNotNone(policy)
        version = simulate.candidate_bundle_version({"cso_policy": "sha256:a", "triage": "sha256:t"}, sha256)
        self.assertEqual(version, bundle_version({"cso_policy": sha256, "triage": "sha256:t"}))

    def test_bad_names_and_files(self):
        shutil.copy(POLICY_PATH, os.path.join(self.folder, "밖.yaml"))
        os.symlink(os.path.join(self.folder, "밖.yaml"), os.path.join(self.candidates, "링크.yaml"))
        for name, text in (("깨짐.yaml", "A: [1,"), ("빈칸.yaml", "QUESTION: 1\n"), ("이상.yaml", "QUESTION: 1\nRULES: 3\nLABELS: [critical, secure, open]\n")):
            with open(os.path.join(self.candidates, name), "w", encoding="utf-8") as bad_file:
                bad_file.write(text)
        for name in ("../밖.yaml", os.path.join(self.folder, "밖.yaml"), "링크.yaml", "없음.yaml", "a\\b.yaml", ".yaml", "README.md",
                     "깨짐.yaml", "빈칸.yaml", "이상.yaml"):
            with self.subTest(name=name):
                self.assertNotEqual(self.load(name)[2], "")
        self.assertIn("PROFILE", self.load("cso_policy_test.yaml", profile="trade_secret")[2])

    def test_model_address(self):
        base = simulate.merge_simulate_settings({})
        self.assertEqual(simulate.check_simulate_settings(base), "")
        for url, is_ok in (("http://127.0.0.1:8083", True), ("http://10.0.0.5:1", True), ("http://8.8.8.8:1", False), ("", False), ("ftp://127.0.0.1", False)):
            with self.subTest(url=url):
                message = simulate.check_simulate_settings({**base, "CANDIDATE_MODELS": {"m": {"LLM_BASE_URL": url}}})
                self.assertEqual(message == "", is_ok)


#######################################################################################################
# 저장소 (T008)
#######################################################################################################
class StoreTest(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="moai_sim_store_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.store = SimulationStore(os.path.join(self.folder, "s.db"))

    def make(self, simulation_id:str, count:int=2) -> bool:
        simulation = {"simulation_id": simulation_id, "status": "queued", "candidate": {}, "criteria": {}, "seed": 1, "baseline": "stored",
                      "population": 2, "sample": 2, "stored_version_differs": 0, "strata": [], "excluded": {}, "notes": [],
                      "created_by": "", "created_at": "2026-12-01T00:00:00+00:00"}
        items = [{"source_request_id": f"r{i}", "key_weak": 0, "stratum": "a", "status": "pending", "from_grade": "S"} for i in range(count)]
        return self.store.create(simulation, items)

    def test_one_at_a_time_and_finish(self):
        self.assertTrue(self.make("sim_1"))
        self.assertFalse(self.make("sim_2"))
        self.store.update_item("sim_1", "r0", status="judged", to_grade="O")
        self.assertEqual(self.store.get("sim_1")["status"], "queued")
        self.store.update_item("sim_1", "r1", status="judged", to_grade="O")
        self.assertEqual(self.store.get("sim_1")["status"], "done")
        self.assertTrue(self.make("sim_2"))

    def test_no_estimate_note_only_after_judging(self):   # 도는 중에는 '전체 추정에 넣지 못함' 안내를 하지 않음
        simulation = {"simulation_id": "s", "status": "queued", "candidate": {}, "current_policy_version": "", "criteria": {}, "seed": 1, "baseline": "stored",
                      "population": 1, "sample": 1, "stored_version_differs": 0, "excluded": {}, "notes": [], "created_by": "", "created_at": "", "finished_at": None,
                      "strata": [{"name": "a", "grade": "S", "business_code": "", "ext": "txt", "population": 1, "sample": 1}]}
        item = {"source_request_id": "r0", "doc_key": "d", "key_weak": 0, "stratum": "a", "status": "pending", "from_grade": "S"}
        self.assertEqual(simulate.build_report(simulation, [item], 10)["notes"], [])
        item.update(status="unjudgeable", unjudgeable_reason="missing_source")
        self.assertEqual(len(simulate.build_report(simulation, [item], 10)["notes"]), 1)

    def test_cancelled_is_frozen(self):   # 취소한 뒤 끝난 판정이 집계를 바꾸지 않음
        self.make("sim_1")
        self.assertTrue(self.store.close("sim_1", "cancelled"))
        self.assertFalse(self.store.close("sim_1", "stale"))
        self.store.update_item("sim_1", "r0", status="judged", to_grade="O")
        self.assertEqual({item["status"] for item in self.store.list_items("sim_1")}, {"pending"})

    def test_purge(self):
        self.make("sim_1")
        self.assertEqual(self.store.purge(keep_days=1), 0)   # 돌고 있는 것은 두어야 함
        self.store.close("sim_1", "done")
        with sqlite3.connect(self.store.db_path) as connection:
            connection.execute("UPDATE simulations SET finished_at = '2020-01-01T00:00:00+00:00'")
        self.assertEqual(self.store.purge(keep_days=0), 0)
        self.assertEqual(self.store.purge(keep_days=1), 1)
        self.assertEqual(self.store.list_items("sim_1"), [])


#######################################################################################################
# 서버 흐름 (T011 · T012 · T018 · T022)
#######################################################################################################
class FlowTest(unittest.TestCase):
    COUNT = 1000

    # 결과 DB 1,000건은 한 번만 만들고 시험마다 복사
    @classmethod
    def setUpClass(cls):
        import src.server.app as app_module
        cls.app = app_module
        cls.base_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_sim_base_"))
        cls.registry = PolicyRegistry()
        cls.registry.register_file(name="cso_policy", path=POLICY_PATH)
        cls.truths = make_samples(ResultStore(db_path=os.path.join(cls.base_dir, "base.db")), cls.base_dir, cls.COUNT, cls.registry.version)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_dir, ignore_errors=True)

    def setUp(self):
        import src.server.result_store as store_module
        app_module = self.app
        self.folder = os.path.realpath(tempfile.mkdtemp(prefix="moai_sim_flow_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.db_path = os.path.join(self.folder, "results.db")
        shutil.copy(os.path.join(self.base_dir, "base.db"), self.db_path)
        self.candidates = write_candidate(self.folder)

        self.settings = copy.deepcopy(app_module._load_settings())
        self.settings["SECURITY"].update({"ALLOWED_LOCAL_DIRS": [self.base_dir, self.folder], "API_KEY": ""})
        self.settings["TRIAGE"] = {"ENABLED": True, "SAMPLE_RATE": 0.0}
        for name in ("BUSINESS_GRADE", "TAXONOMY", "ITEM_ESTIMATE"):
            self.settings[name] = {"ENABLED": False}
        self.settings["ASYNC"] = {"ENABLED": True, "MAX_QUEUE": 1000, "MAX_ATTEMPTS": 2, "RETRY_DELAY_SEC": 0}
        self.settings["RECLASSIFY_SIMULATE"] = {"ENABLED": True, "CANDIDATE_DIR": self.candidates, "DB_PATH": os.path.join(self.folder, "sim.db"),
                                                "LIST_LIMIT": 500}
        registry = PolicyRegistry()
        registry.register_file(name="cso_policy", path=POLICY_PATH)
        self.jobs = JobStore(db_path=self.db_path)
        self.results = ResultStore(db_path=self.db_path)
        for target, name, value in ((app_module, "_load_settings", lambda: self.settings), (app_module, "_g_policy_registry", registry),
                                    (app_module, "_g_classifier", FakeSimClassifier(load_policy(POLICY_PATH)[0])),
                                    (app_module, "_g_llm_selfcheck", None), (app_module, "_g_lora_label", ""), (app_module, "_g_job_store", self.jobs),
                                    (app_module, "_g_job_worker", None), (store_module, "_g_result_store", self.results)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = app_module._g_simulate
        self.service.store, self.service.prepared = None, {}
        self.worker = JobWorker(job_store=self.jobs, classify_func=app_module._run_async_job, settings_getter=lambda: self.settings)

    def create(self, **values) -> dict:
        return self.app._g_simulate.create(SimulateRequest(**{"candidate_policy": "cso_policy_test.yaml", "seed": 1, **values}))

    def run_jobs(self):
        while self.worker.process_one():
            pass

    def assert_http(self, status_code:int, function, *arguments, **values):
        with self.assertRaises(HTTPException) as caught:
            function(*arguments, **values)
        self.assertEqual(caught.exception.status_code, status_code, caught.exception.detail)
        return caught.exception.detail

    # 결과 DB 에서 판정과 관련된 표 전부의 내용 (작업 표만 빼고)
    def dump_results(self) -> dict:
        contents:dict = {}
        with sqlite3.connect(self.db_path) as connection:
            for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'classify_jobs'").fetchall():
                contents[table] = connection.execute(f"SELECT * FROM {table}").fetchall()
        return contents

    # 정답표에서 기대값 계산 (리포트 코드와 따로)
    def expected(self, request_ids:list) -> dict:
        matrix = {before: {after: 0 for after in "CSO"} for before in "CSO"}
        expected = {"matrix": matrix, "lowered": set(), "evidence": set(), "manual": 0, "unjudgeable": {"missing_source": 0, "content_changed": 0, "error": 0}}
        for request_id in request_ids:
            truth = self.truths[request_id]
            if truth["state"] in expected["unjudgeable"]:
                expected["unjudgeable"][truth["state"]] += 1
                continue
            before, after = truth["before"], truth["after"]
            if truth["state"] == "manual":
                before = after = "S"
                expected["manual"] += 1
                expected["evidence"].add(request_id)
            matrix[before][after] += 1
            if RANK[after] < RANK[before]:
                expected["lowered"].add(request_id)
            elif before == after and truth["before_item"] != truth["after_item"]:
                expected["evidence"].add(request_id)
        return expected

    def test_report_matches_truth_and_nothing_saved(self):   # SC-001 · SC-002 · SC-005
        before = self.dump_results()
        with mock.patch.object(self.app._g_cluster, "store_embedding") as store_embedding, mock.patch.object(self.app, "_send_zone_alert") as send_alert:
            created = self.create(sample_size=300)
            self.run_jobs()
        store_embedding.assert_not_called()
        send_alert.assert_not_called()
        self.assertEqual(self.dump_results(), before)

        report = self.service.report(created["simulation_id"])
        items = self.service.get_store().list_items(created["simulation_id"])
        expected = self.expected([item["source_request_id"] for item in items])
        self.assertEqual((report["status"], report["dry_run"], report["sample"], report["population"]), ("done", True, 300, self.COUNT))
        self.assertEqual(report["matrix"], expected["matrix"])
        self.assertEqual({row["source_request_id"] for row in report["lowered_items"]}, expected["lowered"])
        self.assertEqual({row["source_request_id"] for row in report["evidence_changed_items"]}, expected["evidence"])
        self.assertEqual(report["unjudgeable"], expected["unjudgeable"])
        self.assertEqual(report["manual_kept"], expected["manual"])
        self.assertEqual(report["excluded"], {"unsupported_source": 2, "unsupported_type": 2})
        for value in (report["lowered"], report["raised"], report["manual_kept"], report["evidence_changed"], *report["unjudgeable"].values()):
            self.assertGreater(value, 0)                       # 시험 자료가 모든 경우를 실제로 담고 있는지
        judged = [item for item in items if item["status"] == "judged"]
        self.assertTrue(all(item["to_probs"] and abs(sum(item["to_probs"].values()) - 1) < 0.01 for item in judged))
        estimated_total = sum(sum(row.values()) for row in report["matrix_estimated"].values())
        self.assertAlmostEqual(estimated_total, self.COUNT, delta=5)

        # 작업 표에 판정 결과가 없고, 글이 어디에도 없음
        with sqlite3.connect(self.db_path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM classify_jobs WHERE json_extract(result_json, '$.result') IS NOT NULL").fetchone()[0], 0)
        with open(self.settings["RECLASSIFY_SIMULATE"]["DB_PATH"], "rb") as database_file:
            database = database_file.read()
        markdown = simulate.report_markdown(report)
        for word in SECRET_TEXT.split():
            self.assertNotIn(word, str(report))
            self.assertNotIn(word, markdown)
            self.assertNotIn(word.encode(), database)
        self.assertIn(f"내려가는 문서 {report['lowered']}건", markdown)

    def test_same_seed_same_sample(self):   # SC-003
        samples = []
        for _ in range(2):
            created = self.create(sample_size=120)
            self.assertEqual(sum(stratum["sample"] for stratum in created["strata"]), 120)
            samples.append([item["source_request_id"] for item in self.service.get_store().list_items(created["simulation_id"])])
            self.service.cancel(created["simulation_id"])
        self.assertEqual(samples[0], samples[1])

    def test_live_job_goes_first(self):   # SC-004
        self.create(sample_size=20)
        self.worker.process_one()
        path = os.path.join(self.base_dir, "원본", "문서0002.txt")
        job, _dedup, _error = self.jobs.enqueue(doc_id="LIVE", source_type="document", path=path, file_hash="sha256:x", options={}, callback_url=None,
                                                priority=1, max_queue=1000)
        self.assertEqual(self.jobs.claim_next()["job_id"], job["job_id"])

    def test_live_request_uses_current_policy(self):   # 시뮬레이션이 도는 중에도 실시간 판정은 지금 기준
        created = self.create(sample_size=20)
        self.worker.process_one()
        from src.server.schemas import ClassifyRequest
        path = os.path.join(self.base_dir, "원본", "문서0001.txt")   # 지금=S 후보=O
        response = self.app._classify_and_save(request=ClassifyRequest(source_type="document", path=path), doc_id="LIVE")
        self.assertEqual(response.result.code, "S")
        self.service.cancel(created["simulation_id"])

    def test_bad_requests(self):
        self.assert_http(400, self.create, candidate_policy=None)
        self.assert_http(400, self.create, candidate_policy="../cso_policy_test.yaml")
        self.assert_http(400, self.create, sample_size=501)
        self.assert_http(400, self.create, sample_size=0)
        self.assert_http(400, self.create, criteria={"grades": ["X"]})
        self.assert_http(400, self.create, criteria={"doc_ids": ["없는 문서"]})
        self.assert_http(400, self.create, candidate_policy=None, candidate_model="없는 모델")
        shutil.copy(POLICY_PATH, os.path.join(self.candidates, "같음.yaml"))
        self.assertIn("같습니다", self.assert_http(400, self.create, candidate_policy="같음.yaml"))
        with self.assertRaises(ValueError):
            SimulateRequest(candidate_policy="a.yaml", llm_base_url="http://8.8.8.8")
        self.create(sample_size=5)
        self.assert_http(409, self.create, sample_size=5)

    def test_queue_room(self):   # 실시간 요청 자리를 남겨 둠
        self.settings["ASYNC"]["MAX_QUEUE"] = 100
        self.assert_http(429, self.create, sample_size=71)
        self.create(sample_size=70)

    def test_disabled(self):
        self.settings["RECLASSIFY_SIMULATE"]["ENABLED"] = False
        self.assert_http(503, self.create)
        self.assert_http(503, self.service.list_recent)
        self.settings["RECLASSIFY_SIMULATE"]["ENABLED"] = True
        with mock.patch.object(self.app, "_g_job_store", None):
            self.assert_http(503, self.create)

    def test_criteria(self):
        created = self.create(sample_size=10, criteria={"grades": ["C"]})
        self.assertEqual({stratum["grade"] for stratum in created["strata"]}, {"C"})
        self.assertEqual(created["population"], 50)

    def test_candidate_changed_is_stale(self):
        created = self.create(sample_size=10)
        self.worker.process_one()
        write_candidate(self.folder, mark="후보정책표시 고침")
        self.run_jobs()
        self.assertEqual(self.service.report(created["simulation_id"])["status"], "stale")

    def test_current_policy_changed_is_stale(self):
        created = self.create(sample_size=10)
        self.app._g_policy_registry.register_settings(name="triage", values={"새": 1})
        self.run_jobs()
        self.assertEqual(self.service.report(created["simulation_id"])["status"], "stale")

    def test_restart_continues(self):
        created = self.create(sample_size=30)
        self.jobs.claim_next()                              # 처리 중에 서버가 꺼졌다고 침
        JobStore(db_path=self.db_path).recover_running()
        self.service.store, self.service.prepared = None, {}
        self.run_jobs()
        report = self.service.report(created["simulation_id"])
        self.assertEqual((report["status"], report["progress"]["pending"]), ("done", 0))

    def test_cancel(self):
        created = self.create(sample_size=30)
        for _ in range(3):
            self.worker.process_one()
        with mock.patch.object(self.app, "_classify_pipeline") as pipeline:
            report = self.service.cancel(created["simulation_id"])
            self.run_jobs()
            pipeline.assert_not_called()
        self.assertEqual(report["status"], "cancelled")
        self.assertEqual(self.service.report(created["simulation_id"])["progress"], report["progress"])
        self.assert_http(409, self.service.cancel, created["simulation_id"])
        self.assert_http(404, self.service.report, "sim_없음")

    def test_rerun_baseline(self):   # 저장된 등급이 옛 기준이라 틀려도, 지금 기준으로 다시 판정한 값과 견줌
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE classify_results SET code = 'C', policy_version = 'sha256:old' WHERE request_id LIKE 'r%' AND manual_override IS NOT 1")
        created = self.create(sample_size=100, baseline="rerun")
        self.assertEqual(self.jobs.count_queued(), created["queued"])   # 작업은 문서마다 하나 (대기열을 두 배로 쓰지 않음)
        self.run_jobs()
        report = self.service.report(created["simulation_id"])
        items = self.service.get_store().list_items(created["simulation_id"])
        self.assertEqual(report["matrix"], self.expected([item["source_request_id"] for item in items])["matrix"])

    def test_candidate_model(self):
        self.settings["RECLASSIFY_SIMULATE"]["CANDIDATE_MODELS"] = {"새모델": {"LLM_BASE_URL": "http://127.0.0.1:1", "LLM_ADAPTER_PATH": ""}}
        candidate_policy = load_policy(os.path.join(self.candidates, "cso_policy_test.yaml"))[0]

        # 새 모델 = 후보처럼 판정하는 판정기
        def fake_classifier(policy, model_entry):
            classifier = FakeSimClassifier(candidate_policy if model_entry else policy)
            classifier.model = "new-llm" if model_entry else "fake-llm"
            return classifier

        with mock.patch.object(self.app, "_simulation_classifier", fake_classifier):
            with mock.patch.object(self.service, "check_model_fn", lambda classifier: (False, "어댑터가 안 붙음")):
                self.assert_http(503, self.create, candidate_policy=None, candidate_model="새모델")
            with mock.patch.object(self.service, "check_model_fn", lambda classifier: (True, "")):
                created = self.create(candidate_policy=None, candidate_model="새모델", sample_size=50)
                self.run_jobs()
        report = self.service.report(created["simulation_id"])
        self.assertEqual(report["candidate"]["models"], {"llm": "new-llm"})
        self.assertGreater(report["progress"]["judged"], 0)
        self.assertGreater(report["lowered"] + report["raised"], 0)

    def test_approval(self):   # US3
        def reclassify(simulation_id=None):
            return self.app.create_reclassify(ReclassifyRequest(doc_ids=["DOC-0002"], simulation_id=simulation_id))
        self.assertEqual(reclassify()["total"], 1)                    # 요구 설정이 꺼져 있으면 예전 그대로
        self.run_jobs()
        self.settings["RECLASSIFY_SIMULATE"]["REQUIRE_FOR_RECLASSIFY"] = True
        self.assert_http(400, reclassify)
        self.assert_http(409, reclassify, "sim_없음")
        simulation_id = self.create(sample_size=5)["simulation_id"]
        self.assert_http(409, reclassify, simulation_id)              # 아직 안 끝남
        self.run_jobs()
        self.assert_http(409, reclassify, simulation_id)              # 후보를 아직 반영하지 않음
        self.app._g_policy_registry.register_file(name="cso_policy", path=os.path.join(self.candidates, "cso_policy_test.yaml"))
        batch = reclassify(simulation_id)
        self.assertEqual(self.results.get_reclassify_batch(batch["batch_id"])["criteria"]["simulation_id"], simulation_id)
        with sqlite3.connect(self.settings["RECLASSIFY_SIMULATE"]["DB_PATH"]) as connection:
            connection.execute("UPDATE simulations SET finished_at = '2026-01-01T00:00:00+00:00'")
        self.assertIn("오래", self.assert_http(409, reclassify, simulation_id))

    def test_http_routes(self):   # 'simulate' 가 배치 ID 로 읽히지 않는지, md 형식
        paths = [route.path for route in self.app.app.routes if getattr(route, "path", "").startswith("/reclassify")]
        self.assertLess(paths.index("/reclassify/simulate"), paths.index("/reclassify/{batch_id}"))


if __name__ == "__main__":
    unittest.main()
