//----------------------------------------------------------------------
// MD-047 [기준] 탭 : 기준 문서 넣기 → 종류 확인 → 확인 · 수정 → 다른 관리자 승인 → 적용 · 되돌리기
// - CRITERIA_ADMIN 이 켜진 서버에서만 app.js 가 이 파일을 부른다. make · call · $ 는 app.js 의 것을 씀
// - 문서에서 뽑은 글은 늘 textContent 로만 넣는다
// - 관리자 키는 이 창의 메모리에만 둔다
//----------------------------------------------------------------------
"use strict";

// 전역 변수들 선언
//----------------------------------------------------------------------
const CRITERIA_KINDS = {agency: "비공개 세부기준", retention: "기록관리기준표", guideline: "법 · 정부 지침"};
const ACTIVE_NAMES = {agency: "세부기준", retention: "보존기간"};
const DRAFT_STATES = {received: "종류를 골라 주세요", queued: "차례를 기다리는 중", building: "초안을 만드는 중", stopped: "멈춤",
                      submitted: "승인을 기다림"};
const STAGES = {read: "문서를 읽는 중", assign: "근거 호를 정하는 중", group: "세부항목으로 묶는 중", compare: "지금 기준과 견주는 중", save: "저장하는 중"};
const FLAG_TEXTS = {
  model_name: "이름을 모델이 지음", no_number: "근거 호를 정하지 못함", model_number: "근거 호를 모델이 정함", loose: "표가 깨져 줄을 추정함",
  article: "조문이라 비공개 기준인지 확인 필요", unread: "표에서 줄을 읽지 못함", conflict: "같은 업무인데 보존기간이나 처리가 다름",
  key_conflict: "같은 업무 코드인데 보존기간이나 처리가 다름", bad_period: "보존기간을 읽지 못함", code_changed: "문서에 적힌 코드와 다름",
  need_key: "업무 코드가 비어 있음", need_disposition: "처리가 비어 있음",
};
const ORIGIN_TEXTS = {human: "사람이 넣음", rule: "원칙으로 채움", carried_rule: "지난 판에서 이어받음", codes: "코드 표에서 채움",
                      carried: "지난 판에서 이어받음", model: "모델이 정함"};
const DECISIONS = {keep: "그대로 둠", change: "바꾸자고 요청", na: "해당 없음"};

let managerKey = "";
let home = null;                 // 첫 화면 정보 (내 이름 · 지금 쓰는 기준 · 진행 중인 초안)
let viewTurn = 0;                // 화면을 옮기면 올라감. 늦게 온 답이 새 화면을 덮지 않게


//------------------------------------------------------------------
// 서버를 부른다. (관리자 키를 붙이고, 틀렸으면 키 넣는 칸으로)
//------------------------------------------------------------------
async function criteria(path, method = "GET", body = undefined, headers = {}) {
  const options = {method, headers: {"X-Moai-Manager-Key": managerKey, ...headers}};
  if (body instanceof Blob) options.body = body;
  else if (body !== undefined) {
    options.body = JSON.stringify(body);
    options.headers["Content-Type"] = "application/json";
  }
  try {
    return await call("/ui/criteria" + path, options);
  } catch (error) {
    if (error.status === 401) error.message = "관리자 키가 맞지 않습니다.";
    throw error;
  }
}

const sendFile = (path, file) => criteria(path, "POST", file, {"X-File-Name": encodeURIComponent(file.name), "Content-Type": "application/octet-stream"});

// 파일로 내려받기 (키를 주소에 넣지 않으려고 받아서 저장)
async function download(path, name) {
  const headers = {"X-Moai-Ui": "1", "X-Moai-Manager-Key": managerKey};
  if (apiKey) headers["X-API-Key"] = apiKey;
  const response = await fetch("/ui/criteria" + path, {headers});
  if (!response.ok) {
    const answer = await response.json().catch(() => ({}));
    throw new Error(answer.detail || "내려받지 못했습니다.");
  }
  const link = make("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}


//==============================================================
// 화면 부품
//==============================================================

//------------------------------------------------------------------
// 단추. 누른 동안 막고, 실패하면 message 자리에 까닭을 보인다
//------------------------------------------------------------------
function action(text, work, message, className = "") {
  const button = make("button", text, className);
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    if (message) message.textContent = "";
    try {
      await work();
    } catch (error) {
      if (message) message.textContent = error.message;
    }
    button.disabled = false;
  };
  return button;
}

//------------------------------------------------------------------
// 되돌릴 수 없는 일은 두 번 누르게 한다. 처음 누르면 무엇이 일어나는지 알리고 단추 글을 바꿈
// -in : question = 알릴 글. '' 을 돌려주는 함수면 묻지 않고 바로 함
//------------------------------------------------------------------
function actionTwice(text, question, sureText, work, message, className = "") {
  let isAsked = false;
  const button = action(text, async () => {
    const asked = typeof question === "function" ? question() : question;
    if (asked && !isAsked) {
      isAsked = true;
      button.textContent = sureText;
      message.textContent = asked;
      return;
    }
    isAsked = false;
    button.textContent = text;
    await work();
  }, message, className);
  return button;
}

function alertLine() {
  const line = make("p", "", "err");
  line.setAttribute("role", "alert");
  return line;
}

function labeled(text, input) {
  const label = make("label", text + " ", input.maxLength >= 200 ? "field wide" : "field");   // 긴 글을 적는 칸은 한 줄을 다 씀
  label.append(input);
  return label;
}

function textInput(value = "", maxLength = 100) {
  const input = make("input");
  input.value = value;
  input.maxLength = maxLength;
  input.autocomplete = "off";
  return input;
}

// -in : options = [["값", "보일 글"], …]
function select(options, value) {
  const box = make("select");
  for (const [code, text] of options) {
    const option = make("option", text);
    option.value = code;
    box.append(option);
  }
  box.value = value;
  return box;
}

function filePicker(text, accept, work, message, className = "") {
  const input = make("input");
  input.type = "file";
  input.accept = accept;
  input.hidden = true;
  const button = make("button", text, className);
  button.type = "button";
  button.onclick = () => input.click();
  input.onchange = async () => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    button.disabled = true;
    message.textContent = "";
    try {
      await work(file);
    } catch (error) {
      message.textContent = error.message;
    }
    button.disabled = false;
  };
  const place = make("span");
  place.append(button, input);
  return place;
}

