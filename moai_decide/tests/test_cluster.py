#----------------------------------------------------------------------
# 유사 문서 군집 · 대표 확정 등급 전파 시험 (MD-013) — 실제 모델 · 임베딩 서버 없이
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_cluster -v
# - 출처 : specs/MD-013-similar-doc-clusters (US1~US3 수락 시나리오 · SC-005 · Clarifications)
#----------------------------------------------------------------------
# 확인하는 것 :
#   EmbedderTest     — 내부 주소만 · 서버 꺼짐이면 None · 연속 실패 쉬기
#   StoreTest        — 벡터만 저장 (글 없음), 모델 · 차원이 다른 벡터 제외
#   AlgorithmTest    — 모든 쌍을 잰 결과와 같은 군집, 한 문서 한 군집, MIN_SIZE
#   DecideTest       — max 규칙 · 사람 결정 보존 · 개별 검토에 남길 것
#   ClusterApiTest   — 분류 때 저장(끔 · 켬 · 서버 오류), build · confirm · dry_run · 표본 · revert · 재분류
#----------------------------------------------------------------------

import copy
import math
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
from array import array
from unittest import mock

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "tests"))

from fastapi import HTTPException  # pip install fastapi

import src.classifier.text_embedder as embedder_module
import src.server.app as app_module
import src.server.cluster as cluster_module
import src.server.result_store as result_store_module
from fake_embed_server import FakeEmbedServer
from make_cluster_samples import make_records
from src.classifier.text_embedder import TextEmbedder, is_embed_url_allowed, normalize_vector
from src.server.cluster import build_clusters, choose_samples, decide_member
from src.server.cluster_store import ClusterStore
from src.server.schemas import (ApproveRequest, ClassifyRequest, ClusterBuildRequest, ClusterConfirmRequest,
                                ClusterRevertRequest, ReviewRequest)
from src.server.triage import DEFAULT_TRIAGE_SETTINGS

CLOSED_URL = "http://127.0.0.1:9/v1"    # 아무도 듣지 않는 포트 (바로 접속 실패)
LABEL_OF = {"C": "critical", "S": "secure", "O": "open"}


#------------------------------------------------------------------
# 등급 하나에 확률을 몰아 준 dict
#------------------------------------------------------------------
def make_probs(code:str, top_prob:float=0.96) -> dict:
    probs = {"critical": (1 - top_prob) / 2, "secure": (1 - top_prob) / 2, "open": (1 - top_prob) / 2}
    probs[LABEL_OF[code]] = top_prob
    return probs


#------------------------------------------------------------------
# 결과 한 줄 흉내 (decide_member 시험용)
#------------------------------------------------------------------
def make_row(code:str, final_grade:str="", status:str="auto_confirmed", **values) -> dict:
    row = {"request_id": "r", "code": code, "final_grade": final_grade or code, "review_status": status,
           "review_reason": None, "provisional_grade": None, "manual_override": 0, "pending_grade": None}
    row.update(values)
    return row


#######################################################################################################
class EmbedderTest(unittest.TestCase):

    def test_only_internal_address(self):
        for url in ["http://127.0.0.1:8090/v1", "http://localhost:8090/v1", "http://10.1.2.3/v1", "http://172.16.0.9/v1",
                    "https://192.168.0.5:443/v1", "http://[::1]:8090/v1"]:
            self.assertTrue(is_embed_url_allowed(url)[0], url)
        # 공인 IP · 링크 로컬(메타데이터) · 172.32 (사설 밖) · 감싼 공인 IP · 0.0.0.0 · 다른 스킴 · 빈 값
        for url in ["http://8.8.8.8/v1", "http://169.254.169.254/v1", "http://172.32.0.1/v1", "http://[::ffff:8.8.8.8]/v1",
                    "http://0.0.0.0/v1", "ftp://127.0.0.1/v1", "", "127.0.0.1:8090"]:
            self.assertFalse(is_embed_url_allowed(url)[0], url)

    def test_name_must_resolve_to_internal_only(self):
        mixed_infos = [(2, 1, 6, "", ("10.0.0.1", 80)), (2, 1, 6, "", ("8.8.8.8", 80))]
        with mock.patch.object(embedder_module.socket, "getaddrinfo", return_value=mixed_infos):
            self.assertFalse(is_embed_url_allowed("http://embed.example/v1")[0])
        with mock.patch.object(embedder_module.socket, "getaddrinfo", side_effect=OSError("no name")):
            self.assertFalse(is_embed_url_allowed("http://embed.example/v1")[0])   # 못 풀면 거부

    def test_external_address_never_called(self):
        embedder = TextEmbedder(base_url="http://8.8.8.8/v1", model="m")
        with mock.patch.object(embedder_module.requests, "Session") as session:
            self.assertIsNone(embedder.embed("글"))
            session.assert_not_called()

    def test_embed_and_check(self):
        server = FakeEmbedServer(dim=64)
        server.start()
        self.addCleanup(server.stop)
        embedder = TextEmbedder(base_url=server.base_url, model="bge-m3")
        self.assertEqual(embedder.check(), {"ok": True, "dim": 64, "message": ""})
        vector = embedder.embed("주간 공정회의록")
        self.assertAlmostEqual(sum(value * value for value in vector), 1.0, places=5)   # 크기 1
        self.assertEqual(server.requests[-1], {"model": "bge-m3", "input": ["주간 공정회의록"]})
        self.assertIsNone(embedder.embed("  "))

    def test_failure_returns_none_and_pauses(self):
        embedder = TextEmbedder(base_url=CLOSED_URL, model="m", timeout_sec=1)
        with mock.patch.object(embedder, "_request", wraps=embedder._request) as request:
            for _ in range(5):
                self.assertIsNone(embedder.embed("글"))
            self.assertEqual(request.call_count, embedder_module.FAIL_LIMIT)   # 3번 뒤에는 부르지 않음
        self.assertFalse(embedder.check()["ok"])

    def test_bad_vectors(self):
        for raw_vector in [None, [], [0.0, 0.0], ["a"], [float("nan"), 1.0], [float("inf")], "text"]:
            self.assertIsNone(normalize_vector(raw_vector), raw_vector)


