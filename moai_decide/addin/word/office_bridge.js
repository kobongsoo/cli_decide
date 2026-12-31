//----------------------------------------------------------------------
// MD-049 망분리용 설치 프로그램의 연결 파일 — Microsoft office.js 자리에 들어간다
// - 여는 곳 : /addin/word/native.html (윈도우 프로그램 MoaiWordAddin 이 작업창 안의 WebView2 로 엶)
// - taskpane.js 가 실제로 쓰는 Office · Word 기능만 흉내 내고, 문서 일은 메시지로 C# (WordBridge.cs) 에 맡긴다
// - 보내는 메시지 {id, type, …} : hello | readBody | readProperties | writeProperties{remove, add}
// - 받는 메시지 {id, ok, value | error}. 글(문자열)로만 주고받음
//----------------------------------------------------------------------
(() => {
  const BRIDGE_VERSION = 1;                   // C# WordBridge.Version 과 같아야 함. 메시지 모양이 바뀌면 함께 올림
  const host = window.chrome && window.chrome.webview;
  const waiting = new Map();                  // {id: {resolve, reject}}
  let nextId = 1;

  // 보통 브라우저로 연 경우 : taskpane.js 가 'Word 안에서 열어 주세요' 를 보이도록 requirements 없이 둠
  window.Office = { context: {}, onReady: (work) => Promise.resolve({}).then(work) };
  if (!host) return;

  host.addEventListener("message", (event) => {
    const reply = JSON.parse(event.data);
    const waiter = waiting.get(reply.id);
    if (!waiter) return;
    waiting.delete(reply.id);
    if (reply.ok) waiter.resolve(reply.value);
    else waiter.reject(new Error(reply.error));
  });

  // -in : type = 메시지 종류, values = 더 보낼 값   -out: C# 이 돌려준 value (실패하면 예외)
  function ask(type, values) {
    return new Promise((resolve, reject) => {
      const id = nextId++;
      waiting.set(id, { resolve, reject });
      host.postMessage(JSON.stringify({ id, type, ...values }));
    });
  }

  //------------------------------------------------------------------
  // Word.run 의 context : load · add · delete 는 적어만 두었다가 sync() 에서 한꺼번에 보냄 (office.js 와 같은 방식)
  //------------------------------------------------------------------
  function makeContext() {
    let isBodyWanted = false;
    let isListWanted = false;
    let remove = [];
    let add = {};
    const body = { text: undefined, load() { isBodyWanted = true; } };
    const customProperties = {
      items: [],
      load() { isListWanted = true; },
      add(key, value) { add[key] = value; },
    };
    async function sync() {
      if (remove.length || Object.keys(add).length) {
        const change = { remove, add };
        remove = [];
        add = {};
        await ask("writeProperties", change);
      }
      if (isBodyWanted) {
        isBodyWanted = false;
        const value = await ask("readBody");
        body.text = value.text;
        Office.context.document.url = value.file_name;   // 다른 이름으로 저장했을 수 있어 읽을 때마다 새로
      }
      if (isListWanted) {
        isListWanted = false;
        const properties = await ask("readProperties");
        customProperties.items = Object.entries(properties).map(([key, value]) => ({ key, value, delete() { remove.push(key); } }));
      }
    }
    return { document: { body, properties: { customProperties } }, sync };
  }

  window.Word = { run: async (work) => work(makeContext()) };
  window.Office.onReady = async (work) => {
    const hello = await ask("hello");
    window.Office.context = {
      requirements: { isSetSupported: () => hello.bridge_version === BRIDGE_VERSION },
      document: { url: "" },
    };
    return work({ host: "Word" });
  };
})();
