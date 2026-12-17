#----------------------------------------------------------------------
# MD-017 음성 파일 단독 판정 시험 — 형식 판별 · 워커 파싱 · 구간 묶기 · 구간 판정 합치기 · 서버 분기 · 트리아지 · 압축 안 음성
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_audio -v
# - 출처 : specs/MD-017-audio-classify/tasks.md T003 · T005 · T008 · T009 · T012 · T014 · T016 · T019 · T022
# - 주의 : 1) 모델 서버 · 음성 워커를 부르지 않는다.
#             받아쓰기(extract_audio) · 스트림 확인(probe_audio)은 가짜로 바꿔 끼우고,
#             LLM 은 글 속 'PROBS c s o' 줄을 확률로 쓰는 가짜 분류기를 쓴다.
#          2) 시험 음성 파일은 형식별 '맨 앞 표지' 만 갖춘 가짜 파일이다 (디코딩 시험은 audio_e2e_test.py).
#             파일 끝에 'KEY=이름' 을 넣어 가짜 받아쓰기가 어떤 전사를 돌려줄지 고른다.
#          3) 작업 폴더 삭제(FR-012) 시험만 진짜 subprocess 로 '가짜 워커 스크립트' 를 띄운다 (서버 파이썬으로).
#          4) 결과 저장소는 임시 DB (운영 DB 를 열지 않음).
#----------------------------------------------------------------------

import copy
import email.message
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module                          # noqa: E402
import src.server.result_store as result_store_module        # noqa: E402
import src.extractor.audio_extractor as audio_extractor_module   # noqa: E402
from src.extractor.audio_extractor import (                  # noqa: E402
    build_audio_worker_config, merge_audio_settings, extract_audio, stt_available, audio_fingerprint_values,
)
from src.extractor.video_extractor import build_worker_config   # noqa: E402
from src.loader.audio_detect import detect_audio_format, DEFAULT_AUDIO_EXTENSIONS, unsupported_audio_message   # noqa: E402
from src.loader.container_loader import merge_container_settings, source_type_for   # noqa: E402
from src.classifier.audio_classifier import (               # noqa: E402
    build_chunks, classify_audio, check_no_speech, split_into_sentences, format_clock, format_range, pick_deciding_chunk,
)
from src.server.schemas import ClassifyOptions, ClassifyRequest, SourceType, Status   # noqa: E402
from src.server.triage import (                              # noqa: E402
    DEFAULT_TRIAGE_SETTINGS, REASON_AUDIO_TRUNCATED, REASON_NO_SPEECH, REASON_UNDERCLASS_C, REVIEW_REASONS_BY_RISK,
    decide_review_status,
)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src", "worker"))
import audio_worker                                          # noqa: E402  (워커의 순수 함수만 — 표준 라이브러리만 씀)

# 확신 높은 확률 (트리아지 다른 규칙에 걸리지 않게)
SURE_O = (0.01, 0.02, 0.97)
SURE_S = (0.01, 0.97, 0.02)
SURE_C = (0.97, 0.02, 0.01)
NO_SAMPLE_TRIAGE = dict(DEFAULT_TRIAGE_SETTINGS)
NO_SAMPLE_TRIAGE["SAMPLE_RATE"] = 0.0


#######################################################################################################
# 시험 도우미 — 형식별 맨 앞 표지 · 가짜 분류기 · 가짜 받아쓰기
#######################################################################################################

# 형식별 맨 앞 바이트 (spec '지원 형식' 1) 표의 '내용 판별 표지')
AUDIO_HEADS = {
    "mp3_id3": b"ID3\x04\x00\x00\x00\x00\x00\x00",
    "mp3_sync": b"\xff\xfb\x90\x64\x00\x00\x00\x00",
    "wav": b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00",
    "m4a": b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00",
    "mp4": b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00",
    "heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00",
    "aac": b"\xff\xf1\x50\x80\x02\x1f\xfc",
    "flac": b"fLaC\x00\x00\x00\x22",
    "ogg": b"OggS\x00\x02" + b"\x00" * 22 + b"\x01vorbis",
    "opus": b"OggS\x00\x02" + b"\x00" * 22 + b"OpusHead",
    "wma": bytes([0x30, 0x26, 0xB2, 0x75, 0x8E, 0x66, 0xCF, 0x11, 0xA6, 0xD9, 0x00, 0xAA]),
    "amr": b"#!AMR\n",
    "webm": bytes([0x1A, 0x45, 0xDF, 0xA3, 0x9F, 0x42, 0x86, 0x81]),
    "gsm": b"\xd8\x20\xa2\xe1\x5a\x50\x00\x49",   # GSM 06.10 원시 — 표지 없음
    "pdf": b"%PDF-1.7\n",
    "docx": b"PK\x03\x04\x14\x00\x06\x00",
    "text": "그냥 글 파일입니다.".encode("utf-8"),
}


def audio_bytes(kind:str, key:str="") -> bytes:
    data = AUDIO_HEADS[kind]
    if len(data) < 64:
        data = data + b"\x00" * (64 - len(data))   # 판별기는 앞 64바이트를 읽음
    if key:
        data = data + f"\nKEY={key}\n".encode("ascii")
    return data


def write_bytes(path:str, data:bytes) -> str:
    with open(path, "wb") as out_file:
        out_file.write(data)
    return path


def probs_line(probs:tuple) -> str:
    return f"PROBS {probs[0]} {probs[1]} {probs[2]}"


def fake_result(c_prob:float, s_prob:float, o_prob:float) -> dict:
    probs = {"critical": c_prob, "secure": s_prob, "open": o_prob}
    label = max(probs, key=lambda key: probs[key])
    code = {"critical": "C", "secure": "S", "open": "O"}[label]
    policy_item = {"C": "1~4", "S": "5~8", "O": "O"}[code]
    return {"grade": label, "code": code, "confidence": probs[label], "probs": probs,
            "rationale": {"primary_reason": f"가짜 판정 {code}", "detail": "d", "policy_item": policy_item,
                          "keywords": ["가짜키워드"] if code != "O" else []}}


#------------------------------------------------------------------
# 가짜 LLM : 글 속 'PROBS c s o' 를 확률로 (여러 개면 가장 높은 C 확률 줄), 받은 글을 모두 기록
#------------------------------------------------------------------
class RecordingFakeClassifier:
    model = "fake-model"

    def __init__(self):
        self.texts:list = []

    def classify_with_rationale(self, text:str):
        self.texts.append(text)
        best = SURE_O
        for token_index, token in enumerate(text.split()):
            if token == "PROBS":
                parts = text.split()[token_index + 1:token_index + 4]
                candidate = (float(parts[0]), float(parts[1]), float(parts[2]))
                if candidate[0] + candidate[1] > best[0] + best[1]:
                    best = candidate
        return fake_result(best[0], best[1], best[2]), 0


