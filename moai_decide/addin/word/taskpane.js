//----------------------------------------------------------------------
// MD-046 Word 작업창 — 본문을 읽어 등급을 묻고, 확정한 등급을 문서 속성에 쓴다
// - 여는 곳 : Word 작업창 (/addin/word/taskpane.html). office.js 의 WordApi 1.3 이 필요함
// - 순수 계산은 grade_view.js. 본문은 변수에만 두고 콘솔 · 저장소에 남기지 않는다
//----------------------------------------------------------------------

import * as view from "./grade_view.js";

const KEY_NAME = "moai_addin_key";          // 이 주소(출처)에서만 보이는 브라우저 저장소
const AUTHOR_NAME = "moai_addin_author";
const PREFIX = "Moai";                      // 이 글로 시작하는 문서 속성만 건드림
const BODY_CHARS = "MoaiBodyChars";         // 확정한 판정이 본 본문 글자 수 (서명 밖, 다시 확인 안내에만 씀)

const element = (id) => document.getElementById(id);
let config = null;
let recommendation = null;                  // {result, sent} 마지막 권고 (본문 글은 없음)

//------------------------------------------------------------------
// 서버 호출  -out: 응답 JSON. 실패하면 {status, detail} 을 던짐
//------------------------------------------------------------------
async function call(method, path, body) {
  const headers = { "X-Moai-Addin": "1" };
  const key = localStorage.getItem(KEY_NAME);
  if (key) headers["X-API-Key"] = key;
  if (body) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, { method, headers, body: body && JSON.stringify(body), credentials: "omit" });
  } catch (error) {
    throw { status: 0 };
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) {            // 키가 없거나 틀림 → 다시 받음
    localStorage.removeItem(KEY_NAME);
    showKeyForm();
  }
  if (!response.ok) throw { status: response.status, detail: data.detail };
  return data;
}

function showMessage(text, isError = false) {
  element("message").textContent = text;
  element("message").className = isError ? "error" : "";
  element("message").hidden = !text;
}

// 서버 오류는 안내 글로, Word 오류는 문서를 못 고친 것으로
function showFailure(error) {
  if (error && error.status !== undefined) showMessage(view.errorText(error.status, error.detail), true);
  else showMessage("Word 문서를 읽지 못했습니다. 문서가 열려 있는지 확인하고 다시 눌러 주세요.", true);
}

function showKeyForm() {
  element("work").hidden = true;
  element("key_form").hidden = false;
  element("api_key").value = "";
}

//------------------------------------------------------------------
// Word 읽기 · 쓰기
//------------------------------------------------------------------
async function readBody() {
  return Word.run(async (context) => {
    const body = context.document.body;
    body.load("text");
    await context.sync();
    return body.text;
  });
}

