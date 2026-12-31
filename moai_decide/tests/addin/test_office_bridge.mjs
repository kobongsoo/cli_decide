//----------------------------------------------------------------------
// MD-049 연결 파일 시험 — 가짜 C# 쪽을 붙여 작업창이 부르는 Word 기능이 fake_office.js 와 같은 결과를 내는지
// - 실행 : node tests/addin/test_office_bridge.mjs  또는  jsc -m tests/addin/test_office_bridge.mjs
//----------------------------------------------------------------------
const say = typeof print === "function" ? print : console.log;
const same = (left, right, name) => { if (JSON.stringify(left) !== JSON.stringify(right)) throw new Error(`${name}: ${JSON.stringify(left)} != ${JSON.stringify(right)}`); };

const store = { text: "본문\r글", properties: { MoaiGrade: "S", 다른속성: "그대로" }, isReadOnly: false };
const messages = [];
let listener;
function answer(message) {
  if (message.type === "hello") return { bridge_version: 1 };
  if (message.type === "readBody") return { text: store.text, file_name: "보고서.docx" };
  if (message.type === "readProperties") return Object.fromEntries(Object.entries(store.properties).filter(([key]) => key.startsWith("Moai")));
  if (store.isReadOnly) throw new Error("read_only");
  message.remove.forEach((key) => delete store.properties[key]);
  Object.assign(store.properties, message.add);
  return {};
}
globalThis.window = globalThis;
globalThis.chrome = { webview: {
  addEventListener: (_name, work) => { listener = work; },
  postMessage: (text) => {
    const message = JSON.parse(text);
    messages.push(message.type);
    let reply;
    try { reply = { id: message.id, ok: true, value: answer(message) }; } catch (error) { reply = { id: message.id, ok: false, error: error.message }; }
    Promise.resolve().then(() => listener({ data: JSON.stringify(reply) }));
  } } };

async function test() {
  await import("../../addin/word/office_bridge.js");
  await Office.onReady(() => {});
  same(Office.context.requirements.isSetSupported("WordApi", "1.3"), true, "판 번호");
  // 본문
  const text = await Word.run(async (context) => { const body = context.document.body; body.load("text"); await context.sync(); return body.text; });
  same([text, Office.context.document.url], ["본문\r글", "보고서.docx"], "본문");
  // 속성 바꾸기 (taskpane.js 의 writeMoaiProperties 와 같은 순서)
  await Word.run(async (context) => {
    const items = context.document.properties.customProperties;
    items.load("items/key");
    await context.sync();
    for (const item of items.items) item.delete();
    await context.sync();
    items.add("MoaiGrade", "O");
    items.add("MoaiLabelJson_2", "조각");
    await context.sync();
  });
  same(store.properties, { 다른속성: "그대로", MoaiGrade: "O", MoaiLabelJson_2: "조각" }, "속성");
  same(messages, ["hello", "readBody", "readProperties", "writeProperties", "writeProperties"], "메시지 순서");
  // 읽기 전용이면 예외 → 작업창이 '기록하지 못했습니다' 를 보임
  store.isReadOnly = true;
  let failed = "";
  await Word.run(async (context) => { context.document.properties.customProperties.add("MoaiGrade", "C"); await context.sync(); }).catch((error) => { failed = error.message; });
  same(failed, "read_only", "읽기 전용");
  say("ALL_OK");
}
test().catch((error) => { say(`FAILED ${error.message}\n${error.stack}`); });
