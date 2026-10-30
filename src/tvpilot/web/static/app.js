// TVPilot web UI. No framework and no build step: plain DOM, fetch, and Server-Sent Events.

import { initialLanguage, language, setLanguage, t } from "./i18n.js";

const $ = (selector) => document.querySelector(selector);

const state = {
  busy: false, // a job is running
  recording: false,
  specPath: null, // file shown in the editor, if any
  lastEventId: -1,
  currentStep: 1, // step that agent turns belong to
};

// --- API -----------------------------------------------------------------------------------

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let message = response.statusText;
    try {
      const body = await response.json();
      message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(message);
  }
  const type = response.headers.get("content-type") || "";
  return type.includes("json") ? response.json() : response.text();
}

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body ?? {}) });

let toastTimer;
function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (element.hidden = true), 5000);
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

// --- status ----------------------------------------------------------------------------------

function render() {
  const pill = $("#status-pill");
  pill.className = "pill";
  if (state.recording) {
    pill.classList.add("recording");
    pill.textContent = t("Recording");
  } else if (state.busy) {
    pill.classList.add("running");
    pill.textContent = t("Running · {title}", { title: state.jobTitle ?? "" });
  } else {
    pill.textContent = t("Ready");
  }
  $("#stop").hidden = !state.busy;
  $("#rec-badge").hidden = !state.recording;
  for (const key of document.querySelectorAll("#remote button, #type-text")) {
    key.disabled = state.busy;
  }
  for (const id of ["#run-spec", "#run-goal", "#record-start"]) {
    $(id).disabled = state.busy || state.recording;
  }
  $("#record-start").hidden = state.recording;
  $("#record-stop").hidden = !state.recording;
  $("#save-spec").disabled = !$("#spec-text").value.trim();
  $("#save-spec").textContent = state.specPath ? t("Save") : t("Save as…");
}

// --- screen and remote -----------------------------------------------------------------------

function startScreen(hasScreen) {
  const img = $("#screen");
  if (!hasScreen) {
    img.hidden = true;
    $("#no-screen").hidden = false;
    return;
  }
  img.onerror = () => setTimeout(() => (img.src = `/api/stream.mjpg?t=${Date.now()}`), 2000);
  img.src = "/api/stream.mjpg";
}

function flash(key) {
  const button = document.querySelector(`#remote [data-key="${key}"]`);
  if (!button) return;
  button.classList.add("flash");
  setTimeout(() => button.classList.remove("flash"), 120);
}

async function press(key) {
  flash(key);
  try {
    await post("/api/press", { keys: [key] });
  } catch (error) {
    toast(error.message);
  }
}

const KEYBOARD = {
  ArrowUp: "Up",
  ArrowDown: "Down",
  ArrowLeft: "Left",
  ArrowRight: "Right",
  Enter: "Select",
  Backspace: "Back",
  Escape: "Back",
  h: "Home",
  H: "Home",
  " ": "Play",
  i: "Info",
};

function setUpRemote() {
  for (const button of document.querySelectorAll("#remote [data-key]")) {
    button.addEventListener("click", () => press(button.dataset.key));
  }
  $("#screen-wrap").addEventListener("keydown", (event) => {
    const key = KEYBOARD[event.key];
    if (!key || event.ctrlKey || event.metaKey || event.altKey) return;
    event.preventDefault();
    if (!state.busy) press(key);
  });
  $("#screen-wrap").addEventListener("click", () => $("#screen-wrap").focus());
  $("#type-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("#type-text");
    if (!input.value) return;
    try {
      await post("/api/type", { text: input.value });
      input.value = "";
    } catch (error) {
      toast(error.message);
    }
  });
}

// --- tabs ------------------------------------------------------------------------------------

function setUpTabs() {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const select = (tab) => {
    for (const other of tabs) {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      other.tabIndex = selected ? 0 : -1;
      $(`#${other.getAttribute("aria-controls")}`).hidden = !selected;
    }
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      const next = tabs[(index + step + tabs.length) % tabs.length];
      select(next);
      next.focus();
    });
  });
  return select;
}

// --- specs -----------------------------------------------------------------------------------

async function loadSpecList(selected = state.specPath) {
  const select = $("#spec-select");
  const paths = await api("/api/specs");
  select.replaceChildren(el("option", { value: "", text: t("Choose a spec…") }));
  for (const path of paths) select.append(el("option", { value: path, text: path }));
  select.value = selected && paths.includes(selected) ? selected : "";
}

async function openSpec(path) {
  state.specPath = path || null;
  if (path) {
    const spec = await api(`/api/specs/${encodeURI(path)}`);
    $("#spec-text").value = spec.text;
  }
  render();
}