#------------------------------------------------------------------
# 가짜 받아쓰기 결과 하나 (워커 extract_result.json 모양)
#------------------------------------------------------------------
def worker_result(segments:list, duration_sec:float=60.0, transcribed_sec:float=None, truncated:bool=False,
                  speech_ratio:float=0.6, language:str="ko") -> dict:
    if transcribed_sec is None:
        transcribed_sec = duration_sec
    return {"status": "success", "error": None, "error_code": None,
            "duration_sec": duration_sec, "transcribed_sec": transcribed_sec, "truncated": truncated,
            "max_audio_sec": 7200, "language": language, "transcript": segments,
            "speech_features": {"speech_sec": transcribed_sec * speech_ratio, "speech_ratio": speech_ratio,
                                "chars_per_min": 300.0, "segment_count": len(segments)},
            "format": "mp3", "codec": "mp3", "sample_rate": 44100, "has_video": False, "audio_stream_count": 1,
            "repeat_dropped": 0, "timing": {"decode_sec": 0.1, "stt_sec": 1.0, "total_sec": 1.2}}


def seg(start:float, end:float, text:str) -> dict:
    return {"start": start, "end": end, "text": text}


#######################################################################################################
# 1) 형식 판별 (T003 · SC-008 확장자 없는 파일)
#######################################################################################################
class AudioDetectTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="md017_detect_")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _detect(self, name:str, kind:str):
        path = write_bytes(os.path.join(self.work_dir, name), audio_bytes(kind))
        return detect_audio_format(path=path, extensions=DEFAULT_AUDIO_EXTENSIONS)

    def test_ten_extensions_with_markers(self):
        cases = [("a.mp3", "mp3_id3", "mp3"), ("b.mp3", "mp3_sync", "mp3"), ("c.wav", "wav", "wav"),
                 ("d.m4a", "m4a", "mp4"), ("e.aac", "aac", "aac"), ("f.flac", "flac", "flac"),
                 ("g.ogg", "ogg", "ogg"), ("h.opus", "opus", "opus"), ("i.wma", "wma", "asf"),
                 ("j.amr", "amr", "amr"), ("k.gsm", "gsm", "gsm")]
        for name, kind, expected_format in cases:
            detection = self._detect(name, kind)
            self.assertTrue(detection["is_audio"], name)
            self.assertEqual(detection["format"], expected_format, name)
        # .gsm 은 표지가 없어 확장자로만
        self.assertEqual(self._detect("k2.gsm", "gsm")["by"], "extension")
        # 영상도 담는 형식은 스트림 확인 필요
        self.assertTrue(self._detect("d2.m4a", "m4a")["needs_stream_check"])
        self.assertTrue(self._detect("i2.wma", "wma")["needs_stream_check"])
        self.assertFalse(self._detect("c2.wav", "wav")["needs_stream_check"])

    def test_uppercase_extension(self):
        detection = self._detect("회의.MP3", "mp3_id3")
        self.assertTrue(detection["is_audio"])
        self.assertEqual(detection["extension"], ".mp3")
        self.assertTrue(self._detect("통화.WAV", "gsm")["is_audio"])   # 표지가 엉뚱해도 목록 확장자면 확장자로

    def test_no_extension_by_marker_except_gsm(self):   # SC-008 : 확장자를 지운 파일도 (.gsm 빼고) 음성
        for kind in ["mp3_id3", "mp3_sync", "wav", "m4a", "aac", "flac", "ogg", "opus", "wma", "amr"]:
            detection = self._detect(f"noext_{kind}", kind)
            self.assertTrue(detection["is_audio"], kind)
            self.assertEqual(detection["by"], "magic", kind)
        self.assertFalse(self._detect("noext_gsm", "gsm")["is_audio"])

    def test_unlisted_audio_extension_is_unsupported(self):   # FR-014 : .vox 는 거부
        detection = self._detect("sound.vox", "gsm")
        self.assertFalse(detection["is_audio"])
        self.assertTrue(detection["unsupported"])
        message = unsupported_audio_message(extension=".vox", extensions=DEFAULT_AUDIO_EXTENSIONS)
        self.assertIn(".mp3", message)
        self.assertIn(".gsm", message)
        # 목록에 넣으면 받음 (.aiff 같은 형식)
        path = write_bytes(os.path.join(self.work_dir, "x.aiff"), audio_bytes("gsm"))
        self.assertTrue(detect_audio_format(path=path, extensions=DEFAULT_AUDIO_EXTENSIONS + [".aiff"])["is_audio"])

    def test_document_markers_are_not_audio(self):   # 확장자는 음성이지만 내용이 문서
        pdf_detection = self._detect("fake.mp3", "pdf")
        self.assertFalse(pdf_detection["is_audio"])
        self.assertIn("확장자와 내용 형식 불일치", pdf_detection["mismatch_note"])
        self.assertIn("PDF", pdf_detection["mismatch_note"])
        docx_detection = self._detect("fake.wav", "docx")
        self.assertFalse(docx_detection["is_audio"])
        self.assertTrue(docx_detection["mismatch_note"])
        # 문서 확장자의 문서는 메모 없음
        self.assertEqual(self._detect("real.pdf", "pdf")["mismatch_note"], "")

    def test_non_audio_files(self):
        self.assertFalse(self._detect("photo.heic", "heic")["is_audio"])     # HEIC 사진(ftyp heic)
        self.assertFalse(self._detect("noext_heic", "heic")["is_audio"])
        self.assertFalse(self._detect("data.bin", "mp3_sync")["is_audio"])   # 약한 표지 + 엉뚱한 확장자
        self.assertFalse(self._detect("memo.txt", "text")["is_audio"])

    def test_video_container_extension_needs_stream_check(self):   # spec '지원 형식' 2)
        for name, kind in [("rec.mp4", "mp4"), ("rec.3gp", "mp4"), ("rec.webm", "webm")]:
            detection = self._detect(name, kind)
            self.assertTrue(detection["is_audio"], name)
            self.assertTrue(detection["needs_stream_check"], name)
            self.assertEqual(detection["mismatch_note"], "", name)

    def test_strong_marker_with_wrong_extension_notes_mismatch(self):
        detection = self._detect("녹음.txt", "wav")
        self.assertTrue(detection["is_audio"])
        self.assertIn("확장자와 내용 형식 불일치", detection["mismatch_note"])

    def test_container_source_type_for_audio(self):   # T020
        self.assertEqual(source_type_for("voicemail.WAV"), "audio")
        self.assertEqual(source_type_for("a.mp3"), "audio")
        self.assertEqual(source_type_for("clip.mp4"), "video")
        self.assertEqual(source_type_for("memo.txt"), "document")


