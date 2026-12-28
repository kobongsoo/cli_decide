#----------------------------------------------------------------------
# MD-039 파일에 이미 붙은 라벨 읽기 시험 — 모델 서버 없이 돈다 (라벨 값은 모두 지어낸 것)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_existing_labels
#----------------------------------------------------------------------
# _classify_and_save 를 지나는 길 (T004) : /classify · /classify/batch · /classify/async 작업 · 공유폴더 스캔 · 재분류 · 웹 화면.
#   지나지 않는 길 : /classify/text (파일이 없음), 압축 · 메일 안의 하위 항목 (2단계)
#----------------------------------------------------------------------

import json
import os
import statistics
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.server.app as app_module                                                   # noqa: E402
import src.server.result_store as store_module                                        # noqa: E402
from src.label.bundle import build_label_bundle                                       # noqa: E402
from src.label.reader import compare_labels, merge_existing_label_settings, read_existing_labels   # noqa: E402
from src.label.writer import build_copy_properties                                    # noqa: E402
from src.server.schemas import ClassifyRequest                                        # noqa: E402
from tests import make_label_samples as samples                                       # noqa: E402

KEYS = {"k1": "시험용 라벨 키"}


def settings_on(**changes) -> dict:
    return {"EXISTING_LABEL": {"ENABLED": True, "MSIP_MAP": samples.MSIP_MAP, **changes}}


