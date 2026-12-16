#----------------------------------------------------------------------
# moai_decide 등급 라벨 시험 (MD-002) — 모델 서버 없이 돌아가는 시험
# - 설치 : pikepdf (PDF 사본 시험), 나머지는 표준 라이브러리
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_label -v
# - 출처 : specs/MD-002-label-writeback (수락 시나리오 · SC-001 · SC-002 · SC-005)
#----------------------------------------------------------------------
# 확인하는 것 :
#   BundleTest      — 묶음 JSON Schema(SC-001) · 서명 · 변조 검출 · 키 교체 · env: 비밀값
#   TagTest         — 꼬리표 방식 선택(가짜 OS · 파일시스템) · 사이드카 쓰기/읽기 · ADS 실패 시 사이드카 대체
#   AdsWindowsTest  — 실제 NTFS ADS 쓰기 · 읽기 · 본문 해시 불변 (윈도우에서만, 그 밖에서는 skip)
#   WriterTest      — docx · xlsx · pptx · pdf 사본 속성, 원본 · 다른 zip 항목 바이트 불변, 기존 보안 라벨 보존, 보호 파일 판단
#   LabelApiTest    — /label/{id} · by-hash · verify(묶음 · 경로) · apply, 콜백 본문의 라벨, 50건 원본 불변 · 50건 해시 복원
#----------------------------------------------------------------------

import copy
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.schemas import ClassifyRequest, LabelApplyRequest, LabelVerifyRequest
from src.label.bundle import (build_label_bundle, verify_bundle, validate_against_schema, sign_bundle,
                              canonical_bytes, resolve_secret, load_label_keys, file_sha256, LABEL_JSON_SCHEMA)
from src.label.tag import choose_tag_mode, write_tag, read_tag, write_ads, read_ads, sidecar_path
from src.label.writer import write_copy, read_copy_properties, detect_protected, build_custom_xml
from src.policy.policy_version import PolicyRegistry   # [bong][2026-12-16] MD-006

# 시험 상수
SAMPLE_DIR = os.path.join(PROJECT_ROOT, "tests", "samples", "label")   # LibreOffice 로 만든 docx · xlsx · pptx · pdf
SECRET = "label-unit-secret"
STREAM = "moai.label"
SUFFIX = ".moai-label.json"


#------------------------------------------------------------------
# 결과 저장소 형식의 '성공한 분류 결과' 하나 (묶음 시험용)
#------------------------------------------------------------------
def make_result(grade:str="S", content_sha256:str="a" * 64, doc_id="DOC-1", estimated_item:str="6") -> dict:
    label_of_grade = {"C": "critical", "S": "secure", "O": "open"}
    item_range = {"C": "1~4", "S": "5~8", "O": "O"}
    return {
        "request_id": "req-1", "doc_id": doc_id, "status": "success", "content_sha256": content_sha256,
        "code": grade, "label": label_of_grade[grade],
        "probs": {"critical": 0.03, "secure": 0.91, "open": 0.06},
        "rationale": {"policy_item": item_range[grade], "estimated_item": estimated_item},
        "policy_version": "sha256:" + "b" * 64, "engine_version": "moai_decide 0.1.0 / llm=x / vlm=y",
        "created_at": "2026-12-16T09:00:00+00:00",
    }


#------------------------------------------------------------------
# 시험용 가짜 LLM 분류기 : 글에 '영업비밀' 이 있으면 S, 아니면 O
#------------------------------------------------------------------
class FakeLlmClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        if "영업비밀" in text:
            grade, code, probs = "secure", "S", {"critical": 0.03, "secure": 0.91, "open": 0.06}
        else:
            grade, code, probs = "open", "O", {"critical": 0.05, "secure": 0.05, "open": 0.9}
        result = {
            "grade": grade, "code": code, "confidence": probs[grade], "probs": probs,
            "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "O", "keywords": []},
        }
        return result, 0