#######################################################################################################
# 2) 워커 순수 함수 — ffmpeg -i 출력 파싱 · 반복 거르기 (T005 · T023)
#######################################################################################################
FFMPEG_MP3_WITH_COVER = """Input #0, mp3, from 'a.mp3':
  Metadata:
    title           : 회의
  Duration: 00:03:12.45, start: 0.025057, bitrate: 128 kb/s
  Stream #0:0: Audio: mp3 (mp3float), 44100 Hz, stereo, fltp, 128 kb/s
  Stream #0:1: Video: mjpeg (Baseline), yuvj420p(pc, bt470bg/unknown/unknown), 500x500, 90k tbr, 90k tbn (attached pic)
At least one output file must be specified"""

FFMPEG_MP4_AUDIO_ONLY = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'rec.mp4':
  Duration: 01:02:03.50, start: 0.000000, bitrate: 66 kb/s
  Stream #0:0[0x1](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, mono, fltp, 64 kb/s (default)
At least one output file must be specified"""

FFMPEG_MP4_WITH_VIDEO = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'clip.mp4':
  Duration: 00:00:10.00, start: 0.000000, bitrate: 900 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 640x360, 800 kb/s, 30 fps (default)
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 96 kb/s (default)"""

FFMPEG_INVALID = """sound.vox: Invalid data found when processing input"""


class AudioWorkerParseTest(unittest.TestCase):

    def test_cover_art_is_not_video(self):
        info = audio_worker.parse_ffmpeg_info(FFMPEG_MP3_WITH_COVER)
        self.assertTrue(info["has_audio"])
        self.assertFalse(info["has_video"])
        self.assertEqual(info["audio_codec"], "mp3")
        self.assertEqual(info["sample_rate"], 44100)
        self.assertAlmostEqual(info["duration_sec"], 192.45, places=2)
        self.assertEqual(info["format_name"], "mp3")

    def test_audio_only_mp4(self):
        info = audio_worker.parse_ffmpeg_info(FFMPEG_MP4_AUDIO_ONLY)
        self.assertTrue(info["has_audio"])
        self.assertFalse(info["has_video"])
        self.assertEqual(info["audio_codec"], "aac")
        self.assertAlmostEqual(info["duration_sec"], 3723.5, places=2)
        self.assertEqual(info["format_name"], "mov,mp4,m4a,3gp,3g2,mj2")

    def test_mp4_with_video(self):
        info = audio_worker.parse_ffmpeg_info(FFMPEG_MP4_WITH_VIDEO)
        self.assertTrue(info["has_video"])
        self.assertTrue(info["has_audio"])
        self.assertEqual(info["video_stream_count"], 1)

    def test_invalid_input(self):
        info = audio_worker.parse_ffmpeg_info(FFMPEG_INVALID)
        self.assertFalse(info["has_audio"])
        self.assertFalse(info["has_video"])
        self.assertEqual(info["duration_sec"], 0.0)
        self.assertFalse(audio_worker.parse_ffmpeg_info("")["has_audio"])

    def test_collapse_repeated_segments(self):   # US4 수용 2 : 같은 문구 3번 이상 연속 → 1번
        segments = [seg(0, 2, "안녕하세요"), seg(2, 4, "감사합니다."), seg(4, 6, "감사합니다"), seg(6, 8, " 감사합니다 !"),
                    seg(8, 10, "회의를 시작합니다"), seg(10, 12, "네"), seg(12, 14, "네")]
        kept, dropped = audio_worker.collapse_repeats(segments=segments, min_repeat=3)
        texts = [segment["text"] for segment in kept]
        self.assertEqual(texts, ["안녕하세요", "감사합니다.", "회의를 시작합니다", "네", "네"])   # '네' 2번은 문턱 미만이라 그대로
        self.assertEqual(dropped, 2)
        self.assertEqual(segments[2]["text"], "감사합니다")   # 원본은 그대로

    def test_collapse_repeated_sentences_in_one_segment(self):
        kept, dropped = audio_worker.collapse_repeats(
            segments=[seg(0, 30, "시청해 주셔서 감사합니다. 시청해 주셔서 감사합니다. 시청해 주셔서 감사합니다. 다음 안건입니다.")],
            min_repeat=3)
        self.assertEqual(kept[0]["text"], "시청해 주셔서 감사합니다. 다음 안건입니다.")
        self.assertEqual(dropped, 2)

    def test_collapse_off(self):
        segments = [seg(0, 1, "a"), seg(1, 2, "a"), seg(2, 3, "a")]
        kept, dropped = audio_worker.collapse_repeats(segments=segments, min_repeat=0)
        self.assertEqual(len(kept), 3)
        self.assertEqual(dropped, 0)


