//----------------------------------------------------------------------
// MD-046 Word 문서의 Moai* 사용자 지정 속성 읽기 · 쓰기
// - 쓰는 곳 : taskpane.js
// - 주의 : 진짜 Word 는 날짜처럼 생긴 글을 '날짜' 형식으로 바꿔 저장한다 (2026-12-30 윈도우 Word 16 시험).
//          그래서 서버가 날짜 · 숫자처럼 보일 수 있는 값을 보내지 않고, 여기서는 쓴 값이 그대로인지 다시 읽어 확인한다
//----------------------------------------------------------------------
const PREFIX = "Moai";                      // 이 글로 시작하는 문서 속성만 건드림

//------------------------------------------------------------------
// -out: {MoaiGrade: "S", ...}
//------------------------------------------------------------------
export async function readMoaiProperties() {
  return Word.run(async (context) => {
    const items = context.document.properties.customProperties;
    items.load("items/key,items/value");
    await context.sync();
    const properties = {};
    for (const item of items.items) {
      if (item.key.startsWith(PREFIX)) properties[item.key] = String(item.value);
    }
    return properties;
  });
}

// 문서의 Moai* 속성을 모두 지움 (다른 프로그램의 속성은 그대로)
async function removeMoaiProperties(context) {
  const items = context.document.properties.customProperties;
  items.load("items/key");
  await context.sync();
  for (const item of items.items) {
    if (item.key.startsWith(PREFIX)) item.delete();
  }
  await context.sync();
}

//------------------------------------------------------------------
// 전에 쓴 것을 지우고 새로 쓴 뒤, 그대로 들어갔는지 확인
// -in : properties = {MoaiGrade: "S", ...}
// -out: 없음. 값이 달라졌으면 쓴 것을 지우고 property_name 이 든 오류를 던짐
//------------------------------------------------------------------
export async function writeMoaiProperties(properties) {
  await Word.run(async (context) => {
    await removeMoaiProperties(context);
    const items = context.document.properties.customProperties;
    for (const [name, value] of Object.entries(properties)) items.add(name, value);
    await context.sync();
  });
  const written = await readMoaiProperties();
  const changedName = Object.keys(properties).find((name) => written[name] !== properties[name]);
  if (changedName === undefined) return;
  await Word.run(removeMoaiProperties);      // 반쯤 맞는 등급이 문서에 남지 않게
  throw Object.assign(new Error("property_changed"), { property_name: changedName });
}
