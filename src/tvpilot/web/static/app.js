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
  $("#save-spec").disabled = !state.specPath;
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
  $("#spec-select").addEventListener("change", (event) =>
    openSpec(event.target.value).catch((error) => toast(error.message)),
  );
  $("#save-spec").addEventListener("click", async () => {
    try {
      const saved = await api(`/api/specs/${encodeURI(state.specPath)}`, {
        method: "PUT",
        body: JSON.stringify({ text: $("#spec-text").value }),
      });
      toast(`Saved ${saved.path} (${saved.steps} steps)`);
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

// --- start -----------------------------------------------------------------------------------

let selectTab;

async function main() {
  selectTab = setUpTabs();
  setUpRemote();
  setUpSpecs();
  setUpRecording();
  try {
    const status = await api("/api/status");
    $("#device").textContent = status.device;
    state.recording = status.recording;
    startScreen(status.has_screen);
    await loadSpecList();
  } catch (error) {
    toast(`Cannot reach TVPilot: ${error.message}`);
  }
  render();
  connectEvents();
}

main();