# 늘 정한 확률을 내는 가짜 판정기
class FixedClassifier:
    model = "fake-model"

    def __init__(self):
        self.probs = {"C": 0.01, "S": 0.97, "O": 0.02}

    def classify_with_rationale(self, text:str):
        code = max(self.probs, key=self.probs.get)
        labels = {"C": "critical", "S": "secure", "O": "open"}
        probs = {labels[key]: value for key, value in self.probs.items()}
        return {"grade": labels[code], "code": code, "confidence": self.probs[code], "probs": probs,
                "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "", "keywords": []}}, 0


class LabelFileTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp()

    def path(self, name:str) -> str:
        return os.path.join(self.work_dir, name)

    def read(self, path:str, **changes):
        label_settings, _warnings = merge_existing_label_settings(settings_on(**changes))
        return read_existing_labels(path=path, label_settings=label_settings, label_keys=KEYS,
                                    tag_settings={"stream_name": "moai.label", "sidecar_suffix": ".moai-label.json"})

    def bundle(self, grade:str = "S") -> dict:
        result = {"request_id": "r-1", "doc_id": "d-1", "code": grade, "label": "secure", "content_sha256": "a" * 64, "policy_version": "v3",
                  "engine_version": "1", "created_at": "2026-12-20T00:00:00Z", "confidence": 0.9, "status": "success",
                  "probs": {"critical": 0.05, "secure": 0.9, "open": 0.05}, "rationale": {"policy_item": "5~8"}}
        return build_label_bundle(result=result, key_id="k1", secret=KEYS["k1"])


#######################################################################################################
# 읽기 (US1 · US3)
#######################################################################################################
class ReaderTest(LabelFileTest):

    def test_thirty_files(self):                                    # SC-001
        for case in samples.make_all(self.work_dir):
            labels, note = self.read(case["path"])
            self.assertIsNone(note, case["path"])
            self.assertEqual(sorted(case["expected"]), sorted([label["label_id"], label["name"], label["grade"]] for label in labels), case["path"])

    def test_only_fixed_fields(self):                               # FR-011
        path = self.path("a.docx")
        samples.make_file(path, samples.msip_properties(samples.ID_GENERAL))
        labels, _note = self.read(path)
        self.assertEqual({"source", "label_id", "name", "method", "set_at", "grade"}, set(labels[0]))
        self.assertNotIn(samples.OWNER, json.dumps(labels))

    def test_label_info_removed_or_disabled(self):
        for enabled, removed in [("0", "0"), ("1", "1")]:
            path = self.path(f"{enabled}{removed}.docx")
            samples.make_file(path, label_info=samples.label_info_xml(samples.ID_SECRET, enabled, removed))
            self.assertEqual(([], None), self.read(path))

    def test_custom_xml_off_wins_over_label_info(self):
        path = self.path("a.docx")
        samples.make_file(path, samples.msip_properties(samples.ID_SECRET, enabled=False), label_info=samples.label_info_xml(samples.ID_SECRET))
        self.assertEqual([], self.read(path)[0])

    def test_broken_or_dangerous_files(self):                       # FR-012
        bomb = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "x">]><a>&b;</a>'
        for name, custom_xml, expected in [("깨짐", b"<Properties", "bad_xml"), ("폭탄", bomb, "bad_xml"),
                                           ("폭탄16", bomb.decode().encode("utf-16"), "bad_xml"), ("큼", b"<a>" + b" " * 2_000_000 + b"</a>", "too_large")]:
            path = self.path(name + ".docx")
            samples.make_file(path, custom_xml=custom_xml)
            self.assertEqual(([], expected), self.read(path), name)
        with open(self.path("암호.docx"), "wb") as locked_file:
            locked_file.write(b"\xd0\xcf\x11\xe0" + b"0" * 600)
        self.assertEqual(([], "protected"), self.read(self.path("암호.docx")))
        with open(self.path("a.hwp"), "wb") as other_file:
            other_file.write(b"x")
        self.assertEqual(([], "not_office"), self.read(self.path("a.hwp")))

    def test_moai_copy_signature(self):                             # US3 시나리오 1 · 2, SC-005
        good = build_copy_properties(self.bundle())
        path = self.path("a.docx")
        samples.make_file(path, good)
        labels, _note = self.read(path)
        self.assertEqual({"source": "moai", "grade": "S", "policy_version": "v3", "signature": "valid"},
                         {key: labels[0][key] for key in ("source", "grade", "policy_version", "signature")})
        self.assertEqual([], self.read(path, READ_MOAI=False)[0])

        bundle = self.bundle()
        forged = [{**good, "MoaiGrade": "O"}, {**good, "MoaiGrade": "C"}, {**good, "MoaiLabelJson": "{"}, {**good, "MoaiPolicyVersion": "v9"},
                  {**good, "MoaiDecidedAt": "2020"}, {**good, "MoaiLabelSig": "0"}, {"MoaiGrade": "O"}]
        for changes in [{"grade": "O"}, {"policy_version": "v9"}, {"signature": "0" * 64}]:
            forged.append(build_copy_properties({**bundle, **changes}))
        self.assertEqual(10, len(forged))
        for idx, properties in enumerate(forged):
            path = self.path(f"위조{idx}.docx")
            samples.make_file(path, properties)
            labels, _note = self.read(path)
            self.assertEqual("invalid", labels[0]["signature"], idx)
            compared, label_grade = compare_labels(labels=labels, final_code="S")
            self.assertEqual(("untrusted", None), (compared[0]["relation"], label_grade))

    def test_unknown_key_is_not_called_forged(self):
        path = self.path("a.docx")
        samples.make_file(path, build_copy_properties({**self.bundle(), "key_id": "옛키"}))
        labels, _note = self.read(path)
        self.assertEqual("unknown_key", labels[0]["signature"])
        self.assertEqual("untrusted", compare_labels(labels=labels, final_code="S")[0][0]["relation"])

    def test_sidecar_tag(self):                                     # US3 시나리오 4
        path = self.path("보고서.hwp")
        with open(path, "wb") as hwp_file:
            hwp_file.write(b"hwp")
        from src.label.bundle import file_sha256, sign_bundle
        for sha256, relation in [(file_sha256(path), "same"), ("b" * 64, "untrusted")]:    # 다른 파일의 꼬리표는 믿지 않음
            bundle = sign_bundle(bundle={**self.bundle(), "content_sha256": sha256}, key_id="k1", secret=KEYS["k1"])
            with open(path + ".moai-label.json", "w", encoding="utf-8") as tag_file:
                json.dump(bundle, tag_file)
            labels, _note = self.read(path, READ_MOAI_TAG=True)
            self.assertEqual(("moai_tag", "valid"), (labels[0]["source"], labels[0]["signature"]))
            self.assertEqual(relation, compare_labels(labels=labels, final_code="S")[0][0]["relation"])
        self.assertEqual([], self.read(path)[0])                     # 기본은 꼬리표를 읽지 않음

    def test_compare_uses_highest(self):
        labels = [{"grade": "O"}, {"grade": "S"}, {"grade": None}]
        compared, label_grade = compare_labels(labels=labels, final_code="O")
        self.assertEqual((["same", "higher", "unmapped"], "S"), ([label["relation"] for label in compared], label_grade))

    def test_settings_warnings(self):
        self.assertEqual([], merge_existing_label_settings({})[1])
        self.assertIn("0건", merge_existing_label_settings(settings_on(MSIP_MAP={}))[1][0])
        label_settings, warnings = merge_existing_label_settings(settings_on(MSIP_MAP={"BY_ID": {"{ABC}": "C"}, "BY_NAME": {"일반": "공개"}}))
        self.assertEqual({"BY_ID": {"abc": "C"}, "BY_NAME": {}}, label_settings["MSIP_MAP"])
        self.assertEqual(1, len(warnings))

    def test_time(self):                                            # SC-004 : 중앙 20ms 이하
        path = self.path("a.docx")
        samples.make_file(path, samples.msip_properties(samples.ID_GENERAL))
        times_ms:list = []
        for _ in range(100):
            started = time.perf_counter()
            self.read(path)
            times_ms.append((time.perf_counter() - started) * 1000)
        self.assertLess(statistics.median(times_ms), 20)