// 화면 바꾸기. 제목으로 초점을 옮겨 화면 읽기 · 키보드가 따라오게 함
function show(title, ...nodes) {
  const heading = make("h2", title);
  heading.tabIndex = -1;
  $("criteria-body").replaceChildren(heading, ...nodes);
  heading.focus();
}

const backButton = () => action("← 처음으로", () => openHome());
const titleOf = draft => `${draft.name || draft.file_name} ${draft.edition || ""}`.trim();


//==============================================================
// 1. 관리자 키 · 첫 화면
//==============================================================
function openKeyForm(problem = "") {
  viewTurn += 1;
  const form = make("form", "", "card");
  const input = textInput("", 200);
  input.type = "password";
  const message = alertLine();
  message.textContent = problem;
  form.append(make("p", "기준을 바꾸는 화면이라 관리자마다 다른 키가 필요합니다. 이 창을 닫으면 잊습니다.", "mute"), labeled("관리자 키", input),
              make("button", "들어가기", "main"), message);
  form.onsubmit = async event => {
    event.preventDefault();
    managerKey = input.value.trim();
    try {
      await openHome();
    } catch (error) {
      managerKey = "";
      message.textContent = error.message;
    }
  };
  show("기준 관리", form);
  input.focus();
}

async function openHome(notice = "") {
  const turn = ++viewTurn;
  try {
    home = await criteria("");
  } catch (error) {
    if (error.status !== 401 || $("criteria-body").querySelector("form input[type=password]")) throw error;
    return openKeyForm(error.message);
  }
  if (turn !== viewTurn) return;
  const nodes = [make("p", `${home.me} (관리자)`, "mute")];
  if (notice) {
    const line = make("p", notice, "card");
    line.setAttribute("role", "status");
    nodes.push(line);
  }
  if (!home.can_apply) nodes.push(make("p", "관리자가 1명뿐이라 초안은 만들 수 있지만 적용할 수 없습니다. 만든 사람이 아닌 관리자가 승인해야 합니다.", "warn"));

  // 1) 지금 쓰는 기준
  const active = make("section", "", "card");
  active.append(make("h3", "지금 쓰는 기준"));
  for (const kind of ["agency", "retention"]) active.append(activeLine(kind, home.active[kind]));
  for (const draft of home.guidelines) {
    const line = make("div", "", "line");
    line.append(make("strong", "법 · 지침"), make("span", `${titleOf(draft)} · 봐야 할 것 ${draft.counts.todo}건`), action("보기", () => openDraft(draft.id)));
    active.append(line);
  }
  nodes.push(active);

  // 2) 문서 넣기
  nodes.push(dropBox());

  // 3) 진행 중
  if (home.drafts.length) {
    const box = make("section", "", "card");
    box.append(make("h3", "진행 중"));
    for (const draft of home.drafts) {
      const line = make("div", "", "line");
      const state = draft.state === "editing" ? `확인할 것 ${draft.counts.todo}건` : DRAFT_STATES[draft.state];
      line.append(make("strong", titleOf(draft)), make("span", `${CRITERIA_KINDS[draft.kind] || "종류 모름"} · ${state} · ${draft.created_by} 작성`),
                  action(draft.state === "submitted" ? "살펴보기" : "이어서", () => openDraft(draft.id)));
      box.append(line);
    }
    nodes.push(box);
  }
  show("기준 관리", ...nodes);
}

function activeLine(kind, active) {
  const line = make("div", "", "line");
  let text = "쓰지 않음";
  if (active.enabled) text = `${active.name} ${active.edition} · ${kind === "agency" ? "항목" : "규칙"} ${active.count}개`;
  if (active.mode === "settings" && active.enabled) text += " (설정 파일에서 정함)";
  if (active.error) text = "문제가 있어 껐습니다: " + active.error;
  line.append(make("strong", ACTIVE_NAMES[kind]), make("span", text, active.error ? "err" : ""), action("이력", () => openHistory(kind)));
  return line;
}