#######################################################################################################
class StoreTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_cluster_store_")
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.store = ClusterStore(db_path=os.path.join(self.work_dir, "sub", "cluster.db"))

    def test_vector_round_trip_and_columns(self):
        self.store.save_embedding(request_id="a", model="m", vector=array("f", [0.5, -0.25]))
        self.assertEqual(self.store.load_vectors(request_ids=["a", "none"], model="m"), {"a": array("f", [0.5, -0.25])})
        conn = sqlite3.connect(self.store.db_path)
        columns = [row[1] for row in conn.execute("PRAGMA table_info(doc_embeddings)")]
        conn.close()
        self.assertEqual(columns, ["request_id", "model", "dim", "vector", "created_at"])   # 글 칸이 없음

    def test_other_model_and_dimension_excluded(self):
        self.store.save_embedding(request_id="a", model="m", vector=array("f", [1.0, 0.0]))
        self.store.save_embedding(request_id="b", model="m", vector=array("f", [1.0, 0.0]))
        self.store.save_embedding(request_id="c", model="m", vector=array("f", [1.0, 0.0, 0.0]))
        self.store.save_embedding(request_id="d", model="other", vector=array("f", [1.0, 0.0]))
        self.assertEqual(sorted(self.store.load_vectors(request_ids=["a", "b", "c", "d"], model="m")), ["a", "b"])


