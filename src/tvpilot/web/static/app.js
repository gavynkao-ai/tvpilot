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

/** Show the live view, or the message that there is none; called again when the screen changes. */
function startScreen(hasScreen) {
  const img = $("#screen");
  img.hidden = !hasScreen;
  $("#no-screen").hidden = hasScreen;
  if (!hasScreen) {
    img.onerror = null;
    img.removeAttribute("src");
    return;
  }
  const load = () => (img.src = `/api/stream.mjpg?t=${Date.now()}`);
  img.onerror = () => setTimeout(() => !img.hidden && load(), 2000);
  load();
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
    tab.addEventListener("click", () => {
      select(tab);
      // In terminal mode, opening the Logs tab is ready for typing at once.
      if (tab.id === "tab-logs" && logs.terminal) logView().focus();
    });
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
  if (step.check) {
    const text = t(step.check.confirmed ? "Checked: {text}" : "Not confirmed: {text}", { text: t(step.check.text) });
    item.append(el("p", { class: step.check.confirmed ? "check" : "check unconfirmed", text }));
  }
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
    case "request":
      loadRequests().catch(() => {});
      break;
    case "connection":
      showConnection(event.connection);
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

// What a chat action does: a description, extra elements for its card, the confirm button's
// label, and run(), which returns the started job when the action starts one, else nothing.
function actionPlan(action) {
  const extras = [];
  if (action.type === "use") {
    const args = Object.entries(action.args).map(([key, value]) => `${key}: ${Array.isArray(value) ? value.join(", ") : value}`);
    const long = args.some((arg) => arg.length > 120 || arg.includes("\n"));
    if (long) extras.push(el("pre", { class: "diff", text: args.join("\n") }));
    const title = t(action.title);
    return {
      what: args.length && !long ? `${title} (${args.join(", ")})` : title,
      extras,
      label: t("Do it"),
      run: async () => {
        const options = { method: action.method };
        if (action.body) options.body = JSON.stringify(action.body);
        const data = await api(action.path, options);
        if (action.method !== "GET") await Promise.allSettled([loadIssuesTab(), loadLogSessions(), loadRequests(), loadSpecList()]);
        return { data, job: data?.job };
      },
    };
  }
  if (action.type === "launch") {
    return { what: t("Open the app {app}", { app: action.app }), extras, label: t("Open app"), run: async () => (await post("/api/launch", { app: action.app })).job };
  }
  if (action.type === "goal") {
    return { what: t("Run the agent: {goal}", { goal: action.goal }), extras, label: t("Run goal"), run: async () => (await post("/api/goal", { text: action.goal, max_steps: action.max_steps })).job };
  }
  if (action.type === "goto") {
    const what = action.app ? t("Go to {item} in {app}, checking every key", { item: action.item, app: action.app }) : t("Go to {item}, checking every key", { item: action.item });
    return { what, extras, label: t("Go"), run: async () => (await post("/api/menus/goto", { item: action.item, app: action.app ?? null })).job };
  }
  if (action.type === "scan") {
    return { what: t("Learn the menus of {app}", { app: action.app }), extras, label: t("Scan menus"), run: async () => (await post("/api/menus/scan", { app: action.app })).job };
  }
  if (action.type === "press") {
    return { what: t("Press {keys}", { keys: action.keys.join(", ") }), extras, label: t("Press"), run: async () => { await post("/api/press", { keys: action.keys }); } };
  }
  if (action.type === "watch") {
    return {
      what: t("Watch the screen and report it when it has not changed for {minutes} min", { minutes: action.frozen_minutes }),
      extras,
      label: t("Start watching"),
      run: async () => {
        await api("/api/watch/settings", { method: "PUT", body: JSON.stringify({ frozen_minutes: action.frozen_minutes }) });
        await post("/api/watch/start");
        await loadWatch();
      },
    };
  }
  if (action.type === "trigger") {
    return {
      what: t("Report an issue when a log line matches /{pattern}/ ({name})", { pattern: action.pattern, name: action.name }),
      extras,
      label: t("Add log trigger"),
      run: async () => {
        await post("/api/log-triggers", { name: action.name, pattern: action.pattern });
        await post("/api/watch/start");
        await loadIssuesTab();
      },
    };
  }
  if (action.type === "pattern") {
    const source = action.attachment ? t("the attached file") : t("the screen showing now");
    const keys = action.keys?.length ? t(", press {keys}", { keys: action.keys.join(", ") }) : "";
    if (action.attachment) extras.push(el("div", { class: "thumbs" }, el("img", { src: `/api/chat/attachments/${action.attachment}/preview.jpg`, alt: "" })));
    return {
      what: t("Watch for {name} (from {source}): when it appears{keys}, save the screen and the log", { name: action.name, source, keys }),
      extras,
      label: t("Add and start watching"),
      run: async () => {
        if (action.attachment) {
          await post("/api/patterns/from-attachment", { attachment: action.attachment, name: action.name, keys: action.keys ?? [] });
        } else {
          await post("/api/patterns/from-screen", { name: action.name, keys: action.keys ?? [] });
          await post("/api/watch/start");
        }
        await loadIssuesTab();
      },
    };
  }
  if (action.type === "run") {
    const which = action.path ?? t("the spec in the editor");
    const until = action.stop_on_failure ? t(" (stop at the first failure)") : "";
    return {
      what: action.repeat > 1 ? t("Run {spec} {n} times{until}", { spec: which, n: action.repeat, until }) : t("Run {spec}", { spec: which }),
      extras,
      label: t("Run"),
      run: async () => {
        const body = { repeat: action.repeat, stop_on_failure: action.stop_on_failure };
        if (action.path) body.path = action.path;
        else body.text = $("#spec-text").value;
        const started = await post("/api/run", body);
        selectTab($("#tab-run"));
        return started.job;
      },
    };
  }
  if (action.type === "request") {
    if (action.detail) extras.push(el("p", { class: "muted small", text: action.detail }));
    return {
      what: t("TVPilot cannot do this yet: {summary}", { summary: action.summary }),
      extras,
      label: t("Save as a feature request"),
      run: async () => {
        await post("/api/requests", { summary: action.summary, detail: action.detail, asked: chatAsked });
        await loadRequests();
        selectTab($("#tab-requests"));
      },
    };
  }
  if (action.type === "spec") {
    const current = $("#spec-text").value;
    const before = action.before ?? current;
    extras.push(before.trim() ? diffBlock(before, action.yaml) : el("pre", { class: "diff", text: action.yaml }));
    return {
      what: action.summary,
      extras,
      label: t("Apply to editor"),
      run: async () => {
        $("#spec-text").value = action.yaml;
        if (!current.trim()) state.specPath = null; // a new spec: Save asks for a name
        selectTab($("#tab-run"));
        render();
      },
    };
  }
  if (action.type === "steps") {
    const plans = action.actions.map(actionPlan);
    const list = el("ol", { class: "steps" }, ...plans.map((plan) => el("li", { text: plan.what }, ...plan.extras)));
    return {
      what: t("Do these in order:"),
      extras: [list],
      label: t("Run all"),
      run: async () => {
        // A step that fails does not stop the rest: "play a live channel, then watch for a
        // frozen screen" should still watch when the agent could not find the channel. Only
        // the Stop button ends the sequence.
        const items = [...list.children];
        const results = [];
        for (const [index, plan] of plans.entries()) {
          items[index].className = "active";
          const result = await perform(action.actions[index], plan);
          if (result.status === "error") items[index].title = result.detail;
          items[index].className = result.status === "passed" ? "passed" : "failed";
          results.push(result);
          if (result.status === "stopped") {
            toast(t("Stopped at step {n}; the rest was not done.", { n: index + 1 }));
            break;
          }
        }
        return { results };
      },
    };
  }
  return null;
}

// Do one action and wait until it is over; how it went, for the model's next round.
async function perform(action, plan) {
  const started = Date.now() / 1000;
  const result = await performed(action, plan);
  if (Array.isArray(result)) return result; // steps: each has its own times
  return { ...result, started, ended: Date.now() / 1000 };
}

async function performed(action, plan) {
  try {
    const out = await plan.run();
    if (out?.results) return out.results;
    // launch, goal, run, ... return the background job they started, a feature its answer.
    const job = action.type === "use" ? out.job : out;
    if (job && typeof job.id === "number" && job.status) return { status: await jobOutcome(job.id), detail: "" };
    // The TV reacts a moment later, and an app shows a splash screen first: the next step, and
    // the next screenshot, should see the result.
    if (action.type === "launch") await pause(4000);
    if (action.type === "press" || action.feature === "type_text") await pause(1500);
    const data = action.type === "use" ? out.data : null;
    return { status: "passed", detail: data == null ? "" : resultText(data) };
  } catch (error) {
    return { status: "error", detail: error.message };
  }
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// An answer as text for the model, without the pictures in it and not longer than it can use.
function resultText(data) {
  const text = typeof data === "string" ? data : JSON.stringify(data, (key, value) => (typeof value === "string" && value.startsWith("data:") ? undefined : value));
  return text.length > 20000 ? `${text.slice(0, 10000)}\n[...]\n${text.slice(-10000)}` : text;
}

// Wait for a background job to end; its status: passed, failed, stopped, or error.
async function jobOutcome(id) {
  for (;;) {
    const status = await api("/api/status");
    if (!status.job || status.job.id !== id) return "error";
    if (status.job.status !== "running") return status.job.status;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

// A proposed action. Without a click it runs at once when it only reads, or when the user already
// confirmed this request. Afterwards the model sees the results and goes on.
function actionCard(action, request = { allowed: false }, confirm = "always") {
  const card = el("div", { class: "action-card" });
  const plan = actionPlan(action);
  if (!plan) return card;
  const buttons = el("div", { class: "buttons" });
  const status = el("div", { class: "done" });
  const go = async () => {
    status.textContent = t("Working…");
    buttons.replaceWith(status);
    const outcome = await perform(action, plan);
    const results = Array.isArray(outcome) ? outcome : [outcome];
    const bad = results.filter((result) => result.status !== "passed");
    status.textContent = bad.length ? bad.map((result) => result.detail || t(result.status)).join("; ") : t("Done.");
    if (bad.length) status.classList.add("failed");
    const stopped = results.some((result) => result.status === "stopped");
    if (!stopped && action.type !== "request") await continueChat(results, request);
  };
  const run = confirm === "never" || (confirm === "once" && request.allowed);
  if (!run) {
    const button = el("button", { class: "btn primary small", type: "button", text: plan.label });
    button.addEventListener("click", () => {
      request.allowed = true;
      go();
    });
    buttons.append(button);
  }
  card.append(el("div", { class: "what", text: plan.what }), ...plan.extras, buttons);
  if (run) setTimeout(go); // once the card is on the page
  return card;
}

function addMessage(role, text, action = null, attachments = [], request = undefined, confirm = undefined) {
  chatLog().querySelector(".chat-hint")?.remove();
  const item = el("li", { class: `msg ${role}`, text });
  if (attachments.length) {
    item.append(el("div", { class: "thumbs" }, ...attachments.map((id) => el("img", { src: `/api/chat/attachments/${id}/preview.jpg`, alt: t("Attachment") }))));
  }
  if (action) item.append(actionCard(action, request, confirm));
  chatLog().append(item);
  chatLog().scrollTop = chatLog().scrollHeight;
  return item;
}

let chatAsked = ""; // the user's last message: kept on a feature request saved from its answer

const chatFiles = []; // files waiting to go with the next message

function renderChatFiles() {
  const list = $("#chat-attachments");
  list.hidden = !chatFiles.length;
  list.replaceChildren(
    ...chatFiles.map((file, index) => {
      const remove = el("button", { class: "btn small", type: "button", text: "×", title: t("Remove"), "aria-label": t("Remove") });
      remove.addEventListener("click", () => {
        chatFiles.splice(index, 1);
        renderChatFiles();
      });
      const thumb = file.type.startsWith("image/") ? el("img", { src: URL.createObjectURL(file), alt: "" }) : el("span", { text: "🎞" });
      return el("li", {}, thumb, el("span", { text: file.name }), remove);
    }),
  );
}

function addChatFiles(files) {
  for (const file of files) {
    if (!file.type.startsWith("image/") && !file.type.startsWith("video/")) {
      toast(t("Attach an image or a video."));
      continue;
    }
    if (chatFiles.length >= 4) {
      toast(t("At most 4 attachments per message."));
      break;
    }
    chatFiles.push(file);
  }
  renderChatFiles();
}

async function uploadChatFiles() {
  const ids = [];
  for (const file of chatFiles) {
    const name = file.name && file.name.includes(".") ? file.name : `pasted.${(file.type.split("/")[1] || "png").replace("jpeg", "jpg")}`;
    const response = await fetch(`/api/chat/attachments?filename=${encodeURIComponent(name)}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || t("Cannot attach {name}", { name }));
    ids.push(data.id);
  }
  return ids;
}

async function sendChat(message) {
  const text = message.trim();
  if (!text) return;
  chatAsked = text;
  $("#chat-send").disabled = true;
  let attachments = [];
  try {
    attachments = await uploadChatFiles();
  } catch (error) {
    $("#chat-send").disabled = false;
    return toast(error.message);
  }
  chatFiles.length = 0;
  renderChatFiles();
  addMessage("user", text, null, attachments);
  await askChat("/api/chat", { message: text, attachments }, { allowed: false });
}

// Show the model what its actions did; it goes on, or says how the request ended.
async function continueChat(results, request) {
  if (request !== chatRequest) return; // the user has asked for something else, or stopped it
  selectTab($("#tab-chat"));
  await askChat("/api/chat/continue", { results }, request);
}

let chatRequest = null; // the message being worked on; .allowed once the user confirmed an action

async function askChat(path, body, request) {
  chatRequest = request;
  $("#chat-send").disabled = true;
  const typing = addMessage("assistant typing", "");
  const stop = el("button", { class: "btn small", type: "button", text: t("Stop") });
  stop.addEventListener("click", () => {
    chatRequest = null;
    typing.remove();
  });
  typing.append(stop);
  try {
    const reply = await post(path, { ...body, spec_text: $("#spec-text").value || null });
    typing.remove();
    if (request !== chatRequest) return;
    addMessage("assistant", reply.reply, reply.action, [], request, reply.confirm);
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
  $("#chat-attach").addEventListener("click", () => $("#chat-file").click());
  $("#chat-file").addEventListener("change", (event) => {
    addChatFiles([...event.target.files]);
    event.target.value = "";
  });
  input.addEventListener("paste", (event) => {
    const files = [...(event.clipboardData?.files ?? [])];
    if (files.length) {
      event.preventDefault();
      addChatFiles(files);
    }
  });
  const panel = $("#panel-chat");
  panel.addEventListener("dragover", (event) => {
    if (![...(event.dataTransfer?.types ?? [])].includes("Files")) return;
    event.preventDefault();
    panel.classList.add("dragging");
  });
  panel.addEventListener("dragleave", () => panel.classList.remove("dragging"));
  panel.addEventListener("drop", (event) => {
    event.preventDefault();
    panel.classList.remove("dragging");
    addChatFiles([...(event.dataTransfer?.files ?? [])]);
  });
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
    chatRequest = null;
    chatLog().replaceChildren();
  });
}

async function loadChat() {
  const { messages } = await api("/api/chat");
  for (const message of messages) addMessage(message.role, message.text, message.action, message.attachments ?? []);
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
  heard: new Set(), // sessions that have sent at least one line of their own
  // Keys typed on the log view go to the console. On unless turned off (remembered here).
  terminal: localStorage.getItem("tvpilot.terminal") !== "off",
  lastRow: null, // the newest row, which an "open" line continues
  lastOpen: false,
  typed: "", // keys not sent yet: typed while the previous request was on its way
  sending: false,
  pending: [], // stream messages not drawn yet (drawn once per animation frame)
  frame: 0,
  partialNode: null, // the element showing the partial line
  lastPartial: null, // and what it showed, as the server sent it
  socket: null, // WebSocket for keys typed in terminal mode (requests are the fallback)
  predicted: "", // typed characters shown before the console's echo arrives
  predictTimer: 0,
};

const logView = () => $("#log-view");

function logStatusText(session) {
  if (!session) return "";
  const labels = { connected: "connected", connecting: "connecting…", reconnecting: "reconnecting…", closed: "closed" };
  const status = labels[session.status] ? t(labels[session.status]) : session.status;
  let text = `${session.label} · ${status}${session.error && session.status !== "connected" ? ` · ${session.error}` : ""}`;
  if (session.status === "connected" && !logs.heard.has(session.id)) {
    text += ` · ${t("nothing received yet: the console may be quiet until something happens; press Enter below to wake it")}`;
  }
  return text;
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
  for (const id of ["#log-clear", "#log-close", "#log-pause", "#log-input", "#log-terminal", "#log-newline"]) $(id).disabled = !session;
  if (session?.newline) $("#log-newline").value = session.newline;
  $("#log-serial").hidden = !session?.serial;
  for (const id of ["#log-file", "#log-hex", "#log-find"]) $(id).disabled = !session;
  $("#log-file").setAttribute("aria-pressed", String(Boolean(session?.file)));
  $("#log-file").title = session?.file ? t("Saving to {path}", { path: session.file }) : t("Write every line to a file on this computer");
  if (!session) setHex(false);
  if (!session?.serial) toggleSerialPanel(false);
  renderSavedCommands(session);
  $("#log-download").hidden = !session;
  if (session) $("#log-download").href = `/api/logs/${session.id}/download`;
  $("#tab-logs").textContent = logs.sessions.length ? t("Logs ({count})", { count: logs.sessions.length }) : t("Logs");
}

async function loadLogSessions(select = logs.current) {
  const data = await api("/api/logs");
  logs.sessions = data.sessions;
  $('#log-type option[value="sim"]').hidden = !data.simulator;
  const ids = logs.sessions.map((s) => s.id);
  // Show the newest session: one connected by hand, rather than the simulator's own console.
  const next = ids.includes(select) ? select : (ids.at(-1) ?? null);
  if (next !== logs.current || !logs.stream) showLog(next);
  else renderLogSessions();
}

function showLog(id) {
  logs.stream?.close();
  logs.stream = null;
  logs.current = id;
  logs.lastRow = null;
  logs.lastOpen = false;
  logs.partialNode = null;
  logs.lastPartial = null;
  logs.pending = [];
  logs.typed = "";
  clearPrediction();
  openKeySocket(id);
  logView().replaceChildren();
  if (id == null) {
    logView().append(el("div", { class: "log-empty muted", text: t("Connect a serial port, Telnet, or SSH console to see its log here.") }));
  } else {
    const source = new EventSource(`/api/logs/${id}/stream`);
    source.onmessage = (message) => {
      logs.pending.push(JSON.parse(message.data));
      if (!logs.frame) logs.frame = requestAnimationFrame(() => drawPending(id));
    };
    logs.stream = source;
  }
  renderLogSessions();
}

// A tab in the background gives back its long-lived connections, and takes them again when
// it is shown. Browsers allow six connections per site, and each open tab holds the live view,
// the event feed, and a log stream: two TVPilot tabs used them all, and the live view of the
// one in front then waited forever.
document.addEventListener("visibilitychange", () => {
  const img = $("#screen");
  if (document.hidden) {
    img.onerror = null;
    img.removeAttribute("src");
    logs.stream?.close();
    logs.stream = null;
  } else {
    startScreen(!img.hidden);
    if (logs.current != null && !logs.stream) showLog(logs.current);
  }
});

function formatTime(seconds) {
  const date = new Date(seconds * 1000);
  const pad = (n, width = 2) => String(n).padStart(width, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

// The xterm 256-color palette: 16 named colors (CSS classes), a 6x6x6 cube, and 24 grays.
function xterm256(n) {
  if (n < 16) return null;
  if (n >= 232) {
    const gray = 8 + (n - 232) * 10;
    return `rgb(${gray},${gray},${gray})`;
  }
  const level = (v) => (v ? 55 + v * 40 : 0);
  const i = n - 16;
  return `rgb(${level(Math.floor(i / 36))},${level(Math.floor(i / 6) % 6)},${level(i % 6)})`;
}

/** Colored text from the server's spans: [text, "1 31 44"] pieces of SGR parameters. */
function styledText(text, spans) {
  if (!spans?.length) return document.createTextNode(text);
  const fragment = document.createDocumentFragment();
  for (const [piece, style] of spans) {
    if (!style) {
      fragment.append(piece);
      continue;
    }
    const span = el("span", { text: piece });
    for (const token of style.split(" ")) {
      const extended = token.match(/^(38|48);(?:5;(\d+)|2;(\d+);(\d+);(\d+))$/);
      if (extended) {
        const [, which, index, r, g, b] = extended;
        const named = index != null && Number(index) < 16 ? Number(index) : null;
        const color = index != null ? xterm256(Number(index)) : `rgb(${r},${g},${b})`;
        if (named != null) span.classList.add(`${which === "38" ? "fg" : "bg"}-${named < 8 ? (which === "38" ? 30 : 40) + named : (which === "38" ? 82 : 92) + named}`);
        else span.style[which === "38" ? "color" : "backgroundColor"] = color;
      } else if (token === "7") {
        span.style.filter = "invert(1)";
      } else if (/^[1-4]$/.test(token)) {
        span.classList.add(`sgr-${token}`);
      } else if (/^(3|9)\d$/.test(token)) {
        span.classList.add(`fg-${token}`);
      } else if (/^(4|10)\d$/.test(token)) {
        span.classList.add(`bg-${token}`);
      }
    }
    fragment.append(span);
  }
  return fragment;
}

/** Draw the stream messages that arrived since the last frame, with one layout and scroll. */
function drawPending(id) {
  logs.frame = 0;
  const batch = logs.pending;
  logs.pending = [];
  if (id !== logs.current || !batch.length) return;
  const session = logs.sessions.find((s) => s.id === id);
  let changed = false;
  const last = batch[batch.length - 1];
  if (session && (session.status !== last.status || session.error !== last.error)) {
    Object.assign(session, { status: last.status, error: last.error });
    changed = true;
  }
  if (!logs.heard.has(id) && batch.some((m) => m.lines.some((line) => line.kind === "rx") || m.partial?.text)) {
    logs.heard.add(id);
    changed = true;
  }
  const before = logs.lastPartial;
  appendLogLines(batch.flatMap((m) => m.lines));
  if (batch.some((m) => m.lines.length)) clearPrediction(); // a line ended: start over
  else confirmPrediction(before, last.partial);
  showPartial(last.partial);
  if (changed) renderLogSessions(); // rebuilding the bar on every echoed key made typing lag
  scrollToEnd();
}

function scrollToEnd() {
  if (!logs.paused) logView().scrollTop = logView().scrollHeight;
}

function appendLogLines(lines) {
  if (!lines.length) return;
  const view = logView();
  view.querySelector(".log-empty")?.remove();
  logs.partialNode?.remove();
  logs.partialNode = null;
  const fragment = document.createDocumentFragment();
  for (const line of lines) {
    if (logs.lastOpen && line.kind === "rx" && logs.lastRow) {
      // The console had not ended the previous line: this continues it on the same row.
      logs.lastRow.lastElementChild.append(styledText(line.text, line.spans));
      logs.lastRow.dataset.text += line.text;
      markRow(logs.lastRow);
      logs.lastOpen = Boolean(line.open);
      continue;
    }
    let kind = line.kind;
    if (kind === "rx" && LOG_ALERT.test(line.text)) kind = "rx alert";
    else if (kind === "rx" && LOG_WARN.test(line.text)) kind = "rx warn";
    const prefix = { tx: "> ", info: "-- " }[line.kind] ?? "";
    const body = el("span", {}, prefix, styledText(line.text, line.spans));
    const row = el("div", { class: `log-line ${kind}` }, el("span", { class: "t", text: formatTime(line.time) }), body);
    row.dataset.text = line.text;
    row.hidden = logs.match ? !logs.match(line.text) : false;
    markRow(row);
    fragment.append(row);
    logs.lastRow = row;
    logs.lastOpen = line.kind === "rx" && Boolean(line.open);
  }
  view.append(fragment);
  const extra = view.childElementCount - MAX_LOG_LINES;
  for (let i = 0; i < extra; i++) view.firstElementChild.remove();
}

/** The text the console has drawn on the line it has not ended (a prompt, typed keys). */
function showPartial(partial) {
  logs.lastPartial = partial;
  const view = logView();
  logs.partialNode?.remove();
  logs.partialNode = null;
  const text = partial?.text ?? "";
  if (!text && !logs.terminal && !logs.predicted) return;
  const predicted = logs.predicted ? el("span", { class: "predicted", text: logs.predicted }) : null;
  const piece = el("span", { class: "partial" }, styledText(text, partial?.spans), predicted, logs.terminal ? el("span", { class: "cursor" }) : null);
  if (logs.lastOpen && logs.lastRow && !logs.lastRow.hidden) {
    logs.lastRow.lastElementChild.append(piece);
    logs.partialNode = piece;
  } else {
    view.querySelector(".log-empty")?.remove();
    logs.partialNode = el("div", { class: "log-line rx partial" }, el("span", { class: "t", text: formatTime(Date.now() / 1000) }), piece);
    view.append(logs.partialNode);
  }
}

const NEWLINE_BYTES = { cr: "\r", lf: "\n", crlf: "\r\n" };
// Backspace sends BS (^H) by default, as in Tera Term: a TV console that wants DEL is rarer
// than one that echoes DEL as "^?". The choice is kept in this browser.
const BACKSPACE = { bs: "\x08", del: "\x7f" };
let backspace = localStorage.getItem("tvpilot.backspace") === "del" ? "del" : "bs";
const KEY_SEQUENCES = {
  Tab: "\t",
  Escape: "\x1b",
  ArrowUp: "\x1b[A",
  ArrowDown: "\x1b[B",
  ArrowRight: "\x1b[C",
  ArrowLeft: "\x1b[D",
  Home: "\x1b[H",
  End: "\x1b[F",
  Insert: "\x1b[2~",
  Delete: "\x1b[3~",
  PageUp: "\x1b[5~",
  PageDown: "\x1b[6~",
  F1: "\x1bOP",
  F2: "\x1bOQ",
  F3: "\x1bOR",
  F4: "\x1bOS",
};

/** What a key sends, as a VT100-style terminal does; null to leave it to the browser. */
function keySequence(event) {
  if (event.metaKey) return null;
  const selection = window.getSelection()?.toString();
  if (event.ctrlKey && (event.key === "c" || event.key === "C") && selection) return null; // copy
  if (event.ctrlKey && (event.key === "v" || event.key === "V" || event.shiftKey)) return null; // paste, Ctrl+Shift+C/V
  if (event.key === "Enter") return NEWLINE_BYTES[$("#log-newline").value] ?? "\r";
  if (event.key === "Backspace") return BACKSPACE[backspace];
  if (KEY_SEQUENCES[event.key]) return KEY_SEQUENCES[event.key];
  if (event.ctrlKey && !event.altKey && event.key.length === 1) {
    const code = event.key.toUpperCase().charCodeAt(0);
    if (code >= 64 && code <= 95) return String.fromCharCode(code - 64); // Ctrl+A..Z, [ \ ] ^ _
    if (event.key === " ") return "\x00";
    return null;
  }
  if (event.key.length === 1) return event.altKey ? `\x1b${event.key}` : event.key;
  return null;
}

function typeToConsole(data) {
  if (logs.current == null || !data) return;
  predict(data);
  if (logs.socket?.readyState === WebSocket.OPEN) {
    logs.socket.send(data);
    return;
  }
  logs.typed += data;
  if (!logs.sending) sendTyped(logs.current);
}

/** One WebSocket per shown session carries the keys: no request (and no wait) per key. */
function openKeySocket(id) {
  logs.socket?.close();
  logs.socket = null;
  if (id == null || !("WebSocket" in window)) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/api/logs/${id}/terminal`);
  socket.onmessage = (message) => {
    const data = JSON.parse(message.data);
    if (data.error) toast(data.error);
  };
  socket.onclose = () => {
    if (logs.socket !== socket) return;
    logs.socket = null; // keys go as requests until it reconnects
    setTimeout(() => logs.current === id && !logs.socket && openKeySocket(id), 2000);
  };
  logs.socket = socket;
}

// --- predictive echo: show typed characters at once, until the console's echo replaces them

const SECRET_PROMPT = /pass(word|wd|phrase)?|pin\b|secret/i;
const PREDICTION_TIMEOUT = 1000; // ms; a console that does not echo (a password) drops them

function clearPrediction() {
  logs.predicted = "";
  clearTimeout(logs.predictTimer);
}

function predict(data) {
  const printable = /^[^\x00-\x1f\x7f]+$/.test(data);
  const prompt = logs.lastPartial?.text ?? "";
  if (!logs.terminal || !printable || SECRET_PROMPT.test(prompt)) {
    if (logs.predicted) {
      clearPrediction();
      redrawPartial();
    }
    return;
  }
  logs.predicted += data;
  clearTimeout(logs.predictTimer);
  logs.predictTimer = setTimeout(() => {
    clearPrediction();
    redrawPartial();
  }, PREDICTION_TIMEOUT);
  redrawPartial();
}

/** Drop the predicted characters the console has now echoed (all of them on a mismatch). */
function confirmPrediction(before, after) {
  if (!logs.predicted) return;
  const old = before?.text ?? "";
  const now = after?.text ?? "";
  const grown = now.startsWith(old) ? now.slice(old.length) : null;
  if (grown != null && logs.predicted.startsWith(grown)) logs.predicted = logs.predicted.slice(grown.length);
  else clearPrediction();
  if (!logs.predicted) clearTimeout(logs.predictTimer);
}

function redrawPartial() {
  showPartial(logs.lastPartial);
  scrollToEnd();
}

/** Send what was typed; keys that arrive meanwhile wait and go in one request after it. */
async function sendTyped(id) {
  logs.sending = true;
  while (logs.typed) {
    const data = logs.typed.slice(0, 8192);
    logs.typed = logs.typed.slice(data.length);
    await post(`/api/logs/${id}/write`, { data }).catch((e) => toast(e.message));
  }
  logs.sending = false;
}

// --- finding, highlighting, saving, and hex

const HIGHLIGHT_KEY = "tvpilot.highlights";
const finder = { test: null, rows: [], index: -1 };
let highlights = [];
try {
  highlights = JSON.parse(localStorage.getItem(HIGHLIGHT_KEY) || "[]");
} catch {
  highlights = [];
}

/** A test for "text" (any case) or "/regex/flags"; null when empty or not a valid regex. */
function textTest(text) {
  if (!text) return null;
  const regex = text.match(/^\/(.+)\/([a-z]*)$/);
  if (regex) {
    try {
      const pattern = new RegExp(regex[1], regex[2] || "i");
      return (line) => pattern.test(line);
    } catch {
      return null;
    }
  }
  const needle = text.toLowerCase();
  return (line) => line.toLowerCase().includes(needle);
}

/** Color a row by the first highlight it matches, and mark it when it matches the search. */
function markRow(row) {
  const text = row.dataset.text ?? "";
  const rule = highlightTests.find((h) => h.test?.(text));
  row.classList.toggle("marked", Boolean(rule));
  if (rule) row.style.setProperty("--mark", rule.color);
  else row.style.removeProperty("--mark");
  row.classList.toggle("found", Boolean(finder.test?.(text)));
}

// Compiled once per change: rows are marked as fast as a busy UART prints them.
let highlightTests = [];
function compileHighlights() {
  highlightTests = highlights.map((h) => ({ test: textTest(h.text), color: h.color }));
}

function remarkAll() {
  for (const row of logView().querySelectorAll(".log-line")) markRow(row);
}

function runFind(step = 0) {
  const text = $("#log-find").value.trim();
  finder.test = textTest(text);
  $("#log-find").classList.toggle("invalid", Boolean(text) && !finder.test);
  remarkAll();
  finder.rows = [...logView().querySelectorAll(".log-line.found:not([hidden])")];
  logView().querySelector(".log-line.current")?.classList.remove("current");
  if (!finder.rows.length) {
    finder.index = -1;
    $("#log-find-count").textContent = text ? t("no match") : "";
    return;
  }
  if (step === 0) finder.index = finder.rows.length - 1; // a new search starts at the newest
  else finder.index = (Math.max(finder.index, 0) + step + finder.rows.length) % finder.rows.length;
  const row = finder.rows[finder.index];
  row.classList.add("current");
  row.scrollIntoView({ block: "center" });
  if (!logs.paused) $("#log-pause").click(); // stay on the match instead of following new lines
  $("#log-find-count").textContent = `${finder.index + 1}/${finder.rows.length}`;
}

function renderHighlights() {
  const list = $("#highlight-list");
  list.replaceChildren(
    ...highlights.map((rule, i) => {
      const remove = el("button", { class: "saved-edit", type: "button", title: t("Remove"), "aria-label": t("Remove"), text: "×" });
      remove.addEventListener("click", () => {
        highlights.splice(i, 1);
        saveHighlights();
      });
      const swatch = el("span", { class: "swatch" });
      swatch.style.background = rule.color;
      return el("li", {}, swatch, rule.text, remove);
    }),
  );
}

function saveHighlights() {
  localStorage.setItem(HIGHLIGHT_KEY, JSON.stringify(highlights));
  compileHighlights();
  renderHighlights();
  remarkAll();
}

const hexView = { poll: null };

function hexRows(bytes, offset) {
  const rows = [];
  for (let start = 0; start < bytes.length; start += 16) {
    const chunk = bytes.slice(start, start + 16);
    const hex = [...chunk].map((b) => b.toString(16).padStart(2, "0")).join(" ");
    const text = [...chunk].map((b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("");
    rows.push(`${(offset + start).toString(16).padStart(8, "0")}  ${hex.padEnd(47)}  |${text}|`);
  }
  return rows.join("\n");
}

async function refreshHex() {
  if (logs.current == null) return;
  try {
    const result = await api(`/api/logs/${logs.current}/raw?limit=4096`);
    const bytes = Uint8Array.from(atob(result.data), (c) => c.charCodeAt(0));
    const view = $("#hex-view");
    const atEnd = view.scrollTop + view.clientHeight >= view.scrollHeight - 4;
    view.textContent = bytes.length ? hexRows(bytes, result.offset) : t("Nothing received yet.");
    if (atEnd) view.scrollTop = view.scrollHeight;
  } catch (error) {
    $("#hex-view").textContent = error.message;
  }
}

function setHex(on) {
  $("#log-hex").setAttribute("aria-pressed", String(on));
  $("#hex-view").hidden = !on;
  clearInterval(hexView.poll);
  hexView.poll = null;
  if (on) {
    refreshHex();
    hexView.poll = setInterval(refreshHex, 1000);
  }
}

function setUpLogTools() {
  $("#log-find").addEventListener("input", () => runFind(0));
  $("#log-find").addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    runFind(event.shiftKey ? -1 : 1);
  });
  $("#log-find-next").addEventListener("click", () => runFind(1));
  $("#log-find-prev").addEventListener("click", () => runFind(-1));
  $("#log-highlight").addEventListener("click", () => {
    const open = $("#highlight-panel").hidden;
    $("#highlight-panel").hidden = !open;
    $("#log-highlight").setAttribute("aria-expanded", String(open));
    renderHighlights();
  });
  $("#highlight-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("#highlight-text").value.trim();
    if (!textTest(text)) return toast(t("Enter text, or a valid /regex/."));
    highlights.push({ text, color: $("#highlight-color").value });
    $("#highlight-text").value = "";
    saveHighlights();
  });
  $("#log-file").addEventListener("click", async () => {
    if (logs.current == null) return;
    const on = $("#log-file").getAttribute("aria-pressed") !== "true";
    try {
      const info = await post(`/api/logs/${logs.current}/file`, { on });
      if (info.file) toast(t("Saving to {path}", { path: info.file }));
      await loadLogSessions();
    } catch (error) {
      toast(error.message);
    }
  });
  $("#log-hex").addEventListener("click", () => setHex($("#log-hex").getAttribute("aria-pressed") !== "true"));
}

// --- serial port controls

const serialPanel = { poll: null, lines: null };

function showSerial(info) {
  const s = info.settings;
  $("#serial-baud").value = s.baud;
  $("#serial-bits").value = String(s.bits);
  $("#serial-parity").value = s.parity;
  $("#serial-stop").value = String(s.stop);
  $("#serial-flow").value = s.flow;
  showSerialLines(info.lines);
}

function showSerialLines(lines) {
  serialPanel.lines = lines;
  for (const name of ["dtr", "rts"]) {
    const button = $(`#serial-${name}`);
    button.disabled = !lines;
    button.setAttribute("aria-pressed", String(Boolean(lines?.[name])));
  }
  $("#serial-break").disabled = !lines;
  for (const lamp of document.querySelectorAll(".serial-lamps .lamp")) {
    const value = lines?.[lamp.dataset.line];
    lamp.classList.toggle("on", value === true);
    lamp.classList.toggle("unknown", value == null);
  }
}

async function refreshSerial(full = false) {
  if (logs.current == null) return;
  try {
    const info = await api(`/api/logs/${logs.current}/serial`);
    if (full) showSerial(info);
    else showSerialLines(info.lines);
  } catch {
    toggleSerialPanel(false);
  }
}

function toggleSerialPanel(open) {
  $("#serial-panel").hidden = !open;
  $("#log-serial").setAttribute("aria-expanded", String(open));
  clearInterval(serialPanel.poll);
  serialPanel.poll = null;
  if (open) {
    refreshSerial(true);
    serialPanel.poll = setInterval(() => refreshSerial(), 1000); // the board's lines change
  }
}

async function serialAction(path, body, message) {
  if (logs.current == null) return;
  try {
    const result = await post(`/api/logs/${logs.current}/${path}`, body);
    if (result.lines !== undefined) showSerialLines(result.lines);
    if (message) toast(message);
  } catch (error) {
    toast(error.message);
  }
}

function setUpSerialPanel() {
  $("#log-serial").addEventListener("click", () => toggleSerialPanel($("#serial-panel").hidden));
  $("#serial-apply").addEventListener("click", async () => {
    const body = {
      baud: Number($("#serial-baud").value),
      bits: Number($("#serial-bits").value),
      parity: $("#serial-parity").value,
      stop: Number($("#serial-stop").value),
      flow: $("#serial-flow").value,
    };
    try {
      const info = await api(`/api/logs/${logs.current}/serial`, { method: "PUT", body: JSON.stringify(body) });
      showSerial(info);
      toast(t("Now {label}", { label: info.label }));
      await loadLogSessions();
    } catch (error) {
      toast(error.message);
    }
  });
  $("#serial-break").addEventListener("click", () => serialAction("break", { duration: 0.25 }, t("Break sent.")));
  for (const name of ["dtr", "rts"]) {
    $(`#serial-${name}`).addEventListener("click", () => serialAction("lines", { [name]: !serialPanel.lines?.[name] }));
  }
}

function setTerminal(on, { focus = true } = {}) {
  logs.terminal = on;
  localStorage.setItem("tvpilot.terminal", on ? "on" : "off");
  $("#log-terminal").setAttribute("aria-pressed", String(on));
  logView().classList.toggle("terminal", on);
  $("#log-terminal-hint").hidden = !on;
  if (on && focus) logView().focus();
  showPartial(logs.lastPartial);
  scrollToEnd();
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
    const port = $("#log-port").value === OTHER_PORT ? value("#log-port-other") : $("#log-port").value;
    if (!port) throw new Error(t("Choose a serial port."));
    const query = new URLSearchParams({ baud: $("#log-baud").value });
    const extras = { bits: ["#log-bits", "8"], parity: ["#log-parity", "N"], stop: ["#log-stop", "1"], flow: ["#log-flow", "none"] };
    for (const [name, [id, plain]] of Object.entries(extras)) if ($(id).value !== plain) query.set(name, $(id).value);
    return `serial:${port}?${query}`;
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

const OTHER_PORT = "\0other"; // the "Other…" choice: type a port that was not found

function showPortOther() {
  $("#log-port-other").hidden = $("#log-port").value !== OTHER_PORT;
}

async function loadSerialPorts(again = false) {
  if (logs.portsLoaded && !again) return;
  logs.portsLoaded = true;
  const select = $("#log-port");
  const chosen = select.value;
  $("#log-port-scan").disabled = true;
  const ports = await api("/api/logs/ports").catch(() => []);
  $("#log-port-scan").disabled = false;
  const label = (port) => (port.description ? `${port.device} — ${port.description}` : port.device);
  select.replaceChildren(
    ...ports.map((port) => el("option", { value: port.device, text: label(port) })),
    el("option", { value: OTHER_PORT, text: ports.length ? t("Other (type a port)…") : t("No serial port found — type one…") }),
  );
  if ([...select.options].some((option) => option.value === chosen)) select.value = chosen;
  showPortOther();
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
  $("#log-port").addEventListener("change", showPortOther);
  $("#log-port-scan").addEventListener("click", () => loadSerialPorts(true));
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
  $("#log-terminal").addEventListener("click", () => setTerminal(!logs.terminal));
  $("#log-backspace").value = backspace;
  $("#log-backspace").addEventListener("change", (event) => {
    backspace = event.target.value;
    localStorage.setItem("tvpilot.backspace", backspace);
    logView().focus();
  });
  setTerminal(logs.terminal, { focus: false }); // terminal mode is the default
  $("#log-newline").addEventListener("change", async (event) => {
    if (logs.current == null) return;
    await api(`/api/logs/${logs.current}`, { method: "PATCH", body: JSON.stringify({ newline: event.target.value }) }).catch((e) => toast(e.message));
    await loadLogSessions();
  });
  logView().addEventListener("keydown", (event) => {
    if (!logs.terminal) return;
    const data = keySequence(event);
    if (data == null) return;
    event.preventDefault();
    typeToConsole(data);
  });
  logView().addEventListener("paste", (event) => {
    if (!logs.terminal) return;
    event.preventDefault();
    const text = event.clipboardData?.getData("text") ?? "";
    typeToConsole(text.replace(/\r?\n/g, NEWLINE_BYTES[$("#log-newline").value] ?? "\r"));
  });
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

// --- saved commands ----------------------------------------------------------------------------

const saved = { commands: [], editing: null, available: true };

/** One button per saved command; they send to the session shown, once it is connected. */
function renderSavedCommands(session) {
  const bar = document.querySelector(".saved-bar");
  bar.hidden = !saved.available;
  if (!saved.available) return;
  const connected = session?.status === "connected";
  const buttons = saved.commands.map((command) => {
    const run = el("button", { class: "chip", type: "button", title: command.text || t("(an empty line)"), text: command.name });
    run.disabled = !connected;
    run.addEventListener("click", () => runSavedCommand(command.name));
    const label = t("Edit {name}", { name: command.name });
    const edit = el("button", { class: "saved-edit", type: "button", title: label, "aria-label": label, text: "✎" });
    edit.addEventListener("click", () => editSavedCommand(command));
    return el("span", { class: "saved-command" }, run, edit);
  });
  if (!buttons.length) buttons.push(el("span", { class: "muted small", text: t("Commands you type often can be saved here as buttons.") }));
  $("#saved-list").replaceChildren(...buttons);
}

async function runSavedCommand(name) {
  if (logs.current == null) return;
  await post(`/api/logs/${logs.current}/run`, { name }).catch((e) => toast(e.message));
}

function editSavedCommand(command) {
  saved.editing = command?.name ?? null;
  $("#saved-name").value = command?.name ?? "";
  $("#saved-text").value = command ? command.text : $("#log-input").value;
  $("#saved-delete").hidden = !command;
  $("#saved-form").hidden = false;
  $("#saved-name").focus();
}

function showSavedCommands(result) {
  saved.commands = result.commands;
  $("#saved-path").textContent = result.path;
  renderLogSessions();
}

async function loadSavedCommands() {
  try {
    showSavedCommands(await api("/api/logs/commands"));
  } catch {
    saved.available = false; // saved commands are off
    renderLogSessions();
  }
}

function setUpSavedCommands() {
  $("#saved-add").addEventListener("click", () => editSavedCommand(null));
  $("#saved-cancel").addEventListener("click", () => ($("#saved-form").hidden = true));
  $("#saved-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = { name: $("#saved-name").value.trim(), text: $("#saved-text").value, replace: saved.editing };
    if (!body.name) return toast(t("Name the command first."));
    try {
      showSavedCommands(await api("/api/logs/commands", { method: "PUT", body: JSON.stringify(body) }));
      $("#saved-form").hidden = true;
    } catch (error) {
      toast(error.message);
    }
  });
  $("#saved-delete").addEventListener("click", async () => {
    const name = saved.editing;
    if (name == null || !window.confirm(t("Delete the saved command {name}?", { name }))) return;
    try {
      showSavedCommands(await api(`/api/logs/commands/${encodeURIComponent(name)}`, { method: "DELETE" }));
      $("#saved-form").hidden = true;
    } catch (error) {
      toast(error.message);
    }
  });
}

// --- issues ------------------------------------------------------------------------------------

const watch = { running: false, patterns: [], triggers: [], issues: [], scores: {}, poll: null, available: true };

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
        el("div", {
          class: "meta",
          text:
            t("{count} frames from {source}", { count: pattern.frames.length, source: pattern.source || "?" }) +
            (pattern.keys?.length ? t(" · presses {keys} when seen", { keys: pattern.keys.join(", ") }) : ""),
        }),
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

/** An issue's name in the page's language (a frozen screen's name is made by the server). */
function issueName(issue) {
  const frozen = issue.kind === "frozen" && /^Screen unchanged for (.+)$/.exec(issue.pattern_name);
  return frozen ? t("Screen unchanged for {time}", { time: frozen[1] }) : issue.pattern_name;
}

function issueDetail(issue) {
  const log = el("pre", { text: t("Loading…") });
  fetch(`/api/issues/${issue.id}/log.txt`)
    .then((response) => (response.ok ? response.text() : ""))
    .then((text) => (log.textContent = text || t("No debug log was open.")));
  const screen = (caption) => el("figure", {}, el("img", { src: `/api/issues/${issue.id}/screen.jpg`, alt: caption }), el("figcaption", { text: caption }));
  if (issue.kind === "log") {
    // Raised by a log line: the screen at that moment, and the line (there is no sample).
    return el("div", { class: "issue-detail" }, el("pre", { class: "trigger-line", text: issue.trigger }), screen(t("Screen when the line arrived")), log);
  }
  if (issue.kind === "frozen") return el("div", { class: "issue-detail" }, screen(t("The screen that stopped changing")), log);
  return el(
    "div",
    { class: "issue-detail" },
    el(
      "div",
      { class: "compare" },
      screen(t("Screen")),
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
          el("span", { class: "name", text: `#${issue.number} ${issueName(issue)}` }),
          el("span", { class: `status-chip ${issue.status}`, text: t(issue.status) }),
        ),
        el("div", {
          class: "meta",
          text:
            issue.kind === "log"
              ? t("{time} · log: {line} · {lines} log lines", { time: formatDate(issue.created), line: issue.trigger, lines: issue.log_lines })
              : issue.kind === "frozen"
              ? t("{time} · {lines} log lines", { time: formatDate(issue.created), lines: issue.log_lines })
              : t("{time} · similarity {score} · {lines} log lines", { time: formatDate(issue.created), score: issue.score.toFixed(2), lines: issue.log_lines }) +
                (issue.pressed?.length ? t(" · pressed {keys}", { keys: issue.pressed.join(", ") }) : ""),
        }),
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

function renderTriggers() {
  const list = $("#trigger-list");
  list.replaceChildren();
  if (!watch.triggers.length) {
    list.append(el("li", { class: "muted small", text: t("No log triggers yet.") }));
    return;
  }
  for (const trigger of watch.triggers) {
    const enabled = el("input", { type: "checkbox", title: t("Watch the log for this") });
    enabled.checked = trigger.enabled;
    enabled.addEventListener("change", () => changeTrigger(trigger.id, { enabled: enabled.checked }));
    const remove = el("button", { class: "btn small danger", type: "button", text: t("Delete") });
    remove.addEventListener("click", async () => {
      if (!window.confirm(t("Delete the log trigger {name}?", { name: trigger.name }))) return;
      await api(`/api/log-triggers/${trigger.id}`, { method: "DELETE" }).catch((e) => toast(e.message));
      await loadTriggers();
    });
    list.append(
      el("li", { class: `trigger${trigger.enabled ? "" : " off"}` }, enabled, el("span", { class: "name", text: trigger.name }), el("code", { text: `/${trigger.pattern}/i` }), remove),
    );
  }
}

async function changeTrigger(id, change) {
  try {
    await api(`/api/log-triggers/${id}`, { method: "PATCH", body: JSON.stringify(change) });
  } catch (error) {
    toast(error.message);
  }
  await loadTriggers();
}

async function loadTriggers() {
  watch.triggers = await api("/api/log-triggers");
  renderTriggers();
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
  const minutes = $("#frozen-minutes");
  if (document.activeElement !== minutes) minutes.value = status.frozen_minutes;
  $("#still-for").textContent =
    watch.running && status.frozen_minutes > 0 ? t("Screen unchanged for {time}", { time: formatDuration(status.still_seconds) }) : "";
  $("#watch-error").hidden = !status.error;
  $("#watch-error").textContent = status.error;
  renderWatch();
  renderPatterns();
  setPolling(watch.running);
}

function formatDuration(seconds) {
  return seconds < 60 ? t("{n} s", { n: seconds }) : t("{n} min", { n: Math.floor(seconds / 60) });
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
  const title = t("Issue #{number}: {name}", { number: issue.number, name: issueName(issue) });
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
  const saveFrozen = async () => {
    const minutes = Number($("#frozen-minutes").value);
    if (!Number.isFinite(minutes) || minutes < 0 || minutes > 1440) return toast(t("Enter 0 to 1440 minutes."));
    try {
      await api("/api/watch/settings", { method: "PUT", body: JSON.stringify({ frozen_minutes: minutes }) });
      await loadWatch();
    } catch (error) {
      toast(error.message);
    }
  };
  $("#frozen-minutes").addEventListener("change", saveFrozen);
  $("#frozen-form").addEventListener("submit", (event) => {
    event.preventDefault();
    saveFrozen();
  });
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
  $("#trigger-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("#trigger-name").value.trim();
    const pattern = $("#trigger-pattern").value.trim();
    if (!name) return toast(t("Name the problem first."));
    if (!pattern) return toast(t("Enter the regular expression."));
    try {
      await post("/api/log-triggers", { name, pattern });
      $("#trigger-form").reset();
      await loadTriggers();
    } catch (error) {
      toast(error.message);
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
    await Promise.all([loadPatterns(), loadTriggers(), loadIssues(), loadWatch()]);
  } catch {
    watch.available = false;
    $("#tab-issues").hidden = true; // issue detection is off on this server
  }
}

// --- model settings ----------------------------------------------------------------------------

const SOURCES = {
  web: "set on this page",
  environment: "from environment variables or .env",
  saved: "saved on this computer",
};
// The two model menus: text work (editing specs, chat without a screen) and anything that
// sends a screenshot.
const MODEL_KINDS = {
  text: { select: "#text-model-select", input: "#text-model-name", reload: "#text-model-reload", test: "#text-model-test", name: "Text model name" },
  vision: { select: "#vision-model-select", input: "#vision-model-name", reload: "#vision-model-reload", test: "#vision-model-test", name: "Vision model name" },
};

const models = { info: null, requests: { text: 0, vision: 0 } };

const CUSTOM_MODEL = "__custom__";

const provider = (id) => models.info?.providers.find((p) => p.id === id);

async function loadModelSettings() {
  models.info = await api("/api/settings/model");
  $("#model-dot").classList.toggle("ok", models.info.configured);
  $("#model-button").title = models.info.configured
    ? t("Text: {text} / Vision: {vision}", { text: models.info.text_model, vision: models.info.vision_model })
    : t("No model set up yet.");
  return models.info;
}

function describeModel(info) {
  if (!info.configured) return t("No model set up yet.");
  let text = t("In use: text {text}, vision {vision} ({source})", {
    text: info.text_model,
    vision: info.vision_model,
    source: t(SOURCES[info.source]),
  });
  if (info.source === "environment") text += ` ${t("Environment variables (.env) take precedence when TVPilot starts.")}`;
  return text;
}

function updateKeyField() {
  const chosen = provider($("#model-provider").value);
  const key = $("#model-key");
  const keep = models.info?.has_key && models.info.base_url === $("#model-base-url").value.trim();
  if (chosen && !chosen.needs_key) key.placeholder = t("Not needed");
  else if (keep) key.placeholder = t("Set ({hint}). Leave empty to keep it.", { hint: models.info.key_hint || "…" });
  else key.placeholder = t("Paste your API key");
  for (const [kind, fields] of Object.entries(MODEL_KINDS)) {
    const example = chosen?.[`${kind}_model`];
    $(fields.input).placeholder = example ? t("e.g. {example}", { example }) : t(fields.name);
  }
}

function showModelMessage(kind, text) {
  $(MODEL_KINDS[kind].select).replaceChildren(el("option", { value: "", text, disabled: "" }), el("option", { value: CUSTOM_MODEL, text: t("Other (type a name)…") }));
}

/** Fill one model menu, keeping ``wanted`` selected (added if the provider does not list it). */
function fillModelSelect(kind, ids, wanted, inUse) {
  const fields = MODEL_KINDS[kind];
  const options = ids.map((id) => el("option", { value: id, text: id === inUse ? t("{model} (in use)", { model: id }) : id }));
  if (wanted && !ids.includes(wanted)) options.unshift(el("option", { value: wanted, text: t("{model} (not in the list)", { model: wanted }) }));
  options.push(el("option", { value: CUSTOM_MODEL, text: t("Other (type a name)…") }));
  const select = $(fields.select);
  select.replaceChildren(...options);
  const suggested = provider($("#model-provider").value)?.[`${kind}_model`];
  select.value = wanted || (ids.includes(suggested) ? suggested : (ids[0] ?? CUSTOM_MODEL));
  pickModel(kind, select.value);
}

function pickModel(kind, value) {
  const fields = MODEL_KINDS[kind];
  const custom = value === CUSTOM_MODEL;
  $(fields.input).hidden = !custom;
  if (custom) {
    $(fields.input).focus();
  } else {
    $(fields.input).value = value;
  }
}

/** Ask the provider which models it offers for text or vision (with the key in the form, or the one in use). */
async function loadModelList(kind) {
  const fields = MODEL_KINDS[kind];
  const wanted = $(fields.input).value.trim();
  const body = { provider: $("#model-provider").value, base_url: $("#model-base-url").value.trim(), api_key: $("#model-key").value.trim() || null, kind };
  if (!body.base_url) return;
  const request = ++models.requests[kind];
  showModelMessage(kind, t("Loading models…"));
  $(fields.select).value = "";
  try {
    const result = await post("/api/settings/model/list", body);
    if (request !== models.requests[kind]) return; // a newer request is on its way
    fillModelSelect(kind, result.models, wanted, result.current);
  } catch (error) {
    if (request !== models.requests[kind]) return;
    const needsKey = error.message.includes("API key");
    showModelMessage(kind, needsKey ? t("Enter the API key to see the models") : t("Cannot load the list"));
    $(fields.select).value = wanted || CUSTOM_MODEL;
    pickModel(kind, $(fields.select).value);
    if (!needsKey) showModelResult("error", error.message);
  }
}

function loadModelLists() {
  return Promise.all([loadModelList("text"), loadModelList("vision")]);
}

function chooseProvider(id) {
  const chosen = provider(id);
  if (!chosen) return;
  if (chosen.base_url) $("#model-base-url").value = chosen.base_url;
  $("#text-model-name").value = chosen.text_model;
  $("#vision-model-name").value = chosen.vision_model;
  updateKeyField();
  loadModelLists();
}

function fillSplitModelForm(info) {
  const select = $("#model-provider");
  select.replaceChildren(...info.providers.map((p) => el("option", { value: p.id, text: t(p.label) })));
  select.value = info.provider ?? "gemini";
  const chosen = provider(select.value);
  $("#model-base-url").value = info.base_url ?? chosen?.base_url ?? "";
  $("#text-model-name").value = info.text_model ?? chosen?.text_model ?? "";
  $("#vision-model-name").value = info.vision_model ?? chosen?.vision_model ?? "";
  $("#model-key").value = "";
  $("#model-remember").checked = info.saved;
  $("#model-path").textContent = info.saved_path;
  $("#model-current").textContent = describeModel(info);
  $("#model-forget").hidden = !(info.saved || info.source === "web");
  showModelResult("", "");
  updateKeyField();
  for (const kind of Object.keys(MODEL_KINDS)) {
    $(MODEL_KINDS[kind].input).hidden = true;
    $(MODEL_KINDS[kind].test).disabled = false;
  }
  loadModelLists();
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
    text_model: $("#text-model-name").value.trim(),
    vision_model: $("#vision-model-name").value.trim(),
    api_key: $("#model-key").value.trim() || null,
    remember: $("#model-remember").checked,
  };
}

async function openModelSettings() {
  try {
    fillSplitModelForm(await loadModelSettings());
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
  $("#model-base-url").addEventListener("change", loadModelLists);
  $("#model-key").addEventListener("change", loadModelLists);
  for (const [kind, fields] of Object.entries(MODEL_KINDS)) {
    $(fields.select).addEventListener("change", (event) => pickModel(kind, event.target.value));
    $(fields.reload).addEventListener("click", () => loadModelList(kind));
    $(fields.test).addEventListener("click", async () => {
      showModelResult("", t("Testing…"));
      $(fields.test).disabled = true;
      try {
        const result = await post("/api/settings/model/test", { ...modelFormBody(), kind });
        if (!result.ok) showModelResult("error", t("Test failed: {message}", { message: result.message }));
        else if (kind === "text") showModelResult("ok", t("It works: {model} answered READY.", { model: result.model }));
        else if (result.sees_images) showModelResult("ok", t("It works: {model} saw the red square in the test image.", { model: result.model }));
        else showModelResult("warn", t('{model} answered "{reply}" but may not read images. Choose a vision model.', { model: result.model, reply: result.reply }));
      } catch (error) {
        showModelResult("error", error.message);
      } finally {
        $(fields.test).disabled = false;
      }
    });
  }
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
      fillSplitModelForm(await api("/api/settings/model", { method: "DELETE" }));
      await loadModelSettings();
    } catch (error) {
      showModelResult("error", error.message);
    }
  });
}

// --- connection: the TV and the screen ---------------------------------------------------------

const connection = { info: null, cameras: null };
const NO_SCREEN = "none";
const SIMULATOR = "simulator";

function screenLabel(label) {
  if (label === NO_SCREEN) return t("no screen");
  if (label === SIMULATOR) return t("the simulator");
  const camera = label.match(/^camera (\d+)$/);
  return camera ? t("camera {index}", { index: camera[1] }) : label;
}

function showConnection(info) {
  const changed = connection.info?.screen !== info.screen || connection.info?.has_screen !== info.has_screen;
  connection.info = info;
  $("#device").textContent = info.device;
  $("#screen-dot").classList.toggle("ok", info.has_screen);
  $("#connection-button").title = t("TV: {device} · Screen: {screen}", { device: info.device, screen: screenLabel(info.screen) });
  $("#screen-source").textContent = t("Screen: {screen}", { screen: screenLabel(info.screen) });
  if (changed) startScreen(info.has_screen);
  $("#camera-open").hidden = info.camera == null;
  if (info.camera == null && $("#camera-dialog").open) $("#camera-dialog").close();
  if ($("#connection-dialog").open) fillScreenSelect();
}

function showConnectionResult(kind, text) {
  const result = $("#connection-result");
  result.className = `model-result ${kind}`;
  result.textContent = text;
}

/** The screen menu: none, the simulator's picture (with the simulator), and the cameras found. */
function fillScreenSelect() {
  const info = connection.info;
  const cameras = connection.cameras ?? [];
  const options = [el("option", { value: NO_SCREEN, text: t("No screen") })];
  if (info.device === "sim" && info.simulator_available) options.push(el("option", { value: SIMULATOR, text: t("Simulator picture") }));
  for (const camera of cameras) {
    let text = t("Camera {index}", { index: camera.index });
    if (camera.width) text += ` · ${camera.width}×${camera.height}`;
    if (camera.blank) text += ` · ${t("black (no signal?)")}`;
    if (camera.in_use) text += ` · ${t("in use")}`;
    options.push(el("option", { value: `camera ${camera.index}`, text }));
  }
  if (!options.some((option) => option.value === info.screen)) {
    const suffix = info.camera != null ? ` · ${t("in use")}` : "";
    options.push(el("option", { value: info.screen, text: screenLabel(info.screen) + suffix }));
  }
  const select = $("#screen-select");
  select.replaceChildren(...options);
  select.value = info.screen;
  showPreview();
}

function showPreview() {
  const value = $("#screen-select").value;
  const camera = (connection.cameras ?? []).find((c) => `camera ${c.index}` === value);
  const preview = $("#screen-preview");
  preview.hidden = !camera?.preview;
  if (camera?.preview) preview.src = camera.preview;
}

async function scanCameras() {
  $("#screen-scan").disabled = true;
  showConnectionResult("", t("Looking for cameras… (a camera's light may blink)"));
  try {
    connection.cameras = await api("/api/connection/cameras");
    const count = connection.cameras.length;
    showConnectionResult(
      count ? "ok" : "",
      count ? t("Found {count} camera(s): choose one in the list, then press Use.", { count }) : t("No camera found. Is the capture card plugged in?"),
    );
  } catch (error) {
    showConnectionResult("error", error.message);
  } finally {
    $("#screen-scan").disabled = false;
  }
  fillScreenSelect();
  const select = $("#screen-select");
  const first = connection.cameras?.find((camera) => !camera.in_use);
  if (first && !select.value.startsWith("camera ")) {
    select.value = `camera ${first.index}`; // shows its preview; nothing changes until Use
    showPreview();
  }
}

async function findDevices() {
  $("#connection-find").disabled = true;
  showConnectionResult("", t("Searching the network…"));
  try {
    const found = await api("/api/connection/discover");
    const chips = found.map((d) =>
      el("button", { class: "chip", type: "button", "data-address": d.port === 8060 ? d.host : `${d.host}:${d.port}`, text: d.host }),
    );
    if (connection.info.simulator_available) chips.push(el("button", { class: "chip", type: "button", "data-address": "sim", text: t("Simulator") }));
    $("#connection-found").replaceChildren(...chips);
    showConnectionResult("", found.length ? "" : t("No Roku answered on this network. Type its address."));
  } catch (error) {
    showConnectionResult("error", error.message);
  } finally {
    $("#connection-find").disabled = false;
  }
}

/** PUT a change, then show the new connection and ``done()``'s message (or the error). */
async function changeConnection(button, path, body, waiting, done) {
  button.disabled = true;
  showConnectionResult("", waiting);
  try {
    showConnection(await api(path, { method: "PUT", body: JSON.stringify(body) }));
    showConnectionResult("ok", done());
  } catch (error) {
    showConnectionResult("error", error.message);
  } finally {
    button.disabled = false;
  }
}

async function openConnection() {
  try {
    showConnection(await api("/api/connection"));
  } catch (error) {
    toast(error.message);
    return;
  }
  $("#connection-address").value = connection.info.device;
  showConnectionResult("", "");
  fillScreenSelect();
  $("#connection-dialog").showModal();
  if (connection.cameras === null) scanCameras();
}

function setUpConnection() {
  $("#connection-button").addEventListener("click", openConnection);
  $("#no-screen-choose").addEventListener("click", openConnection);
  $("#screen-change").addEventListener("click", openConnection);
  $("#connection-close").addEventListener("click", () => $("#connection-dialog").close());
  $("#connection-find").addEventListener("click", findDevices);
  $("#screen-scan").addEventListener("click", scanCameras);
  $("#screen-select").addEventListener("change", showPreview);
  $("#connection-found").addEventListener("click", (event) => {
    const address = event.target.dataset?.address;
    if (address) $("#connection-address").value = address;
  });
  $("#connection-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const address = $("#connection-address").value.trim();
    if (!address) return;
    changeConnection($("#connection-connect"), "/api/connection/device", { address }, t("Connecting to {address}…", { address }), () =>
      t("Connected to {device}.", { device: connection.info.device }),
    );
  });
  $("#screen-use").addEventListener("click", () => {
    const value = $("#screen-select").value;
    const camera = value.match(/^camera (\d+)$/);
    const body = camera ? { kind: "camera", index: Number(camera[1]) } : { kind: value === SIMULATOR ? "simulator" : "none" };
    changeConnection($("#screen-use"), "/api/connection/screen", body, t("Opening…"), () =>
      t("Showing {screen}.", { screen: screenLabel(connection.info.screen) }),
    );
  });
}

// --- camera settings ---------------------------------------------------------------------------

const CAMERA_LABELS = {
  auto_exposure: "Exposure mode",
  exposure_time_absolute: "Exposure time",
  gain: "Gain",
  white_balance_automatic: "Auto white balance",
  white_balance_temperature: "White balance",
  focus_automatic_continuous: "Autofocus",
  focus_absolute: "Focus",
  brightness: "Brightness",
  contrast: "Contrast",
  saturation: "Saturation",
  sharpness: "Sharpness",
  gamma: "Gamma",
  backlight_compensation: "Backlight compensation",
  power_line_frequency: "Anti-flicker",
};

function showCameraResult(kind, text) {
  $("#camera-result").className = `model-result ${kind}`;
  $("#camera-result").textContent = text;
}

function cameraControl(control) {
  const id = `camera-${control.name}`;
  const label = el("label", { for: id, text: t(CAMERA_LABELS[control.name] ?? control.name) });
  let input;
  let output = null;
  if (control.kind === "menu") {
    const options = Object.entries(control.options).map(([value, text]) => el("option", { value, text: t(text) }));
    input = el("select", { id }, ...options);
    input.value = String(control.value);
  } else if (control.kind === "bool") {
    input = el("input", { id, type: "checkbox" });
    input.checked = control.value !== 0;
  } else {
    // min, max and step first: a range input clamps the value it is given to them.
    input = el("input", { id, type: "range", min: control.minimum, max: control.maximum, step: control.step || 1 });
    input.value = String(control.value);
    output = el("output", { for: id, text: String(control.value) });
    input.addEventListener("input", () => (output.textContent = input.value));
  }
  input.disabled = !control.active;
  input.addEventListener("change", () => {
    const value = control.kind === "bool" ? Number(input.checked) : Number(input.value);
    changeCamera(() => api("/api/camera/controls", { method: "PUT", body: JSON.stringify({ name: control.name, value }) }));
  });
  return el("div", { class: `camera-control${control.active ? "" : " automatic"}` }, label, input, output);
}

function showCameraControls(info) {
  const focused = document.activeElement?.id;
  $("#camera-controls").replaceChildren(...info.controls.map(cameraControl));
  if (focused?.startsWith("camera-")) document.getElementById(focused)?.focus();
  if (!info.controls.length) showCameraResult("warn", t("This camera has no settings to change."));
}

/** Changes go to the camera one after another, so the last one made is the last one set. */
let cameraQueue = Promise.resolve();
function changeCamera(change) {
  cameraQueue = cameraQueue.then(async () => {
    try {
      showCameraControls(await change());
      showCameraResult("", "");
    } catch (error) {
      showCameraResult("error", error.message);
    }
  });
  return cameraQueue;
}

function openCamera() {
  $("#connection-dialog").close();
  $("#camera-controls").replaceChildren();
  showCameraResult("", "");
  $("#camera-live").src = `/api/stream.mjpg?t=${Date.now()}`;
  $("#camera-dialog").showModal();
  changeCamera(() => api("/api/camera/controls"));
}

function setUpCamera() {
  $("#camera-open").addEventListener("click", openCamera);
  $("#camera-close").addEventListener("click", () => $("#camera-dialog").close());
  $("#camera-dialog").addEventListener("close", () => $("#camera-live").removeAttribute("src"));
  $("#camera-reset").addEventListener("click", () => changeCamera(() => post("/api/camera/controls/reset")));
}

// --- feature requests --------------------------------------------------------------------------

const growth = { available: true, requests: [], agents: [], busy: false, canChange: false, poll: null, implementing: null };

async function loadRequests() {
  const data = await api("/api/requests");
  growth.requests = data.requests;
  growth.agents = data.agents;
  growth.busy = data.busy;
  growth.canChange = data.can_change;
  renderRequests();
  const working = growth.requests.some((r) => r.status === "working");
  if (working && !growth.poll) growth.poll = setInterval(() => loadRequests().catch(() => {}), 3000);
  if (!working && growth.poll) {
    clearInterval(growth.poll);
    growth.poll = null;
  }
}

async function loadRequestsTab() {
  try {
    await loadRequests();
  } catch {
    growth.available = false;
    $("#tab-requests").hidden = true; // feature requests are off on this server
  }
}

/** A git diff, colored line by line. */
function gitDiffBlock(text) {
  const pre = el("pre", { class: "diff" });
  for (const line of text.split("\n")) {
    const kind = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : "same";
    pre.append(el("span", { class: kind, text: `${line}\n` }));
  }
  return pre;
}

function requestButton(text, run, className = "btn small") {
  const button = el("button", { class: className, type: "button", text });
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await run();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

const REQUEST_STATUS = { open: "open", working: "working…", ready: "ready to merge", failed: "failed", merged: "merged", closed: "closed" };

function renderRequests() {
  const list = $("#request-list");
  list.replaceChildren();
  const open = growth.requests.filter((r) => ["open", "working", "ready", "failed"].includes(r.status)).length;
  $("#tab-requests").textContent = open ? t("Requests ({count})", { count: open }) : t("Requests");
  if (!growth.requests.length) {
    list.append(el("li", { class: "muted", text: t("No requests yet. When the chat cannot do something, it offers to save it here.") }));
    return;
  }
  for (const request of [...growth.requests].reverse()) {
    const item = el("li", { class: "request" });
    item.append(
      el(
        "div",
        { class: "issue-head" },
        el("span", { class: "name", text: `#${request.number} ${request.summary}` }),
        el("span", { class: `status-chip ${request.status}`, text: t(REQUEST_STATUS[request.status]) }),
      ),
    );
    if (request.detail) item.append(el("p", { class: "detail muted", text: request.detail }));
    if (request.asked) item.append(el("p", { class: "asked muted", text: t("You asked: {text}", { text: request.asked }) }));
    if (request.files.length) item.append(el("p", { class: "detail muted", text: t("Changes: {files}", { files: request.files.join(", ") }) }));
    if (request.status === "merged") item.append(el("p", { class: "detail", text: t("Merged into TVPilot. Restart TVPilot to use it.") }));
    const buttons = el("div", { class: "buttons" });
    const remove = () =>
      requestButton(t("Delete"), async () => {
        if (!window.confirm(t("Delete request #{number}?", { number: request.number }))) return;
        await api(`/api/requests/${request.id}`, { method: "DELETE" });
        await loadRequests();
      }, "btn small danger");
    const setStatus = (status, label) =>
      requestButton(label, async () => {
        await api(`/api/requests/${request.id}`, { method: "PATCH", body: JSON.stringify({ status }) });
        await loadRequests();
      });
    if (["open", "failed"].includes(request.status) && growth.canChange) {
      buttons.append(requestButton(t("Implement with AI"), async () => openImplement(request), "btn small primary"));
    }
    if (request.status === "ready") {
      const diffHolder = el("div");
      buttons.append(
        requestButton(t("Show change"), async () => {
          if (diffHolder.firstChild) return diffHolder.replaceChildren();
          const response = await fetch(`/api/requests/${request.id}/diff`);
          diffHolder.replaceChildren(gitDiffBlock(await response.text()));
        }),
        requestButton(t("Merge"), async () => {
          if (!window.confirm(t("Merge this change into TVPilot? Restart TVPilot afterwards to use it."))) return;
          await post(`/api/requests/${request.id}/merge`);
          await loadRequests();
        }, "btn small primary"),
      );
      item.append(diffHolder);
    }
    if (["ready", "failed"].includes(request.status) && request.branch) {
      buttons.append(
        requestButton(t("Discard change"), async () => {
          await post(`/api/requests/${request.id}/discard`);
          await loadRequests();
        }, "btn small danger"),
      );
    }
    if (request.status === "open") buttons.append(setStatus("closed", t("Close")));
    if (request.status === "closed") buttons.append(setStatus("open", t("Reopen")));
    if (request.status !== "working") buttons.append(remove());
    item.append(buttons);
    if (request.log) {
      const details = el("details", {}, el("summary", { text: t("Coding agent log") }), el("pre", { text: request.log }));
      if (request.status === "working") details.open = true;
      item.append(details);
    }
    list.append(item);
  }
}

function openImplement(request) {
  growth.implementing = request;
  $("#implement-what").textContent = `#${request.number} ${request.summary}`;
  const select = $("#implement-agent");
  select.replaceChildren(...growth.agents.map((agent) => el("option", { value: agent.id, text: agent.label })));
  const none = !growth.agents.length;
  $("#implement-none").hidden = !none;
  $("#implement-start").disabled = none;
  const hint = () => {
    const agent = growth.agents.find((a) => a.id === select.value);
    $("#implement-key").placeholder = agent ? t("e.g. {example}", { example: agent.key_hint }) : "";
  };
  select.onchange = hint;
  hint();
  $("#implement-key").value = "";
  $("#implement-dialog").showModal();
  $("#implement-key").focus();
}

function setUpRequests() {
  $("#request-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const summary = $("#request-summary").value.trim();
    if (!summary) return;
    try {
      await post("/api/requests", { summary });
      $("#request-summary").value = "";
      await loadRequests();
    } catch (error) {
      toast(error.message);
    }
  });
  $("#implement-close").addEventListener("click", () => $("#implement-dialog").close());
  $("#implement-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const request = growth.implementing;
    const key = $("#implement-key").value.trim();
    if (!request) return;
    if (!key) return toast(t("Enter the API key first."));
    try {
      await post(`/api/requests/${request.id}/implement`, { agent: $("#implement-agent").value, api_key: key });
      $("#implement-key").value = "";
      $("#implement-dialog").close();
      await loadRequests();
    } catch (error) {
      toast(error.message);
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
  if (growth.available) renderRequests();
  if (watch.available) {
    renderWatch();
    renderPatterns();
    renderTriggers();
    renderIssues();
  }
  if (connection.info) showConnection(connection.info);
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
  setUpRequests();
  setUpConnection();
  setUpCamera();
  setUpSavedCommands();
  setUpSerialPanel();
  compileHighlights();
  setUpLogTools();
  try {
    const status = await api("/api/status");
    state.recording = status.recording;
    showConnection(await api("/api/connection"));
    await loadSpecList();
    await loadChat();
    await loadLogSessions();
    await loadSavedCommands();
    await loadModelSettings();
    await loadIssuesTab();
    await loadRequestsTab();
  } catch (error) {
    toast(t("Cannot reach TVPilot: {message}", { message: error.message }));
  }
  render();
  connectEvents();
}

main();
