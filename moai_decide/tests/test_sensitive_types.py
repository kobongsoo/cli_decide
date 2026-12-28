#----------------------------------------------------------------------
# MD-038 민감값 찾기 시험 (번호 · 이름은 모두 지어낸 값)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_sensitive_types
#----------------------------------------------------------------------

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.server.sensitive_types import SENSITIVE_TYPES, find_sensitive   # noqa: E402


# 글 → [(유형, 값), …]
def found(text:str, types=None) -> list:
    return [(match.type, match.value) for match in find_sensitive(text=text, types=types)]


class SensitiveTypesTest(unittest.TestCase):

    def test_registration_number(self):
        for value in ["800101-1234567", "800101 - 1234567", "800101 1234567", "8001011234567", "800101-1******", "800101-*******",
                      "800101–1234567", "050101-3234567", "800101-12"]:          # 마지막은 근거 글이 잘린 경우
            self.assertEqual([("rrn", value)], found(f"번호 {value} 끝"), value)
        self.assertEqual([("foreigner_rn", "900101-5123456")], found("900101-5123456"))

    # 날짜 · 파일 번호 · 지문은 주민번호가 아님
    def test_not_registration_number(self):
        for text in ["2026-12-28", "20261228123456", "991301-1234567", "sha 0101234567890ab", "문서번호 123456-78", "제2026-1234호"]:
            self.assertEqual([], found(text), text)

    def test_card(self):
        self.assertEqual([("card", "4111-1111-1111-1111")], found("4111-1111-1111-1111"))
        self.assertEqual([("card", "4111 1111 1111 1111")], found("4111 1111 1111 1111"))
        self.assertEqual([("card", "4111-****-****-1111")], found("4111-****-****-1111"))
        self.assertEqual([], found("4111 1111 1111 1112"))          # 검증 숫자가 틀림

    def test_phone_and_email(self):
        for value in ["010-1234-5678", "01012345678", "02-123-4567", "02)123-4567", "+82-10-1234-5678", "010.1234.5678", "010-****-5678"]:
            self.assertEqual([("phone", value)], found(f"연락 {value} 로"), value)
        self.assertEqual([("email", "hong.gd@moi.example.kr")], found("메일 hong.gd@moi.example.kr입니다"))

    def test_account(self):
        self.assertEqual([("account", "110-123-456789")], found("신한 110-123-456789"))
        self.assertEqual([("account", "11012345678901")], found("계좌번호: 11012345678901"))
        for text in ["사업자등록번호 123-45-67890", "2026-12-28", "금액 11012345678901", "전화 1588-1234"]:
            self.assertEqual([], found(text), text)

    def test_person_in_label_and_before_title(self):
        cases = {"성명 홍길동 주민등록번호": "홍길동", "성 명 : 홍 길 동": "홍 길 동", "담당자: 이영희(여)": "이영희", "이름|박철수": "박철수",
                 "남궁민수 대리": "남궁민수", "김철수 과장은 어제": "김철수", "이동국 국장": "이동국", "최영 사원": "최영"}
        for text, name in cases.items():
            self.assertEqual([("person", name)], found(text), text)

    # 이름처럼 생긴 부서 · 업무 낱말
    def test_not_person(self):
        for text in ["인사 과장", "정책국 국장", "전산실 실장", "홍보 이사", "성명 및 주소", "담당자 지정", "이번 대표 회의", "우리 의원",
                     "전기 기사 자격", "수사 검사", "이름을 적으세요", "성명 : 주민번호", "공정 대표", "작성자 정보와 함께", "서울시 의원", "신청자 유의사항"]:
            self.assertEqual([], found(text), text)

    # 칸으로 확인된 이름은 같은 글의 다른 자리에서도
    def test_known_name_everywhere(self):
        self.assertEqual(2, len(found("성명: 홍길동 … 홍길동의 징계 사유")))

    def test_types_option_and_order(self):
        text = "a@b.kr 010-1234-5678"
        self.assertEqual([("email", "a@b.kr")], found(text, types=["email"]))
        matches = find_sensitive(text)
        self.assertEqual([match.start for match in matches], sorted(match.start for match in matches))
        self.assertNotIn("1234", repr(matches))                     # print 해도 값이 안 보임

    def test_shared_definition_for_pseudonym(self):
        self.assertEqual(["주민번호", "인물"], [SENSITIVE_TYPES[name].token_prefix for name in ("rrn", "person")])


if __name__ == "__main__":
    unittest.main()
