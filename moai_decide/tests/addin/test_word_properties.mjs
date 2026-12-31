//----------------------------------------------------------------------
// MD-046 문서 속성 쓰기 시험 — 날짜처럼 생긴 글을 날짜로 바꾸는 Word 를 흉내 낸다
// - 실행 : node tests/addin/test_word_properties.mjs  또는  jsc -m tests/addin/test_word_properties.mjs
//----------------------------------------------------------------------
const say = typeof print === "function" ? print : console.log;
const same = (left, right, name) => { if (JSON.stringify(left) !== JSON.stringify(right)) throw new Error(`${name}: ${JSON.stringify(left)} != ${JSON.stringify(right)}`); };
globalThis.window = globalThis;
globalThis.sessionStorage = { getItem: () => null };

async function test() {
  await import("./fake_office.js");
  const { readMoaiProperties, writeMoaiProperties } = await import("../../addin/word/word_properties.js");
  // 1) 지금 서버가 보내는 모양은 그대로 들어감 (글자 수는 수로 바뀌어도 다시 읽으면 같음)
  const good = { MoaiGrade: "O", MoaiLabel: "open", MoaiLabelSig: "ab12", MoaiLabelJson: '{"decided_at":"2026-12-30T11:20:07+09:00"', MoaiLabelJson_2: "}", MoaiBodyChars: "27" };
  await writeMoaiProperties(good);
  same(await readMoaiProperties(), good, "그대로 들어감");
  same(fakeWord.properties.MSIP_Label_test_Name, "일반", "다른 속성은 그대로");
  // 2) 진짜 Word 에서 실패한 경우 : 확정 시각을 따로 쓰면 날짜로 바뀜 → 이름을 알리고, 쓴 것은 남기지 않음
  let failed = null;
  await writeMoaiProperties({ ...good, MoaiDecidedAt: "2026-12-30T11:20:07+09:00" }).catch((error) => { failed = error; });
  same([failed && failed.message, failed && failed.property_name], ["property_changed", "MoaiDecidedAt"], "바뀐 속성 이름");
  same(await readMoaiProperties(), {}, "반쯤 쓴 등급이 남지 않음");
  same(fakeWord.properties.MSIP_Label_test_Name, "일반", "실패해도 다른 속성은 그대로");
  // 3) 읽기 전용은 이름 없이 실패
  fakeWord.readOnly = true;
  await writeMoaiProperties(good).catch((error) => { failed = error; });
  same([failed.message, failed.property_name], ["AccessDenied", undefined], "읽기 전용");
  say("ALL_OK");
}
test().catch((error) => { say(`FAILED ${error.message}\n${error.stack}`); });