#######################################################################################################
# 라벨 묶음 · 서명
#######################################################################################################
class BundleTest(unittest.TestCase):

    def test_schema_and_signature(self):   # SC-001, US1 시나리오 1
        bundle = build_label_bundle(result=make_result(), key_id="k1", secret=SECRET)
        schema_ok, errors = validate_against_schema(bundle)
        self.assertTrue(schema_ok, errors)
        self.assertEqual((bundle["schema"], bundle["grade"], bundle["estimated_item"], bundle["key_id"]),
                         ("moai.label/v1", "S", "6", "k1"))
        self.assertEqual(verify_bundle(bundle=bundle, keys={"k1": SECRET}), (True, "ok"))

        # 정렬 JSON 이라 키 순서가 달라도 같은 서명
        reordered = dict(reversed(list(bundle.items())))
        self.assertEqual(verify_bundle(bundle=reordered, keys={"k1": SECRET}), (True, "ok"))

        # JSON 으로 주고받은 뒤에도 검증됨 (숫자 표기 유지)
        round_trip = json.loads(json.dumps(bundle))
        self.assertEqual(verify_bundle(bundle=round_trip, keys={"k1": SECRET}), (True, "ok"))

    def test_schema_for_all_grades_and_nulls(self):   # SC-001 : 등급 · null 조합 전부
        for grade in ["C", "S", "O"]:
            for content_sha256 in ["c" * 64, None]:
                for doc_id in ["DOC-9", None]:
                    bundle = build_label_bundle(result=make_result(grade=grade, content_sha256=content_sha256,
                                                                   doc_id=doc_id, estimated_item=""),
                                                key_id="k1", secret=SECRET)
                    schema_ok, errors = validate_against_schema(bundle)
                    self.assertTrue(schema_ok, (grade, content_sha256, doc_id, errors))
                    self.assertIsNone(bundle["estimated_item"])

    def test_tampering_detected(self):   # US1 시나리오 2
        bundle = build_label_bundle(result=make_result(), key_id="k1", secret=SECRET)

        tampered = dict(bundle)
        tampered["grade"] = "O"
        tampered["label"] = "open"
        self.assertEqual(verify_bundle(bundle=tampered, keys={"k1": SECRET}), (False, "signature_mismatch"))

        tampered_hash = dict(bundle)
        tampered_hash["content_sha256"] = "d" * 64   # 다른 파일 해시로 바꿔치기
        self.assertEqual(verify_bundle(bundle=tampered_hash, keys={"k1": SECRET})[1], "signature_mismatch")

        self.assertEqual(verify_bundle(bundle=bundle, keys={"k1": "wrong"})[1], "signature_mismatch")
        self.assertEqual(verify_bundle(bundle=bundle, keys={"k2": SECRET}), (False, "unknown_key"))

        broken = dict(bundle)
        broken["grade"] = "X"
        self.assertTrue(verify_bundle(bundle=broken, keys={"k1": SECRET})[1].startswith("bad_schema"))
        extra = dict(bundle)
        extra["admin"] = True
        self.assertTrue(verify_bundle(bundle=extra, keys={"k1": SECRET})[1].startswith("bad_schema"))
        self.assertTrue(verify_bundle(bundle="문자열", keys={"k1": SECRET})[1].startswith("bad_schema"))

    def test_key_rotation(self):   # 키 교체 : 예전 키로 서명한 라벨도 검증
        old_bundle = build_label_bundle(result=make_result(), key_id="k1", secret="old-secret")
        new_bundle = build_label_bundle(result=make_result(), key_id="k2", secret="new-secret")
        keys = {"k1": "old-secret", "k2": "new-secret"}
        self.assertTrue(verify_bundle(bundle=old_bundle, keys=keys)[0])
        self.assertTrue(verify_bundle(bundle=new_bundle, keys=keys)[0])
        self.assertNotEqual(old_bundle["signature"], new_bundle["signature"])

    def test_env_secret(self):
        os.environ["MOAI_LABEL_UNIT_KEY"] = "from-env"
        try:
            self.assertEqual(resolve_secret("env:MOAI_LABEL_UNIT_KEY"), "from-env")
            self.assertEqual(load_label_keys({"KEYS": {"k1": "env:MOAI_LABEL_UNIT_KEY", "k2": "plain", "k3": "env:NONE_X"}}),
                             {"k1": "from-env", "k2": "plain"})   # 값이 없는 env 는 뺌
        finally:
            del os.environ["MOAI_LABEL_UNIT_KEY"]

    def test_canonical_excludes_signature(self):
        bundle = build_label_bundle(result=make_result(), key_id="k1", secret=SECRET)
        self.assertNotIn(b'"signature"', canonical_bytes(bundle))
        self.assertIn(b'"key_id":"k1"', canonical_bytes(bundle))   # key_id 는 서명 대상