function setUpSpecs() {
  $("#spec-text").addEventListener("input", render);
  $("#spec-select").addEventListener("change", (event) =>
    openSpec(event.target.value).catch((error) => toast(error.message)),
  );
  $("#save-spec").addEventListener("click", async () => {
    if (!state.specPath) {
      const name = window.prompt(t("Save as (a .yaml file in the specs folder):"), "new-spec.yaml");
      if (!name) return;
      state.specPath = name.endsWith(".yaml") || name.endsWith(".yml") ? name : `${name}.yaml`;
    }
    try {
      const saved = await api(`/api/specs/${encodeURI(state.specPath)}`, {
        method: "PUT",
        body: JSON.stringify({ text: $("#spec-text").value }),
      });
      toast(t("Saved {path} ({steps} steps)", { path: saved.path, steps: saved.steps }));
      await loadSpecList(saved.path);
    } catch (error) {
      toast(error.message);
    }
  });
  $("#run-spec").addEventListener("click", async () => {
    const text = $("#spec-text").value.trim();
    if (!text) return toast(t("Choose a spec or write one first."));
    try {
      await post("/api/run", { text });
    } catch (error) {
      toast(error.message);
    }
  });
  $("#run-goal").addEventListener("click", async () => {
    const text = $("#goal-text").value.trim();
    if (!text) return toast(t("Describe the goal first."));
    try {
      await post("/api/goal", { text, max_steps: Number($("#goal-steps").value) || 15 });
    } catch (error) {
      toast(error.message);
    }
  });
  $("#stop").addEventListener("click", () => post("/api/stop").catch((e) => toast(e.message)));
}

// --- recording -------------------------------------------------------------------------------

function setUpRecording() {
  $("#record-start").addEventListener("click", async () => {
    try {
      await post("/api/record/start");
      $("#screen-wrap").focus();
    } catch (error) {
      toast(error.message);
    }
  });
  $("#record-stop").addEventListener("click", async () => {
    try {
      await post("/api/record/stop", {
        style: $("#record-style").value || null,
        ai: $("#record-ai").checked,
        name: $("#record-name").value.trim() || null,
      });
    } catch (error) {
      toast(error.message);
    }
  });
}

// --- activity feed ---------------------------------------------------------------------------

const feed = () => $("#feed");

function stepItem(index) {
  return document.getElementById(`step-${index}`);
}

function addStep(index, label) {
  const item = el(
    "li",
    { class: "step pending", id: `step-${index}` },
    el(
      "div",
      { class: "step-head" },
      el("span", { class: "badge pending", text: "···" }),
      el("span", { class: "label", text: `${index}. ${label}` }),
      el("span", { class: "dur" }),
    ),
    el("ol", { class: "turns" }),
  );
  feed().append(item);
  return item;
}

function markRunning(index) {
  const item = stepItem(index);
  if (!item) return;
  const badge = item.querySelector(".badge");
  if (badge.classList.contains("pending")) {
    badge.className = "badge running";
    badge.textContent = t("RUN");
  }
}

const BADGES = { passed: "PASS", failed: "FAIL", skipped: "SKIP" };

function updateStep(step) {
  const item = stepItem(step.index) ?? addStep(step.index, step.label);
  item.className = `step ${step.status}`;
  const badge = item.querySelector(".badge");
  badge.className = `badge ${step.status}`;
  badge.textContent = BADGES[step.status] ? t(BADGES[step.status]) : step.status;
  if (step.status !== "skipped") item.querySelector(".dur").textContent = `${step.duration.toFixed(2)}s`;
  if (step.message) item.append(el("p", { class: "message", text: step.message }));
  state.currentStep = step.index + 1;
  markRunning(state.currentStep);
}

function addTurn(turn) {
  const item = stepItem(state.currentStep) ?? addStep(state.currentStep, "agent");
  const details = turn.reasoning
    ? el("details", {}, el("summary", { text: t("Reasoning") }), el("p", { text: turn.reasoning }))
    : null;
  item.querySelector(".turns").append(
    el(
      "li",
      { class: "turn" },
      el("img", { src: turn.image, alt: t("Screen at turn {index}", { index: turn.index }) }),
      el(
        "div",
        {},
        el("div", { class: "action", text: t("turn {index}: {action} · {duration}s", { index: turn.index, action: turn.action, duration: turn.duration }) }),
        el("div", { class: "obs", text: turn.observation }),
        turn.note ? el("div", { class: "log", text: turn.note }) : null,
        details,
      ),
    ),
  );
}

function addResult(event) {
  const item = el("li", { class: `result ${event.status}` });
  item.append(el("span", { text: event.summary || event.message || event.status }));
  if (event.report) item.append(el("a", { href: event.report, target: "_blank", rel: "noopener", text: t("Open report") }));
  if (event.note) item.append(el("span", { class: "note", text: t("Note: {note}", { note: event.note }) }));
  if (event.spec_text) {
    const open = el("button", { class: "btn small", text: t("Open in editor") });
    open.addEventListener("click", async () => {
      await loadSpecList(event.spec_path);
      await openSpec(event.spec_path);
      selectTab($("#tab-run"));
    });
    item.append(open, el("pre", { class: "spec", text: event.spec_text }));
  }
  feed().append(item);
}

function handle(event) {
  if (event.id <= state.lastEventId) return; // replayed after a reconnect
  state.lastEventId = event.id;
  switch (event.type) {
    case "job_started":
      feed().replaceChildren(
        el("li", { class: "job-title" }, el("span", { class: "tag", text: t(event.job.kind) }), el("span", { text: event.job.title })),
      );
      state.busy = true;
      state.jobTitle = event.job.title;
      state.currentStep = 1;
      break;
    case "spec":
      event.steps.forEach((label, i) => addStep(i + 1, label));
      markRunning(1);
      break;
    case "step":
      updateStep(event.step);
      break;
    case "turn":
      addTurn(event.turn);
      break;
    case "log":
      feed().append(el("li", { class: "log", text: event.message }));
      break;
    case "recording":
      state.recording = event.active;
      if (event.active) {
        feed().replaceChildren(el("li", { class: "log", text: t("Recording to {path}. Use the remote or your keyboard.", { path: event.path }) }));
      }
      break;
    case "issue":
      notifyIssue(event.issue);
      break;
    case "watch":
      loadWatch().catch(() => {});
      break;
    case "job_finished":
      state.busy = false;
      addResult(event);
      if (event.spec_path) loadSpecList().catch(() => {});
      break;
  }
  render();
  const list = feed();
  list.scrollTop = list.scrollHeight;
}