function dropBox() {
  const box = make("div", "", "drop");
  const message = alertLine();
  const receive = async file => {
    if (file.size > home.max_mb * 1024 * 1024) throw new Error(`파일이 너무 큽니다 (최대 ${home.max_mb}MB).`);
    message.textContent = "문서를 읽는 중입니다.";
    openKind(await sendFile("/files", file));
  };
  box.append(make("p", "기준 문서를 여기에 놓으세요"), filePicker("파일 고르기", home.extensions.join(","), receive, message, "main"),
             make("p", `비공개 세부기준 · 기록관리기준표 · 법과 지침 (${home.extensions.map(item => item.slice(1)).join(" · ")}, ${home.max_mb}MB까지)`, "mute"), message);
  box.ondragover = () => box.classList.add("over");
  box.ondragleave = () => box.classList.remove("over");
  box.ondrop = event => {
    event.preventDefault();
    box.classList.remove("over");
    const files = [...event.dataTransfer.files];
    if (files.length !== 1) { message.textContent = "한 번에 파일 하나만 넣어 주세요."; return; }
    receive(files[0]).catch(error => { message.textContent = error.message; });
  };
  return box;
}


//==============================================================
// 2. 종류 확인 · 진행 상황
//==============================================================
function openKind(draft) {
  viewTurn += 1;
  const card = make("form", "", "card");
  const guess = draft.info.guess;
  const message = alertLine();
  message.textContent = draft.message || "";
  card.append(make("p", draft.info.reason));

  const kinds = make("fieldset");
  kinds.append(make("legend", "문서 종류"));
  for (const [kind, name] of Object.entries(CRITERIA_KINDS)) {
    const radio = make("input");
    radio.type = "radio";
    radio.name = "criteria-kind";
    radio.value = kind;
    radio.checked = kind === (draft.kind || guess);
    const label = make("label");
    label.append(radio, " " + name);
    kinds.append(label);
  }
  const name = textInput(draft.name);
  const edition = textInput(draft.edition, 50);
  const nameLabel = labeled("기관 이름", name);
  const help = make("p", "", "mute");
  const update = () => {
    const kind = (kinds.querySelector("input:checked") || {}).value;
    nameLabel.firstChild.textContent = kind === "guideline" ? "법 · 지침 이름 " : "기관 이름 ";
    help.textContent = {agency: "조문으로 된 규정은 비공개 기준이 아닌 조항이 섞일 수 있어 모든 줄을 확인해야 합니다. 표가 큰 문서는 몇 분 걸립니다.",
                        retention: "표에 업무 코드나 처리가 없으면 다음 화면에서 한꺼번에 채울 수 있습니다.",
                        guideline: "지금 판정 기준과 견주기만 합니다. 판정 기준을 바꾸지 않습니다."}[kind] || "";
  };
  kinds.onchange = update;
  update();
  card.append(kinds, nameLabel, labeled("문서 날짜나 판", edition), help, make("button", "초안 만들기", "main"), " ",
              action("그만두기", async () => { await criteria(`/drafts/${draft.id}/cancel`, "POST"); await openHome(); }, message), message);
  card.onsubmit = async event => {
    event.preventDefault();
    const kind = (kinds.querySelector("input:checked") || {}).value;
    try {
      await criteria(`/drafts/${draft.id}/build`, "POST", {kind, name: name.value, edition: edition.value});
      await openDraft(draft.id);
    } catch (error) {
      message.textContent = error.message;
    }
  };
  show(draft.file_name, card, backButton());
}

// 초안의 지금 상태에 맞는 화면을 연다
async function openDraft(id) {
  const turn = ++viewTurn;
  const draft = await criteria(`/drafts/${id}`);
  if (turn !== viewTurn) return;
  if (draft.state === "received") return openKind(draft);
  if (draft.state === "queued" || draft.state === "building") return openProgress(draft);
  if (draft.state === "stopped") return openStopped(draft);
  if (draft.state === "submitted") return openDiff(draft);
  if (draft.state === "editing") return draft.kind === "guideline" ? openGuideline(draft) : openRows(draft);
  return openHome(draft.state === "applied" ? "이미 적용된 초안입니다." : "취소된 초안입니다.");
}