#######################################################################################################
# 분류 · 검토 연결 (US1 · US2 · US4)
#######################################################################################################
class ClassifyTest(LabelFileTest):

    def setUp(self):
        super().setUp()
        self.settings = {"SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir], "API_KEY": ""}, "LIMITS": {"MIN_DOC_CHARS": 5, "MAX_DOC_CHARS": 1500},
                         "TRIAGE": {"SAMPLE_RATE": 0.0}, "LABEL": {"KEYS": KEYS}, **settings_on()}
        self.classifier = FixedClassifier()
        self.store = store_module.ResultStore(db_path=self.path("r.db"))
        for target, name, value in [(app_module, "_load_settings", lambda: self.settings), (app_module, "_g_classifier", self.classifier),
                                    (app_module, "_g_llm_selfcheck", None), (app_module, "_g_item_estimator", None),
                                    (store_module, "_g_result_store", self.store)]:
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def classify(self, name:str, properties:dict, probs:dict = None, doc_id:str = None):
        path = self.path(name)
        samples.make_file(path, properties)
        if probs:
            self.classifier.probs = probs
        response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=path), doc_id=doc_id)
        self.assertEqual("success", response.status.value if hasattr(response.status, "value") else response.status, response.error)
        return response

    def test_off_has_no_key(self):
        self.settings["EXISTING_LABEL"]["ENABLED"] = False
        response = self.classify("a.docx", samples.msip_properties(samples.ID_SECRET))
        self.assertNotIn("existing_labels", response.model_dump(mode="json")["result"])
        self.assertNotIn("existing_labels", self.store.get_result(response.request_id)["processing"])
        self.assertEqual("auto_confirmed", response.result.review_status)

    def test_no_label_is_empty_list(self):
        response = self.classify("a.docx", {})
        self.assertEqual([], response.model_dump(mode="json")["result"]["existing_labels"])
        self.assertEqual("auto_confirmed", response.result.review_status)

    def test_lower_label_goes_to_review(self):                      # US2 시나리오 1
        response = self.classify("a.docx", samples.msip_properties(samples.ID_GENERAL))
        result = response.result
        self.assertEqual(("needs_review", "label_mismatch", "S"), (result.review_status, result.review_reason, result.provisional_grade))
        self.assertEqual("lower", result.existing_labels[0]["relation"])
        self.assertEqual(("S", "S", 0.97), (result.code, result.final_grade, result.confidence))
        stored = self.store.get_result(response.request_id)
        self.assertEqual(result.existing_labels, stored["processing"]["existing_labels"])
        self.assertEqual("label_mismatch", stored["review_reason"])

    def test_higher_label_raises_only_provisional(self):            # US2 시나리오 2
        result = self.classify("a.docx", samples.msip_properties(samples.ID_SECRET), {"C": 0.01, "S": 0.02, "O": 0.97}).result
        self.assertEqual(("label_mismatch", "C", "O", "O"), (result.review_reason, result.provisional_grade, result.final_grade, result.code))

    def test_same_unmapped_and_switch_off(self):                    # US2 시나리오 3 · 6, US1 시나리오 2
        for name, label_id in [("a.docx", samples.ID_INTERNAL), ("b.docx", samples.ID_PROJECT)]:
            self.assertEqual("auto_confirmed", self.classify(name, samples.msip_properties(label_id)).result.review_status)
        self.settings["TRIAGE"]["REVIEW_LABEL_MISMATCH"] = False
        result = self.classify("c.docx", samples.msip_properties(samples.ID_SECRET)).result
        self.assertEqual(("auto_confirmed", "higher"), (result.review_status, result.existing_labels[0]["relation"]))

    def test_riskier_reason_first(self):                            # US2 시나리오 4
        result = self.classify("a.docx", samples.msip_properties(samples.ID_GENERAL), {"C": 0.3, "S": 0.68, "O": 0.02}).result
        self.assertEqual(("underclass_risk_c", "lower"), (result.review_reason, result.existing_labels[0]["relation"]))

    def test_human_decision_wins(self):                             # US2 시나리오 5
        first = self.classify("a.docx", samples.msip_properties(samples.ID_GENERAL), doc_id="d-1")
        from src.server.schemas import ReviewRequest
        app_module.review_result(first.request_id, ReviewRequest(action="change", new_grade="C", reason="사람 확인"), x_reviewer="검토자")
        result = self.classify("a.docx", samples.msip_properties(samples.ID_SECRET), doc_id="d-1").result
        self.assertEqual(("manual_override_kept", "C"), (result.review_reason, result.final_grade))
        self.assertEqual("same", result.existing_labels[0]["relation"])     # 사람이 정한 등급과 견줌

    def test_thirty_mismatches(self):                               # SC-002
        probs = {"C": {"C": 0.97, "S": 0.02, "O": 0.01}, "S": {"C": 0.01, "S": 0.97, "O": 0.02}, "O": {"C": 0.01, "S": 0.02, "O": 0.97}}
        label_of = {"C": samples.ID_SECRET, "S": samples.ID_INTERNAL, "O": samples.ID_GENERAL}
        pairs = {"higher": [("C", "S"), ("C", "O"), ("S", "O")], "lower": [("O", "S"), ("O", "C"), ("S", "C")], "same": [("C", "C"), ("S", "S"), ("O", "O")]}
        for relation, combinations in pairs.items():
            for idx in range(10):
                label_grade, judged = combinations[idx % 3]
                result = self.classify(f"{relation}{idx}.docx", samples.msip_properties(label_of[label_grade]), probs[judged]).result
                self.assertEqual(relation, result.existing_labels[0]["relation"])
                self.assertEqual("label_mismatch" if relation != "same" else None, result.review_reason)

    def test_list_puts_higher_first(self):                          # US4
        self.classify("낮음.docx", samples.msip_properties(samples.ID_GENERAL))
        self.classify("높음.docx", samples.msip_properties(samples.ID_SECRET))
        rows = app_module.get_results(review_status="needs_review", review_reason="label_mismatch")["results"]
        self.assertEqual(["높음.docx", "낮음.docx"], [os.path.basename(row["input_path"]) for row in rows])

    def test_health_warning_only_when_needed(self):
        self.assertNotIn("warnings", app_module.health().model_dump())
        self.settings["EXISTING_LABEL"]["MSIP_MAP"] = {}
        self.assertIn("0건", app_module.health().model_dump()["warnings"][0])

    def test_triage_fingerprint_unchanged(self):                    # SC-003
        from src.server.triage import DEFAULT_TRIAGE_SETTINGS
        self.assertNotIn("REVIEW_LABEL_MISMATCH", DEFAULT_TRIAGE_SETTINGS)
        with mock.patch.object(app_module._g_policy_registry, "register_settings") as register:
            app_module._register_triage_component({"TRIAGE": {"REVIEW_LABEL_MISMATCH": True}})
            self.assertNotIn("REVIEW_LABEL_MISMATCH", register.call_args.kwargs["values"])


if __name__ == "__main__":
    unittest.main()
