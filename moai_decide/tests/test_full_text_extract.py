#----------------------------------------------------------------------
# 전체 글 추출 시험 (MD-026 긴 문서 구간 판정 · MD-027 원본 지문이 함께 쓰는 부분)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_full_text_extract
# - 모델 서버 필요 없음
#----------------------------------------------------------------------
import os
import tempfile
import unittest

from src.extractor.text_extractor import extract_text
from src.server import app as server_app
from src.server.schemas import ClassifyRequest

# 시험용 파싱 결과 : 제목 → 머리글(제외) → 문단 → 표(3쪽) → 제목
SAMPLE_BLOCKS:list = [
    {"type": "heading", "text": "사업 개요", "page": 0},
    {"type": "header", "text": "반복 머리글", "page": 0},
    {"type": "paragraph", "text": "첫 문단입니다.", "page": 0},
    {"type": "table", "text": "품목 | 단가\n가상부품 | 100", "page": 2},
    {"type": "heading", "text": "맺음말", "page": 3},
]


class ExtractSpansTest(unittest.TestCase):
    #------------------------------------------------------------------
    # 블록 위치로 잘라 낸 글이 그 블록의 글과 같아야 한다
    #------------------------------------------------------------------
    def test_spans_point_to_block_text(self):
        doc = {"format": "structured", "blocks": SAMPLE_BLOCKS}
        text, stats = extract_text(doc, max_chars=0, keep_spans=True)

        pieces = [text[span["start"]:span["end"]] for span in stats["spans"]]   # 위치로 잘라 낸 글
        self.assertEqual(pieces, ["## 사업 개요", "첫 문단입니다.", "품목 | 단가\n가상부품 | 100", "## 맺음말"])
        self.assertEqual([span["page"] for span in stats["spans"]], [0, 0, 2, 3])

    #------------------------------------------------------------------
    # 기본 호출은 예전과 같다 (글 같음, 'spans' 칸 없음)
    #------------------------------------------------------------------
    def test_default_call_unchanged(self):
        doc = {"format": "structured", "blocks": SAMPLE_BLOCKS}
        plain_text, plain_stats = extract_text(doc, max_chars=0)
        span_text, _stats = extract_text(doc, max_chars=0, keep_spans=True)
        self.assertEqual(plain_text, span_text)
        self.assertNotIn("spans", plain_stats)

    #------------------------------------------------------------------
    # 잘린 글이면 위치도 잘린 글 안에만 있다
    #------------------------------------------------------------------
    def test_spans_clipped_when_truncated(self):
        doc = {"format": "structured", "blocks": SAMPLE_BLOCKS}
        text, stats = extract_text(doc, max_chars=12, keep_spans=True)
        self.assertEqual(len(text), 12)
        self.assertTrue(all(span["end"] <= 12 for span in stats["spans"]))

    def test_legacy_one_span(self):
        text, stats = extract_text({"format": "legacy", "raw_text": " 평문 글 "}, max_chars=0, keep_spans=True)
        self.assertEqual(stats["spans"], [{"start": 0, "end": len(text), "page": None, "type": "legacy"}])


class ExtractDocumentFullTextTest(unittest.TestCase):
    #------------------------------------------------------------------
    # 긴 텍스트 파일 : 판정 글은 지금처럼 앞 1,500자, 전체 글은 keep_full 일 때만
    #------------------------------------------------------------------
    def test_keep_full_text_file(self):
        long_text = "가나다라마바사아자차" * 300   # 3,000자
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "long.txt")
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write(long_text)
            request = ClassifyRequest(source_type="document", path=path)
            settings = {"LIMITS": {"MAX_DOC_CHARS": 1500, "MIN_DOC_CHARS": 20}}

            doc_text, stats, code, _message = server_app._extract_document_text(request=request, settings=settings)
            full_doc_text, full_stats, _code, _message = server_app._extract_document_text(
                request=request, settings=settings, keep_full=True)

        self.assertEqual(code, "")
        self.assertNotIn("full_text", stats)
        self.assertEqual(doc_text, full_doc_text)            # 판정 글은 그대로
        self.assertEqual(full_stats["full_text"], long_text)
        self.assertEqual(full_stats["char_count"], 1500)     # 기존 통계도 그대로


if __name__ == "__main__":
    unittest.main()
