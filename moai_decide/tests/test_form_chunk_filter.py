#----------------------------------------------------------------------
# 결재란 · 빈 서식 구간 찾기 시험 (MD-026)
# - 실행 : .venv/bin/python -m unittest discover -s tests -p "test_form_chunk_filter.py"
# - 이름 · 번호는 모두 가짜
#----------------------------------------------------------------------
import unittest

from src.classifier.form_chunk_filter import is_form_only


class FormChunkFilterTest(unittest.TestCase):

    # 내용이 없는 결재란 · 서식은 뺌
    def test_form_only(self):
        for text in ["|  |  |  |  | 감사 |  | 12/02 17:13 |  |  |  |",
                     "| 시행 |  |  | 가상관리부-1234 |  |  | ( | 2026. 12. 2. |  | ) | 접수 |  |  |  |",
                     "홍길동 | 결재 승인 |  | 김가상 |  |  |  |  |\n| 예산 | 차장 | 협조 |  |  |  | 일상 감사 |  |  |",
                     "주민등록번호 :\n성 명: (인)\n가상공사 사장 귀하\n임차사택현황 보고서\n( 년 월 일 현재)",
                     "1. 신청사항 [신청자 작성]\n| 소속 | 사번 성명 |\n| 구분 (해당체크) | □신규, □추가 (기존지원액: , 추가신청액: ) |"]:
            with self.subTest(text=text):
                self.assertTrue(is_form_only(text))

    # 값이 하나라도 있으면 빈칸이 많아도 판정함 (놓침 방지)
    def test_filled_is_judged(self):
        for text in ["| 징계 | 박지훈 | 정직 |  |  |  |  |  |",
                     "| 감사 | 박지훈 | 금품 수수 |  |  |  |  |  |",
                     "| 감사 |  | 010-0000-1234 |  |  |  |",
                     "| 결재 |  | 000101-3000001 |  |  |  |",
                     "| 협조 |  | 2억 8,400만 원 |  |  |  |",
                     "| 접수 |  |  |  |\n박지훈 주임을 승진에서 뺀다.",
                     "주민등록번호 : 000101-3000001\n성 명: (인)\n( 년 월 일 현재)",
                     "| 성명 | 박지훈 |\n| 구분 | (기존지원액: , 추가신청액: ) |",
                     "성명: \n주소: \n박지훈 정직 3개월",
                     "성명: \n주소: \n입사일자 940502"]:
            with self.subTest(text=text):
                self.assertFalse(is_form_only(text))

    # 보통 글 · 빈 표 · 빈 글은 이 규칙의 대상이 아님
    def test_plain_text(self):
        for text in ["", "감사", "제1조(목적) 이 규정은 감사에 관한 사항을 정한다.", "|  |  |  |"]:
            with self.subTest(text=text):
                self.assertFalse(is_form_only(text))


if __name__ == "__main__":
    unittest.main()