function connectEvents() {
  const source = new EventSource("/api/events");
  source.onopen = () => $("#conn").classList.add("live");
  source.onerror = () => $("#conn").classList.remove("live");
  source.onmessage = (message) => handle(JSON.parse(message.data));
}

// --- chat ------------------------------------------------------------------------------------

const chatLog = () => $("#chat-log");

/** Line diff (longest common subsequence) between two texts, for previewing spec changes. */
function lineDiff(before, after) {
  const a = before.replace(/\n$/, "").split("\n");
  const b = after.replace(/\n$/, "").split("\n");
  const n = a.length;
  const m = b.length;
  const lcs = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const lines = [];
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) {
      lines.push(["same", a[i++]]);
      j++;
    } else if (j < m && (i === n || lcs[i][j + 1] >= lcs[i + 1][j])) {
      lines.push(["add", b[j++]]);
    } else {
      lines.push(["del", a[i++]]);
    }
  }
  return lines;
}

function diffBlock(before, after) {
  const pre = el("pre", { class: "diff" });
  for (const [kind, line] of lineDiff(before, after)) {
    const prefix = { add: "+ ", del: "- ", same: "  " }[kind];
    pre.append(el("span", { class: kind, text: `${prefix}${line}\n` }));
  }
  return pre;
}

function actionCard(action) {
  const card = el("div", { class: "action-card" });
  const buttons = el("div", { class: "buttons" });
  const confirm = (label, run) => {
    const button = el("button", { class: "btn primary small", type: "button", text: label });
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await run();
        buttons.replaceWith(el("div", { class: "done", text: t("Done.") }));
      } catch (error) {
        button.disabled = false;
        toast(error.message);
      }
    });
    buttons.append(button);
  };

  if (action.type === "launch") {
    card.append(el("div", { class: "what", text: t("Open the app {app}", { app: action.app }) }));
    confirm(t("Open app"), () => post("/api/launch", { app: action.app }));
  } else if (action.type === "goal") {
    card.append(el("div", { class: "what", text: t("Run the agent: {goal}", { goal: action.goal }) }));
    confirm(t("Run goal"), () => post("/api/goal", { text: action.goal, max_steps: action.max_steps }));
  } else if (action.type === "press") {
    card.append(el("div", { class: "what", text: t("Press {keys}", { keys: action.keys.join(", ") }) }));
    confirm(t("Press"), () => post("/api/press", { keys: action.keys }));
  } else if (action.type === "spec") {
    const current = $("#spec-text").value;
    card.append(el("div", { class: "what", text: action.summary }));
    const before = action.before ?? current;
    card.append(before.trim() ? diffBlock(before, action.yaml) : el("pre", { class: "diff", text: action.yaml }));
    confirm(t("Apply to editor"), async () => {
      $("#spec-text").value = action.yaml;
      if (!current.trim()) state.specPath = null; // a new spec: Save asks for a name
      selectTab($("#tab-run"));
      render();
    });
  }
  card.append(buttons);
  return card;
}

function addMessage(role, text, action = null) {
  chatLog().querySelector(".chat-hint")?.remove();
  const item = el("li", { class: `msg ${role}`, text });
  if (action) item.append(actionCard(action));
  chatLog().append(item);
  chatLog().scrollTop = chatLog().scrollHeight;
  return item;
}

async function sendChat(message) {
  const text = message.trim();
  if (!text) return;
  addMessage("user", text);
  const typing = addMessage("assistant typing", "");
  $("#chat-send").disabled = true;
  try {
    const reply = await post("/api/chat", { message: text, spec_text: $("#spec-text").value || null });
    typing.remove();
    addMessage("assistant", reply.reply, reply.action);
  } catch (error) {
    typing.remove();
    addMessage("error", error.message);
    if (error.message.includes("Model settings")) openModelSettings();
  } finally {
    $("#chat-send").disabled = false;
  }
}

function setUpChat() {
  const input = $("#chat-input");
  $("#chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const message = input.value;
    input.value = "";
    sendChat(message);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });
  for (const chip of document.querySelectorAll(".chat-hint .chip")) {
    chip.addEventListener("click", () => sendChat(chip.textContent));
  }
  $("#chat-clear").addEventListener("click", async () => {
    await api("/api/chat", { method: "DELETE" }).catch((e) => toast(e.message));
    chatLog().replaceChildren();
  });
}

async function loadChat() {
  const { messages } = await api("/api/chat");
  for (const message of messages) addMessage(message.role, message.text, message.action);
}

// --- logs ------------------------------------------------------------------------------------

const MAX_LOG_LINES = 5000; // older lines leave the page (the server keeps more; see Download)
const LOG_ALERT = /panic|fatal|crash|exception|segfault|oops|\berror\b|\bfail(ed|ure)?\b/i;
const LOG_WARN = /\bwarn(ing)?\b/i;

const logs = {
  sessions: [],
  current: null, // id of the session shown
  stream: null, // its EventSource
  paused: false, // stop following new lines
  match: null, // filter predicate, or null for every line
  history: [],
  historyIndex: 0,
  portsLoaded: false,
};

