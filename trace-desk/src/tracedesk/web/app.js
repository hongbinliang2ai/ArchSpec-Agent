const el = (id) => document.getElementById(id);
const names = {logs: "日志 Agent", metrics: "指标 Agent", deployments: "发布 Agent"};
const state = {cases: {}, selected: null, thread: null, result: null, running: false};

async function request(path, payload) {
  const res = await fetch(path, payload === undefined ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
  const response = await res.json();
  if (!res.ok) throw new Error(typeof response.detail === "string" ? response.detail : "请求未完成。");
  return response;
}

function node(tag, text = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function list(id, items, render) {
  el(id).replaceChildren(...items.map(render));
}

function setRunning(active) {
  state.running = active;
  el("new").disabled = active;
  el("import-button").disabled = active;
  el("run").disabled = active || !state.selected;
  for (const button of el("cases").querySelectorAll("button")) button.disabled = active;
}

function selectCase(id, thread = crypto.randomUUID()) {
  state.selected = id;
  state.thread = thread;
  state.result = null;
  sessionStorage.setItem("tracedesk-investigation", JSON.stringify({caseId: id, thread}));
  el("question").value = state.cases[id].question;
  el("result").hidden = true;
  el("status").textContent = "";
  for (const button of el("cases").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.caseId === id));
  }
  setRunning(false);
}

function show(result) {
  state.result = result;
  el("result").hidden = false;
  el("question").value = result.question;
  const exported = el("export-snapshot");
  exported.hidden = result.source !== "snapshot";
  exported.href = "/api/snapshots/" + encodeURIComponent(result.case_id);
  const diagnosis = result.diagnosis;
  el("verdict").textContent = diagnosis.title;
  el("verdict").parentElement.classList.toggle("caution", !diagnosis.supporting_sources.length);
  el("summary").textContent = diagnosis.summary;
  el("next").textContent = diagnosis.next_step;
  list("sources", diagnosis.supporting_sources, (item) => node("li", item));
  list("timeline", result.timeline, (item) => {
    const row = node("li");
    const hour = String(Math.floor(item.minute / 60)).padStart(2, "0");
    const minute = String(item.minute % 60).padStart(2, "0");
    const detail = node("div", item.text);
    detail.append(node("code", [item.source_id, ...(item.record_ids || [])].join(" · ")));
    const time = node("time", item.observed_at ? item.observed_at.slice(11, 19) + " UTC" : hour + ":" + minute);
    if (item.observed_at) time.dateTime = item.observed_at;
    row.append(time, detail);
    return row;
  });
  list("workers", result.workers, (item) => node(
    "li", names[item.role] + " · " + item.tool_calls + " 次工具调用 · " + item.duration_ms + " ms"
      + (item.error ? " · " + item.error : ""),
  ));
  el("prior").hidden = !result.prior_case;
  el("prior-detail").textContent = result.prior_case
    ? result.prior_case.diagnosis + " · " + result.prior_case.note
    : "";
  el("memory").hidden = !diagnosis.supporting_sources.length;
  el("note").value = "";
  el("save-status").textContent = "";
}

el("investigation").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.running) return;
  setRunning(true);
  el("status").textContent = "正在调度排查 Agent…";
  try {
    const result = await request("/api/investigations", {
      thread: state.thread, case_id: state.selected, question: el("question").value,
    });
    show(result);
    el("status").textContent = result.routing_fallback ? "调度失败，已用默认的三路调查。" : "本轮调查完成。";
  } catch (error) {
    el("status").textContent = error.message;
  } finally {
    setRunning(false);
  }
});

el("memory").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.running || !state.result) return;
  const button = event.submitter;
  button.disabled = true;
  try {
    await request("/api/memory", {thread: state.thread, run_id: state.result.run_id, note: el("note").value});
    el("save-status").textContent = "已保存到历史故障。";
  } catch (error) {
    el("save-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

el("new").addEventListener("click", () => selectCase(state.selected));

function addCase(id, item) {
  if (el("cases").querySelector(`[data-case-id="${id}"]`)) return;
  const button = node("button", item.label);
  button.className = "case";
  button.dataset.caseId = id;
  button.append(node("small", item.service + (item.source === "snapshot" ? " · 导入证据" : " · 演示")));
  button.addEventListener("click", () => selectCase(id));
  el("cases").append(button);
}

el("import").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.running) return;
  const file = el("snapshot-file").files[0];
  if (!file) return;
  if (file.size > 256 * 1024) {
    el("import-status").textContent = "证据包大小上限为 256 KB。";
    return;
  }
  setRunning(true);
  try {
    let snapshot;
    try {
      snapshot = JSON.parse(await file.text());
    } catch {
      throw new Error("文件不是有效的 JSON。");
    }
    const imported = await request("/api/snapshots", snapshot);
    state.cases[imported.case_id] = imported.case;
    addCase(imported.case_id, imported.case);
    selectCase(imported.case_id);
    el("import-status").textContent = "证据包已导入。";
  } catch (error) {
    el("import-status").textContent = error.message;
  } finally {
    setRunning(false);
  }
});

async function init() {
  const data = await request("/api/cases");
  state.cases = data.cases;
  el("model").textContent = data.model;
  for (const [id, item] of Object.entries(state.cases)) addCase(id, item);
  const saved = JSON.parse(sessionStorage.getItem("tracedesk-investigation") || "null");
  if (saved && state.cases[saved.caseId]) {
    selectCase(saved.caseId, saved.thread);
    const thread = state.thread;
    const response = await fetch("/api/investigations/" + encodeURIComponent(thread));
    if (response.ok && state.thread === thread && !state.running) show(await response.json());
  } else {
    selectCase(Object.keys(state.cases)[0]);
  }
}

el("new").disabled = true;
init().catch((error) => { el("status").textContent = error.message; });
