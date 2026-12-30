//----------------------------------------------------------------------
// MD-037 최소 웹 화면 동작 (판정 · 검토)
// - 바깥 라이브러리를 쓰지 않는다
// - 파일 이름 · 판정 이유 · 사유는 늘 textContent 로 넣는다 (이름에 든 태그가 실행되지 않게)
// - 접속 키는 이 창의 메모리에만 둔다 (창을 닫거나 새로 고치면 다시 넣어야 함)
//----------------------------------------------------------------------
"use strict";

// 전역 변수들 선언
//----------------------------------------------------------------------
const PAGE_SIZE = 20;            // 검토 목록을 한 번에 가져오는 건수
const POLL_MS = 1000;            // 판정 상태를 물어보는 간격
const NAME_STORAGE = "moai_reviewer";
const GRADE_ORDER = ["O", "S", "C"];     // 뒤로 갈수록 높은 등급
const PROB_KEYS = {C: "critical", S: "secure", O: "open"};
const KIND_NAMES = {document: "문서", image: "이미지", cad: "CAD", audio: "음성", video: "동영상"};
const STATUS_NEED = "needs_review";
const STATUS_WAIT = "pending_approval";

// 검토 사유 코드 → 담당자가 읽는 글 (src/server/triage.py 의 REVIEW_REASONS_BY_RISK 와 같은 코드)
const REASONS = {
  underclass_risk_c: "C(기밀)일 가능성이 있음",
  underclass_risk_s: "S(민감)일 가능성이 있음",
  always_review_grade: "이 등급은 늘 사람이 확인함",
  low_confidence: "AI 확신이 낮음",
  low_margin: "두 등급의 확률이 비슷함",
  sample_audit: "표본 점검으로 뽑힘",
  manual_override_kept: "전에 사람이 정한 등급과 AI 판정이 다름",
  inferred_business_raise: "업무 분류를 보고 등급을 올림",
  detector_raise: "등록한 문서 유형이라 등급을 올림",
  fewshot_raise: "등록한 이미지와 비슷해 등급을 올림",
  fingerprint_raise: "등록한 기밀 문서와 내용이 겹침",
  low_resolution_preview: "도면 그림이 흐려 확인이 필요함",
  marking_not_supported: "비밀 표시가 있지만 내용에서 까닭을 찾지 못함",
  container_partial: "압축 · 메일 안에 판정하지 못한 파일이 있음",
  container_encrypted: "압축 · 메일 안에 암호가 걸린 파일이 있음",
  agency_criteria_mismatch: "기관 세부기준의 등급과 AI 판정이 다름",
  audio_truncated: "녹음을 끝까지 듣지 못함",
  no_speech: "말소리가 거의 없어 들은 내용이 없음",
  doc_type_hint_conflict: "문서 유형에 흔한 등급과 AI 판정이 다름",
  doc_chunks_truncated: "문서가 길어 끝까지 읽지 못함",
  cluster_propagated: "비슷한 문서의 등급을 따름",
  label_mismatch: "파일에 이미 붙은 라벨과 판정이 다름",   // [bong][2026-12-28] MD-039
  marking_mismatch_over: "문서에 적힌 등급 표시가 판정보다 높음",
  marking_mismatch_under: "문서에 적힌 등급 표시가 판정보다 낮음",
  zone_violation: "이 저장소에 둘 수 있는 등급보다 높음",
  secret_detected: "비밀번호 · 접근 키 같은 비밀값이 들어 있음",
  public_match: "이미 공개된 자료와 겹침 (공개로 바꿀지 확인)",
};

const $ = id => document.getElementById(id);
let config = null;               // 서버가 준 설정 (받는 형식 · 등급 이름)
let apiKey = "";
let filter = STATUS_NEED;        // 검토 탭에서 보는 목록
let rows = [];                   // 지금 목록
let total = 0;
let picked = null;               // 펼친 문서
let lastRow = null;              // 방금 판정한 결과
let listTurn = 0;                // 늦게 온 옛 목록이 새 목록을 덮지 않게


