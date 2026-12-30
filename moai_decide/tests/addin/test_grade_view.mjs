//----------------------------------------------------------------------
// MD-046 작업창 순수 함수 시험
// - 실행 : cd moai_decide && node tests/addin/test_grade_view.mjs   (맥은 jsc -m tests/addin/test_grade_view.mjs)
// - tests/test_addin.py 가 jsc 나 node 로 돌린다. 틀리면 예외로 끝나고, 다 맞으면 'ALL_OK' 를 찍음
//----------------------------------------------------------------------
import * as view from "../../addin/word/grade_view.js";

const say = typeof print === "function" ? print : console.log;
function equal(actual, expected, name) {
  const [a, b] = [JSON.stringify(actual), JSON.stringify(expected)];
  if (a !== b) throw new Error(`${name}: ${a} != ${b}`);
}

const LABELS = { C: "기밀", S: "민감", O: "공개" };
const result = { code: "S", final_grade: null, probs: { critical: 0.06, secure: 0.823, open: 0.117 }, secrets: [], truncated: false, judged_chars: 10 };
const sent = { sent_chars: 10, body_chars: 10, is_cut: false };

// 등급 글
equal(view.gradeText(result, LABELS), "등급 S (민감) · 82%", "gradeText");
equal(view.gradeText({ ...result, final_grade: "C" }, LABELS), "등급 C (기밀)", "비밀값으로 올라간 등급에는 확률 없음");
equal(view.gradeText({ ...result, final_grade: "S" }, { S: "대외비" }), "등급 S (대외비) · 82%", "프로파일 이름");
equal(view.gradeName("S", null), "S", "이름 없음");

// 보낼 글
equal(view.cutForSend("가\r나\u0007\u0000다\r\n라", 100), { text: "가\n나  다\n라", sent_chars: 8, body_chars: 8, is_cut: false }, "Word 문자");
equal(view.cutForSend("가나다라", 3), { text: "가나다", sent_chars: 3, body_chars: 4, is_cut: true }, "자르기");
equal(view.cutForSend("가나😀다", 3).text, "가나", "그림 글자를 반으로 자르지 않음");
equal(view.cutForSend("", 3), { text: "", sent_chars: 0, body_chars: 0, is_cut: false }, "빈 글");

// 하향 · 바뀐 비율
equal(["CS", "CO", "SO", "SS", "SC", "OC"].map((pair) => view.isDowngrade(pair[0], pair[1])), [true, true, true, false, false, false], "하향");
equal([view.needsRecheck(100, 130, 0.3), view.needsRecheck(100, 131, 0.3), view.needsRecheck(100, 69, 0.3)], [false, true, true], "30% 경계");
equal([view.changeRatio(0, 0), view.changeRatio(0, 5), view.changeRatio(NaN, 5)], [0, 1, 1], "확정 때 글자 수가 이상함");

// 알릴 것
equal(view.resultNotes(result, sent), [], "알릴 것 없음");
equal(view.resultNotes({ ...result, truncated: true, judged_chars: 1500, secrets: [{ label_ko: "비밀번호", count: 1 }] }, { sent_chars: 20000, is_cut: true }).length, 3, "세 가지");

// 오류 · 확정 등급 · 문서 이름
equal(view.errorText(503, { code: "BUSY", message: "x" }), "서버가 바쁩니다. 잠시 뒤 다시 눌러 주세요.", "BUSY");
equal(view.errorText(410, { code: "RECOMMENDATION_EXPIRED", message: "다시 확인" }), "다시 확인", "서버 글 그대로");
equal(view.errorText(422, [{ msg: "x" }]).includes("422"), true, "모르는 오류");
equal(view.currentLabelText({ grade: "S", decided_at: "2026-12-30T10:00:00+09:00", signature: "valid" }, LABELS), { text: "S (민감) · 2026-12-30 확정", note: "" }, "확정 등급");
equal(view.currentLabelText({ grade: "O", decided_at: null, signature: "invalid" }, LABELS).note.includes("믿을 수 없"), true, "서명 틀림");
equal([view.fileName("C:\\문서\\보고서.docx"), view.fileName("https://nas/a/보고서.docx"), view.fileName(null)], ["보고서.docx", "보고서.docx", ""], "문서 이름");

say("ALL_OK");
