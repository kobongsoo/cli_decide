//----------------------------------------------------------------------
// MD-046 가짜 office.js — Word 없이 브라우저에서 작업창을 확인할 때만 쓴다
// - 쓰는 법 : 이 파일을 http://localhost:<포트> 로 내보내고 ADDIN.OFFICE_JS_URL 에 그 주소를 적은 뒤 /addin/word/taskpane.html 을 연다
// - 다시 열어도 문서가 남아 있는 것처럼 보려면 sessionStorage 의 fakeWord 에 JSON 을 넣고 새로 고침
// - window.fakeWord 로 본문 · 속성을 바꾼다. 실제 Word 처럼 속성 값은 255자에서 자르고, 읽기 전용이면 쓰기가 실패한다
// - [bong][2026-12-30] 날짜처럼 생긴 글은 날짜로, 숫자만 있는 글은 수로 바꾼다. 날짜는 윈도우 Word 16 시험의 증상을 흉내 낸 것이고, 수로 바뀌는지는 확인하지 않은 가정이다
//----------------------------------------------------------------------
window.fakeWord = { text: "", properties: { MSIP_Label_test_Name: "일반" }, readOnly: false, supported: true, ...JSON.parse(sessionStorage.getItem("fakeWord") || "{}") };
(() => {
  const word = window.fakeWord;
  const convert = (value) => {
    if (typeof value !== "string") return value;
    if (/^\d{4}[-./]\d{1,2}[-./]\d{1,2}/.test(value) && !Number.isNaN(Date.parse(value))) return new Date(value);
    if (/^\d+$/.test(value)) return Number(value);
    return value.slice(0, 255);
  };
  class FakeContext {
    constructor() {
      const queue = [];
      const collection = {
        items: [],
        load() { queue.push(() => { collection.items = Object.entries(word.properties).map(([key, value]) => ({ key, value, delete() { queue.push(() => { mustWrite(); delete word.properties[key]; }); } })); }); },
        add(key, value) { queue.push(() => { mustWrite(); word.properties[key] = convert(value); }); },
      };
      const mustWrite = () => { if (word.readOnly) throw new Error("AccessDenied"); };
      const body = { text: undefined, load() { queue.push(() => { body.text = word.text; }); } };
      this.document = { body, properties: { customProperties: collection } };
      this.sync = async () => { while (queue.length) queue.shift()(); };
    }
  }
  window.Word = { run: async (work) => work(new FakeContext()) };
  window.Office = {
    context: { requirements: { isSetSupported: () => word.supported }, document: { url: "C:\\문서\\보고서.docx" } },
    onReady: (work) => Promise.resolve({ host: "Word" }).then(work),
  };
})();