//------------------------------------------------------------------
// 요소 하나를 만든다. 글은 textContent 로만 넣음
// -in : tag = "p", text = "글", className = "mute"
//------------------------------------------------------------------
function make(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

const gradeName = code => `${code} ${config.labels[code] || ""}`.trim();
const LABEL_CODES = {critical: "C", secure: "S", open: "O"};
// 판정 이유 글에 섞인 영어 등급 이름을 화면의 이름으로 ('open 등급' → 'O 공개 등급')
const koreanGrades = text => text.replace(/\b(critical|secure|open)(?= 등급|:)/g, word => gradeName(LABEL_CODES[word]));
// '로' · '으로' 붙이기 : 받침이 없거나 ㄹ 이면 '로' (공개로 · 기밀로 · 민감으로)
function toGrade(code) {
  const name = gradeName(code);
  const final = (name.charCodeAt(name.length - 1) - 0xAC00) % 28;
  return name + (final > 0 && final !== 8 ? "으로" : "로");
}
const gradeBadge = code => make("span", gradeName(code), "grade " + code);
const currentGrade = row => row.final_grade || row.code;      // 사람이 정했거나 올린 등급이 있으면 그것
const percent = value => Math.round((value || 0) * 100) + "%";
const reasonText = code => REASONS[code] || `검토가 필요함 (${code})`;


//------------------------------------------------------------------
// 서버를 부른다. 실패하면 화면에 보일 글을 담은 Error 를 던짐
// -in : path = "/results?limit=20", options = fetch 옵션
//------------------------------------------------------------------
async function call(path, options = {}) {
  const headers = {"X-Moai-Ui": "1", ...(options.headers || {})};   // [bong][2026-12-28] MD-038 : 서버가 화면용 가림(CHANNELS.web_ui)을 쓰게
  if (apiKey) headers["X-API-Key"] = apiKey;
  let response;
  try {
    response = await fetch(path, {...options, headers});
  } catch {
    const error = new Error("서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인해 주세요.");
    error.isNetwork = true;
    throw error;
  }
  const body = await response.json().catch(() => ({}));
  if (response.ok) return body;
  const detail = typeof body.detail === "string" ? body.detail : "요청을 처리하지 못했습니다.";
  const error = new Error(response.status === 401 ? "접속 키가 맞지 않습니다." : detail);
  error.status = response.status;
  throw error;
}

const postJson = (path, body, headers = {}) =>
  call(path, {method: "POST", headers: {"Content-Type": "application/json", ...headers}, body: JSON.stringify(body)});


//------------------------------------------------------------------
// 화면에 보일 문서 이름 : 서버 폴더와 주소의 '?' 뒤는 보이지 않게 한다
// -in : row.input_path = '/…/ui_12_ab…/@a.go.kr/공고.pdf' → 'a.go.kr / 공고.pdf'
//------------------------------------------------------------------
function displayName(row) {
  const path = row.input_path || "";
  if (/^https?:/i.test(path)) {
    try {
      const url = new URL(path);
      const videoId = url.hostname === "www.youtube.com" ? url.searchParams.get("v") : "";
      if (videoId) return "유튜브 " + videoId;
      return url.hostname + " / " + decodeURIComponent(url.pathname.split("/").pop());
    } catch {
      return "주소로 받은 파일";
    }
  }
  const parts = path.split(/[\\/]/);
  const name = parts.pop();
  const folder = parts.pop() || "";
  const isFetched = folder.startsWith("@") && (parts.pop() || "").startsWith("ui_");
  return isFetched ? `${folder.slice(1)} / ${name}` : name;
}

const clock = seconds => `${Math.floor(seconds / 60)}분 ${Math.round(seconds % 60)}초`;

// 서버 시각(UTC) → 이 컴퓨터 시각 '12-24 13:02'
function shortTime(text) {
  const hasZone = /(Z|[+-]\d\d:?\d\d)$/.test(text || "");
  const date = new Date(hasZone ? text : text + "Z");
  if (isNaN(date)) return "";
  const two = number => String(number).padStart(2, "0");
  return `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
}


//------------------------------------------------------------------
// 종류마다 꼭 알려야 할 말 (어디까지 들었는지 · 압축 안에서 못 읽은 것)
// -out: 글 목록
//------------------------------------------------------------------
function extraNotes(row) {
  const notes = [];
  const processing = row.processing || {};
  const audio = processing.audio;
  if (audio && audio.truncated) notes.push(`말소리는 전체 ${clock(audio.duration_sec)} 가운데 앞 ${clock(audio.transcribed_sec)}까지만 들었습니다.`);
  if (row.source_type === "video" && !audio) notes.push(`동영상의 말소리는 앞 ${config.video_audio_min}분까지만 듣습니다.`);
  // [bong][2026-12-28] MD-039 : 파일에 이미 붙은 라벨이 지금 등급과 다르면 무엇이 어떻게 다른지
  for (const label of processing.existing_labels || []) {
    const name = label.name || (label.source === "msip" ? "이름 없는 라벨" : "이전 판정 라벨");
    if (label.relation === "higher") notes.push(`기존 라벨 ${name}(${label.grade})보다 판정(${currentGrade(row)})이 낮습니다.`);
    if (label.relation === "lower") notes.push(`기존 라벨 ${name}(${label.grade})보다 판정(${currentGrade(row)})이 높습니다.`);
    if (label.relation === "untrusted") notes.push(`${name}은 서명을 확인하지 못해 비교하지 않았습니다.`);
  }
  // [bong][2026-12-29] MD-041 : 문서에 적힌 등급 표시. 같은 문구는 한 번만, 앞뒤 글(snippet)은 보이지 않음
  const markings = processing.text_markings;
  if (markings && (markings.found || []).length) {
    const words = markings.found.map(item => {
      const itemText = item.item_no && !item.word.includes("호") ? `(${item.item_no}호)` : "";
      const gradeText = item.grade ? ` → ${gradeName(item.grade)}` : "";
      return `'${item.word}${itemText}'${gradeText}`;
    });
    notes.push(`문서에 적힌 표시: ${[...new Set(words)].join(", ")}`);
  }
  // [bong][2026-12-29] MD-044 : 찾은 비밀값의 종류와 건수. 값은 서버가 보내지 않음
  const secrets = processing.secrets || [];
  if (secrets.length) notes.push(`찾은 비밀값: ${secrets.map(item => `${item.label_ko} ${item.count}건`).join(", ")} (값은 보이지 않습니다. 원본에서 지우거나 바꾸세요)`);
  if (processing.secrets_note === "truncated") notes.push("글이 길어 비밀값은 앞부분에서만 찾았습니다.");
  if (processing.secrets_note === "error") notes.push("비밀값을 찾는 중에 오류가 나서 확인하지 못했습니다.");
  const container = row.container;
  if (container) {
    const judged = (container.classified_count || 0) + (container.dedup_count || 0);
    const missed = [["암호가 걸림", container.encrypted_count], ["오류", container.error_count]].filter(item => item[1] > 0);
    let note = `안에 든 파일 가운데 ${judged}개를 판정했습니다.`;
    if (missed.length) note += ` 판정하지 못한 것: ${missed.map(item => `${item[0]} ${item[1]}개`).join(", ")}.`;
    else if (container.partial) note += " 판정하지 못한 파일이 있습니다.";
    notes.push(note);
  }
  return notes;
}


//------------------------------------------------------------------
// 판정 결과를 그린다. (판정 탭 · 검토 탭 공통)
//------------------------------------------------------------------
function drawResult(box, row) {
  const grade = currentGrade(row);
  box.replaceChildren(make("h2", displayName(row)));

  // 1) 등급 한 줄
  const line = make("p");
  line.append(gradeBadge(grade), `  종류: ${KIND_NAMES[row.source_type] || row.source_type}`);
  if (grade === row.code) line.append(` · AI 확신 ${percent(row.confidence)}`);
  box.append(line);
  if (grade !== row.code) {
    const who = row.manual_override ? "전에 사람이 정한 등급입니다." : "정해 둔 규칙에 따라 바뀐 등급입니다.";
    box.append(make("p", `${who} AI 판정은 ${gradeName(row.code)} (${percent(row.confidence)}).`));
  }

  // 2) 검토가 필요한지
  if (row.review_status === STATUS_NEED) {
    const warn = make("p", "", "warn");
    warn.append(make("strong", "검토 필요: "), reasonText(row.review_reason));
    box.append(warn);
  } else if (row.review_status === STATUS_WAIT) {
    box.append(make("p", "등급을 내려 달라는 요청이 승인을 기다리고 있습니다.", "warn"));
  } else {
    box.append(make("p", "검토가 필요하지 않습니다."));
  }

  // 3) 까닭 · 알릴 말
  const rationale = row.rationale || {};
  if (rationale.primary_reason) box.append(make("p", koreanGrades(rationale.primary_reason)));
  if (rationale.detail) {
    const details = make("details");
    details.append(make("summary", "자세한 근거"), make("p", koreanGrades(rationale.detail), "mute"));
    box.append(details);
  }
  // [bong][2026-12-28] MD-038 : 근거를 가렸으면 그렇다고 알림 (무엇을 몇 개 가렸는지는 근거 글에 있음)
  if (rationale.redaction && rationale.redaction.applied && rationale.redaction.reason !== "error") {
    box.append(make("p", "근거 속 개인정보 · 원문은 가렸습니다. 내용을 봐야 하면 원본 파일을 여세요.", "mute"));
  }
  for (const note of extraNotes(row)) box.append(make("p", note, "mute"));

  // 4) 등급별 확률
  for (const code of ["C", "S", "O"]) {
    const value = (row.probs || {})[PROB_KEYS[code]];
    const prob = make("div", "", "prob");
    const bar = make("i", "", code);
    bar.style.width = percent(value);
    prob.append(make("span", gradeName(code)), bar, make("span", percent(value)));
    box.append(prob);
  }
}


//------------------------------------------------------------------
// [bong][2026-12-29] MD-042 : 긴 문서의 구간 등급 띠 · 요약 · 부분공개 사본 단추 (서버에서 꺼져 있거나 구간 결과가 없으면 아무것도 안 보임)
// => 색만으로 구분하지 않게 요약 글과 칸마다 설명(title)을 함께 둔다
//------------------------------------------------------------------
async function drawSections(box, row) {
  if (!config.section_view || row.source_type !== "document") return;
  const place = make("section");
  box.append(place);
  let view;
  try {
    view = await call(`/results/${row.request_id}/sections`);
  } catch {
    return;                                        // 짧은 문서 등 구간 결과가 없음
  }
  const counts = view.summary;
  const parts = ["C", "S", "O"].map(code => `${gradeName(code)} ${counts[code]}구간`);
  if (counts.weak) parts.push(`확신 낮음 ${counts.weak}`);
  if (counts.form_skipped) parts.push(`서식 제외 ${counts.form_skipped}`);
  parts.push(`판정 안 함 ${counts.not_judged}`);
  place.append(make("h3", "문서 안 구간별 등급"), make("p", parts.join(" · "), "mute"));

  const band = make("div", "", "band");
  for (const section of view.sections) {
    const cell = make("i", "", section.code || section.status);
    if (section.status === "weak") cell.classList.add("weak");
    cell.style.flexGrow = section.end ? section.end - section.start : 100;
    const page = section.page_from ? `${section.page_from}쪽 ` : "";
    const state = {weak: " (확신 낮음)", form_skipped: "서식 제외", not_judged: "판정 안 함"}[section.status] || "";
    cell.title = page + (section.code ? gradeName(section.code) : "") + state;
    band.append(cell);
  }
  band.setAttribute("role", "img");
  band.setAttribute("aria-label", "문서 앞에서 뒤로 구간별 등급: " + parts.join(", "));
  place.append(band);
  for (const range of view.ranges.filter(item => item.code === "C" || item.code === "S").slice(0, 20)) {
    const pages = range.page_from ? `${range.page_from}${range.page_to !== range.page_from ? "~" + range.page_to : ""}쪽` : `글자 ${range.start}~${range.end}`;
    place.append(make("div", `${pages} · ${gradeName(range.code)}`));
  }
  for (const warning of view.warnings) place.append(make("p", warning, "mute"));

  const isPartial = view.coverage === "partial";
  const button = make("button", isPartial ? "끝까지 판정하고 부분공개 사본 만들기" : "부분공개 사본 만들기");
  const message = make("p", view.can_copy ? "" : view.copy_blocked_reason, "mute");
  message.setAttribute("role", "status");
  button.type = "button";
  button.disabled = !view.can_copy;
  button.addEventListener("click", async () => {
    const actor = reviewerName(message);
    if (!actor) return;
    button.disabled = true;
    message.textContent = isPartial ? "끝까지 다시 판정하는 중입니다. 긴 문서는 몇 분 걸립니다." : "만드는 중입니다.";
    try {
      const made = await postJson(`/results/${row.request_id}/redacted-copy`, {format: "txt", rejudge_all: isPartial, actor});
      const name = made.output_path.split(/[\\/]/).pop();
      message.textContent = [`${name} 을 만들었습니다 (가린 구간 ${made.redacted_sections}개). 초안이니 내보내기 전에 꼭 확인하세요.`, ...made.warnings].join(" ");
    } catch (error) {
      message.textContent = error.message;
    }
    button.disabled = false;
  });
  place.append(button, message);
}


//==============================================================
// 판정 탭
//==============================================================

// 넣는 칸 · 판정 중 · 결과 가운데 하나만 보인다
function showJudge(name) {
  $("drop").hidden = name !== "drop";
  $("busy").hidden = name !== "busy";
  $("result").hidden = name !== "result";
}

function judgeFailed(message) {
  showJudge("drop");
  $("judge-error").textContent = message;
}

// 받는 형식 · 크기를 올리기 전에 확인한다. -out: 오류 글 (괜찮으면 "")
function checkFile(file) {
  const dot = file.name.lastIndexOf(".");
  const extension = dot < 0 ? "" : file.name.slice(dot).toLowerCase();
  const kind = Object.values(config.kinds).find(item => item.extensions.includes(extension));
  if (!kind) return `판정할 수 없는 형식입니다 (${extension || "확장자 없음"}).`;
  if (file.size === 0) return "빈 파일입니다.";
  if (file.size > kind.max_mb * 1024 * 1024) return `파일이 너무 큽니다 (이 형식은 최대 ${kind.max_mb}MB).`;
  return "";
}

function judgeFiles(files) {
  if ($("busy").hidden === false || files.length === 0) return;
  if (files.length > 1) return judgeFailed("한 번에 파일 하나만 넣어 주세요.");
  const file = files[0];
  const problem = checkFile(file);
  if (problem) return judgeFailed(problem);
  runJudge(file.name, () => call("/ui/classify", {
    method: "POST", body: file,
    headers: {"X-Moai-Ui": "1", "X-File-Name": encodeURIComponent(file.name), "Content-Type": "application/octet-stream"},
  }));
}

const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

//------------------------------------------------------------------
// 접수하고 끝날 때까지 상태를 물어본다.
// -in : name = 처음에 보일 이름, send = 접수 요청을 보내는 함수
//------------------------------------------------------------------
async function runJudge(name, send) {
  $("judge-error").textContent = "";
  $("busy-status").textContent = `${name} 보내는 중`;
  $("busy-time").textContent = $("busy-note").textContent = "";
  showJudge("busy");
  try {
    let job = await send();
    let missed = 0;                      // 잠깐 끊긴 것은 몇 번 더 물어봄
    while (job.state === "waiting" || job.state === "working") {
      drawBusy(job);
      await wait(POLL_MS);
      try {
        job = await call("/ui/classify/" + job.id);
        missed = 0;
      } catch (error) {
        missed += 1;
        if (!error.isNetwork || missed >= 5) throw error;
      }
    }
    if (job.state === "error") return judgeFailed(`${job.name}: ${job.message}`);
    lastRow = job.row;
    drawResult($("result-body"), lastRow);
    drawSections($("result-body"), lastRow);   // [bong][2026-12-29] MD-042
    $("go-review").hidden = lastRow.review_status !== STATUS_NEED;
    $("url").value = "";
    showJudge("result");
    $("result").focus();
    refreshCounts();
  } catch (error) {
    judgeFailed(error.message);
  }
}

function drawBusy(job) {
  const status = job.is_queued ? `${job.name} 차례를 기다리는 중` : `${job.name} 판정하는 중`;
  if ($("busy-status").textContent !== status) $("busy-status").textContent = status;   // 바뀔 때만 (화면 읽기가 매초 읽지 않게)
  $("busy-time").textContent = `${job.elapsed_sec}초 지남`;
  let note = "";
  if (job.is_queued) note = "앞의 판정이 끝나면 시작합니다. ";
  if (job.kind === "audio" || job.kind === "video") {
    note += "음성과 동영상은 몇 분 걸릴 수 있습니다. 창을 닫아도 판정은 계속되고, 검토가 필요하면 검토 탭에 나옵니다.";
  }
  if ($("busy-note").textContent !== note) $("busy-note").textContent = note;
}


//==============================================================
// 검토 탭
//==============================================================
const fetchList = (status, limit, offset) => call(`/results?review_status=${status}&limit=${limit}&offset=${offset}`);

async function refreshCounts() {
  try {
    const [need, waiting] = await Promise.all([fetchList(STATUS_NEED, 1, 0), fetchList(STATUS_WAIT, 1, 0)]);
    $("need-count").textContent = need.total;
    $("filter-need").textContent = "검토 필요 " + need.total;
    $("filter-wait").textContent = "승인 대기 " + waiting.total;
  } catch (error) {
    $("review-status").textContent = error.message;
  }
}

// 목록을 가져온다. isMore = true 면 뒤에 이어 붙임
async function loadList(isMore = false) {
  const turn = ++listTurn;
  try {
    const page = await fetchList(filter, PAGE_SIZE, isMore ? rows.length : 0);
    if (turn !== listTurn) return;
    const known = new Set(isMore ? rows.map(row => row.request_id) : []);
    rows = (isMore ? rows : []).concat(page.results.filter(row => !known.has(row.request_id)));
    total = page.total;
    drawList();
  } catch (error) {
    if (turn === listTurn) $("review-status").textContent = error.message;
  }
}

function drawList() {
  $("filter-need").setAttribute("aria-pressed", filter === STATUS_NEED);
  $("filter-wait").setAttribute("aria-pressed", filter === STATUS_WAIT);
  const items = rows.map(row => {
    const item = make("button", "", "row");
    const why = row.review_status === STATUS_WAIT ? `${toGrade(row.pending_grade)} 내려 달라는 요청` : reasonText(row.review_reason);
    item.append(gradeBadge(currentGrade(row)), make("span", displayName(row)), make("span", why, "mute"),
                make("span", shortTime(row.created_at), "mute"));
    item.setAttribute("aria-pressed", picked !== null && picked.request_id === row.request_id);
    item.onclick = () => pick(row);
    return item;
  });
  $("list").replaceChildren(...(items.length ? items : [make("p", "검토할 문서가 없습니다.", "mute")]));
  $("more").hidden = rows.length >= total;
}

function pick(row) {
  picked = row;
  $("review-status").textContent = "";
  drawList();
  drawDetail();
  $("detail").focus();
}

function closeDetail() {
  picked = null;
  $("detail").hidden = true;
  $("detail").replaceChildren();
}

function drawDetail() {
  const box = $("detail");
  drawResult(box, picked);
  drawSections(box.appendChild(make("div")), picked);   // [bong][2026-12-29] MD-042
  box.append(...(picked.review_status === STATUS_WAIT ? approveForm(picked) : reviewForm(picked)));
  box.hidden = false;
}

// 이름이 비었으면 알리고 "" 을 돌려준다
function reviewerName(message) {
  const name = $("who").value.trim();
  if (!name) {
    message.textContent = "위쪽에 이름을 먼저 적어 주세요.";
    $("who").focus();
  }
  return name;
}

//------------------------------------------------------------------
// 등급을 고르고 저장하는 칸
//------------------------------------------------------------------
function reviewForm(row) {
  const current = currentGrade(row);
  const choices = make("fieldset");
  const legend = make("legend");
  legend.append(make("strong", "최종 등급"));
  choices.append(legend);
  for (const code of ["C", "S", "O"]) {
    const label = make("label");
    const radio = make("input");
    radio.type = "radio";
    radio.name = "grade";
    radio.value = code;
    radio.checked = code === current;
    let text = gradeName(code) + " 그대로";
    if (code !== current) text = toGrade(code) + (GRADE_ORDER.indexOf(code) > GRADE_ORDER.indexOf(current) ? " 올림" : " 내림");
    label.append(radio, " " + text);
    choices.append(label);
  }
  const reasonLabel = make("label", "사유 (내릴 때는 꼭 적습니다)");
  const reason = make("textarea");
  reason.rows = 2;
  reason.maxLength = 1000;
  reasonLabel.append(reason);
  const message = make("p", "", "err");
  message.setAttribute("role", "alert");
  const save = make("button", "저장", "main");

  save.onclick = () => {
    const chosen = choices.querySelector("input:checked").value;
    const isDown = GRADE_ORDER.indexOf(chosen) < GRADE_ORDER.indexOf(current);
    const reviewer = reviewerName(message);
    if (!reviewer) return;
    if (isDown && !reason.value.trim()) {
      message.textContent = "등급을 내리려면 사유를 적어 주세요.";
      return reason.focus();
    }
    const body = {action: chosen === current ? "confirm" : "change", reason: reason.value.trim(), reviewer};
    if (chosen !== current) body.new_grade = chosen;
    commit(row, "review", body, message, [save]);
  };
  return [choices, reasonLabel, message, save];
}

//------------------------------------------------------------------
// 내려 달라는 요청을 승인 · 반려하는 칸
//------------------------------------------------------------------
function approveForm(row) {
  const change = make("p");
  change.append(make("strong", `${gradeName(currentGrade(row))} → ${gradeName(row.pending_grade)}`), ` (요청한 사람: ${row.reviewer || "모름"})`);
  const why = make("p", "요청 사유: 불러오는 중");
  call(`/results/${row.request_id}/history`).then(data => {
    const request = data.history.filter(item => item.action === "request_downgrade").pop();
    why.textContent = "요청 사유: " + ((request && request.reason) || "적혀 있지 않음");
  }).catch(() => { why.textContent = "요청 사유를 불러오지 못했습니다."; });
  const message = make("p", "", "err");
  message.setAttribute("role", "alert");
  const approve = make("button", "승인", "main");
  const reject = make("button", "반려");
  const send = isApproved => {
    const approver = reviewerName(message);
    if (!approver) return;
    if (approver === (row.reviewer || "").trim()) {
      message.textContent = "내려 달라고 요청한 사람은 승인하거나 반려할 수 없습니다. 다른 담당자가 처리해 주세요.";
      return;
    }
    commit(row, "approve", {approve: isApproved, approver}, message, [approve, reject]);
  };
  approve.onclick = () => send(true);
  reject.onclick = () => send(false);
  return [change, why, message, approve, " ", reject];
}

//------------------------------------------------------------------
// 검토 · 승인을 저장한다. 그사이 다른 사람이 바꿨으면(409) 새 상태를 다시 보인다
//------------------------------------------------------------------
async function commit(row, action, body, message, buttons) {
  message.textContent = "";
  buttons.forEach(button => { button.disabled = true; });
  try {
    const saved = await postJson(`/results/${row.request_id}/${action}`, body);
    closeDetail();
    $("review-status").textContent = saved.review_status === STATUS_WAIT
      ? `${displayName(row)}: 내려 달라는 요청을 남겼습니다. 다른 담당자가 승인하면 바뀝니다.`
      : `${displayName(row)}: ${toGrade(saved.final_grade)} 확정했습니다.`;
  } catch (error) {
    if (error.status !== 409) {
      message.textContent = error.message;
      buttons.forEach(button => { button.disabled = false; });
      return;
    }
    closeDetail();
    $("review-status").textContent = `${displayName(row)}: 그사이 다른 사람이 처리했습니다. 목록을 새로 불러왔습니다.`;
  }
  await Promise.all([loadList(), refreshCounts()]);
}

function setFilter(status) {
  filter = status;
  closeDetail();
  $("review-status").textContent = "";
  return loadList();
}


//==============================================================
// 탭 · 시작
//==============================================================
let tabs = ["judge", "review"];

function showTab(name) {
  for (const each of tabs) {
    const isOn = each === name;
    $("panel-" + each).hidden = !isOn;
    $("tab-" + each).setAttribute("aria-selected", isOn);
    $("tab-" + each).tabIndex = isOn ? 0 : -1;
  }
  if (name === "review") {
    refreshCounts();
    return loadList();
  }
  if (name === "criteria") return openCriteria();
}

//------------------------------------------------------------------
// [bong][2026-12-29] MD-047 : 기준 관리가 켜진 서버에서만 [기준] 탭과 그 스크립트를 더한다
//------------------------------------------------------------------
function addCriteriaTab() {
  const script = make("script");
  script.src = "/ui/criteria.js";
  script.onload = () => {
    const tab = make("button", "기준");
    tab.id = "tab-criteria";
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", "false");
    tab.setAttribute("aria-controls", "panel-criteria");
    tab.tabIndex = -1;
    tab.onclick = () => showTab("criteria");
    const panel = make("section");
    panel.id = "panel-criteria";
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", "tab-criteria");
    panel.hidden = true;
    const body = make("div");
    body.id = "criteria-body";
    panel.append(body);
    $("tab-review").after(tab);
    $("panel-review").after(panel);
    tabs = [...tabs, "criteria"];
  };
  document.head.append(script);
}

function startApp() {
  $("key-form").hidden = true;
  $("app").hidden = false;
  $("url-form").hidden = $("url-help").hidden = !config.url_input;
  if (!config.youtube) $("url-help").textContent = "파일로 바로 가는 주소";

  // 크기 안내 : 한도가 같은 종류끼리 묶어 한 줄로 ('문서 · 이미지 · CAD는 50MB, 음성 · 동영상은 500MB까지')
  const groups = new Map();
  for (const [kind, item] of Object.entries(config.kinds)) {
    groups.set(item.max_mb, [...(groups.get(item.max_mb) || []), KIND_NAMES[kind]]);
  }
  $("limits").textContent = [...groups].map(([size, names]) => `${names.join(" · ")} ${size}MB`).join(", ") + "까지";
  $("file").accept = Object.values(config.kinds).flatMap(item => item.extensions).join(",");
  refreshCounts();
  if (config.criteria_admin) addCriteriaTab();   // [bong][2026-12-29] MD-047
}

function bindEvents() {
  // 1) 파일
  $("pick").onclick = () => $("file").click();
  $("file").onchange = () => { judgeFiles([...$("file").files]); $("file").value = ""; };
  // 칸 밖에 떨어뜨려도 브라우저가 파일을 열어 화면이 사라지지 않게
  document.addEventListener("dragover", event => { event.preventDefault(); $("drop").classList.toggle("over", $("drop").contains(event.target)); });
  document.addEventListener("dragleave", () => $("drop").classList.remove("over"));
  document.addEventListener("drop", event => {
    event.preventDefault();
    $("drop").classList.remove("over");
    if (config && $("drop").contains(event.target)) judgeFiles([...event.dataTransfer.files]);
  });

  // 2) 주소
  $("url-form").onsubmit = event => {
    event.preventDefault();
    const url = $("url").value.trim();
    if (!/^https?:\/\/./i.test(url)) {
      judgeFailed("주소를 https:// 부터 넣어 주세요.");
      return $("url").focus();
    }
    runJudge("주소의 파일", () => postJson("/ui/classify", {url}, {"X-Moai-Ui": "1"}));
  };

  // 3) 결과
  $("again").onclick = () => { showJudge("drop"); $("pick").focus(); };
  $("go-review").onclick = async () => {
    filter = STATUS_NEED;
    closeDetail();
    await showTab("review");
    pick(lastRow);
  };

  // 4) 검토 · 탭 (왼쪽 · 오른쪽 화살표로도 옮김)
  $("filter-need").onclick = () => setFilter(STATUS_NEED);
  $("filter-wait").onclick = () => setFilter(STATUS_WAIT);
  $("more").onclick = () => loadList(true);
  $("tab-judge").onclick = () => showTab("judge");
  $("tab-review").onclick = () => showTab("review");
  document.querySelector("[role=tablist]").onkeydown = event => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    // [bong][2026-12-29] MD-047 : 탭이 셋일 수 있어 지금 자리에서 앞뒤로 (끝에서는 반대쪽으로)
    const now = tabs.findIndex(name => !$("panel-" + name).hidden);
    const other = tabs[(now + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    showTab(other);
    $("tab-" + other).focus();
  };

  // 5) 이름은 이 브라우저가 기억함
  $("who").value = localStorage.getItem(NAME_STORAGE) || "";
  $("who").onchange = () => localStorage.setItem(NAME_STORAGE, $("who").value.trim());

  // 6) 접속 키
  $("key-form").onsubmit = async event => {
    event.preventDefault();
    apiKey = $("key").value.trim();
    try {
      await fetchList(STATUS_NEED, 1, 0);
      $("key").value = "";
      startApp();
    } catch (error) {
      $("key-error").textContent = error.message;
    }
  };
}

async function start() {
  try {
    config = await call("/ui/config");
  } catch (error) {
    $("page-error").textContent = error.message;
    $("page-error").hidden = false;
    return;
  }
  bindEvents();
  if (config.needs_key) $("key-form").hidden = false;
  else startApp();
}

start();
