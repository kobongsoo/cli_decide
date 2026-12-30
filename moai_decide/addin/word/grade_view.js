//----------------------------------------------------------------------
// MD-046 작업창의 순수 함수 (화면 · Word 를 모름) — 등급 글, 보낼 글 자르기, 하향 판단, 바뀐 비율
// - 시험 : tests/addin/test_grade_view.mjs (tests/test_addin.py 가 jsc 나 node 로 돌림)
//----------------------------------------------------------------------

const GRADE_RANK = { C: 3, S: 2, O: 1 };
const PROB_NAMES = { C: "critical", S: "secure", O: "open" };

//------------------------------------------------------------------
// 등급 이름. 정책 프로파일(영업비밀 등)이면 그 이름
// -in : grade = 'S', labels = {C: '기밀', S: '민감', O: '공개'}
// -out: 'S (민감)'
//------------------------------------------------------------------
export function gradeName(grade, labels) {
  const label = labels && labels[grade];
  return label ? `${grade} (${label})` : grade;
}

// 권고 등급 : 비밀값 때문에 올라간 최종 등급이 있으면 그것
export function recommendedGrade(result) {
  return result.final_grade || result.code;
}

//------------------------------------------------------------------
// 권고 한 줄. 확률은 모델이 판정한 등급의 것이라, 비밀값으로 올라간 등급에는 붙이지 않는다
//------------------------------------------------------------------
export function gradeText(result, labels) {
  const grade = recommendedGrade(result);
  const name = `등급 ${gradeName(grade, labels)}`;
  if (grade !== result.code) return name;
  return `${name} · ${percent(result.probs[PROB_NAMES[grade]])}`;
}

// 0.823 → '82%'
export function percent(probability) {
  return `${Math.round(probability * 100)}%`;
}

export function probabilityOf(result, grade) {
  return result.probs[PROB_NAMES[grade]];
}

//------------------------------------------------------------------
// 보낼 글 : Word 의 문단 표시(\r)는 줄바꿈으로, 다른 제어 문자는 빈칸으로, 앞 maxChars 자만
// => 두 칸짜리 글자(그림 글자)가 반으로 잘리면 서버가 읽지 못하므로 그 앞에서 자름
// -out: {text, sent_chars, body_chars, is_cut}
//------------------------------------------------------------------
export function cutForSend(bodyText, maxChars) {
  const clean = bodyText.replace(/\r\n?|\v|\f/g, "\n").replace(/[\u0000-\u0008\u000e-\u001f]/g, " ");
  let text = clean.slice(0, maxChars);
  const lastCode = text.charCodeAt(text.length - 1);
  const isHalf = text.length < clean.length && lastCode >= 0xd800 && lastCode <= 0xdbff;
  if (isHalf) text = text.slice(0, -1);
  return { text, sent_chars: text.length, body_chars: clean.length, is_cut: text.length < clean.length };
}

// 권고보다 낮은 등급인지
export function isDowngrade(recommended, chosen) {
  return GRADE_RANK[chosen] < GRADE_RANK[recommended];
}

// 확정할 때와 지금 본문 글자 수가 얼마나 다른지 (0.3 = 30%)
export function changeRatio(confirmedChars, nowChars) {
  if (!(confirmedChars > 0)) return nowChars > 0 ? 1 : 0;
  return Math.abs(nowChars - confirmedChars) / confirmedChars;
}

export function needsRecheck(confirmedChars, nowChars, limitRatio) {
  return changeRatio(confirmedChars, nowChars) > limitRatio;
}

//------------------------------------------------------------------
// 권고와 함께 알릴 것들 (잘림 · 비밀값)
//------------------------------------------------------------------
export function resultNotes(result, sent) {
  const notes = [];
  for (const secret of result.secrets) {
    notes.push(`${secret.label_ko} ${secret.count}건이 본문에 있습니다. 문서에서 지우는 것이 좋습니다.`);
  }
  if (result.secrets_note) notes.push("비밀번호·키 검사를 끝까지 하지 못했습니다.");
  if (sent.is_cut) notes.push(`앞 ${sent.sent_chars.toLocaleString()}자만 서버로 보냈습니다.`);
  if (result.truncated) notes.push(`등급은 앞 ${result.judged_chars.toLocaleString()}자만 보고 정했습니다. 뒤쪽 내용은 직접 확인해 주세요.`);
  return notes;
}

//------------------------------------------------------------------
// 오류 안내 글
// -in : status = HTTP 상태 (서버에 닿지 못했으면 0), detail = 서버가 준 detail
//------------------------------------------------------------------
export function errorText(status, detail) {
  const code = detail && detail.code;
  if (status === 0) return "서버에 연결하지 못했습니다. 네트워크를 확인하고 다시 눌러 주세요.";
  if (code === "TEXT_EMPTY") return "판정할 글이 없습니다. 본문을 쓴 뒤 다시 눌러 주세요.";
  if (code === "BUSY" || code === "MODEL_TIMEOUT") return "서버가 바쁩니다. 잠시 뒤 다시 눌러 주세요.";
  if (detail && detail.message) return detail.message;
  if (typeof detail === "string") return detail;
  return `요청을 처리하지 못했습니다 (오류 ${status}). 관리자에게 문의하세요.`;
}

//------------------------------------------------------------------
// 문서에 남은 확정 등급 안내
// -in : label = /addin/label/verify 응답 {grade, decided_at, signature}
// -out: {text, note} = note 는 주의할 것이 있을 때만
//------------------------------------------------------------------
export function currentLabelText(label, labels) {
  const date = (label.decided_at || "").slice(0, 10);
  const text = `${gradeName(label.grade || "알 수 없음", labels)}${date ? ` · ${date} 확정` : ""}`;
  if (label.signature === "invalid") return { text, note: "문서 속성이 바뀌어 이 등급을 믿을 수 없습니다. 다시 확인해 주세요." };
  if (label.signature === "unknown_key") return { text, note: "다른 서버에서 확정한 등급이라 서명을 확인하지 못했습니다." };
  if (label.signature === "none") return { text, note: "서명 없이 기록된 등급입니다." };
  return { text, note: "" };
}

// 'https://nas/문서/보고서.docx' · 'C:\\문서\\보고서.docx' → '보고서.docx'
export function fileName(documentUrl) {
  return (documentUrl || "").split(/[\\/]/).pop();
}
