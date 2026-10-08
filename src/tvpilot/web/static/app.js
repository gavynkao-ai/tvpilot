// TVPilot web UI. No framework and no build step: plain DOM, fetch, and Server-Sent Events.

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
    pill.textContent = "Recording";
  } else if (state.busy) {
    pill.classList.add("running");
    pill.textContent = `Running · ${state.jobTitle ?? ""}`;
  } else {
    pill.textContent = "Ready";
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
  $("#save-spec").textContent = state.specPath ? "Save" : "Save as…";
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
  select.replaceChildren(el("option", { value: "", text: "Choose a spec…" }));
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
      const name = window.prompt("Save as (a .yaml file in the specs folder):", "new-spec.yaml");
      if (!name) return;
      state.specPath = name.endsWith(".yaml") || name.endsWith(".yml") ? name : `${name}.yaml`;
    }
    try {
      const saved = await api(`/api/specs/${encodeURI(state.specPath)}`, {
        method: "PUT",
        body: JSON.stringify({ text: $("#spec-text").value }),
      });
      toast(`Saved ${saved.path} (${saved.steps} steps)`);
      await loadSpecList(saved.path);
    } catch (error) {
      toast(error.message);
    }
  });
  $("#run-spec").addEventListener("click", async () => {
    const text = $("#spec-text").value.trim();
    if (!text) return toast("Choose a spec or write one first.");
    try {
      await post("/api/run", { text });
    } catch (error) {
      toast(error.message);
    }
  });
  $("#run-goal").addEventListener("click", async () => {
    const text = $("#goal-text").value.trim();
    if (!text) return toast("Describe the goal first.");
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
    badge.textContent = "RUN";
  }
}

const BADGES = { passed: "PASS", failed: "FAIL", skipped: "SKIP" };

function updateStep(step) {
  const item = stepItem(step.index) ?? addStep(step.index, step.label);
  item.className = `step ${step.status}`;
  const badge = item.querySelector(".badge");
  badge.className = `badge ${step.status}`;
  badge.textContent = BADGES[step.status] ?? step.status;
  if (step.status !== "skipped") item.querySelector(".dur").textContent = `${step.duration.toFixed(2)}s`;
  if (step.message) item.append(el("p", { class: "message", text: step.message }));
  state.currentStep = step.index + 1;
  markRunning(state.currentStep);
}

function addTurn(turn) {
  const item = stepItem(state.currentStep) ?? addStep(state.currentStep, "agent");
  const details = turn.reasoning
    ? el("details", {}, el("summary", { text: "Reasoning" }), el("p", { text: turn.reasoning }))
    : null;
  item.querySelector(".turns").append(
    el(
      "li",
      { class: "turn" },
      el("img", { src: turn.image, alt: `Screen at turn ${turn.index}` }),
      el(
        "div",
        {},
        el("div", { class: "action", text: `turn ${turn.index}: ${turn.action} · ${turn.duration}s` }),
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
  if (event.report) item.append(el("a", { href: event.report, target: "_blank", rel: "noopener", text: "Open report" }));
  if (event.note) item.append(el("span", { class: "note", text: `Note: ${event.note}` }));
  if (event.spec_text) {
    const open = el("button", { class: "btn small", text: "Open in editor" });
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
        el("li", { class: "job-title" }, el("span", { class: "tag", text: event.job.kind }), el("span", { text: event.job.title })),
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
        feed().replaceChildren(el("li", { class: "log", text: `Recording to ${event.path}. Use the remote or your keyboard.` }));
      }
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
        buttons.replaceWith(el("div", { class: "done", text: "Done." }));
      } catch (error) {
        button.disabled = false;
        toast(error.message);
      }
    });
    buttons.append(button);
  };

  if (action.type === "goal") {
    card.append(el("div", { class: "what", text: `Run the agent: ${action.goal}` }));
    confirm("Run goal", () => post("/api/goal", { text: action.goal, max_steps: action.max_steps }));
  } else if (action.type === "press") {
    card.append(el("div", { class: "what", text: `Press ${action.keys.join(", ")}` }));
    confirm("Press", () => post("/api/press", { keys: action.keys }));
  } else if (action.type === "spec") {
    const current = $("#spec-text").value;
    card.append(el("div", { class: "what", text: action.summary }));
    const before = action.before ?? current;
    card.append(before.trim() ? diffBlock(before, action.yaml) : el("pre", { class: "diff", text: action.yaml }));
    confirm("Apply to editor", async () => {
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

// --- start -----------------------------------------------------------------------------------

let selectTab;

async function main() {
  selectTab = setUpTabs();
  setUpRemote();
  setUpSpecs();
  setUpRecording();
  setUpChat();
  try {
    const status = await api("/api/status");
    $("#device").textContent = status.device;
    state.recording = status.recording;
    startScreen(status.has_screen);
    await loadSpecList();
    await loadChat();
  } catch (error) {
    toast(`Cannot reach TVPilot: ${error.message}`);
  }
  render();
  connectEvents();
}

main();