#######################################################################################################
class AlgorithmTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 묶음 여러 개 + 낱개 벡터 (답 : 묶음 번호, 낱개는 -1)
    #------------------------------------------------------------------
    def _make_vectors(self, sizes:list, single_count:int, dim:int=128, noise:float=0.3):
        generator = random.Random(7)
        vectors:list = []
        answers:list = []
        for number, size in enumerate(sizes):
            center = [generator.gauss(0, 1) for _ in range(dim)]
            for _ in range(size):
                vectors.append(normalize_vector([value + generator.gauss(0, noise) for value in center]))
                answers.append(number)
        for _ in range(single_count):
            vectors.append(normalize_vector([generator.gauss(0, 1) for _ in range(dim)]))
            answers.append(-1)
        return vectors, answers

    def test_groups_singles_and_min_size(self):
        vectors, answers = self._make_vectors(sizes=[30, 20, 4], single_count=10)
        clusters = build_clusters(vectors=vectors, threshold=0.8, min_size=5)
        self.assertEqual([len(cluster["members"]) for cluster in clusters], [30, 20])   # 4건짜리는 낱개
        seen:set = set()
        for cluster in clusters:
            groups = {answers[index] for index, _ in cluster["members"]}
            self.assertEqual(len(groups), 1)
            self.assertEqual(cluster["members"][0], (cluster["center"], 1.0))            # 대표가 맨 앞
            for index, similarity in cluster["members"]:
                exact = math.fsum(a * b for a, b in zip(vectors[cluster["center"]], vectors[index]))
                self.assertAlmostEqual(similarity, exact, places=5)
                self.assertGreaterEqual(similarity, 0.8 - 1e-5)
                self.assertNotIn(index, seen)                                            # 한 문서는 한 군집
                seen.add(index)

    # 비트로 거르는 단계가 문턱을 넘는 문서를 빠뜨리지 않는지 : 모든 쌍을 잰 값과 비교
    def test_prefilter_matches_brute_force(self):
        vectors, _ = self._make_vectors(sizes=[40, 40, 40], single_count=40, noise=0.45)
        for threshold in [0.7, 0.8, 0.85]:
            clusters = build_clusters(vectors=vectors, threshold=threshold, min_size=5)
            similarity_of:dict = {}
            for cluster in clusters:
                for index, similarity in cluster["members"]:
                    similarity_of[index] = similarity
            for cluster in clusters:
                own = {index for index, _ in cluster["members"]}
                for index, vector in enumerate(vectors):
                    exact = math.fsum(a * b for a, b in zip(vectors[cluster["center"]], vector))
                    if index in own:
                        self.assertGreaterEqual(exact, threshold - 1e-5)
                    elif exact >= threshold:
                        # 문턱을 넘는데 이 군집에 없으면 반드시 더 가까운 다른 대표에 붙어 있어야 함
                        self.assertGreaterEqual(similarity_of.get(index, -1), exact - 1e-5)

    # 두 대표 모두 문턱을 넘으면 더 가까운 대표에
    def test_nearest_center_wins(self):
        def at(degree:float):
            return array("f", [math.cos(math.radians(degree)), math.sin(math.radians(degree))])
        # 0도에 8건, 40도에 6건, 24도에 1건 : 문턱 cos(30도) — 24도는 0도 대표와도 이어지지만 40도에 더 가까움
        vectors = [at(0)] * 8 + [at(40)] * 6 + [at(24)]
        clusters = build_clusters(vectors=vectors, threshold=math.cos(math.radians(30)), min_size=5)
        self.assertEqual([len(cluster["members"]) for cluster in clusters], [8, 7])
        self.assertIn(14, [index for index, _ in clusters[1]["members"]])

    def test_same_vectors_and_small_input(self):
        vector = normalize_vector([0.1] * 100)
        clusters = build_clusters(vectors=[vector] * 6, threshold=1.0, min_size=5)
        self.assertEqual(len(clusters[0]["members"]), 6)
        self.assertEqual(build_clusters(vectors=[vector] * 4, threshold=0.8, min_size=5), [])
        self.assertEqual(build_clusters(vectors=[], threshold=0.8, min_size=5), [])

    def test_samples_are_stable(self):
        ids = [f"id{number}" for number in range(50)]
        self.assertEqual(len(choose_samples(ids, 0.05)), 3)              # 올림
        self.assertEqual(choose_samples(ids, 0.05), choose_samples(list(reversed(ids)), 0.05))
        self.assertEqual(choose_samples(ids, 0), set())