#######################################################################################################
# 3) 구간 묶기 · 구간 판정 합치기 (T009 · T022)
#######################################################################################################
class AudioChunkTest(unittest.TestCase):

    def test_chunks_respect_segment_boundaries_and_limit(self):
        segments = [seg(index * 10, index * 10 + 9, "가" * 40) for index in range(10)]   # 조각마다 40자
        chunks = build_chunks(transcript=segments, max_chars=100, overlap_segments=1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk["text"]), 100)
        # 첫 구간 = 조각 0·1 (40+1+40=81, 셋이면 122 > 100)
        self.assertEqual(chunks[0]["start"], 0)
        self.assertEqual(chunks[0]["end"], 19)
        self.assertEqual(chunks[0]["segment_count"], 2)
        # 둘째 구간은 앞 구간의 마지막 조각(1)으로 시작 (겹침)
        self.assertEqual(chunks[1]["start"], 10)
        # 모든 조각이 어딘가에 들어감 (마지막 조각 포함)
        self.assertEqual(chunks[-1]["end"], 99)

    def test_no_overlap(self):
        segments = [seg(index, index + 1, "나" * 40) for index in range(4)]
        chunks = build_chunks(transcript=segments, max_chars=100, overlap_segments=0)
        self.assertEqual([chunk["start"] for chunk in chunks], [0, 2])

    def test_overlap_dropped_when_it_does_not_fit(self):
        segments = [seg(0, 1, "가" * 30), seg(1, 2, "나" * 90)]
        chunks = build_chunks(transcript=segments, max_chars=100, overlap_segments=1)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[1]["text"], "나" * 90)   # 겹치면 121자 → 겹침을 뺌

    def test_long_single_segment_is_split(self):
        segments = [seg(0, 5, "짧은 앞말"), seg(5, 65, "다" * 250), seg(65, 70, "짧은 뒷말")]
        chunks = build_chunks(transcript=segments, max_chars=100, overlap_segments=1)
        long_pieces = [chunk for chunk in chunks if chunk["start"] == 5 and chunk["end"] == 65]
        self.assertEqual(len(long_pieces), 3)                    # 100 + 100 + 50
        self.assertEqual("".join(piece["text"] for piece in long_pieces), "다" * 250)
        self.assertEqual(chunks[0]["text"], "짧은 앞말")
        self.assertEqual(chunks[-1]["text"], "짧은 뒷말")

    def test_empty_transcript(self):
        self.assertEqual(build_chunks(transcript=[], max_chars=100), [])
        self.assertEqual(build_chunks(transcript=[seg(0, 1, "  ")], max_chars=100), [])

    def test_split_into_sentences(self):   # [bong][2026-12-17] 문장 나누기 · 시각 글자 비율
        sentences = split_into_sentences([seg(10, 20, "가나다라. 마바사아?"), seg(20, 22, "  "), seg(22, 30, "끝 없는 문장"),
                                          seg(30, 40, "이용객이 3.5% 늘었습니다. 1.5억 원입니다.")])
        texts = [sentence["text"] for sentence in sentences]
        self.assertEqual(texts, ["가나다라.", "마바사아?", "끝 없는 문장", "이용객이 3.5% 늘었습니다.", "1.5억 원입니다."])   # 소수점은 안 자름
        self.assertEqual(sentences[0]["start"], 10)
        self.assertEqual(sentences[0]["end"], 14.55)       # 11글자 중 앞 5글자(공백 포함 6번째 전) → 10 + 10*5/11
        self.assertEqual(sentences[1]["end"], 20)
        self.assertEqual(sentences[2]["start"], 22)

    def test_sensitive_sentence_not_diluted(self):   # [bong][2026-12-17] 실서버 e2e 희석 문제 재현 (가짜 LLM : 공개 문장이 섞이면 O)
        class DilutingClassifier(RecordingFakeClassifier):
            def classify_with_rationale(self, text:str):
                self.texts.append(text)
                sensitive = "직원 주민번호와 계좌번호, 집 주소와 휴대전화 번호를 지금부터 한 사람씩 차례로 불러 드리겠습니다."
                if sensitive in text and len(sensitive) >= len(text) * 0.4:   # 민감 문장이 글의 40% 이상일 때만 S (희석 흉내)
                    return fake_result(0.01, 0.97, 0.02), 0
                return fake_result(*SURE_O), 0
        segments:list = []
        for index in range(20):
            segments.append(seg(index * 10, index * 10 + 10, f"{index}번 강당에서 행사가 열립니다. 누구나 참여할 수 있습니다."))
        segments.append(seg(200, 215, "직원 주민번호와 계좌번호, 집 주소와 휴대전화 번호를 지금부터 한 사람씩 차례로 불러 드리겠습니다. "
                                      "3번 강당에서 음악회가 열립니다. 4번 강당에서 강연이 열립니다."))
        outcome, _ = classify_audio(extract_result=worker_result(segments, duration_sec=215), llm_classifier=DilutingClassifier(),
                                    audio_settings=merge_audio_settings({}), max_chars=1500)
        self.assertEqual(outcome["code"], "S")
        self.assertLessEqual(abs(outcome["deciding_chunk"]["start"] - 200), 30)
        # 예전 방식(1500자 · 조각 그대로)이면 묻혀서 O
        outcome_old, _ = classify_audio(extract_result=worker_result(segments, duration_sec=215), llm_classifier=DilutingClassifier(),
                                        audio_settings=merge_audio_settings({"CHUNK_CHARS": 1500, "SPLIT_SENTENCES": False}), max_chars=1500)
        self.assertEqual(outcome_old["code"], "O")

    def test_clock_format(self):
        self.assertEqual(format_clock(192.4), "03:12")
        self.assertEqual(format_clock(3725), "1:02:05")
        self.assertEqual(format_range(192, 205), "03:12~03:25")

    def test_single_chunk_keeps_document_probs_and_input(self):   # SC-002 : 글 파일 판정과 같은 입력 · 확률
        classifier = RecordingFakeClassifier()
        segments = [seg(0, 3, "직원 연락처를 불러 드립니다"), seg(3, 6, probs_line((0.05, 0.85, 0.10)))]
        outcome, error = classify_audio(extract_result=worker_result(segments), llm_classifier=classifier,
                                        audio_settings=merge_audio_settings({}), max_chars=1500)
        self.assertEqual(error, 0)
        self.assertEqual(outcome["code"], "S")
        self.assertEqual(outcome["probs"], {"critical": 0.05, "secure": 0.85, "open": 0.10})
        self.assertIsNone(outcome["combined"])
        # LLM 에 간 글 = 전사를 이어 붙인 글 그대로 (음성 특징 문구 없음 — 결정 4)
        self.assertEqual(classifier.texts, ["직원 연락처를 불러 드립니다 " + probs_line((0.05, 0.85, 0.10))])
        for forbidden in ["말하는 비율", "음성 특징", "분당", "speech"]:
            self.assertNotIn(forbidden, classifier.texts[0])

    def test_late_sensitive_chunk_decides_and_noisy_or(self):   # US2 : 끝부분 민감 발언
        classifier = RecordingFakeClassifier()
        segments:list = []
        for index in range(30):   # 공개 안내 30분 (분마다 조각 하나, 60자)
            segments.append(seg(index * 60, index * 60 + 50, "공개 안내 방송입니다 " + "라" * 48))
        segments.append(seg(1800, 1815, "대외비 작전 계획 " + probs_line(SURE_C)))
        outcome, error = classify_audio(extract_result=worker_result(segments, duration_sec=1820),
                                        llm_classifier=classifier, audio_settings=merge_audio_settings({}), max_chars=300)
        self.assertEqual(error, 0)
        self.assertGreater(outcome["chunk_count"], 1)
        self.assertEqual(outcome["code"], "C")
        self.assertEqual(outcome["deciding_chunk"]["end"], 1815)
        self.assertGreater(outcome["deciding_chunk"]["start"], 1500)   # 결정 구간이 끝부분 (앞 25분 안이 아님)
        self.assertLessEqual(outcome["deciding_chunk"]["start"], 1800)  # 민감 발언(30:00)을 담음
        self.assertIsNotNone(outcome["combined"])
        self.assertAlmostEqual(sum(outcome["probs"].values()), 1.0, places=5)
        self.assertGreaterEqual(outcome["probs"]["critical"], SURE_C[0])
        # 구간 요약에는 글이 없음 (FR-012)
        for chunk in outcome["chunks"]:
            self.assertNotIn("text", chunk)

    def test_noisy_or_raises_c_probability_across_chunks(self):   # 구간 10개 각 P(C)=0.08 → 합친 P(C)≈0.57
        classifier = RecordingFakeClassifier()
        segments = []
        for index in range(10):
            segments.append(seg(index * 10, index * 10 + 9, f"구간{index} " + probs_line((0.08, 0.02, 0.90)) + " " + "마" * 70))
        outcome, _ = classify_audio(extract_result=worker_result(segments), llm_classifier=classifier,
                                    audio_settings=merge_audio_settings({"CHUNK_OVERLAP_SEGMENTS": 0}), max_chars=100)
        self.assertEqual(outcome["chunk_count"], 10)
        self.assertEqual(outcome["code"], "O")
        self.assertAlmostEqual(outcome["probs"]["critical"], 1 - (0.92 ** 10), places=4)
        review = decide_review_status(code=outcome["code"], probs=outcome["probs"], request_id="r1",
                                      triage_settings=NO_SAMPLE_TRIAGE)
        self.assertEqual(review["review_reason"], REASON_UNDERCLASS_C)

    def test_pick_deciding_chunk_tie_break(self):
        results = [{"code": "S", "label": "secure", "probs": {"secure": 0.6}},
                   {"code": "S", "label": "secure", "probs": {"secure": 0.9}},
                   {"code": "O", "label": "open", "probs": {"open": 0.99}}]
        self.assertEqual(pick_deciding_chunk(results), 1)

    def test_no_speech(self):   # US4 수용 1
        classifier = RecordingFakeClassifier()
        silent = worker_result([], speech_ratio=0.0)
        outcome, error = classify_audio(extract_result=silent, llm_classifier=classifier,
                                        audio_settings=merge_audio_settings({}), max_chars=1500)
        self.assertEqual(error, 0)
        self.assertEqual(outcome["code"], "O")
        self.assertEqual(outcome["review_hint"], "no_speech")
        self.assertEqual(classifier.texts, [])   # LLM 을 부르지 않음
        # 말하는 비율은 높아도 전사가 너무 짧으면 no_speech
        short = worker_result([seg(0, 1, "네")], speech_ratio=0.9)
        self.assertTrue(check_no_speech(short, min_speech_ratio=0.05, min_chars=20)[0])
        # 전사는 길어도 말하는 비율이 문턱 미만이면 no_speech
        sparse = worker_result([seg(0, 1, "가" * 50)], speech_ratio=0.01)
        self.assertTrue(check_no_speech(sparse, min_speech_ratio=0.05, min_chars=20)[0])