const logView = () => $("#log-view");

function logStatusText(session) {
  if (!session) return "";
  const labels = { connected: "connected", connecting: "connecting…", reconnecting: "reconnecting…", closed: "closed" };
  const status = labels[session.status] ? t(labels[session.status]) : session.status;
  return `${session.label} · ${status}${session.error && session.status !== "connected" ? ` · ${session.error}` : ""}`;
}

function renderLogSessions() {
  const list = $("#log-session-list");
  list.replaceChildren();
  for (const session of logs.sessions) {
    const chip = el(
      "button",
      { class: "log-chip", type: "button", "aria-pressed": String(session.id === logs.current), title: logStatusText(session) },
      el("span", { class: `dot ${session.status}` }),
      el("span", { text: session.name }),
    );
    chip.addEventListener("click", () => showLog(session.id));
    list.append(chip);
  }
  const session = logs.sessions.find((s) => s.id === logs.current);
  $("#log-status").textContent = logStatusText(session);
  for (const id of ["#log-clear", "#log-close", "#log-pause", "#log-input"]) $(id).disabled = !session;
  $("#log-download").hidden = !session;
  if (session) $("#log-download").href = `/api/logs/${session.id}/download`;
  $("#tab-logs").textContent = logs.sessions.length ? t("Logs ({count})", { count: logs.sessions.length }) : t("Logs");
}

async function loadLogSessions(select = logs.current) {
  const data = await api("/api/logs");
  logs.sessions = data.sessions;
  $('#log-type option[value="sim"]').hidden = !data.simulator;
  const ids = logs.sessions.map((s) => s.id);
  const next = ids.includes(select) ? select : (ids[0] ?? null);
  if (next !== logs.current || !logs.stream) showLog(next);
  else renderLogSessions();
}

function showLog(id) {
  logs.stream?.close();
  logs.stream = null;
  logs.current = id;
  logView().replaceChildren();
  if (id == null) {
    logView().append(el("div", { class: "log-empty muted", text: t("Connect a serial port, Telnet, or SSH console to see its log here.") }));
  } else {
    const source = new EventSource(`/api/logs/${id}/stream`);
    source.onmessage = (message) => {
      const data = JSON.parse(message.data);
      const session = logs.sessions.find((s) => s.id === id);
      if (session) Object.assign(session, { status: data.status, error: data.error });
      appendLogLines(data.lines);
      renderLogSessions();
    };
    logs.stream = source;
  }
  renderLogSessions();
}