#######################################################################################################
class DecideTest(unittest.TestCase):

    def _decide(self, row:dict, grade:str="S", is_representative:bool=False) -> dict:
        return decide_member(row=row, grade=grade, is_representative=is_representative, blocked_grades=["C"], reason="사유")

    def test_max_rule(self):
        self.assertEqual(self._decide(make_row("O"))["action"], "raised")
        self.assertEqual(self._decide(make_row("S"))["action"], "unchanged")
        self.assertEqual(self._decide(make_row("C"))["action"], "unchanged")            # 내용이 더 높음
        self.assertEqual(self._decide(make_row("S"), grade="O")["action"], "unchanged")  # US2-2 하향 제안 없음

    def test_raise_is_not_manual_but_representative_is(self):
        plan = self._decide(make_row("O"))["plan"]
        self.assertEqual((plan["final_grade"], plan["new_status"], plan["manual_override"], plan["review_reason"],
                          plan["grade_source"]), ("S", "reviewed", False, "cluster_propagated", "cluster"))
        plan = self._decide(make_row("O"), is_representative=True)["plan"]
        self.assertTrue(plan["manual_override"])

    # 업무 기본등급 등으로 최종 등급이 제안보다 높은 경우 → 늘 승인 대기
    def test_lower_is_pending(self):
        decision = self._decide(make_row("O", final_grade="S"), grade="O")
        self.assertEqual(decision["action"], "pending_downgrade")
        self.assertEqual((decision["plan"]["final_grade"], decision["plan"]["pending_grade"]), ("S", "O"))

    def test_manual_and_pending_untouched(self):
        decision = self._decide(make_row("O", manual_override=1))
        self.assertEqual((decision["action"], decision["plan"]), ("conflict_manual", None))
        self.assertEqual(self._decide(make_row("S", manual_override=1))["action"], "manual_kept")
        self.assertEqual(self._decide(make_row("O", status="pending_approval"))["action"], "conflict_pending")

    def test_representative_with_higher_content(self):
        decision = self._decide(make_row("C"), is_representative=True)
        self.assertEqual((decision["action"], decision["plan"]), ("conflict_representative", None))

    def test_waiting_results(self):
        # 확신이 낮았을 뿐이면 전파로 확인 처리
        low = self._decide(make_row("S", status="needs_review", review_reason="low_confidence", provisional_grade="S"))
        self.assertEqual((low["action"], low["held"], low["plan"]["new_status"]), ("confirmed", False, "reviewed"))
        # C 일 위험이 있으면(잠정 C) S 로 덮지 않고 대기에 남김
        risk = self._decide(make_row("S", status="needs_review", review_reason="underclass_risk_c", provisional_grade="C"))
        self.assertEqual((risk["action"], risk["held"], risk["plan"]), ("unchanged", True, None))
        # 등급은 올리되 대기 · 원래 사유는 그대로
        raised = self._decide(make_row("O", status="needs_review", review_reason="underclass_risk_c", provisional_grade="C"))
        self.assertEqual((raised["action"], raised["held"], raised["plan"]["new_status"]), ("raised", True, "needs_review"))
        self.assertNotIn("review_reason", raised["plan"])
        # O 확정인데 S 일 위험이 있던 것도 남김, 다른 구체적 사유 · 막힌 등급도 남김
        self.assertTrue(self._decide(make_row("O", status="needs_review", review_reason="underclass_risk_s",
                                              provisional_grade="S"), grade="O")["held"])
        self.assertTrue(self._decide(make_row("S", status="needs_review", review_reason="agency_criteria_mismatch"))["held"])
        self.assertTrue(self._decide(make_row("C", status="needs_review", review_reason="low_margin"))["held"])