async function openProgress(draft) {
  const turn = ++viewTurn;
  const status = make("p");
  status.setAttribute("role", "status");
  const time = make("p", "", "mute");
  const message = alertLine();
  const card = make("div", "", "card");
  card.append(status, time, make("p", "창을 닫아도 계속됩니다. [기준] 탭의 '진행 중'에서 다시 열 수 있습니다.", "mute"),
              action("취소", async () => { await criteria(`/drafts/${draft.id}/cancel`, "POST"); await openHome(); }, message), message);
  show(titleOf(draft), card, backButton());
  let missed = 0;
  while (turn === viewTurn && (draft.state === "queued" || draft.state === "building")) {
    const progress = draft.progress || {};
    const text = draft.state === "queued" ? "앞의 문서가 끝나면 시작합니다" : STAGES[progress.stage] || STAGES.read;
    if (status.textContent !== text) status.textContent = text;
    time.textContent = (progress.total ? `${progress.done} / ${progress.total}줄 · ` : "") + `${progress.elapsed_sec || 0}초 지남`;
    await wait(POLL_MS);
    try {
      draft = await criteria(`/drafts/${draft.id}`);
      missed = 0;
    } catch (error) {
      missed += 1;
      if (missed >= 5) { message.textContent = error.message; return; }
    }
  }
  if (turn === viewTurn) await openDraft(draft.id);
}

function openStopped(draft) {
  viewTurn += 1;
  const message = alertLine();
  const card = make("div", "", "card");
  card.append(make("p", draft.message, "warn"), action("이어서 만들기", async () => {
    await criteria(`/drafts/${draft.id}/resume`, "POST");
    await openDraft(draft.id);
  }, message, "main"), " ", action("그만두기", async () => { await criteria(`/drafts/${draft.id}/cancel`, "POST"); await openHome(); }, message), message);
  show(titleOf(draft), card, backButton());
}


//==============================================================
// 3. 확인 · 수정 (세부기준 · 보존기간)
//==============================================================

// 목록 고르는 단추들 + 줄 목록 + 앞 · 뒤 쪽. drawRow 가 한 줄을 그림
function pager(draft, filters, drawRow, onPage) {
  const bar = make("div", "", "filters");
  const list = make("div", "", "list");
  const pages = make("p");
  const message = alertLine();
  const state = {filter: filters[0][0], offset: 0, rows: [], items: []};
  state.load = async () => {
    const turn = viewTurn;
    const page = await criteria(`/drafts/${draft.id}/rows?filter=${state.filter}&offset=${state.offset}`);
    if (turn !== viewTurn) return;
    if (!page.rows.length && state.offset) { state.offset = 0; return state.load(); }
    state.rows = page.rows;
    state.items = page.items;
    onPage(page.draft);
    bar.replaceChildren(...filters.map(([code, text]) => {
      const button = action(text(page.draft.counts), () => { state.filter = code; state.offset = 0; return state.load(); }, message);
      button.setAttribute("aria-pressed", code === state.filter);
      return button;
    }));
    list.replaceChildren(...(page.rows.length ? page.rows.map(row => drawRow(row, state)) : [make("p", "해당하는 줄이 없습니다.", "mute")]));
    pages.replaceChildren();
    if (page.total > page.rows.length) {
      const move = step => async () => { state.offset += step; await state.load(); list.scrollIntoView(); };
      const before = action("앞쪽", move(-50), message);
      const after = action("다음 쪽", move(50), message);
      pages.append(before, ` ${state.offset + 1}~${state.offset + page.rows.length} / ${page.total}줄 `, after);
      before.disabled = state.offset === 0;
      after.disabled = state.offset + page.rows.length >= page.total;
    }
  };
  state.nodes = [bar, message, list, pages];
  return state;
}

