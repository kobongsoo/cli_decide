//----------------------------------------------------------------------
// MD-040 PC별 리포트 화면 : GET /agent/report 를 그대로 보여 줌
// - 접속 키는 이 창의 메모리에만 둔다. PC 가 보낸 글은 늘 textContent 로만 넣는다
//----------------------------------------------------------------------
"use strict";

// 전역 변수들 선언
//----------------------------------------------------------------------
const GRADE_NAMES = {C: "C 기밀", S: "S 민감", O: "O 공개"};
const STATES = {stale: "스캔 멈춤", never: "아직 스캔 없음", revoked: "막은 PC", pending: "승인 대기"};
const $ = id => document.getElementById(id);
let apiKey = "";


function make(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

const showTime = text => text ? new Date(text).toLocaleString("ko-KR", {dateStyle: "medium", timeStyle: "short"}) : "-";


//------------------------------------------------------------------
// 서버를 부른다. 오류면 사람이 읽을 글로
//------------------------------------------------------------------
async function call(path) {
  let response;
  try {
    response = await fetch(path, {headers: {"X-API-Key": apiKey}});
  } catch {
    throw new Error("서버에 연결하지 못했습니다.");
  }
  if (response.ok) return response;
  if (response.status === 401) throw new Error("접속 키가 맞지 않습니다.");
  const answer = await response.json().catch(() => ({}));
  throw new Error(typeof answer.detail === "string" ? answer.detail : "불러오지 못했습니다.");
}


// PC 한 대
function deviceCard(pc, hasNames) {
  const card = make("section", "", "card");
  card.append(make("h2", `${pc.pc_name || "이름 없는 PC"} (${pc.check_number})`));
  const state = STATES[pc.state] ? ` · ${STATES[pc.state]}` : "";
  card.append(make("p", `${pc.user_name || "사용자 모름"} · 마지막 스캔 ${showTime(pc.last_scan)}${state}`, STATES[pc.state] ? "warn" : "mute"));
  const counts = make("p");
  for (const grade of ["C", "S", "O"]) counts.append(make("span", `${GRADE_NAMES[grade]} ${pc.counts[grade]}`, `grade ${grade}`), " ");
  counts.append(`판정 전 · 불가 ${pc.counts.unknown}`);
  card.append(counts);
  if (!pc.items.length) return card;

  const details = make("details");
  details.append(make("summary", `C · S 문서 ${pc.items.length}건${pc.is_truncated ? " (일부만 보임, 전체는 CSV)" : ""}`));
  for (const item of pc.items) {
    const line = make("div", "", "line");
    const name = hasNames && item.file_name ? item.file_name : `문서 ${item.doc_key.slice(0, 8)}`;
    line.append(make("strong", GRADE_NAMES[item.grade], `grade ${item.grade}`), make("span", `${name} · ${item.ext}${item.item_no ? ` · 비공개 ${item.item_no}호` : ""}`),
                make("small", showTime(item.classified_at), "mute"));
    details.append(line);
  }
  card.append(details);
  return card;
}


async function load() {
  const report = await (await call("/agent/report")).json();
  const total = {C: 0, S: 0, O: 0, unknown: 0};
  for (const pc of report.devices) for (const name of Object.keys(total)) total[name] += pc.counts[name];
  $("summary").textContent = report.devices.length
    ? `PC ${report.devices.length}대 · C ${total.C} · S ${total.S} · O ${total.O} · 판정 전 · 불가 ${total.unknown}` : "등록된 PC 가 없습니다.";
  $("devices").replaceChildren(...report.devices.map(pc => deviceCard(pc, report.has_file_names)));
}


// 키를 주소에 넣지 않으려고 받아서 저장
async function saveCsv() {
  const link = make("a");
  link.href = URL.createObjectURL(await (await call("/agent/report?format=csv")).blob());
  link.download = "PC별_문서등급.csv";
  link.click();
  URL.revokeObjectURL(link.href);
}


async function run(action) {
  $("error").textContent = "";
  try {
    await action();
    return true;
  } catch (error) {
    $("error").textContent = error.message;
    return false;
  }
}

$("key-form").onsubmit = async event => {
  event.preventDefault();
  apiKey = $("key").value.trim();
  if (!await run(load)) return;
  $("key").value = "";
  $("key-form").hidden = true;
  $("app").hidden = false;
};
$("refresh").onclick = () => run(load);
$("csv").onclick = () => run(saveCsv);