function formatTime(seconds) {
  const date = new Date(seconds * 1000);
  const pad = (n, width = 2) => String(n).padStart(width, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function appendLogLines(lines) {
  if (!lines.length) return;
  const view = logView();
  view.querySelector(".log-empty")?.remove();
  const fragment = document.createDocumentFragment();
  for (const line of lines) {
    let kind = line.kind;
    if (kind === "rx" && LOG_ALERT.test(line.text)) kind = "rx alert";
    else if (kind === "rx" && LOG_WARN.test(line.text)) kind = "rx warn";
    const prefix = { tx: "> ", info: "-- " }[line.kind] ?? "";
    const row = el("div", { class: `log-line ${kind}` }, el("span", { class: "t", text: formatTime(line.time) }), el("span", { text: prefix + line.text }));
    row.dataset.text = line.text;
    row.hidden = logs.match ? !logs.match(line.text) : false;
    fragment.append(row);
  }
  view.append(fragment);
  const extra = view.childElementCount - MAX_LOG_LINES;
  for (let i = 0; i < extra; i++) view.firstElementChild.remove();
  if (!logs.paused) view.scrollTop = view.scrollHeight;
}

function setLogFilter(text) {
  logs.match = null;
  $("#log-filter").classList.remove("invalid");
  const regex = text.match(/^\/(.+)\/([a-z]*)$/);
  if (regex) {
    try {
      const pattern = new RegExp(regex[1], regex[2] || "i");
      logs.match = (line) => pattern.test(line);
    } catch {
      $("#log-filter").classList.add("invalid");
    }
  } else if (text) {
    const needle = text.toLowerCase();
    logs.match = (line) => line.toLowerCase().includes(needle);
  }
  for (const row of logView().querySelectorAll(".log-line")) {
    row.hidden = logs.match ? !logs.match(row.dataset.text) : false;
  }
}

function logSourceFromForm() {
  const type = $("#log-type").value;
  const value = (id) => $(id).value.trim();
  if (type === "sim") return "sim";
  if (type === "serial") {
    if (!value("#log-port")) throw new Error(t("Choose a serial port."));
    return `serial:${value("#log-port")}?baud=${$("#log-baud").value}`;
  }
  const host = value("#log-host");
  if (!host) throw new Error(t("Enter the host."));
  const port = value("#log-tcp-port") ? `:${value("#log-tcp-port")}` : "";
  if (type === "telnet") return `telnet://${host}${port}`;
  const user = value("#log-user") ? `${encodeURIComponent(value("#log-user"))}@` : "";
  const query = new URLSearchParams();
  if (value("#log-command")) query.set("cmd", value("#log-command"));
  if ($("#log-hostkey").checked) query.set("hostkey", "accept");
  const suffix = query.toString() ? `?${query}` : "";
  return `ssh://${user}${host}${port}${suffix}`;
}

function showLogFields() {
  const type = $("#log-type").value;
  for (const field of document.querySelectorAll("#log-connect [data-for]")) {
    field.hidden = !field.dataset.for.split(" ").includes(type);
  }
  $("#log-tcp-port").placeholder = type === "ssh" ? "22" : "23";
}

async function loadSerialPorts() {
  if (logs.portsLoaded) return;
  logs.portsLoaded = true;
  const ports = await api("/api/logs/ports").catch(() => []);
  $("#log-ports").replaceChildren(...ports.map((port) => el("option", { value: port.device, text: port.description })));
  if (ports.length && !$("#log-port").value) $("#log-port").value = ports[0].device;
}

function toggleLogConnect(open) {
  $("#log-connect").hidden = !open;
  $("#log-connect-toggle").setAttribute("aria-expanded", String(open));
  if (open) {
    showLogFields();
    loadSerialPorts();
    $("#log-type").focus();
  }
}

function setUpLogs() {
  $("#log-connect-toggle").addEventListener("click", () => toggleLogConnect($("#log-connect").hidden));
  $("#log-connect-cancel").addEventListener("click", () => toggleLogConnect(false));
  $("#log-type").addEventListener("change", showLogFields);
  $("#log-connect").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const session = await post("/api/logs", {
        source: logSourceFromForm(),
        name: $("#log-name").value.trim() || null,
        password: $("#log-password").value || null,
      });
      $("#log-password").value = "";
      $("#log-name").value = "";
      toggleLogConnect(false);
      if (session.error) toast(t("{name}: {error} (retrying)", { name: session.name, error: session.error }));
      await loadLogSessions(session.id);
    } catch (error) {
      toast(error.message);
    }
  });
  $("#log-filter").addEventListener("input", (event) => setLogFilter(event.target.value.trim()));
  $("#log-times").addEventListener("change", (event) => logView().classList.toggle("no-times", !event.target.checked));
  $("#log-pause").addEventListener("click", () => {
    logs.paused = !logs.paused;
    $("#log-pause").textContent = logs.paused ? t("Resume") : t("Pause");
    $("#log-pause").setAttribute("aria-pressed", String(logs.paused));
    if (!logs.paused) logView().scrollTop = logView().scrollHeight;
  });
  $("#log-clear").addEventListener("click", async () => {
    if (logs.current == null) return;
    await post(`/api/logs/${logs.current}/clear`).catch((e) => toast(e.message));
    logView().replaceChildren();
  });
  $("#log-close").addEventListener("click", async () => {
    if (logs.current == null) return;
    await api(`/api/logs/${logs.current}`, { method: "DELETE" }).catch((e) => toast(e.message));
    await loadLogSessions(null);
  });
  $("#log-send").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (logs.current == null) return;
    const input = $("#log-input");
    const text = input.value;
    if (text && logs.history.at(-1) !== text) logs.history.push(text);
    logs.historyIndex = logs.history.length;
    input.value = "";
    await post(`/api/logs/${logs.current}/send`, { text }).catch((e) => toast(e.message));
  });
  $("#log-input").addEventListener("keydown", (event) => {
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!step || !logs.history.length) return;
    event.preventDefault();
    logs.historyIndex = Math.min(logs.history.length, Math.max(0, logs.historyIndex + step));
    event.target.value = logs.history[logs.historyIndex] ?? "";
  });
}

// --- issues ------------------------------------------------------------------------------------

const watch = { running: false, patterns: [], issues: [], scores: {}, poll: null, available: true };

function formatDate(seconds) {
  return new Date(seconds * 1000).toLocaleString(language());
}

function renderWatch() {
  const pill = $("#watch-state");
  pill.className = `pill${watch.running ? " watching" : ""}`;
  pill.textContent = watch.running ? t("Watching") : t("Not watching");
  const toggle = $("#watch-toggle");
  toggle.textContent = watch.running ? t("Stop watching") : t("Start watching");
  toggle.className = `btn small ${watch.running ? "danger" : "primary"}`;
  const open = watch.issues.filter((issue) => issue.status === "open").length;
  $("#tab-issues").textContent = open ? t("Issues ({count})", { count: open }) : t("Issues");
}

function renderPatterns() {
  const list = $("#pattern-list");
  list.replaceChildren();
  for (const pattern of watch.patterns) {
    const score = watch.scores[pattern.id];
    const enabled = el("input", { type: "checkbox", title: t("Watch for this pattern") });
    enabled.checked = pattern.enabled;
    enabled.addEventListener("change", () => changePattern(pattern.id, { enabled: enabled.checked }));
    const threshold = el("input", { type: "number", min: "0.5", max: "1", step: "0.01", value: pattern.threshold.toFixed(2) });
    threshold.addEventListener("change", () => changePattern(pattern.id, { threshold: Number(threshold.value) }));
    const remove = el("button", { class: "btn small danger", type: "button", text: t("Delete") });
    remove.addEventListener("click", async () => {
      if (!window.confirm(t("Delete the pattern {name}?", { name: pattern.name }))) return;
      await api(`/api/patterns/${pattern.id}`, { method: "DELETE" }).catch((e) => toast(e.message));
      await loadPatterns();
    });
    const frames = el("div", { class: "frames" });
    for (const frame of pattern.frames) {
      const drop = el("button", { type: "button", title: t("Remove this frame"), "aria-label": t("Remove this frame"), text: "×" });
      drop.addEventListener("click", async () => {
        await api(`/api/patterns/${pattern.id}/frames/${frame}`, { method: "DELETE" }).catch((e) => toast(e.message));
        await loadPatterns();
      });
      frames.append(el("div", { class: "frame" }, el("img", { src: `/api/patterns/${pattern.id}/frames/${frame}`, alt: pattern.name, loading: "lazy" }), pattern.frames.length > 1 ? drop : null));
    }
    list.append(
      el(
        "li",
        { class: `pattern${pattern.enabled ? "" : " off"}` },
        el(
          "div",
          { class: "pattern-head" },
          enabled,
          el("span", { class: "name", text: pattern.name }),
          score == null ? null : el("span", { class: `score${score >= pattern.threshold ? " hit" : ""}`, title: t("Similarity to the current screen"), text: score.toFixed(2) }),
          el("label", { class: "threshold" }, t("Threshold"), threshold),
          remove,
        ),
        el("div", { class: "meta", text: t("{count} frames from {source}", { count: pattern.frames.length, source: pattern.source || "?" }) }),
        frames,
      ),
    );
  }
}