#######################################################################################################
# 보조 꼬리표 (모든 OS)
#######################################################################################################
class TagTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_tag_")
        self.path = os.path.join(self.work_dir, "보고서.hwp")
        with open(self.path, "wb") as f:
            f.write(b"HWP Document File" + bytes(range(256)))
        self.bundle = build_label_bundle(result=make_result(content_sha256=file_sha256(self.path)), key_id="k1", secret=SECRET)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_choose_mode(self):   # 가짜 OS · 파일시스템 판정
        ntfs = lambda path: "NTFS"
        fat32 = lambda path: "FAT32"
        unknown = lambda path: ""
        self.assertEqual(choose_tag_mode("auto", self.path, os_name="nt", filesystem_func=ntfs), ("ads", ""))
        self.assertEqual(choose_tag_mode("ads", self.path, os_name="nt", filesystem_func=ntfs), ("ads", ""))
        self.assertEqual(choose_tag_mode("auto", self.path, os_name="nt", filesystem_func=fat32), ("sidecar", "NTFS 가 아님 (FAT32)"))
        self.assertEqual(choose_tag_mode("auto", self.path, os_name="nt", filesystem_func=unknown)[0], "sidecar")
        self.assertEqual(choose_tag_mode("auto", self.path, os_name="posix", filesystem_func=ntfs)[0], "sidecar")
        self.assertIn("윈도우가 아니라", choose_tag_mode("ads", self.path, os_name="posix")[1])
        self.assertEqual(choose_tag_mode("sidecar", self.path, os_name="nt", filesystem_func=ntfs), ("sidecar", ""))
        self.assertEqual(choose_tag_mode("off", self.path, os_name="nt", filesystem_func=ntfs), ("off", ""))
        self.assertEqual(choose_tag_mode("이상한값", self.path)[0], "sidecar")

    def test_sidecar_write_read(self):   # US3 시나리오 2
        sha256_before = file_sha256(self.path)
        tag_result = write_tag(path=self.path, bundle=self.bundle, mode="sidecar", stream_name=STREAM, sidecar_suffix=SUFFIX)
        self.assertEqual((tag_result["mode"], tag_result["output_path"]), ("sidecar", self.path + SUFFIX))
        self.assertEqual(file_sha256(self.path), sha256_before)
        read_bundle, source = read_tag(path=self.path, stream_name=STREAM, sidecar_suffix=SUFFIX)
        self.assertEqual((read_bundle, source), (self.bundle, "sidecar"))

    def test_ads_falls_back_to_sidecar_off_windows(self):   # FR-006 : ADS 실패 → 사이드카, 사유 기록
        tag_result = write_tag(path=self.path, bundle=self.bundle, mode="ads", stream_name=STREAM,
                               sidecar_suffix=SUFFIX, os_name="posix")
        self.assertEqual(tag_result["mode"], "sidecar")
        self.assertIn("윈도우가 아니라", tag_result["fallback_reason"])
        self.assertTrue(os.path.exists(self.path + SUFFIX))
        # 윈도우가 아닌 곳에서 '보고서.hwp:moai.label' 이라는 엉뚱한 파일이 생기면 안 됨
        self.assertFalse(os.path.exists(self.path + ":" + STREAM))
        self.assertIsNone(read_ads(path=self.path, stream_name=STREAM, os_name="posix"))

    def test_off_writes_nothing(self):
        tag_result = write_tag(path=self.path, bundle=self.bundle, mode="off", stream_name=STREAM, sidecar_suffix=SUFFIX)
        self.assertEqual((tag_result["mode"], tag_result["output_path"]), ("off", ""))
        self.assertEqual(os.listdir(self.work_dir), ["보고서.hwp"])

    def test_read_tag_none(self):
        self.assertEqual(read_tag(path=self.path, stream_name=STREAM, sidecar_suffix=SUFFIX), (None, ""))
        with open(self.path + SUFFIX, "w") as f:
            f.write("JSON 아님")
        self.assertEqual(read_tag(path=self.path, stream_name=STREAM, sidecar_suffix=SUFFIX), (None, ""))


@unittest.skipUnless(os.name == "nt", "NTFS ADS 는 윈도우에서만 시험")
class AdsWindowsTest(TagTest):

    def test_ads_write_read_keeps_content(self):   # US3 시나리오 1
        sha256_before = file_sha256(self.path)
        ok, message = write_ads(path=self.path, bundle=self.bundle, stream_name=STREAM)
        self.assertTrue(ok, message)
        self.assertEqual(file_sha256(self.path), sha256_before)
        self.assertEqual(read_ads(path=self.path, stream_name=STREAM), self.bundle)
        self.assertEqual(read_tag(path=self.path, stream_name=STREAM, sidecar_suffix=SUFFIX)[1], "ads")
        self.assertEqual(os.listdir(self.work_dir), ["보고서.hwp"])   # 탐색기 목록에 새 파일 없음