async function openRows(draft, notice = "") {
  viewTurn += 1;
  const isAgency = draft.kind === "agency";
  const summary = make("p");
  const message = alertLine();
  const done = make("p", notice, "mute");
  done.setAttribute("role", "status");
  const nodes = [];
  if (draft.message) nodes.push(make("p", draft.message, "warn"));
  if (draft.info.format === "article") nodes.push(make("p", "조문으로 된 규정입니다. 비공개 기준이 아닌 조항이 섞일 수 있어 모든 줄을 확인해야 합니다.", "warn"));
  if (draft.info.previous) {
    nodes.push(make("p", `지난 판(${draft.info.previous})에서 이름과 보존기간이 모두 같은 ${draft.info.carried.filled}줄을 이어받았습니다. 없어진 업무 ${draft.info.removed.length}개.`));
    if (draft.info.removed.length) {
      const more = make("details");
      more.append(make("summary", "없어진 업무 보기"), make("p", draft.info.removed.join(" · "), "mute"));
      nodes.push(more);
    }
  }
  let counts = draft.counts;
  const onPage = latest => {
    counts = latest.counts;
    summary.textContent = isAgency ? `세부항목 ${counts.items}개 · 원문 ${counts.total}줄`
      : `${counts.total}줄 가운데 바로 쓸 수 있는 줄 ${counts.usable}개. 업무 코드 · 분류 · 폴더가 모두 빈 줄 ${counts.no_key}개, 처리가 빈 줄 ${counts.no_disposition}개.`;
  };
  const filters = [["todo", now => `확인할 것 ${now.todo}`], ["all", now => `전체 ${isAgency ? now.total + now.items : now.total}`]];
  if (!isAgency) filters.push(["empty", () => "비어 있는 것"]);
  if (draft.info.previous) filters.push(["changed", now => `지난 판과 다른 것 (짧아짐 ${now.shorter})`]);
  const state = pager(draft, filters, (row, page) => isAgency ? agencyRow(draft, row, page) : retentionRow(draft, row, page), onPage);
  nodes.push(summary);
  if (!isAgency) nodes.push(fillBox(draft, state, done));
  nodes.push(done, ...state.nodes);

  // 아래쪽 단추들
  const willSkip = () => !isAgency && counts.no_key > 0 && counts.usable > 0 && counts.blocking === 0;
  const buttons = make("div", "", "buttons");
  buttons.append(
    action("보이는 줄 모두 확인함", async () => {
      const lines = state.rows.filter(row => row.todo).map(row => [row.no, row.revision]);
      if (!lines.length) throw new Error("이 쪽에는 확인할 줄이 없습니다.");
      await criteria(`/drafts/${draft.id}/confirm`, "POST", {rows: lines});
      await state.load();
    }, message),
    action("지금 기준과 달라지는 점", () => openDiff(draft), message),
    action("엑셀로 내려받기", () => download(`/drafts/${draft.id}/review.csv`, `${titleOf(draft)}_검토표.csv`), message),
    filePicker("엑셀 올리기", ".csv", async file => {
      const answer = await criteria(`/drafts/${draft.id}/review.csv`, "POST", file, {"Content-Type": "application/octet-stream"});
      done.textContent = `${answer.counts.changed}줄을 바꾸고 ${answer.counts.added}줄을 더했습니다.`;
      await state.load();
    }, message),
    actionTwice("승인 요청", () => willSkip() ? `업무 코드 · 분류 · 폴더가 모두 빈 ${counts.no_key}줄은 빠지고 ${counts.usable}줄만 적용됩니다. 이대로 요청하려면 한 번 더 누르세요.` : "",
      "빈 줄을 빼고 승인 요청", async () => {
        await criteria(`/drafts/${draft.id}/submit`, "POST", {accept_skipped: willSkip() ? counts.no_key : 0});
        await openHome(`${titleOf(draft)}: 승인을 요청했습니다. 만들거나 고치지 않은 다른 관리자가 승인하면 적용됩니다.`);
      }, message, "main"),
    actionTwice("그만두기", "이 초안과 고친 내용이 모두 사라지고 되돌릴 수 없습니다. 지우려면 한 번 더 누르세요.", "초안 지우기", async () => {
      await criteria(`/drafts/${draft.id}/cancel`, "POST");
      await openHome();
    }, message));
  show(`${titleOf(draft)} — ${CRITERIA_KINDS[draft.kind]}`, ...nodes, buttons, message, backButton());
  try {
    await state.load();
  } catch (error) {
    message.textContent = error.message;
  }
}

// 줄 하나의 겉 : 까닭 · 원문 · 고치는 칸 · 단추
function rowCard(row) {
  const card = make("div", "", "edit" + (row.dropped ? " dropped" : ""));
  const reasons = row.flags.map(flag => FLAG_TEXTS[flag] || flag);
  if (reasons.length) card.append(make("p", reasons.join(" · ") + (row.confirmed_by && !row.todo ? ` — ${row.confirmed_by} 확인함` : ""), row.todo ? "err" : "mute"));
  return card;
}

const originNote = (row, column) => row.origins[column] && ORIGIN_TEXTS[row.origins[column]] ? ` (${ORIGIN_TEXTS[row.origins[column]]})` : "";
const longer = (first, second) => ((first || "").length >= (second || "").length ? first : second);   // 원문 칸 하나는 길면 잘려 있음
const placeOf = values => values.page ? `${values.page}쪽 ` : "";

// 고친 값을 저장하고 목록을 다시 부른다
function saver(draft, row, state) {
  return async change => {
    await criteria(`/drafts/${draft.id}/rows/${row.no}`, "PATCH", {revision: row.revision, ...change});
    await state.load();
  };
}

function rowButtons(row, save, message, readValues) {
  const line = make("div", "", "buttons");
  line.append(action("저장", () => save({values: readValues(), confirm: true}), message));
  if (row.todo) line.append(action("맞음", () => save({confirm: true}), message));
  line.append(action(row.values.action === "drop" ? "다시 넣기" : "빼기", () => save({values: {action: row.values.action === "drop" ? "" : "drop"}}), message));
  return line;
}

const NUMBER_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8].map(number => [String(number), `제${number}호`]);