async function changePattern(id, change) {
  try {
    await api(`/api/patterns/${id}`, { method: "PATCH", body: JSON.stringify(change) });
  } catch (error) {
    toast(error.message);
  }
  await loadPatterns();
}

function issueDetail(issue) {
  const log = el("pre", { text: t("Loading…") });
  fetch(`/api/issues/${issue.id}/log.txt`)
    .then((response) => (response.ok ? response.text() : ""))
    .then((text) => (log.textContent = text || t("No debug log was open.")));
  return el(
    "div",
    { class: "issue-detail" },
    el(
      "div",
      { class: "compare" },
      el("figure", {}, el("img", { src: `/api/issues/${issue.id}/screen.jpg`, alt: t("Screen") }), el("figcaption", { text: t("Screen") })),
      el("figure", {}, el("img", { src: `/api/issues/${issue.id}/sample.jpg`, alt: t("Matched sample") }), el("figcaption", { text: t("Matched sample") })),
    ),
    log,
  );
}

function renderIssues() {
  const list = $("#issue-list");
  list.replaceChildren();
  if (!watch.issues.length) {
    list.append(el("li", { class: "muted", text: t("No issues yet.") }));
    return;
  }
  for (const issue of watch.issues) {
    const item = el("li", { class: `issue ${issue.status}`, id: `issue-${issue.id}` });
    const thumb = el("img", { src: `/api/issues/${issue.id}/screen.jpg`, alt: t("Screen"), loading: "lazy" });
    const details = el("button", { class: "btn small", type: "button", text: t("Details") });
    const toggle = () => {
      const open = item.querySelector(".issue-detail");
      if (open) open.remove();
      else item.append(issueDetail(issue));
    };
    details.addEventListener("click", toggle);
    thumb.addEventListener("click", toggle);
    const status = el("button", { class: "btn small", type: "button", text: issue.status === "open" ? t("Close issue") : t("Reopen") });
    status.addEventListener("click", async () => {
      const next = issue.status === "open" ? "closed" : "open";
      await api(`/api/issues/${issue.id}`, { method: "PATCH", body: JSON.stringify({ status: next }) }).catch((e) => toast(e.message));
      await loadIssues();
    });
    const remove = el("button", { class: "btn small danger", type: "button", text: t("Delete") });
    remove.addEventListener("click", async () => {
      if (!window.confirm(t("Delete issue #{number}?", { number: issue.number }))) return;
      await api(`/api/issues/${issue.id}`, { method: "DELETE" }).catch((e) => toast(e.message));
      await loadIssues();
    });
    item.append(
      thumb,
      el(
        "div",
        {},
        el(
          "div",
          { class: "issue-head" },
          el("span", { class: "name", text: `#${issue.number} ${issue.pattern_name}` }),
          el("span", { class: `status-chip ${issue.status}`, text: t(issue.status) }),
        ),
        el("div", { class: "meta", text: t("{time} · similarity {score} · {lines} log lines", { time: formatDate(issue.created), score: issue.score.toFixed(2), lines: issue.log_lines }) }),
        el("div", { class: "buttons" }, details, status, remove),
      ),
    );
    list.append(item);
  }
}

async function loadPatterns() {
  watch.patterns = await api("/api/patterns");
  renderPatterns();
}

async function loadIssues() {
  watch.issues = await api("/api/issues");
  renderIssues();
  renderWatch();
}

async function loadWatch() {
  const status = await api("/api/watch");
  watch.running = status.running;
  watch.scores = status.scores;
  $("#watch-error").hidden = !status.error;
  $("#watch-error").textContent = status.error;
  renderWatch();
  renderPatterns();
  setPolling(watch.running);
}

function setPolling(on) {
  if (on && !watch.poll) watch.poll = setInterval(() => loadWatch().catch(() => {}), 1000);
  if (!on && watch.poll) {
    clearInterval(watch.poll);
    watch.poll = null;
  }
}

function notifyIssue(issue) {
  loadIssues().catch(() => {});
  if (Date.now() / 1000 - issue.created > 30) return; // replayed after a reload: already announced
  const title = t("Issue #{number}: {name}", { number: issue.number, name: issue.pattern_name });
  toast(title);
  feed().append(el("li", { class: "log issue-alert", text: title }));
  if ("Notification" in window && Notification.permission === "granted") {
    const note = new Notification(title, { body: t("A known problem appeared on the TV. Open TVPilot to see it."), tag: `issue-${issue.id}`, icon: `/api/issues/${issue.id}/screen.jpg` });
    note.onclick = () => {
      window.focus();
      selectTab($("#tab-issues"));
    };
  }
}