#######################################################################################################
# 사본 기록 (Office · PDF)
#######################################################################################################
class WriterTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_writer_")
        self.bundle = build_label_bundle(result=make_result(), key_id="k1", secret=SECRET)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _copy_sample(self, name:str) -> str:
        path = os.path.join(self.work_dir, name)
        shutil.copy(os.path.join(SAMPLE_DIR, name), path)
        return path

    def test_copies_have_properties_and_original_unchanged(self):   # US2 시나리오 1
        for name in ["보고서.docx", "단가표.xlsx", "발표.pptx", "보고서.pdf"]:
            source_path = self._copy_sample(name)
            sha256_before = file_sha256(source_path)
            self.assertEqual(detect_protected(source_path), (False, ""), name)

            output_path = os.path.join(self.work_dir, "out", "copy_" + name)
            ok, message = write_copy(source_path=source_path, output_path=output_path, bundle=self.bundle)
            self.assertTrue(ok, (name, message))
            self.assertEqual(file_sha256(source_path), sha256_before, name)   # 원본 그대로

            properties = read_copy_properties(output_path)
            self.assertEqual((properties["MoaiGrade"], properties["MoaiPolicyItem"], properties["MoaiLabelSig"]),
                             ("S", "6", self.bundle["signature"]), name)
            self.assertEqual(json.loads(properties["MoaiLabelJson"]), self.bundle, name)
            self.assertEqual(verify_bundle(json.loads(properties["MoaiLabelJson"]), {"k1": SECRET}), (True, "ok"))
            self.assertEqual(os.listdir(os.path.dirname(output_path)).count("copy_" + name), 1)
            self.assertFalse([f for f in os.listdir(os.path.dirname(output_path)) if f.startswith(".moai_copy_")])   # 임시 파일 정리

    def test_office_other_entries_untouched(self):
        source_path = self._copy_sample("보고서.docx")
        output_path = os.path.join(self.work_dir, "copy.docx")
        write_copy(source_path=source_path, output_path=output_path, bundle=self.bundle)

        with zipfile.ZipFile(source_path) as source_zip, zipfile.ZipFile(output_path) as copy_zip:
            self.assertIsNone(copy_zip.testzip())   # zip 손상 없음
            changed_names = ["docProps/custom.xml", "_rels/.rels", "[Content_Types].xml"]
            for name in source_zip.namelist():
                if name not in changed_names:
                    self.assertEqual(source_zip.read(name), copy_zip.read(name), name)   # 본문 등 나머지는 바이트 그대로
            self.assertIn("custom-properties", copy_zip.read("_rels/.rels").decode())
            self.assertIn('PartName="/docProps/custom.xml"', copy_zip.read("[Content_Types].xml").decode())
            self.assertEqual(copy_zip.namelist()[0], source_zip.namelist()[0])   # 첫 항목 순서 유지

    def test_existing_security_label_kept_and_reapply_replaces(self):   # plan 결정 2 : MSIP_Label_* 보존
        source_path = self._copy_sample("보고서.docx")
        msip_custom = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            '<property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" pid="2" name="MSIP_Label_1234_Enabled">'
            '<vt:lpwstr>true</vt:lpwstr></property>'
            '<property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" pid="5" name="MoaiGrade">'
            '<vt:lpwstr>O</vt:lpwstr></property></Properties>'
        ).encode("utf-8")
        new_xml = build_custom_xml(existing_xml=msip_custom, properties={"MoaiGrade": "S", "MoaiLabel": "secure"})
        text = new_xml.decode("utf-8")
        self.assertIn('name="MSIP_Label_1234_Enabled"', text)
        self.assertEqual(text.count('name="MoaiGrade"'), 1)   # 예전 Moai 값은 지우고 새로
        self.assertIn('pid="3"', text)                        # 남은 pid 2 다음부터
        self.assertNotIn("ns0:", text)

        # 사본을 다시 사본으로 기록해도 Moai 속성은 한 벌만
        first_copy = os.path.join(self.work_dir, "first.docx")
        second_copy = os.path.join(self.work_dir, "second.docx")
        write_copy(source_path=source_path, output_path=first_copy, bundle=self.bundle)
        other_bundle = build_label_bundle(result=make_result(grade="C", estimated_item="2"), key_id="k1", secret=SECRET)
        write_copy(source_path=first_copy, output_path=second_copy, bundle=other_bundle)
        properties = read_copy_properties(second_copy)
        self.assertEqual((properties["MoaiGrade"], properties["MoaiPolicyItem"]), ("C", "2"))
        with zipfile.ZipFile(second_copy) as copy_zip:
            self.assertEqual(copy_zip.read("_rels/.rels").decode().count("custom-properties"), 1)

    def test_protected_files(self):   # Edge : 암호화 · DRM
        fake_drm = os.path.join(self.work_dir, "drm.docx")
        with open(fake_drm, "wb") as f:
            f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)   # OLE 머리 = 암호화 Office 모양
        self.assertTrue(detect_protected(fake_drm)[0])

        import pikepdf
        encrypted_pdf = os.path.join(self.work_dir, "enc.pdf")
        with pikepdf.open(os.path.join(SAMPLE_DIR, "보고서.pdf")) as pdf:
            pdf.save(encrypted_pdf, encryption=pikepdf.Encryption(owner="owner", user="user"))
        self.assertTrue(detect_protected(encrypted_pdf)[0])
        self.assertTrue(detect_protected(os.path.join(self.work_dir, "x.hwp"))[0])   # 지원 안 하는 형식