async function readMoaiProperties() {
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

// 전에 쓴 Moai* 속성을 모두 지우고 새로 씀 (나뉜 조각이 남아 섞이지 않게). 다른 속성은 그대로
async function writeMoaiProperties(properties) {
  await Word.run(async (context) => {
    const items = context.document.properties.customProperties;
    items.load("items/key");
    await context.sync();
    for (const item of items.items) {
      if (item.key.startsWith(PREFIX)) item.delete();
    }
    await context.sync();
    for (const [name, value] of Object.entries(properties)) items.add(name, value);
    await context.sync();
  });
  // Word 가 값을 자르거나 바꾸지 않았는지 다시 읽어 확인
  const written = await readMoaiProperties();
  for (const [name, value] of Object.entries(properties)) {
    if (written[name] !== value) throw new Error("property_changed");
  }
}

//------------------------------------------------------------------
// 문서에 이미 있는 확정 등급 보이기
//------------------------------------------------------------------
async function showCurrentLabel() {
  const properties = await readMoaiProperties();
  const hasLabel = Boolean(properties.MoaiGrade);
  element("current").hidden = !hasLabel;
  if (!hasLabel) return;
  const label = await call("POST", "/addin/label/verify", { properties });
  const { text, note } = view.currentLabelText(label, config.labels);
  const notes = note ? [note] : [];
  if (properties[BODY_CHARS]) {
    const nowChars = view.cutForSend(await readBody(), config.max_send_chars).body_chars;
    if (view.needsRecheck(Number(properties[BODY_CHARS]), nowChars, config.recheck_change_ratio)) {
      notes.push("확정한 뒤 본문이 많이 바뀌었습니다. 다시 확인을 권합니다.");
    }
  }
  element("current_text").textContent = text;
  element("current_note").textContent = notes.join(" ");
  element("current_note").hidden = notes.length === 0;
}

//------------------------------------------------------------------
// 권고 보이기
//------------------------------------------------------------------
function showResult() {
  const { result, sent } = recommendation;
  const labels = (result.display && result.display.labels) || config.labels;
  const grade = view.recommendedGrade(result);
  element("result_title").textContent = view.gradeText(result, labels);
  element("result_title").className = `grade-${grade}`;
  element("result_reason").textContent = `근거: ${result.primary_reason}`;
  element("result_detail").textContent = result.detail;
  element("result_keywords").textContent = result.keywords.length ? `근거 낱말: ${result.keywords.join(", ")}` : "";

  element("notes").replaceChildren(...view.resultNotes(result, sent).map((note) => {
    const item = document.createElement("li");
    item.textContent = note;
    return item;
  }));

  const bars = [];
  for (const name of ["C", "S", "O"]) {
    const probability = view.probabilityOf(result, name);
    const title = document.createElement("dt");
    title.textContent = view.gradeName(name, labels);
    const barCell = document.createElement("dd");
    const bar = document.createElement("progress");
    bar.max = 1;
    bar.value = probability;
    bar.setAttribute("aria-label", `${name} 확률`);
    barCell.append(bar);
    const number = document.createElement("dd");
    number.textContent = view.percent(probability);
    bars.push(title, barCell, number);
  }
  element("bars").replaceChildren(...bars);

  for (const choice of document.querySelectorAll("input[name=grade]")) {
    choice.checked = choice.value === grade;
    choice.nextElementSibling.textContent = ` ${view.gradeName(choice.value, labels)}${choice.value === grade ? " · 권고" : ""}`;
  }
  element("reason").value = "";
  updateReason();
  element("confirm_form").hidden = !config.can_confirm;
  element("cannot_confirm").hidden = config.can_confirm;
  element("result").hidden = false;
}

function chosenGrade() {
  return document.querySelector("input[name=grade]:checked").value;
}

// 권고보다 낮은 등급을 고르면 사유 칸을 보임
function updateReason() {
  const isDown = view.isDowngrade(view.recommendedGrade(recommendation.result), chosenGrade());
  element("reason_row").hidden = !isDown;
  element("reason").required = isDown && config.downgrade_reason_required;
}

async function checkGrade() {
  element("check").disabled = true;
  element("result").hidden = true;
  showMessage("확인하고 있습니다…");
  try {
    const sent = view.cutForSend(await readBody(), config.max_send_chars);
    const result = await call("POST", "/addin/classify", {
      text: sent.text, sent_chars: sent.sent_chars, body_chars: sent.body_chars, doc_name: view.fileName(Office.context.document.url).slice(0, 1000),
    });
    delete sent.text;
    recommendation = { result, sent };
    showMessage("");
    showResult();
  } catch (error) {
    showFailure(error);
  }
  element("check").disabled = false;
}

async function confirmGrade(event) {
  event.preventDefault();
  element("confirm").disabled = true;
  try {
    const author = element("author").value.trim();
    localStorage.setItem(AUTHOR_NAME, author);
    const reason = element("reason_row").hidden ? "" : element("reason").value.trim();
    const confirmed = await call("POST", "/addin/confirm", {
      recommendation_id: recommendation.result.recommendation_id, confirmed_grade: chosenGrade(), reason, author,
    });
    let isWritten = true;
    try {
      await writeMoaiProperties({ ...confirmed.properties, [BODY_CHARS]: String(recommendation.sent.body_chars) });
    } catch (error) {
      isWritten = false;                     // 읽기 전용 · 보호된 문서 등
    }
    await call("POST", `/addin/confirm/${confirmed.confirm_id}/written`, { written: isWritten });
    if (isWritten) {
      element("result").hidden = true;
      showMessage("등급을 문서에 기록했습니다. 문서를 저장해야 남습니다.");
      await showCurrentLabel();
    } else {
      showMessage("문서에 등급을 기록하지 못했습니다. 읽기 전용이거나 보호된 문서인지 확인해 주세요.", true);
    }
  } catch (error) {
    if (error && error.status === 410) element("result").hidden = true;   // 권고가 만료됨 → 다시 확인
    showFailure(error);
  }
  element("confirm").disabled = false;
}

//------------------------------------------------------------------
// 시작
//------------------------------------------------------------------
async function startWork() {
  element("key_form").hidden = true;
  element("work").hidden = false;
  showMessage("");
  await showCurrentLabel().catch(showFailure);
}

async function start() {
  if (!Office.context.requirements) {        // 그냥 브라우저에서 연 경우 (office.js 는 받았지만 Word 가 없음)
    element("starting").textContent = "Word 안에서 열어 주세요. 홈 탭의 '등급 확인' 단추를 누르면 열립니다.";
    return;
  }
  if (!Office.context.requirements.isSetSupported("WordApi", "1.3")) {
    element("starting").textContent = "이 Word 판은 지원하지 않습니다. Word를 최신 판으로 올리거나 관리자에게 문의하세요.";
    return;
  }
  try {
    config = await call("GET", "/addin/word/config");
  } catch (error) {
    element("starting").textContent = view.errorText(error.status, error.detail);
    return;
  }
  element("starting").hidden = true;
  element("author").value = localStorage.getItem(AUTHOR_NAME) || "";
  element("check").addEventListener("click", checkGrade);
  element("confirm_form").addEventListener("submit", confirmGrade);
  element("confirm_form").addEventListener("change", updateReason);
  element("key_form").addEventListener("submit", (event) => {
    event.preventDefault();
    localStorage.setItem(KEY_NAME, element("api_key").value.trim());
    startWork();
  });
  if (config.needs_key && !localStorage.getItem(KEY_NAME)) showKeyForm();
  else await startWork();
}

if (window.Office) Office.onReady(start);