function setUpIssues() {
  $("#watch-toggle").addEventListener("click", async () => {
    if (!watch.running && "Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
    try {
      await post(watch.running ? "/api/watch/stop" : "/api/watch/start");
      await loadWatch();
    } catch (error) {
      toast(error.message);
    }
  });
  $("#pattern-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = $("#pattern-file").files[0];
    const name = $("#pattern-name").value.trim();
    if (!name) return toast(t("Name the problem first."));
    if (!file) return toast(t("Choose a video or an image."));
    const button = $("#pattern-upload");
    button.disabled = true;
    button.textContent = t("Analyzing…");
    try {
      const query = new URLSearchParams({ name, filename: file.name });
      const response = await fetch(`/api/patterns?${query}`, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } });
      if (!response.ok) throw new Error((await response.json()).detail ?? response.statusText);
      const pattern = await response.json();
      toast(t("Added {name}: {count} frames", { name: pattern.name, count: pattern.frames.length }));
      $("#pattern-form").reset();
      await loadPatterns();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
      button.textContent = t("Upload");
    }
  });
  $("#pattern-from-screen").addEventListener("click", async () => {
    const name = $("#pattern-name").value.trim();
    if (!name) return toast(t("Name the problem first."));
    try {
      await post("/api/patterns/from-screen", { name });
      $("#pattern-name").value = "";
      await loadPatterns();
    } catch (error) {
      toast(error.message);
    }
  });
}

async function loadIssuesTab() {
  try {
    await Promise.all([loadPatterns(), loadIssues(), loadWatch()]);
  } catch {
    watch.available = false;
    $("#tab-issues").hidden = true; // issue detection is off on this server
  }
}

// --- model settings ----------------------------------------------------------------------------

const MODEL_EXAMPLES = { gemini: "", openai: "gpt-4o", openrouter: "google/gemini-2.5-flash", ollama: "qwen2.5vl", custom: "" };
const SOURCES = {
  web: "set on this page",
  environment: "from environment variables or .env",
  saved: "saved on this computer",
};

const models = { info: null };

const provider = (id) => models.info?.providers.find((p) => p.id === id);

async function loadModelSettings() {
  models.info = await api("/api/settings/model");
  $("#model-dot").classList.toggle("ok", models.info.configured);
  $("#model-button").title = models.info.configured
    ? t("Model: {model}", { model: models.info.model })
    : t("No model set up yet.");
  return models.info;
}

function describeModel(info) {
  if (!info.configured) return t("No model set up yet.");
  let text = t("In use: {model} ({source})", { model: info.model, source: t(SOURCES[info.source]) });
  if (info.source === "environment") text += ` ${t("Environment variables (.env) take precedence when TVPilot starts.")}`;
  return text;
}

function updateKeyField() {
  const chosen = provider($("#model-provider").value);
  const key = $("#model-key");
  const keep = models.info.has_key && models.info.base_url === $("#model-base-url").value.trim();
  if (chosen && !chosen.needs_key) key.placeholder = t("Not needed");
  else if (keep) key.placeholder = t("Set ({hint}). Leave empty to keep it.", { hint: models.info.key_hint || "…" });
  else key.placeholder = t("Paste your API key");
  const example = MODEL_EXAMPLES[$("#model-provider").value];
  $("#model-name").placeholder = example ? t("e.g. {example}", { example }) : t("Model name");
}

const CUSTOM_MODEL = "__custom__";

function showModelMessage(text) {
  $("#model-select").replaceChildren(el("option", { value: "", text, disabled: "" }), el("option", { value: CUSTOM_MODEL, text: t("Other (type a name)…") }));
}

/** Fill the model menu, keeping ``wanted`` selected (added if the provider does not list it). */
function fillModelSelect(ids, wanted, inUse) {
  const options = ids.map((id) => el("option", { value: id, text: id === inUse ? t("{model} (in use)", { model: id }) : id }));
  if (wanted && !ids.includes(wanted)) options.unshift(el("option", { value: wanted, text: t("{model} (not in the list)", { model: wanted }) }));
  options.push(el("option", { value: CUSTOM_MODEL, text: t("Other (type a name)…") }));
  const select = $("#model-select");
  select.replaceChildren(...options);
  const suggested = provider($("#model-provider").value)?.model;
  select.value = wanted || (ids.includes(suggested) ? suggested : (ids[0] ?? CUSTOM_MODEL));
  pickModel(select.value);
}

function pickModel(value) {
  const custom = value === CUSTOM_MODEL;
  $("#model-name").hidden = !custom;
  if (custom) {
    $("#model-name").focus();
  } else {
    $("#model-name").value = value;
  }
}

let modelListRequest = 0;

/** Ask the provider which models it offers (with the key in the form, or the one in use). */
async function loadModelList() {
  const wanted = $("#model-name").value.trim();
  const body = { provider: $("#model-provider").value, base_url: $("#model-base-url").value.trim(), api_key: $("#model-key").value.trim() || null };
  if (!body.base_url) return;
  const request = ++modelListRequest;
  showModelMessage(t("Loading models…"));
  $("#model-select").value = "";
  try {
    const result = await post("/api/settings/model/list", body);
    if (request !== modelListRequest) return; // a newer request is on its way
    fillModelSelect(result.models, wanted, result.current);
  } catch (error) {
    if (request !== modelListRequest) return;
    const needsKey = error.message.includes("API key");
    showModelMessage(needsKey ? t("Enter the API key to see the models") : t("Cannot load the list"));
    $("#model-select").value = wanted ? CUSTOM_MODEL : "";
    if (wanted) pickModel(CUSTOM_MODEL);
    if (!needsKey) showModelResult("error", error.message);
  }
}