#######################################################################################################
# 4) 트리아지 규칙 · 설정 (T016 · T022)
#######################################################################################################
class AudioTriageTest(unittest.TestCase):

    def test_truncated_before_underclass_risk(self):
        probs = {"critical": 0.3, "secure": 0.1, "open": 0.6}   # O 판정인데 P(C) 높음
        review = decide_review_status(code="O", probs=probs, request_id="r", triage_settings=NO_SAMPLE_TRIAGE,
                                      audio_truncated=True)
        self.assertEqual(review["review_reason"], REASON_AUDIO_TRUNCATED)
        self.assertEqual(review["provisional_grade"], "C")   # 잠정 등급은 상향 위험 그대로

    def test_no_speech_goes_to_review(self):
        review = decide_review_status(code="O", probs={"critical": 0.0, "secure": 0.0, "open": 1.0}, request_id="r",
                                      triage_settings=NO_SAMPLE_TRIAGE, no_speech=True)
        self.assertEqual(review["review_status"], "needs_review")
        self.assertEqual(review["review_reason"], REASON_NO_SPEECH)
        # 설정으로 끌 수 있음
        settings = dict(NO_SAMPLE_TRIAGE, REVIEW_NO_SPEECH=False)
        review = decide_review_status(code="O", probs={"critical": 0.0, "secure": 0.0, "open": 1.0}, request_id="r",
                                      triage_settings=settings, no_speech=True)
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_reasons_listed(self):
        self.assertIn(REASON_AUDIO_TRUNCATED, REVIEW_REASONS_BY_RISK)
        self.assertIn(REASON_NO_SPEECH, REVIEW_REASONS_BY_RISK)
        self.assertLess(REVIEW_REASONS_BY_RISK.index(REASON_AUDIO_TRUNCATED), REVIEW_REASONS_BY_RISK.index(REASON_NO_SPEECH))

    def test_settings_defaults_and_fingerprint_keys(self):
        merged = merge_audio_settings({"EXTENSIONS": ["MP3", "wav"]})
        self.assertEqual(merged["EXTENSIONS"], [".mp3", ".wav"])
        self.assertEqual(merged["MAX_AUDIO_SEC"], 7200)
        values = audio_fingerprint_values(merge_audio_settings({}))
        self.assertEqual(sorted(values.keys()), sorted(["CHUNK_CHARS", "CHUNK_OVERLAP_SEGMENTS", "SPLIT_SENTENCES", "COMBINE_MIN_P",
                                                       "MIN_SPEECH_RATIO", "MIN_TRANSCRIPT_CHARS", "REPEAT_COLLAPSE"]))
        self.assertEqual(merge_container_settings({})["MAX_AUDIO_SEC_TOTAL"], 3600)

    def test_max_audio_sec_default_none_keeps_video_1200(self):   # T008 회귀 : 동영상 워커에는 여전히 1200
        self.assertIsNone(ClassifyOptions().max_audio_sec)
        captured:dict = {}
        saved_extract_video = app_module.extract_video
        saved_video_classifier = app_module._g_video_classifier
        saved_vlm = app_module._g_vlm_classifier
        saved_selfcheck = app_module._g_llm_selfcheck

        def fake_extract_video(source, settings, skip_stt=0):
            captured["settings"] = settings
            return {}, 3001
        try:
            app_module.extract_video = fake_extract_video
            app_module._g_video_classifier = object()
            app_module._g_vlm_classifier = object()   # [bong][2026-12-17] 기본 판정 방식(vlm_direct)은 VLM 분류기를 먼저 확인
            app_module._g_llm_selfcheck = None
            request = ClassifyRequest(source_type="video", path="/tmp/none.mp4")
            app_module._classify_video(request, "rid", 0.0)
        finally:
            app_module.extract_video = saved_extract_video
            app_module._g_video_classifier = saved_video_classifier
            app_module._g_vlm_classifier = saved_vlm
            app_module._g_llm_selfcheck = saved_selfcheck
        self.assertEqual(build_worker_config(captured["settings"])["max_audio_sec"], 1200)