#######################################################################################################
# API 시험 (엔드포인트 함수를 직접 부름)
#######################################################################################################
class LabelApiTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 시험 전 준비 : 임시 폴더 · DB · 가짜 분류기 · 설정 사본(LABEL 켬)
    #------------------------------------------------------------------
    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_label_api_")
        self.real_work_dir = os.path.realpath(self.work_dir)
        self.out_dir = os.path.join(self.real_work_dir, "out")

        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "label.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.real_work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["LABEL"] = {
            "ENABLED": True, "ACTIVE_KEY_ID": "k1", "KEYS": {"k1": SECRET}, "OUTPUT_DIR": self.out_dir,
            "APPLY_FORMATS": [".docx", ".xlsx", ".pptx", ".pdf"], "TAG_MODE": "auto",
            "ADS_STREAM_NAME": STREAM, "SIDECAR_SUFFIX": SUFFIX,
        }
        app_module._load_settings = lambda: self.settings

        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = FakeLlmClassifier()
        self.saved_policy_version = app_module._g_policy_version
        # [bong][2026-12-16] MD-006 : 라벨 policy_version = 정책 묶음 지문 (등록부를 시험용으로 갈아끼움)
        self.saved_registry = app_module._g_policy_registry
        test_registry = PolicyRegistry()
        test_registry._register(name="cso_policy", kind="file", source="test", sha256="sha256:" + "e" * 64)
        app_module._g_policy_registry = test_registry
        app_module._g_policy_version = test_registry.version   # 아래 _save_result_for 가 같은 값을 저장하도록

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_policy_version = self.saved_policy_version
        app_module._g_policy_registry = self.saved_registry
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _write(self, name:str, text:str) -> str:
        path = os.path.join(self.real_work_dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def _classify(self, path:str):
        return app_module.classify(ClassifyRequest(source_type="document", path=path))

    #------------------------------------------------------------------
    # 사본 시험용 : docx 등은 실제 파싱(sdp) 없이 결과 행을 직접 저장
    #------------------------------------------------------------------
    def _save_result_for(self, path:str, grade:str="S", request_id:str="req-office", doc_id=None) -> str:
        store = result_store_module._g_result_store
        store.save_result({
            "request_id": request_id, "source_type": "document", "input_path": path, "status": "success",
            "result": {"label": {"C": "critical", "S": "secure", "O": "open"}[grade], "code": grade, "confidence": 0.9,
                       "probs": {"critical": 0.03, "secure": 0.91, "open": 0.06},
                       "rationale": {"policy_item": "5~8", "estimated_item": "6"}, "processing": {}},
            "error": None, "elapsed_ms": 1, "timestamp": datetime.now(timezone.utc).isoformat(),   # 지금 시각 = 가장 최근 판정
        }, doc_id=doc_id, content_sha256=file_sha256(path), policy_version=app_module._g_policy_version,
            engine_version="moai_decide test")
        return request_id

    def _status_of(self, func, *args, **kwargs) -> int:
        try:
            func(*args, **kwargs)
            return 200
        except HTTPException as e:
            return e.status_code

    def _body(self, response) -> dict:
        return json.loads(response.body)   # JSONResponse → dict

    #-------------------------------------------------------------------
    # US1 : 라벨 묶음
    #-------------------------------------------------------------------
    def test_label_after_classify(self):
        path = self._write("비밀.txt", "본 문서는 영업비밀인 반도체 공정 조건과 고객 단가표를 담고 있다.")
        response = self._classify(path)
        bundle = self._body(app_module.get_label(response.request_id))

        self.assertTrue(validate_against_schema(bundle)[0])
        self.assertEqual((bundle["grade"], bundle["content_sha256"], bundle["policy_version"]),
                         ("S", file_sha256(path), app_module._g_policy_registry.version))   # [bong][2026-12-16] MD-006 묶음 지문
        self.assertTrue(bundle["engine_version"].startswith("moai_decide "))

        verify_result = app_module.verify_label(LabelVerifyRequest(bundle=bundle))
        self.assertEqual((verify_result.valid, verify_result.reason, verify_result.stale), (True, "ok", False))

        bundle["grade"] = "O"   # 누가 등급을 고침
        tampered = app_module.verify_label(LabelVerifyRequest(bundle=bundle))
        self.assertEqual((tampered.valid, tampered.reason), (False, "signature_mismatch"))

    def test_label_errors(self):
        tiny = self._write("tiny.txt", "짧음")
        failed = self._classify(tiny)   # EXTRACTION_ERROR
        self.assertEqual(self._status_of(app_module.get_label, failed.request_id), 409)
        self.assertEqual(self._status_of(app_module.get_label, "없는-id"), 404)
        self.assertEqual(self._status_of(app_module.verify_label, LabelVerifyRequest()), 400)

        self.settings["LABEL"]["KEYS"] = {}
        self.assertEqual(self._status_of(app_module.get_label, failed.request_id), 503)
        self.settings["LABEL"]["ENABLED"] = False
        self.assertEqual(self._status_of(app_module.get_label, failed.request_id), 503)

    def test_url_input_has_no_hash(self):   # URL 입력은 원본 파일이 없어 content_sha256 = null
        self.assertIsNone(app_module._content_sha256_of("https://example.com/a.pdf"))
        self.assertEqual(app_module._content_sha256_of("/없는/파일.txt", known_sha256="f" * 64), "f" * 64)

    #-------------------------------------------------------------------
    # US4 : 해시로 다시 찾기
    #-------------------------------------------------------------------
    def test_by_hash(self):   # US4 시나리오 1 · 2
        path = self._write("공지.txt", "본 공문은 2026년 체육대회 일정을 알리는 문서입니다.")
        response = self._classify(path)
        sha = file_sha256(path)

        found = self._body(app_module.get_label_by_hash(sha))
        self.assertEqual((found["count"], found["labels"][0]["request_id"], found["labels"][0]["grade"]),
                         (1, response.request_id, "O"))
        self.assertEqual(self._body(app_module.get_label_by_hash("SHA256:" + sha.upper()))["count"], 1)   # 앞머리 · 대문자 허용

        with open(path, "a", encoding="utf-8") as f:
            f.write(" ")   # 한 바이트 바뀜
        with self.assertRaises(HTTPException) as caught:
            app_module.get_label_by_hash(file_sha256(path))
        self.assertEqual(caught.exception.status_code, 404)
        self.assertIn("재분류 필요", caught.exception.detail)
        self.assertEqual(self._status_of(app_module.get_label_by_hash, "1234"), 400)

    def test_by_hash_multiple_doc_ids(self):   # 같은 본문을 여러 문서가 공유
        path = self._write("공유.txt", "본 공문은 2026년 체육대회 일정을 알리는 문서입니다.")
        self._save_result_for(path, grade="O", request_id="r-old", doc_id="DOC-A")
        self._save_result_for(path, grade="S", request_id="r-new-a", doc_id="DOC-A")   # 같은 문서의 더 최근 판정
        store = result_store_module._g_result_store
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE classify_results SET created_at='2026-12-16T00:00:00+00:00' WHERE request_id='r-old'")
        conn.commit()
        conn.close()
        self._save_result_for(path, grade="O", request_id="r-b", doc_id="DOC-B")

        found = self._body(app_module.get_label_by_hash(file_sha256(path)))
        doc_ids = [label["doc_id"] for label in found["labels"]]
        self.assertEqual(sorted(doc_ids), ["DOC-A", "DOC-B"])   # doc_id 마다 1건
        label_a = [label for label in found["labels"] if label["doc_id"] == "DOC-A"][0]
        self.assertEqual(label_a["request_id"], "r-new-a")       # 그 문서의 최신 판정

    def test_restore_50_files_by_hash(self):   # SC-005
        for index in range(50):
            path = self._write(f"문서{index:02d}.txt", f"본 공문은 2026년 체육대회 {index}번 일정을 알리는 문서입니다.")
            response = self._classify(path)
            app_module.apply_label(LabelApplyRequest(request_id=response.request_id))
            os.remove(path + SUFFIX)   # 꼬리표가 사라짐
            found = self._body(app_module.get_label_by_hash(file_sha256(path)))
            self.assertEqual(found["labels"][0]["request_id"], response.request_id)

    #-------------------------------------------------------------------
    # US2 · US3 : apply
    #-------------------------------------------------------------------
    def test_apply_office_copy(self):   # US2 시나리오 1
        source_path = os.path.join(self.real_work_dir, "보고서.docx")
        shutil.copy(os.path.join(SAMPLE_DIR, "보고서.docx"), source_path)
        request_id = self._save_result_for(source_path)

        apply_result = app_module.apply_label(LabelApplyRequest(request_id=request_id))
        self.assertEqual(apply_result.mode, "copy")
        self.assertTrue(apply_result.original_unchanged)
        self.assertEqual(os.path.dirname(apply_result.output_path), self.out_dir)
        self.assertEqual(os.path.basename(apply_result.output_path), "보고서.S.req-offi.docx")
        self.assertEqual(apply_result.copy_sha256, file_sha256(apply_result.output_path))
        properties = read_copy_properties(apply_result.output_path)
        self.assertEqual((properties["MoaiGrade"], properties["MoaiPolicyItem"]), ("S", "6"))

        # 사본을 경로로 검증 : 사본은 원본과 내용이 달라 본문 비교는 건너뜀
        verify_result = app_module.verify_label(LabelVerifyRequest(path=apply_result.output_path))
        self.assertEqual((verify_result.valid, verify_result.source, verify_result.content_check), (True, "copy", "skipped_copy"))
        self.assertEqual(os.listdir(self.real_work_dir).count("보고서.docx" + SUFFIX), 0)   # 원본 옆에 아무것도 안 생김

    def test_apply_unsupported_format_uses_tag(self):   # US2 시나리오 2 · US3 시나리오 2
        hwp_path = os.path.join(self.real_work_dir, "보고서.hwp")
        with open(hwp_path, "wb") as f:
            f.write(b"HWP Document File" + bytes(range(200)))
        request_id = self._save_result_for(hwp_path, request_id="req-hwp")

        apply_result = app_module.apply_label(LabelApplyRequest(request_id=request_id))
        if os.name == "nt":
            self.assertIn(apply_result.mode, ["ads", "sidecar"])
        else:
            self.assertEqual(apply_result.mode, "sidecar")
            self.assertIn("윈도우가 아니라", apply_result.fallback_reason)
            self.assertEqual(apply_result.output_path, hwp_path + SUFFIX)
        self.assertTrue(apply_result.original_unchanged)

        verify_result = app_module.verify_label(LabelVerifyRequest(path=hwp_path))
        self.assertEqual((verify_result.valid, verify_result.content_check), (True, "match"))

    def test_transplanted_tag_is_mismatch(self):   # US3 시나리오 3
        first_path = self._write("가.txt", "본 문서는 영업비밀인 반도체 공정 조건을 담고 있다.")
        second_path = self._write("나.txt", "본 공문은 2026년 체육대회 일정을 알리는 문서입니다.")
        response = self._classify(first_path)
        app_module.apply_label(LabelApplyRequest(request_id=response.request_id))
        shutil.copy(first_path + SUFFIX, second_path + SUFFIX)   # 다른 파일의 꼬리표를 옮겨 붙임

        verify_result = app_module.verify_label(LabelVerifyRequest(path=second_path))
        self.assertEqual((verify_result.valid, verify_result.reason, verify_result.content_check),
                         (False, "content_mismatch", "mismatch"))

    def test_verify_path_no_tag_and_stale(self):
        path = self._write("공지.txt", "본 공문은 2026년 체육대회 일정을 알리는 문서입니다.")
        response = self._classify(path)
        no_tag = app_module.verify_label(LabelVerifyRequest(path=path))
        self.assertEqual((no_tag.valid, no_tag.reason, no_tag.db_grade), (False, "no_tag", "O"))   # 꼬리표 없어도 DB 등급은 알려 줌

        app_module.apply_label(LabelApplyRequest(request_id=response.request_id))
        self._save_result_for(path, grade="S", request_id="re-judged")   # 다시 판정했더니 S
        stale = app_module.verify_label(LabelVerifyRequest(path=path))
        self.assertEqual((stale.valid, stale.stale, stale.db_grade, stale.db_request_id), (True, True, "S", "re-judged"))

        self.assertEqual(self._status_of(app_module.verify_label, LabelVerifyRequest(path="/etc/hosts")), 400)
        self.assertEqual(self._status_of(app_module.verify_label, LabelVerifyRequest(path=path + ".none")), 404)

    def test_apply_variants(self):
        # copy=false 인 docx → 꼬리표
        docx_path = os.path.join(self.real_work_dir, "보고서.docx")
        shutil.copy(os.path.join(SAMPLE_DIR, "보고서.docx"), docx_path)
        request_id = self._save_result_for(docx_path, request_id="req-nocopy")
        self.assertEqual(app_module.apply_label(LabelApplyRequest(request_id=request_id, copy=False)).mode, "sidecar")

        # DRM 의심 docx → 꼬리표, 이유 기록
        drm_path = os.path.join(self.real_work_dir, "drm.docx")
        with open(drm_path, "wb") as f:
            f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)
        drm_request_id = self._save_result_for(drm_path, request_id="req-drm")
        drm_result = app_module.apply_label(LabelApplyRequest(request_id=drm_request_id))
        self.assertEqual(drm_result.mode, "sidecar")
        self.assertIn("DRM", drm_result.fallback_reason)

        # TAG_MODE=off → 아무것도 안 씀
        self.settings["LABEL"]["TAG_MODE"] = "off"
        hwp_path = os.path.join(self.real_work_dir, "off.hwp")
        with open(hwp_path, "wb") as f:
            f.write(b"HWP")
        off_request_id = self._save_result_for(hwp_path, request_id="req-off")
        off_result = app_module.apply_label(LabelApplyRequest(request_id=off_request_id))
        self.assertEqual((off_result.mode, off_result.output_path), ("off", ""))
        self.assertFalse(os.path.exists(hwp_path + SUFFIX))

    def test_apply_rejections(self):
        docx_path = os.path.join(self.real_work_dir, "보고서.docx")
        shutil.copy(os.path.join(SAMPLE_DIR, "보고서.docx"), docx_path)
        request_id = self._save_result_for(docx_path, request_id="req-reject")

        # 허용 폴더 밖 출력
        self.assertEqual(self._status_of(app_module.apply_label,
                                         LabelApplyRequest(request_id=request_id, output_dir="/etc/moai_out")), 400)
        # 분류 뒤 원본이 바뀜
        with open(docx_path, "ab") as f:
            f.write(b"\x00")
        with self.assertRaises(HTTPException) as caught:
            app_module.apply_label(LabelApplyRequest(request_id=request_id))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("재분류 필요", caught.exception.detail)

        # URL 로 분류한 결과
        result_store_module._g_result_store.save_result({
            "request_id": "req-url", "source_type": "document", "input_path": "https://example.com/a.pdf",
            "status": "success", "result": {"label": "open", "code": "O", "confidence": 0.9,
                                            "probs": {"critical": 0, "secure": 0, "open": 1}, "rationale": {}, "processing": {}},
        })
        self.assertEqual(self._status_of(app_module.apply_label, LabelApplyRequest(request_id="req-url")), 409)
        self.assertEqual(self._status_of(app_module.apply_label, LabelApplyRequest(request_id="없음")), 404)

    def test_apply_50_times_original_unchanged(self):   # SC-002
        samples = ["보고서.docx", "단가표.xlsx", "발표.pptx", "보고서.pdf"]
        for index in range(50):
            sample_name = samples[index % len(samples)]
            stem, extension = os.path.splitext(sample_name)
            source_path = os.path.join(self.real_work_dir, f"{stem}_{index:02d}{extension}")
            shutil.copy(os.path.join(SAMPLE_DIR, sample_name), source_path)
            sha256_before = file_sha256(source_path)
            request_id = self._save_result_for(source_path, request_id=f"req-{index:02d}-x")
            apply_result = app_module.apply_label(LabelApplyRequest(request_id=request_id))
            self.assertEqual(apply_result.mode, "copy", sample_name)
            self.assertTrue(apply_result.original_unchanged)
            self.assertEqual(file_sha256(source_path), sha256_before)

    #-------------------------------------------------------------------
    # FR-003 : MD-001 콜백 본문에 라벨
    #-------------------------------------------------------------------
    def test_callback_payload_has_label(self):
        from src.server.callback import build_payload, CallbackSender
        from src.server.job_queue import JobStore

        path = self._write("콜백.txt", "본 문서는 영업비밀인 반도체 공정 조건을 담고 있다.")
        response = self._classify(path)
        job = {"doc_id": "DOC-1", "job_id": "j_1", "status": "done", "result": {}, "request_id": response.request_id}

        label = app_module._label_for_callback(response.request_id)
        payload = build_payload(job=job, label=label)
        self.assertEqual(verify_bundle(payload["label"], {"k1": SECRET}), (True, "ok"))
        self.assertEqual(payload["policy_version"], app_module._g_policy_registry.version)

        self.settings["LABEL"]["ENABLED"] = False   # 꺼지면 label 은 null
        self.assertIsNone(app_module._label_for_callback(response.request_id))
        self.assertIsNone(build_payload(job=job, label=None)["label"])


if __name__ == "__main__":
    unittest.main()