function chooseProvider(id) {
  const chosen = provider(id);
  if (!chosen) return;
  if (chosen.base_url) $("#model-base-url").value = chosen.base_url;
  $("#model-name").value = chosen.model;
  updateKeyField();
  loadModelList();
}

function fillModelForm(info) {
  const select = $("#model-provider");
  select.replaceChildren(...info.providers.map((p) => el("option", { value: p.id, text: t(p.label) })));
  select.value = info.provider ?? "gemini";
  const chosen = provider(select.value);
  $("#model-base-url").value = info.base_url ?? chosen?.base_url ?? "";
  $("#model-name").value = info.model ?? chosen?.model ?? "";
  $("#model-key").value = "";
  $("#model-remember").checked = info.saved;
  $("#model-path").textContent = info.saved_path;
  $("#model-current").textContent = describeModel(info);
  $("#model-forget").hidden = !(info.saved || info.source === "web");
  showModelResult("", "");
  updateKeyField();
  $("#model-name").hidden = true;
  loadModelList();
}

function showModelResult(kind, text) {
  const result = $("#model-result");
  result.className = `model-result ${kind}`;
  result.textContent = text;
}

function modelFormBody() {
  return {
    provider: $("#model-provider").value,
    base_url: $("#model-base-url").value.trim(),
    model: $("#model-name").value.trim(),
    api_key: $("#model-key").value.trim() || null,
    remember: $("#model-remember").checked,
  };
}

async function openModelSettings() {
  try {
    fillModelForm(await loadModelSettings());
    $("#model-dialog").showModal();
  } catch (error) {
    toast(error.message);
  }
}

function setUpModelSettings() {
  $("#model-button").addEventListener("click", openModelSettings);
  $("#model-close").addEventListener("click", () => $("#model-dialog").close());
  $("#model-provider").addEventListener("change", (event) => chooseProvider(event.target.value));
  $("#model-base-url").addEventListener("input", updateKeyField);
  $("#model-base-url").addEventListener("change", loadModelList);
  $("#model-key").addEventListener("change", loadModelList);
  $("#model-reload").addEventListener("click", loadModelList);
  $("#model-select").addEventListener("change", (event) => pickModel(event.target.value));
  $("#model-test").addEventListener("click", async () => {
    showModelResult("", t("Testing…"));
    $("#model-test").disabled = true;
    try {
      const result = await post("/api/settings/model/test", modelFormBody());
      if (!result.ok) showModelResult("error", t("Test failed: {message}", { message: result.message }));
      else if (result.sees_images) showModelResult("ok", t("It works: {model} saw the red square in the test image.", { model: result.model }));
      else showModelResult("warn", t('{model} answered "{reply}" but may not read images. Choose a vision model.', { model: result.model, reply: result.reply }));
    } catch (error) {
      showModelResult("error", error.message);
    } finally {
      $("#model-test").disabled = false;
    }
  });
  $("#model-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await api("/api/settings/model", { method: "PUT", body: JSON.stringify(modelFormBody()) });
      await loadModelSettings();
      $("#model-dialog").close();
      toast(t("Model settings saved."));
    } catch (error) {
      showModelResult("error", error.message);
    }
  });
  $("#model-forget").addEventListener("click", async () => {
    if (!window.confirm(t("Forget the key entered here and the saved settings?"))) return;
    try {
      fillModelForm(await api("/api/settings/model", { method: "DELETE" }));
      await loadModelSettings();
    } catch (error) {
      showModelResult("error", error.message);
    }
  });
}

// --- start -----------------------------------------------------------------------------------

let selectTab;

const LANGUAGE_NAMES = { en: "English", "zh-TW": "中文" };

function applyLanguage(lang) {
  setLanguage(lang);
  const other = language() === "en" ? "zh-TW" : "en";
  const button = $("#lang");
  button.textContent = LANGUAGE_NAMES[other];
  button.lang = other;
  button.title = LANGUAGE_NAMES[other];
  $("#log-pause").textContent = logs.paused ? t("Resume") : t("Pause");
  render();
  renderLogSessions();
  if (watch.available) {
    renderWatch();
    renderPatterns();
    renderIssues();
  }
  loadSpecList().catch(() => {});
}

async function main() {
  applyLanguage(initialLanguage());
  $("#lang").addEventListener("click", () => applyLanguage(language() === "en" ? "zh-TW" : "en"));
  selectTab = setUpTabs();
  setUpRemote();
  setUpSpecs();
  setUpRecording();
  setUpChat();
  setUpLogs();
  setUpModelSettings();
  setUpIssues();
  try {
    const status = await api("/api/status");
    $("#device").textContent = status.device;
    state.recording = status.recording;
    startScreen(status.has_screen);
    await loadSpecList();
    await loadChat();
    await loadLogSessions();
    await loadModelSettings();
    await loadIssuesTab();
  } catch (error) {
    toast(t("Cannot reach TVPilot: {message}", { message: error.message }));
  }
  render();
  connectEvents();
}

main();