#######################################################################################################
# 5) 추출기 — 실제 subprocess 로 가짜 워커를 띄워 결과 읽기 · 오류 코드 · 작업 폴더 삭제 (FR-012) · 리눅스 거부 (T014)
#######################################################################################################
FAKE_WORKER_SCRIPT = r'''
import json, os, sys
args = sys.argv[1:]
out_dir = args[args.index("--out-dir") + 1]
source = args[args.index("--source") + 1]
os.makedirs(out_dir, exist_ok=True)
if "--probe" in args:
    result = {"status": "success", "has_video": False, "has_audio": True, "duration_sec": 12.0}
    name = "probe.json"
elif "BROKEN" in os.path.basename(source):
    result = {"status": "error", "error": "decode", "error_code": "AUDIO_DECODE_FAILED"}
    name = "extract_result.json"
else:
    max_sec = int(args[args.index("--max-audio-sec") + 1])
    result = {"status": "success", "transcript": [{"start": 0, "end": 1, "text": "비밀 전사 원문"}],
              "duration_sec": 12.0, "transcribed_sec": min(12.0, max_sec), "truncated": max_sec < 12}
    name = "extract_result.json"
with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False)
sys.exit(1 if result["status"] == "error" else 0)
'''


class AudioExtractorTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md017_extract_"))
        self.tmp_root = os.path.join(self.work_dir, "audio_tmp")
        self.worker_path = write_bytes(os.path.join(self.work_dir, "fake_worker.py"), FAKE_WORKER_SCRIPT.encode("utf-8"))
        self.audio_cfg = build_audio_worker_config({"AUDIO": {"TMP_DIR": self.tmp_root}})
        self.audio_cfg["worker_python"] = sys.executable
        self.audio_cfg["worker_script"] = self.worker_path

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_extract_reads_result_and_removes_work_dir(self):
        source = write_bytes(os.path.join(self.work_dir, "meeting.wav"), audio_bytes("wav"))
        result, error_code, _message = extract_audio(source=source, audio_cfg=self.audio_cfg, max_audio_sec=5)
        self.assertEqual(error_code, "")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["transcribed_sec"], 5)
        self.assertEqual(os.listdir(self.tmp_root), [])   # 전사 JSON 이 든 작업 폴더를 지움

    def test_decode_failure_maps_code_and_removes_work_dir(self):
        source = write_bytes(os.path.join(self.work_dir, "BROKEN.mp3"), audio_bytes("mp3_id3"))
        _result, error_code, _message = extract_audio(source=source, audio_cfg=self.audio_cfg)
        self.assertEqual(error_code, "AUDIO_DECODE_FAILED")
        self.assertEqual(os.listdir(self.tmp_root), [])

    def test_probe(self):
        source = write_bytes(os.path.join(self.work_dir, "rec.mp4"), audio_bytes("mp4"))
        probe, error_code, _message = audio_extractor_module.probe_audio(path=source, audio_cfg=self.audio_cfg)
        self.assertEqual(error_code, "")
        self.assertFalse(probe["has_video"])
        self.assertEqual(os.listdir(self.tmp_root), [])

    def test_linux_has_no_stt(self):   # T014
        with mock.patch.object(audio_extractor_module.sys, "platform", "linux"):
            ok, message = stt_available(self.audio_cfg)
        self.assertFalse(ok)
        self.assertIn("음성 받아쓰기 모델 없음", message)