function agencyRow(draft, row, state) {
  const values = row.values;
  const card = rowCard(row);
  const message = alertLine();
  const save = saver(draft, row, state);
  if (values.kind === "item") {
    // 1) 세부항목
    const name = textInput(values.name);
    name.size = 40;
    const description = textInput(values.description, 500);
    const grade = select([["", "없음"], ["C", "C 기밀"], ["S", "S 민감"], ["O", "O 공개"]], values.grade);
    const number = select(NUMBER_OPTIONS, values.item_id.split("-")[0]);
    card.prepend(make("strong", `세부항목 ${values.item_id}`));
    card.append(labeled("근거 호", number), labeled("이름" + originNote(row, "name"), name), labeled("설명", description), labeled("이 문서의 기본 등급", grade));
    for (const quote of row.quotes || []) card.append(make("p", `${quote.page ? quote.page + "쪽 " : ""}“${quote.text}”`, "mute"));
    if (row.quote_count > (row.quotes || []).length) card.append(make("p", `… 원문 모두 ${row.quote_count}줄`, "mute"));
    card.append(rowButtons(row, change => {
      const moved = change.values && change.values.name !== undefined && number.value !== values.item_id.split("-")[0];
      return save(moved ? {...change, number: number.value} : change);
    }, message, () => ({name: name.value, description: description.value, grade: grade.value})), message);
    return card;
  }
  // 2) 원문 줄 : 어느 세부항목에 넣을지 (또는 그 호에 새로 만들기)
  const options = [["", "고르기"], ...state.items.map(item => [item.id, `제${item.id.split("-")[0]}호 · ${item.name}`]),
                   ...NUMBER_OPTIONS.map(([number, text]) => ["new" + number, `${text}에 새 세부항목으로`])];
  const item = select(options, values.item_id);
  const example = textInput(values.example, 200);
  card.append(make("p", `${placeOf(values)}“${longer(values.quote, values.target_text)}”`), labeled("세부항목" + originNote(row, "item_id"), item),
              labeled("보기로 쓸 글", example));
  card.append(rowButtons(row, change => {
    if (change.values && change.values.item_id && change.values.item_id.startsWith("new")) {
      return save({values: {example: example.value}, number: change.values.item_id.slice(3), confirm: true});
    }
    return save(change);
  }, message, () => ({item_id: item.value, example: example.value})), message);
  return card;
}

function retentionRow(draft, row, state) {
  const values = row.values;
  const card = rowCard(row);
  const message = alertLine();
  const change = values._change;
  if (change) card.prepend(make("p", change.kind === "신설" ? "지난 판에 없던 업무" : `지난 판과 다름: ${change.kind} (${change.old_name} · ${change.old_period || "모름"})`,
                                change.kind === "짧아짐" ? "warn" : "mute"));
  card.append(make("p", `${placeOf(values)}${values.dept ? values.dept + " · " : ""}“${values.quote || values.name}” ${values.source_period || ""}`, "mute"));
  if (values.note) card.append(make("p", values.note, "mute"));
  const columns = {
    business_code: ["업무 코드", textInput(values.business_code)], name: ["업무 이름", textInput(values.name, 300)],
    period: ["보존기간", select([["", "고르기"], ...home.periods.map(period => [period, period])], values.period)],
    disposition: ["처리", select([["", "고르기"], ...home.dispositions.map(name => [name, name])], values.disposition)],
    folder: ["폴더", textInput(values.folder, 500)], dc_id: ["문서 분류", textInput(values.dc_id)],
  };
  for (const [column, [text, input]] of Object.entries(columns)) card.append(labeled(text + originNote(row, column), input));
  // 바뀐 칸만 보냄 (문서에 적힌 값이 '사람이 넣음' 으로 바뀌지 않게)
  const readValues = () => Object.fromEntries(Object.entries(columns).filter(([column, [, input]]) => input.value !== values[column]).map(([column, [, input]]) => [column, input.value]));
  card.append(rowButtons(row, saver(draft, row, state), message, readValues), message);
  return card;
}

// 보존기간 빈칸 한꺼번에 채우기
function fillBox(draft, state, done) {
  const box = make("details", "", "card");
  const message = alertLine();
  const finish = async answer => {
    const counts = answer.counts;
    const rest = [["여러 개와 맞아 비워 둠", counts.ambiguous], ["표에 없음", counts.missing], ["보존기간이 달라 안 채움", counts.different]].filter(item => item[1]);
    done.textContent = `${counts.filled}줄을 채웠습니다.` + rest.map(([text, count]) => ` ${text} ${count}줄.`).join("");
    await state.load();
  };
  box.append(make("summary", "빈칸 한꺼번에 채우기"), make("p", "이미 값이 있는 칸은 바꾸지 않습니다. 채운 방법은 줄마다 남습니다.", "mute"));
  const buttons = make("div", "", "buttons");
  buttons.append(
    filePicker("업무 코드 표로 채우기 (엑셀 · csv)", ".xlsx,.csv", async file => finish(await sendFile(`/drafts/${draft.id}/fill`, file)), message),
    action("처리: 30년 이상은 이관, 그 밖은 폐기", async () => finish(await criteria(`/drafts/${draft.id}/fill`, "POST", {method: "rule"})), message));
  if (draft.info.previous) buttons.append(action("지난 판에서 이어받기", async () => finish(await criteria(`/drafts/${draft.id}/fill`, "POST", {method: "carry"})), message));
  box.append(buttons, message);
  box.open = draft.counts.usable === 0;
  return box;
}