#######################################################################################################
class ClusterApiTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 임시 결과 DB · 임시 cluster.db · 가짜 분류기 · 가짜 임베딩 서버
    #------------------------------------------------------------------
    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_cluster_"))
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.server = FakeEmbedServer()
        self.server.start()
        self.addCleanup(self.server.stop)

        self.settings = copy.deepcopy(app_module._load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["TRIAGE"] = dict(DEFAULT_TRIAGE_SETTINGS)
        self.settings["TRIAGE"]["SAMPLE_RATE"] = 0.0
        self.settings["CLUSTER"].update({"EMBED_ENABLED": True, "EMBED_URL": self.server.base_url, "SAMPLE_RATE": 0.0,
                                         "DB_PATH": os.path.join(self.work_dir, "cluster.db")})

        self.result_store = result_store_module.ResultStore(db_path=os.path.join(self.work_dir, "results.db"))
        self.classifier = mock.Mock()
        self.classifier.model = "fake-model"
        self.classifier.classify_with_rationale.side_effect = self._fake_classify
        for target, name, value in [(result_store_module, "_g_result_store", self.result_store),
                                    (app_module, "_load_settings", lambda: self.settings),
                                    (app_module, "_g_classifier", self.classifier),
                                    (app_module, "_g_item_estimator", None)]:
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = app_module._g_cluster

    # 글 끝의 'GRADE S 0.96' 을 판정으로 씀
    def _fake_classify(self, text:str):
        code, top_prob = "O", 0.96
        for line in text.splitlines():
            if line.startswith("GRADE "):
                code, top_prob = line.split()[1], float(line.split()[2])
        return {"grade": LABEL_OF[code], "code": code, "confidence": top_prob, "probs": make_probs(code, top_prob),
                "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "O", "keywords": []}}, 0

    #------------------------------------------------------------------
    # 문서 하나 분류
    #------------------------------------------------------------------
    def _classify(self, name:str, text:str, code:str="O", top_prob:float=0.96, batch_id:str="b1"):
        path = os.path.join(self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(f"{text}\nGRADE {code} {top_prob}\n")
        response = app_module._classify_and_save(request=ClassifyRequest(source_type="document", path=path), batch_id=batch_id)
        self.assertEqual(response.status.value, "success")
        return response

    # 같은 양식 문서 여러 건 (번호만 다름)
    def _classify_form(self, codes:list, form:str="주간 공정회의록 사업명 도로 정비 공정 계획 대비 정상 진행 자재 반입 안전 교육") -> list:
        request_ids:list = []
        for number, code in enumerate(codes):
            request_ids.append(self._classify(name=f"{form[:2]}_{number}.txt", text=f"{form} 제{number}호", code=code).request_id)
        return request_ids

    def _build(self, **values) -> dict:
        if not values:
            values = {"batch_id": "b1"}
        return self.service.build(ClusterBuildRequest(**values))

    def _confirm(self, cluster:dict, grade:str, **values) -> dict:
        ids = values.pop("representative_ids", [member["request_id"] for member in cluster["representatives"]])
        return self.service.confirm(cluster_id=cluster["id"], actor="kim",
                                    request=ClusterConfirmRequest(grade=grade, representative_ids=ids, **values))

    def _error_code(self, func, *args, **kwargs) -> int:
        with self.assertRaises(HTTPException) as context:
            func(*args, **kwargs)
        return context.exception.status_code

    # 한 군집에 있는 결과들의 최종 등급
    def _grades(self, request_ids:list) -> list:
        return [self.result_store.get_result(request_id)["final_grade"] for request_id in request_ids]

    #==============================================================
    # 분류 때 임베딩 저장
    #==============================================================
    def test_store_on_classify(self):
        response = self._classify("a.txt", "비밀이아닌시험본문 " * 5)
        store = self.service.store()
        self.assertEqual(store.count_embeddings(), 1)
        self.assertEqual(list(store.load_vectors([response.request_id], "bge-m3")), [response.request_id])
        with open(store.db_path, "rb") as db_file:
            self.assertNotIn("비밀이아닌시험본문".encode("utf-8"), db_file.read())   # 글이 DB 파일 어디에도 없음

    def test_embeds_only_judged_text(self):
        self._classify("long.txt", "가" * 3000)
        self.assertEqual(self.server.requests[-1]["input"][0], self.classifier.classify_with_rationale.call_args[0][0])
        self.assertEqual(len(self.server.requests[-1]["input"][0]), 1500)

    # SC-005 : 끄면 부르지 않고 · 파일도 만들지 않고 · 결과가 같음
    def test_disabled_is_same(self):
        enabled = self._classify("a.txt", "같은 글입니다 " * 5, code="S").model_dump(mode="json")
        self.settings["CLUSTER"]["EMBED_ENABLED"] = False
        self.settings["CLUSTER"]["DB_PATH"] = os.path.join(self.work_dir, "off.db")
        request_count = len(self.server.requests)
        disabled_response = self._classify("a.txt", "같은 글입니다 " * 5, code="S")
        disabled = disabled_response.model_dump(mode="json")
        self.assertEqual(len(self.server.requests), request_count)
        self.assertNotIn("cluster", app_module.get_result_by_id(disabled_response.request_id))
        self.assertFalse(os.path.exists(os.path.join(self.work_dir, "off.db")))
        for name in ["request_id", "elapsed_ms", "timestamp"]:
            enabled.pop(name)
            disabled.pop(name)
        self.assertEqual(enabled, disabled)
        # CLUSTER 절이 없는 옛 설정도 끔
        self.settings.pop("CLUSTER")
        self._classify("b.txt", "같은 글입니다 " * 5)
        self.assertEqual(len(self.server.requests), request_count)

    def test_server_errors_do_not_fail_classify(self):
        self.server.status = 500
        self._classify("a.txt", "시험 본문입니다 충분히 긴 글")
        self.settings["CLUSTER"]["EMBED_URL"] = CLOSED_URL
        self._classify("b.txt", "시험 본문입니다 충분히 긴 글")
        self.settings["CLUSTER"]["EMBED_URL"] = "http://8.8.8.8/v1"
        self._classify("c.txt", "시험 본문입니다 충분히 긴 글")
        self.settings["CLUSTER"]["EMBED_TIMEOUT_SEC"] = "잘못된 값"
        self._classify("d.txt", "시험 본문입니다 충분히 긴 글")
        self.assertEqual(self._build()["unembedded"], 4)

    #==============================================================
    # US1
    #==============================================================
    def test_build_and_list(self):
        self._classify_form(["S"] * 28 + ["O"] * 2)
        self._classify_form(["S"] * 20, form="물품 구매 계약서 갑과 을은 아래 조건으로 계약하며 대금은 검수 뒤 지급한다")
        words = make_records()[-10:]   # 잡다한 글 10건
        for record in words:
            self._classify(record["id"] + ".txt", record["text"])
        build = self._build()
        self.assertEqual([cluster["size"] for cluster in build["clusters"]], [30, 20])
        self.assertEqual((build["singles"], build["unembedded"], build["document_count"]), (10, 0, 60))
        first = build["clusters"][0]
        self.assertEqual(first["grades"], {"S": 28, "O": 2})
        self.assertEqual(len(first["representatives"]), 3)
        self.assertEqual(first["representatives"][0]["request_id"], first["center_request_id"])
        similarities = [member["similarity"] for member in first["representatives"]]
        self.assertEqual(similarities, sorted(similarities, reverse=True))
        # 다시 읽기 · 하나 보기
        self.assertEqual(self.service.list_clusters()["build_id"], build["build_id"])
        self.assertEqual(len(self.service.get_cluster(first["id"])["members"]), 30)
        self.assertEqual(self._error_code(self.service.list_clusters, build_id="none"), 404)
        self.assertEqual(self._error_code(self.service.get_cluster, "none"), 404)

    def test_build_conditions(self):
        self._classify_form(["O"] * 6)
        self.assertEqual(self._error_code(self.service.build, ClusterBuildRequest()), 400)            # 조건 없음
        self.assertEqual(self._error_code(self._build, since="12/22"), 400)
        self.assertEqual(self._error_code(self._build, batch_id="b1", threshold=1.5), 400)
        self.assertEqual(self._build(batch_id="other")["document_count"], 0)
        self.assertEqual(self._build(since="2020-01-01")["document_count"], 6)
        self.assertEqual(self._build(until="2020-01-01")["document_count"], 0)
        self.settings["CLUSTER"]["MAX_DOCS_PER_BUILD"] = 5
        self.assertEqual(self._error_code(self._build), 400)                                          # 잘라 내지 않고 거절

    # 같은 문서를 두 번 분류하면 나중 것만
    def test_latest_result_only(self):
        self._classify_form(["O"] * 5)
        self._classify_form(["S"] * 5)
        build = self._build()
        self.assertEqual((build["document_count"], build["clusters"][0]["grades"]), (5, {"S": 5}))

    #==============================================================
    # US2
    #==============================================================
    # 스펙 Independent Test : O 40 · S 8 · C 2 에 S 확정
    def test_confirm_spec_example(self):
        request_ids = self._classify_form(["O"] * 40 + ["S"] * 8 + ["C"] * 2)
        cluster = self._build()["clusters"][0]
        self.assertEqual(cluster["size"], 50)
        representative_ids = request_ids[:3]

        # 미리보기는 아무것도 바꾸지 않음
        preview = self._confirm(cluster, "S", representative_ids=representative_ids, dry_run=True)
        self.assertEqual((preview["raised"], preview["kept"], preview["pending_downgrade"]), (40, 10, 0))
        self.assertEqual(len(preview["items"]), 50)
        self.assertEqual(self._grades(request_ids), ["O"] * 40 + ["S"] * 8 + ["C"] * 2)

        response = self._confirm(cluster, "S", representative_ids=representative_ids)
        self.assertEqual((response["raised"], response["kept"], response["pending_downgrade"], response["conflicts"]),
                         (40, 10, 0, []))
        self.assertEqual(self._grades(request_ids), ["S"] * 48 + ["C"] * 2)

        # 이력 40줄, 확률 · code 는 그대로, 사유 · 출처 · 군집 정보
        history_count = sum(len(self.result_store.list_review_history(request_id)) for request_id in request_ids)
        self.assertEqual(history_count, 40)
        saved = app_module.get_result_by_id(request_ids[10])
        self.assertEqual((saved["code"], saved["final_grade"], saved["grade_source"], saved["review_reason"],
                          saved["review_status"], saved["manual_override"]),
                         ("O", "S", "cluster", "cluster_propagated", "reviewed", 0))
        self.assertEqual((saved["cluster"]["id"], saved["cluster"]["build_id"]), (cluster["id"], cluster["build_id"]))
        self.assertIn(cluster["build_id"], self.result_store.list_review_history(request_ids[10])[0]["reason"])
        self.assertEqual(self.result_store.get_result(request_ids[0])["manual_override"], 1)   # 대표는 사람이 본 것
        self.assertEqual(self._error_code(self._confirm, cluster, "S"), 409)                   # 두 번 확정 안 됨

    def test_confirm_rejects(self):
        self._classify_form(["O"] * 6)
        other_id = self._classify("other.txt", "전혀 다른 글 하나 바람 나무 골목 시장").request_id
        cluster = self._build()["clusters"][0]
        ids = [member["request_id"] for member in cluster["representatives"]]
        for grade, representative_ids in [("X", ids), ("C", ids), ("S", ids[:2]), ("S", [ids[0]] * 3), ("S", []),
                                          ("S", ids + [other_id])]:
            self.assertEqual(self._error_code(self._confirm, cluster, grade, representative_ids=representative_ids), 400)
        self.settings["TRIAGE"]["ALWAYS_REVIEW_GRADES"] = ["S"]
        self.assertEqual(self._error_code(self._confirm, cluster, "S"), 400)
        self.assertEqual(self._error_code(app_module._resolve_actor, "", None, "reviewer"), 400)

    # 사람이 정한 문서는 그대로 (군집을 만든 뒤에 정했어도)
    def test_manual_decision_is_kept(self):
        request_ids = self._classify_form(["O"] * 8)
        cluster = self._build()["clusters"][0]
        app_module.review_result(request_ids[7], ReviewRequest(action="confirm", reviewer="lee"), x_reviewer=None)
        response = self._confirm(cluster, "S", representative_ids=request_ids[:3])
        self.assertEqual(response["conflicts"], [{"request_id": request_ids[7], "type": "conflict_manual",
                                                  "final_grade": "O", "proposed": "S"}])
        self.assertEqual(self._grades(request_ids), ["S"] * 7 + ["O"])

    # 계산과 반영 사이에 사람이 먼저 정하면 덮지 않음
    def test_manual_decision_during_confirm(self):
        request_ids = self._classify_form(["O"] * 6)
        cluster = self._build()["clusters"][0]
        original_begin = ClusterStore.begin_confirm

        def begin_then_review(store, confirm, items):
            for request_id in request_ids[4:]:   # 상태가 이미 reviewed 인 경우까지 보려고 두 번 바꿈
                app_module.review_result(request_id, ReviewRequest(action="confirm", reviewer="lee"), x_reviewer=None)
            return original_begin(store, confirm=confirm, items=items)

        with mock.patch.object(ClusterStore, "begin_confirm", begin_then_review):
            response = self._confirm(cluster, "S", representative_ids=request_ids[:3])
        self.assertEqual([conflict["type"] for conflict in response["conflicts"]], ["conflict_changed"] * 2)
        self.assertEqual(self._grades(request_ids), ["S"] * 4 + ["O"] * 2)

    # 하향은 DOWNGRADE_NEEDS_APPROVAL 을 꺼도 승인 대기, 확정한 사람은 승인할 수 없음
    def test_lowering_always_waits(self):
        self.settings["TRIAGE"]["DOWNGRADE_NEEDS_APPROVAL"] = False
        request_ids = self._classify_form(["O"] * 6)
        conn = sqlite3.connect(self.result_store.db_path)   # 업무 기본등급이 S 로 올려 둔 결과 흉내
        conn.execute("UPDATE classify_results SET final_grade = 'S', grade_source = 'business' WHERE request_id = ?",
                     (request_ids[5],))
        conn.commit()
        conn.close()
        cluster = self._build()["clusters"][0]
        response = self._confirm(cluster, "O", representative_ids=request_ids[:3])
        self.assertEqual((response["pending_downgrade"], response["raised"]), (1, 0))
        saved = self.result_store.get_result(request_ids[5])
        self.assertEqual((saved["final_grade"], saved["review_status"], saved["pending_grade"]), ("S", "pending_approval", "O"))
        self.assertEqual(self._error_code(app_module.approve_result, request_ids[5],
                                          ApproveRequest(approve=True, approver="kim"), x_reviewer=None), 400)

    # 재분류된 문서 : 같은 본문이면 새 결과에, 본문이 바뀌었으면 건너뜀
    def test_reclassified_member(self):
        request_ids = self._classify_form(["O"] * 7)
        cluster = self._build()["clusters"][0]
        path = self.result_store.get_result(request_ids[5])["input_path"]
        same = app_module._classify_and_save(request=ClassifyRequest(source_type="document", path=path))
        changed = self._classify("주간_6.txt", "완전히 다른 내용으로 바뀐 글입니다")
        response = self._confirm(cluster, "S", representative_ids=request_ids[:3])
        self.assertEqual(self._grades([same.request_id, changed.request_id]), ["S", "O"])
        self.assertEqual([(conflict["request_id"], conflict["type"]) for conflict in response["conflicts"]],
                         [(changed.request_id, "conflict_content_changed")])

    # 표본 : 군집마다 뽑아 검토 대기로, 통계에 사유로 집계 (US2-5)
    def test_sampling_and_stats(self):
        request_ids = self._classify_form(["O"] * 20 + ["S"] * 5)
        self.settings["CLUSTER"]["SAMPLE_RATE"] = 0.1
        cluster = self._build()["clusters"][0]
        preview = self._confirm(cluster, "S", representative_ids=request_ids[:3], dry_run=True)
        response = self._confirm(cluster, "S", representative_ids=request_ids[:3])
        self.assertEqual(response["sampled"], preview["sampled"])
        self.assertEqual(len(response["sampled"]), 3)   # (25 - 대표 3) × 0.1 올림
        for request_id in response["sampled"]:
            saved = self.result_store.get_result(request_id)
            self.assertEqual((saved["review_status"], saved["review_reason"], saved["final_grade"]),
                             ("needs_review", "cluster_propagated", "S"))
            self.assertNotIn(request_id, request_ids[:3])
        stats = app_module.get_triage_stats()
        self.assertEqual(stats["pending_by_reason"], {"cluster_propagated": 3})
        self.assertEqual(stats["cluster_propagated"]["by_status"]["needs_review"], 3)
        listing = app_module.get_results(limit=10, offset=0, review_status="needs_review", review_reason="cluster_propagated")
        self.assertEqual(listing["total"], 3)

    #==============================================================
    # US3
    #==============================================================
    def test_revert_waits_for_approval(self):
        request_ids = self._classify_form(["O"] * 8 + ["S"] * 2)
        cluster = self._build()["clusters"][0]
        self._confirm(cluster, "S", representative_ids=request_ids[:3])
        # 전파 뒤 사람이 한 건을 확정 → 되돌리지 않음
        app_module.review_result(request_ids[7], ReviewRequest(action="confirm", reviewer="lee"), x_reviewer=None)

        self.assertEqual(self._error_code(self.service.revert, cluster["id"], ClusterRevertRequest(), actor="park"), 400)
        response = self.service.revert(cluster["id"], ClusterRevertRequest(reason="표본에서 틀림"), actor="park")
        self.assertEqual((response["pending_downgrade"], response["reverted"], response["completed"]), (4, 0, True))
        self.assertEqual(sorted(skip["reason"] for skip in response["skipped"]), ["changed"] + ["representative"] * 3)
        self.assertEqual(self._grades(request_ids), ["S"] * 10)   # 승인 전에는 그대로
        app_module.approve_result(request_ids[4], ApproveRequest(approve=True, approver="choi"), x_reviewer=None)
        self.assertEqual(self.result_store.get_result(request_ids[4])["final_grade"], "O")
        self.assertIn("되돌리기", self.result_store.list_review_history(request_ids[4])[1]["reason"])
        self.assertEqual(self._error_code(self.service.revert, cluster["id"], ClusterRevertRequest(reason="또"), actor="park"), 409)
        self.assertNotIn("cluster", app_module.get_result_by_id(request_ids[5]))

    # 승인 규칙을 끈 기관이면 바로 이전 상태로. 상태만 바꾼 것 · 승인 대기 요청도 이전으로
    def test_revert_restores_state(self):
        self.settings["TRIAGE"]["DOWNGRADE_NEEDS_APPROVAL"] = False
        self.settings["CLUSTER"]["SAMPLE_RATE"] = 0.2
        request_ids = self._classify_form(["O"] * 6 + ["S"] * 3)
        low_id = self._classify("주간_낮음.txt", "주간 공정회의록 사업명 도로 정비 공정 계획 대비 정상 진행 자재 반입 안전 교육 제99호",
                                code="S", top_prob=0.85).request_id
        all_ids = request_ids + [low_id]
        names = ["final_grade", "review_status", "review_reason", "provisional_grade", "grade_source", "manual_override",
                 "reviewer"]
        before = [[self.result_store.get_result(request_id)[name] for name in names] for request_id in all_ids]
        cluster = self._build(batch_id="b1", threshold=0.7)["clusters"][0]
        self.assertEqual(cluster["size"], 10)
        self._confirm(cluster, "S", representative_ids=request_ids[:3])
        self.assertEqual(self.result_store.get_result(low_id)["review_reason"], "cluster_propagated")
        response = self.service.revert(cluster["id"], ClusterRevertRequest(reason="잘못 확정"), actor="park")
        self.assertEqual(response["pending_downgrade"], 0)
        after = [[self.result_store.get_result(request_id)[name] for name in names] for request_id in all_ids]
        self.assertEqual(after[3:], before[3:])      # 대표 3건 말고는 모두 처음 상태
        self._confirm(cluster, "S", representative_ids=request_ids[:3], dry_run=True)   # 다시 확정할 수 있음


#######################################################################################################
class SampleSetTest(unittest.TestCase):

    def test_records(self):
        records = make_records()
        self.assertEqual(len(records), 300)
        self.assertEqual(records, make_records())                       # 다시 만들어도 같음
        for record in records:
            self.assertIn("합성 시험 자료", record["text"])
            self.assertLess(len(record["text"]), 1500)
        self.assertEqual(len({record["text"] for record in records}), 300)


if __name__ == "__main__":
    unittest.main()