#######################################################################################################
# 6) 서버 흐름 — 분기 · 응답 · 근거 시각 · 발췌 · 트리아지 · 동기 안내 · 압축 안 음성 (T011 · T012 · T013 · T016 · T019)
#   => 서버 함수를 직접 부름 (test_container 와 같은 방식)
#######################################################################################################
class AudioApiTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md017_api_"))

        self.saved_store = result_store_module._g_result_store
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=os.path.join(self.work_dir, "r.db"))

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["SECURITY"]["INCLUDE_EXCERPT"] = False
        self.settings["TRIAGE"] = dict(NO_SAMPLE_TRIAGE)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["ASYNC"] = dict(self.settings.get("ASYNC") or {}, ENABLED=False)
        self.settings["AUDIO"] = merge_audio_settings({"TMP_DIR": os.path.join(self.work_dir, "audio_tmp")})
        self.settings["CONTAINER"] = merge_container_settings({"TMP_DIR": os.path.join(self.work_dir, "container_tmp")})
        app_module._load_settings = lambda: self.settings

        self.saved_globals = {name: getattr(app_module, name) for name in
                              ["_g_classifier", "_g_item_estimator", "_g_llm_selfcheck", "extract_audio", "probe_audio",
                               "stt_available", "_classify_video", "_classify_document"]}
        self.classifier = RecordingFakeClassifier()
        app_module._g_classifier = self.classifier
        app_module._g_item_estimator = None
        app_module._g_llm_selfcheck = None

        # 가짜 받아쓰기 : 파일 끝 'KEY=이름' 으로 결과를 고름, 받은 상한을 기록
        self.transcripts:dict = {}
        self.extract_calls:list = []
        self.probe_results:dict = {}

        def fake_extract_audio(source, audio_cfg, max_audio_sec=0):
            with open(source, "rb") as source_file:
                content = source_file.read().decode("latin-1")
            key = ""
            if "KEY=" in content:
                key = content.split("KEY=")[-1].split("\n")[0].strip()   # KEY= 뒤 첫 줄
            self.extract_calls.append({"key": key, "max_audio_sec": max_audio_sec})
            if key not in self.transcripts:
                return {}, "AUDIO_DECODE_FAILED", "디코딩 실패 (가짜)"
            result = copy.deepcopy(self.transcripts[key])
            if max_audio_sec and result["duration_sec"] > max_audio_sec:
                result["transcribed_sec"] = float(max_audio_sec)
                result["truncated"] = True
            return result, "", ""

        def fake_probe_audio(path, audio_cfg):
            name = os.path.basename(path)
            return dict(self.probe_results.get(name, {"has_video": False, "has_audio": True, "duration_sec": 60.0})), "", ""

        app_module.extract_audio = fake_extract_audio
        app_module.probe_audio = fake_probe_audio
        app_module.stt_available = lambda audio_cfg: (True, "")
        app_module._register_audio_component(self.settings)

    def tearDown(self):
        for name, value in self.saved_globals.items():
            setattr(app_module, name, value)
        app_module._load_settings = self.saved_load_settings
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _file(self, name:str, kind:str, key:str="") -> str:
        return write_bytes(os.path.join(self.work_dir, name), audio_bytes(kind, key))

    def _classify(self, path:str, source_type:str="audio", options:dict=None):
        request_options = ClassifyOptions(**(options or {}))
        return app_module.classify(ClassifyRequest(source_type=source_type, path=path, options=request_options))

    #------------------------------------------------------------------
    # US1 수용 1 · 4 : audio → 성공, 결정 구간 시각, 발췌 꺼짐이면 대사 없음
    #------------------------------------------------------------------
    def test_audio_success_with_time_range(self):
        self.transcripts["c_meeting"] = worker_result([seg(0, 5, "회의를 시작합니다"),
                                                       seg(192, 205, "작전 계획 " + probs_line(SURE_C))], duration_sec=300)
        response = self._classify(self._file("c_meeting.mp3", "mp3_id3", "c_meeting"))
        self.assertEqual(response.status, Status.SUCCESS)
        result = response.result
        self.assertEqual(result.code, "C")
        self.assertEqual(response.source_type, SourceType.AUDIO)
        self.assertTrue(result.processing.audio_transcribed)
        self.assertIn("00:00~03:25", result.rationale.primary_reason)   # 구간 하나 = 처음 ~ 끝
        audio_info = result.processing.audio
        self.assertEqual(audio_info["chunk_count"], 1)
        self.assertEqual(audio_info["deciding_chunk"]["range"], "00:00~03:25")
        self.assertFalse(audio_info["truncated"])
        self.assertIn("audio_settings", result.processing.policy_components)
        # 발췌 꺼짐 → 응답 · DB 어디에도 전사 원문이 없음 (FR-012)
        dumped = json.dumps(response.model_dump(mode="json"), ensure_ascii=False)
        self.assertNotIn("작전 계획", dumped)
        self.assertNotIn("회의를 시작합니다", dumped)
        saved = result_store_module._g_result_store.get_result(response.request_id)
        self.assertNotIn("작전 계획", json.dumps(saved, ensure_ascii=False, default=str))

    def test_excerpt_follows_setting(self):
        self.settings["SECURITY"]["INCLUDE_EXCERPT"] = True
        self.transcripts["s_call"] = worker_result([seg(0, 9, "직원 연락처 " + probs_line(SURE_S))])
        response = self._classify(self._file("s_call.wav", "wav", "s_call"))
        self.assertEqual(response.result.code, "S")
        self.assertIn("대사: 직원 연락처", response.result.rationale.detail)

    #------------------------------------------------------------------
    # US1 수용 2 · 3 : document · video 로 온 음성 / 소리만 든 영상 → 음성 경로
    #------------------------------------------------------------------
    def test_audio_sent_as_document_or_video(self):
        self.transcripts["k"] = worker_result([seg(0, 9, "직원 주소 " + probs_line(SURE_S))])
        for source_type in ["document", "video"]:
            response = self._classify(self._file(f"rec_{source_type}.m4a", "m4a", "k"), source_type=source_type)
            self.assertEqual(response.status, Status.SUCCESS, source_type)
            self.assertEqual(response.result.code, "S")
            self.assertEqual(response.source_type.value, source_type)        # 응답 source_type 은 보낸 값
            self.assertEqual(response.result.processing.audio["routed_from"], source_type)
            self.assertIn(f"source_type={source_type} 로 왔지만", response.result.rationale.detail)

    def test_audio_only_mp4_goes_audio_but_video_mp4_stays_video(self):
        self.transcripts["k"] = worker_result([seg(0, 9, "공지 " + probs_line(SURE_O) + " 안내 방송입니다 여러분")])
        video_calls:list = []

        def fake_classify_video(request, request_id, start_time):
            video_calls.append(request.path)
            return app_module._error_response(request=request, request_id=request_id, start_time=start_time,
                                              code="FAKE_VIDEO", message="동영상 경로")
        app_module._classify_video = fake_classify_video
        self.probe_results["phone.mp4"] = {"has_video": False, "has_audio": True, "duration_sec": 30.0}
        self.probe_results["clip.mp4"] = {"has_video": True, "has_audio": True, "duration_sec": 30.0}
        for name, kind in [("phone.mp4", "mp4")]:
            response = self._classify(self._file(name, kind, "k"), source_type="video")
            self.assertEqual(response.status, Status.SUCCESS)
            self.assertIsNotNone(response.result.processing.audio)
        response = self._classify(self._file("clip.mp4", "mp4", "k"), source_type="video")
        self.assertEqual(response.error.code, "FAKE_VIDEO")
        self.assertEqual(len(video_calls), 1)

    #------------------------------------------------------------------
    # FR-014 · Edge : 목록 밖 형식 거부 · 확장자만 음성인 문서 · 디코딩 실패 · 받아쓰기 모델 없음
    #------------------------------------------------------------------
    def test_unsupported_vox(self):
        response = self._classify(self._file("voice.vox", "gsm", "k"), source_type="document")
        self.assertEqual(response.error.code, "UNSUPPORTED_FORMAT")
        self.assertIn(".mp3", response.error.message)

    def test_pdf_named_mp3_goes_document(self):
        document_paths:list = []

        def fake_document(request, request_id, start_time):
            document_paths.append(request.path)
            return app_module._error_response(request=request, request_id=request_id, start_time=start_time,
                                              code="FAKE_DOC", message="문서 경로")
        app_module._classify_document = fake_document
        response = self._classify(self._file("report.mp3", "pdf"), source_type="audio")
        self.assertEqual(response.error.code, "FAKE_DOC")
        self.assertTrue(document_paths[0].endswith(".pdf"))
        self.assertIn("확장자와 내용 형식 불일치", response.error.detail)
        self.assertEqual(response.input_path, os.path.join(self.work_dir, "report.mp3"))

    def test_decode_failure(self):
        response = self._classify(self._file("broken.mp3", "mp3_id3", "unknown_key"))
        self.assertEqual(response.error.code, "AUDIO_DECODE_FAILED")

    def test_stt_unavailable_is_model_error(self):   # T014
        app_module.stt_available = lambda audio_cfg: (False, "음성 받아쓰기 모델 없음 — 리눅스")
        response = self._classify(self._file("a.mp3", "mp3_id3", "k"))
        self.assertEqual(response.error.code, "MODEL_ERROR")
        self.assertEqual(response.error.message, "음성 받아쓰기 모델 없음")

    def test_llm_check_failure_blocks_before_stt(self):   # US1 수용 5
        class BlockingCheck:
            def ensure_checked(self, classifier):
                return False, "어댑터 없음"
        app_module._g_llm_selfcheck = BlockingCheck()
        self.transcripts["k"] = worker_result([seg(0, 9, "가" * 30)])
        response = self._classify(self._file("a.mp3", "mp3_id3", "k"))
        self.assertEqual(response.error.code, "MODEL_ERROR")
        self.assertEqual(self.extract_calls, [])   # 받아쓰기를 하지 않음

    def test_audio_disabled(self):
        self.settings["AUDIO"]["ENABLED"] = False
        response = self._classify(self._file("a.mp3", "mp3_id3", "k"))
        self.assertEqual(response.error.code, "UNSUPPORTED_FORMAT")

    #------------------------------------------------------------------
    # US2 : 상한 · partial · audio_truncated, 동기 안내
    #------------------------------------------------------------------
    def test_truncated_marks_partial_and_review(self):
        self.transcripts["long"] = worker_result([seg(0, 9, "공개 안내 " + probs_line(SURE_O) + " 입니다 여러분 반갑습니다")],
                                                 duration_sec=9000)
        response = self._classify(self._file("long.mp3", "mp3_id3", "long"))
        result = response.result
        self.assertEqual(self.extract_calls[-1]["max_audio_sec"], 7200)   # 음성은 AUDIO.MAX_AUDIO_SEC
        self.assertTrue(result.partial)
        self.assertTrue(result.processing.audio["truncated"])
        self.assertEqual(result.review_reason, REASON_AUDIO_TRUNCATED)
        self.assertIn("앞 120분만 들었음", result.rationale.detail)
        # 요청 옵션 max_audio_sec 가 있으면 그 값
        self._classify(self._file("long2.mp3", "mp3_id3", "long"), options={"max_audio_sec": 600})
        self.assertEqual(self.extract_calls[-1]["max_audio_sec"], 600)

    def test_no_speech_result_is_o_with_review(self):   # US4 · SC-004
        self.transcripts["silent"] = worker_result([], speech_ratio=0.0)
        response = self._classify(self._file("silent.wav", "wav", "silent"))
        result = response.result
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(result.code, "O")
        self.assertEqual(result.review_status, "needs_review")
        self.assertEqual(result.review_reason, REASON_NO_SPEECH)
        self.assertIn("말소리 없음", result.rationale.primary_reason)
        self.assertFalse(result.processing.audio_transcribed)

    def test_sync_redirect_for_long_recording(self):   # US2 수용 4
        self.settings["ASYNC"]["ENABLED"] = True
        self.probe_results["hour.mp3"] = {"has_video": False, "has_audio": True, "duration_sec": 3600.0}
        response = self._classify(self._file("hour.mp3", "mp3_id3", "k"))
        self.assertEqual(response.status_code, 202)
        body = json.loads(response.body)
        self.assertEqual(body["async_endpoint"], "/classify/async")
        self.assertEqual(body["sync_max_sec"], 600)
        # 짧으면 그대로 동기
        self.transcripts["k"] = worker_result([seg(0, 9, "가" * 30)])
        self.probe_results["short.mp3"] = {"has_video": False, "has_audio": True, "duration_sec": 60.0}
        response = self._classify(self._file("short.mp3", "mp3_id3", "k"))
        self.assertEqual(response.status, Status.SUCCESS)

    #------------------------------------------------------------------
    # US3 : 압축 · 메일 안 음성 — 승계 · partial=false, 총 길이 예산
    #------------------------------------------------------------------
    def test_zip_with_audio_inherits_grade(self):   # SC-006
        self.transcripts["voicemail"] = worker_result([seg(0, 9, "주민등록번호를 불러 드립니다 " + probs_line(SURE_S))])
        zip_path = os.path.join(self.work_dir, "mail_box.zip")
        with zipfile.ZipFile(zip_path, "w") as zip_file:
            zip_file.writestr("body.txt", "공지 본문입니다. 분류기가 읽을 만큼 충분히 긴 글을 넣습니다 " + probs_line(SURE_O))
            zip_file.writestr("voicemail.wav", audio_bytes("wav", "voicemail"))
        response = self._classify(zip_path, source_type="document")
        result = response.result
        self.assertEqual(result.code, "S")
        self.assertFalse(result.partial)
        self.assertEqual(result.container["deciding_child"], "voicemail.wav")
        voice_child = [child for child in result.children if child["path_in_container"] == "voicemail.wav"][0]
        self.assertEqual(voice_child["source_type"], "audio")
        self.assertTrue(result.processing.audio_transcribed)

    def test_eml_with_wav_attachment(self):
        self.transcripts["vm"] = worker_result([seg(0, 9, "계좌번호 " + probs_line(SURE_S))])
        message = email.message.EmailMessage()
        message["Subject"] = "음성 사서함"
        message["From"] = "kim@example.com"
        message["To"] = "lee@example.com"
        message.set_content("음성 메시지가 도착했습니다. 첨부 파일을 확인하세요. " + probs_line(SURE_O))
        message.add_attachment(audio_bytes("wav", "vm"), maintype="audio", subtype="wav", filename="vm.wav")
        eml_path = os.path.join(self.work_dir, "voicemail.eml")
        with open(eml_path, "wb") as eml_file:
            eml_file.write(message.as_bytes())
        response = self._classify(eml_path, source_type="document")
        self.assertEqual(response.result.code, "S")
        self.assertFalse(response.result.partial)

    def test_zip_audio_budget(self):   # US3 수용 2
        self.settings["CONTAINER"]["MAX_AUDIO_SEC_TOTAL"] = 150
        self.transcripts["r"] = worker_result([seg(0, 9, "회의 내용 " + probs_line(SURE_O) + " 진행합니다 여러분")],
                                              duration_sec=100)
        zip_path = os.path.join(self.work_dir, "recs.zip")
        with zipfile.ZipFile(zip_path, "w") as zip_file:
            zip_file.writestr("r1.mp3", audio_bytes("mp3_id3", "r") + b"1")
            zip_file.writestr("r2.mp3", audio_bytes("mp3_id3", "r") + b"2")
            zip_file.writestr("r3.mp3", audio_bytes("mp3_id3", "r") + b"3")
        # 같은 KEY 를 쓰지만 내용이 달라 sha256 이 다름 → 셋 다 분류 대상
        response = self._classify(zip_path, source_type="document")
        result = response.result
        budgets = [call["max_audio_sec"] for call in self.extract_calls]
        self.assertEqual(budgets[0], 150)
        self.assertEqual(budgets[1], 50)                # 남은 예산만큼만
        self.assertEqual(len(budgets), 2)              # 셋째는 미검사
        self.assertTrue(result.partial)
        self.assertEqual(result.container["skipped_reasons"].get("audio_budget"), 1)
        third = [child for child in result.children if child["path_in_container"] == "r3.mp3"][0]
        self.assertEqual(third["status"], "skipped")
        self.assertEqual(third["skipped"], "audio_budget")
        self.assertEqual(result.review_status, "needs_review")


if __name__ == "__main__":
    unittest.main()