//==============================================================
// 4. 달라지는 점 · 승인
//==============================================================
async function openDiff(draft) {
  const turn = ++viewTurn;
  const diff = await criteria(`/drafts/${draft.id}/diff`);
  if (turn !== viewTurn) return;
  const message = alertLine();
  const card = make("div", "", "card");
  const counts = diff.counts;
  card.append(make("p", `더해짐 ${counts.added} · 없어짐 ${counts.removed} · 바뀜 ${counts.changed} · 그대로 ${counts.same}  (적용하면 ${diff.summary})`));
  const notes = make("ul");
  for (const note of diff.notes) notes.append(make("li", note));
  card.append(notes);
  for (const [text, entries] of [["없어짐", diff.removed], ["바뀜", diff.changed], ["더해짐", diff.added]]) {
    if (!entries.length) continue;
    const details = make("details");
    details.append(make("summary", `${text} 자세히`));
    for (const entry of entries) {
      const line = make("div", "", "edit");
      line.append(make("strong", `${entry.where} ${entry.name}`));
      const now = entry.now || {};
      const was = entry.was || {};
      for (const column of Object.keys({...was, ...now})) {
        if (entry.was && entry.now && was[column] === now[column]) continue;
        const value = entry.was && entry.now ? `${was[column] || "(없음)"} → ${now[column] || "(없음)"}` : (now[column] || was[column]);
        if (value) line.append(make("p", `${column}: ${value}`, "mute"));
      }
      details.append(line);
    }
    card.append(details);
  }

  if (draft.state === "submitted") {
    card.append(make("p", `${draft.created_by} 작성 · ${draft.submitted_by} 승인 요청` + (draft.editors.length ? ` · 고친 사람 ${draft.editors.join(", ")}` : ""), "mute"));
    if (draft.can_approve) {
      const reason = textInput("", 300);
      const buttons = make("div", "", "buttons");
      buttons.append(action("승인하고 적용", async () => {
        const answer = await criteria(`/drafts/${draft.id}/approve`, "POST", {content_sha256: diff.content_sha256, active_token: diff.active_token});
        await openHome(appliedText(`${titleOf(draft)}: 적용했습니다.`, answer));
      }, message, "main"), action("돌려보내기", async () => {
        await criteria(`/drafts/${draft.id}/return`, "POST", {reason: reason.value});
        await openHome(`${titleOf(draft)}: 돌려보냈습니다.`);
      }, message));
      card.append(labeled("돌려보낼 때 사유", reason), buttons);
    } else {
      card.append(make("p", "만들거나 고치거나 요청한 사람은 승인할 수 없습니다. 다른 관리자가 승인해야 합니다.", "warn"));
    }
  }
  const back = action(draft.state === "submitted" ? "줄 살펴보기 · 고치기 (고치면 승인 요청이 풀림)" : "← 고치던 화면으로", () => openRows(draft));
  show(`지금 기준과 달라지는 점 — ${titleOf(draft)}`, card, message, back, " ", backButton());
}

function appliedText(text, answer) {
  if (!answer.outdated) return text;
  return `${text} 전 기준으로 판정한 결과 ${answer.outdated}건은 그대로입니다. 다시 판정하려면 서버 관리자가 재분류를 실행해야 합니다.`;
}


//==============================================================
// 5. 이력 · 되돌리기
//==============================================================
async function openHistory(kind) {
  const turn = ++viewTurn;
  const history = await criteria(`/versions?kind=${kind}`);
  if (turn !== viewTurn) return;
  const message = alertLine();
  const reason = textInput("", 300);
  const change = (text, body, notice) => action(text, async () => {
    if (!reason.value.trim()) { reason.focus(); throw new Error("바꾸는 사유를 먼저 적어 주세요."); }
    const answer = await criteria("/active", "POST", {kind, reason: reason.value, ...body});
    await openHome(appliedText(notice, answer));
  }, message);
  const card = make("div", "", "card");
  card.append(activeLine(kind, history.active), labeled("바꾸는 사유 (되돌리거나 끌 때 꼭 적습니다)", reason), message);
  card.querySelector("button").remove();                       // 이 화면에서는 [이력] 단추가 필요 없음
  for (const version of history.versions) {
    const line = make("div", "", "line");
    line.append(make("strong", `${version.version}판`), make("span", `${version.name} ${version.edition} · ${version.summary} · ${version.created_at} · ${version.created_by} 작성, ${version.approved_by} 승인`),
                version.in_use ? make("span", "지금 씀") : change("이 판으로 되돌리기", {mode: "version", key: version.key, version: version.version}, `${version.version}판으로 바꿨습니다.`));
    card.append(line);
  }
  if (!history.versions.length) card.append(make("p", "이 화면에서 승인한 판이 아직 없습니다.", "mute"));
  const buttons = make("div", "", "buttons");
  if (history.active.mode !== "off") buttons.append(change("쓰지 않기", {mode: "off"}, `${ACTIVE_NAMES[kind]}을 껐습니다. 판은 지워지지 않습니다.`));
  if (history.active.mode !== "settings") buttons.append(change("설정 파일에 적힌 대로", {mode: "settings"}, "설정 파일에 적힌 기준을 씁니다."));
  card.append(buttons);

  const log = make("details", "", "card");
  log.append(make("summary", "한 일 모두 보기"));
  for (const entry of history.audit) log.append(make("p", `${entry.at} ${entry.manager} — ${entry.action} ${entry.target}${entry.reason ? ` (${entry.reason})` : ""}`, "mute"));
  show(`${ACTIVE_NAMES[kind]} 이력`, card, log, backButton());
}


//==============================================================
// 6. 법 · 지침 비교
//==============================================================
async function openGuideline(draft) {
  viewTurn += 1;
  const message = alertLine();
  const state = pager(draft, [["todo", now => `봐야 할 것 ${now.todo}`], ["all", now => `전체 ${now.total} (같음 ${now.same})`]],
                      (row, page) => guidelineRow(draft, row, page), () => {});
  const editions = make("div");
  const buttons = make("div", "", "buttons");
  buttons.append(action("변경 요청서 내려받기", () => download(`/drafts/${draft.id}/request.md`, `${titleOf(draft)}_변경요청서.md`), message, "main"),
                 action("지난 판과 바뀐 조문 보기", async () => drawEditions(editions, await criteria(`/drafts/${draft.id}/editions`)), message),
                 actionTwice("이 비교 지우기", "이 비교와 적어 둔 결정이 모두 사라지고 되돌릴 수 없습니다. 지우려면 한 번 더 누르세요.", "비교 지우기", async () => {
                   await criteria(`/drafts/${draft.id}/cancel`, "POST");
                   await openHome();
                 }, message));
  const nodes = [make("p", "이 화면은 판정 기준을 바꾸지 않습니다. 결정을 적고 변경 요청서를 내려받는 곳입니다.", "warn")];
  if (draft.info.others.length) {
    const others = make("details");
    others.append(make("summary", `비공개 대상을 정한 조문이 아니라서 견주지 않은 조항 ${draft.info.others.length}개`), make("p", draft.info.others.join(" · "), "mute"));
    nodes.push(others);
  }
  if (draft.info.tables) nodes.push(make("p", `문서 안의 표 ${draft.info.tables}개는 견주지 않았습니다.`, "mute"));
  show(`${titleOf(draft)} ↔ 지금 판정 기준`, ...nodes, ...state.nodes, buttons, message, editions, backButton());
  try {
    await state.load();
  } catch (error) {
    message.textContent = error.message;
  }
}

function guidelineRow(draft, row, state) {
  const values = row.values;
  const card = make("div", "", "edit");
  const where = values.guideline_label || (values.number === "O" ? "공개(O)" : values.number ? `제${values.number}호` : "");
  card.append(make("strong", `${where} — ${values.kind_name}`));
  if (values.flags.length) card.append(make("p", "뜻이 바뀔 수 있는 곳: " + values.flags.join(" · "), "err"));
  if (values.guideline_text) card.append(make("p", `지침${values.page ? ` ${values.page}쪽` : ""}: “${values.guideline_text}”`));
  if (values.policy_text) card.append(make("p", `지금 기준: “${values.policy_text}”`));
  if (values.model_note) card.append(make("p", "모델 의견(확정 아님): " + values.model_note, "mute"));
  for (const note of values.actions.concat(values.notes)) card.append(make("p", note, "mute"));
  if (!values.needs_review) return card;

  const saved = row.decision || {};
  const message = alertLine();
  const choices = make("fieldset");
  choices.append(make("legend", "결정"));
  for (const [code, text] of Object.entries(DECISIONS)) {
    const radio = make("input");
    radio.type = "radio";
    radio.name = "decision-" + row.no;
    radio.value = code;
    radio.checked = saved.decision === code;
    const label = make("label");
    label.append(radio, " " + text);
    choices.append(label);
  }
  const memo = textInput(saved.memo || "", 500);
  card.append(choices, labeled("메모", memo), action("결정 저장", async () => {
    const chosen = choices.querySelector("input:checked");
    if (!chosen) throw new Error("결정을 골라 주세요.");
    await criteria(`/drafts/${draft.id}/decisions/${row.no}`, "PUT", {decision: chosen.value, memo: memo.value});
    await state.load();
  }, message), message);
  if (saved.manager) card.append(make("p", `${saved.at} ${saved.manager} 저장`, "mute"));
  return card;
}

function drawEditions(box, answer) {
  if (!answer.old) return box.replaceChildren(make("p", "견줄 지난 판이 없습니다. 이름이 같고 '제n조'로 된 문서를 먼저 넣었을 때만 볼 수 있습니다.", "mute"));
  const card = make("div", "", "card");
  card.append(make("h3", `${answer.old.name} ${answer.old.edition} 판과 바뀐 조문 ${answer.changes.length}곳`));
  for (const change of answer.changes) {
    const line = make("div", "", "edit");
    line.append(make("strong", `${change.label || change.old_label} — ${change.kind}`));
    if (change.old_text) line.append(make("p", `전: ${change.old_text}`, "mute"));
    if (change.new_text) line.append(make("p", `새: ${change.new_text}`));
    card.append(line);
  }
  box.replaceChildren(card);
}


//==============================================================
// 탭을 열 때 (app.js 의 showTab 이 부름)
//==============================================================
function openCriteria() {
  if (!managerKey) return openKeyForm();
  if (!$("criteria-body").childElementCount) return openHome();
}
