// English and Traditional Chinese for the web UI. English text is the key: a missing translation
// falls back to English. Text in the page is translated in place (see translatePage); text built
// by app.js goes through t().

const ZH = {
  // top bar and status
  Device: "裝置",
  "Connecting…": "連線中…",
  Ready: "就緒",
  Recording: "錄製中",
  "Running · {title}": "執行中 · {title}",
  Stop: "停止",
  Language: "語言",

  // screen and remote
  TV: "電視",
  "TV screen. Focus it to use your keyboard as the remote.": "電視畫面。點一下即可用鍵盤當遙控器。",
  "Live picture of the TV screen": "電視即時畫面",
  "No screen source. Start": "沒有畫面來源。請以",
  with: "加上",
  "to see the TV here.": "啟動，才能在這裡看到電視畫面。",
  "Click the screen, then use": "點一下畫面，然後使用",
  "OK ·": "確定 ·",
  "Back ·": "返回 ·",
  "Home ·": "首頁 ·",
  Play: "播放",
  Back: "返回",
  Home: "首頁",
  Options: "選項",
  "✱ Options": "✱ 選項",
  Search: "搜尋",
  Up: "上",
  Down: "下",
  Left: "左",
  Right: "右",
  OK: "確定",
  Rewind: "倒轉",
  "Play or pause": "播放或暫停",
  "Fast forward": "快轉",
  "Volume down": "音量減",
  "Volume up": "音量加",
  "Vol −": "音量 −",
  "Vol +": "音量 +",
  Mute: "靜音",
  "Type text on the TV": "在電視上輸入文字",
  Send: "送出",

  // tabs
  Tests: "測試",
  Chat: "對話",
  Run: "執行",
  Goal: "目標",
  Record: "錄製",
  Logs: "日誌",
  "Logs ({count})": "日誌 ({count})",

  // chat
  "Ask about the screen, the spec in the Run tab, or the last run. For example:":
    "可以詢問畫面、「執行」分頁中的規格或上一次執行結果。例如：",
  "What is on the screen?": "畫面上有什麼？",
  "Why did the last run fail?": "上一次執行為什麼失敗？",
  "Write a test that sets the picture mode to Movie": "寫一個把畫面模式設為電影的測試",
  Message: "訊息",
  "Message the assistant (Enter to send, Shift+Enter for a new line)":
    "傳訊息給助手（Enter 送出，Shift+Enter 換行）",
  Clear: "清除",
  "Run the agent: {goal}": "執行 Agent：{goal}",
  "Run goal": "執行目標",
  "Open the app {app}": "開啟 App：{app}",
  "Open app": "開啟 App",
  "Press {keys}": "按下 {keys}",
  Press: "按下",
  "Apply to editor": "套用到編輯器",
  "Done.": "完成。",

  // run and goal
  "Spec file": "規格檔",
  "Spec YAML": "規格 YAML",
  "Choose a spec…": "選擇規格…",
  Save: "儲存",
  "Save as…": "另存為…",
  "Save as (a .yaml file in the specs folder):": "另存為（specs 資料夾中的 .yaml 檔）：",
  "Saved {path} ({steps} steps)": "已儲存 {path}（{steps} 個步驟）",
  "Choose a spec or write one first.": "請先選擇或撰寫一個規格。",
  "What should the agent do?": "要讓 Agent 做什麼？",
  "Open Settings > Display > Picture mode and select Movie": "打開 設定 > 顯示 > 畫面模式，並選擇電影",
  "Max turns": "最多回合",
  Start: "開始",
  "Describe the goal first.": "請先描述目標。",

  // record
  "Start recording, operate the TV with the remote on the left, then stop. TVPilot turns the session into a spec and saves it next to your other specs.":
    "開始錄製，用左側遙控器操作電視，然後停止。TVPilot 會把這段操作轉成規格，存在其他規格旁邊。",
  "Spec name": "規格名稱",
  "(optional)": "（選填）",
  "Picture mode to Movie": "畫面模式設為電影",
  Style: "風格",
  Automatic: "自動",
  "Exact keys + checkpoints": "精確按鍵 + 檢查點",
  "Vision goals": "視覺目標",
  "Use AI to name steps and add checkpoints": "用 AI 為步驟命名並加入檢查點",
  "Start recording": "開始錄製",
  "Stop and write spec": "停止並產生規格",
  "Recording to {path}. Use the remote or your keyboard.": "正在錄製到 {path}。請使用遙控器或鍵盤。",

  // logs
  "Log sessions": "日誌連線",
  "+ Connect": "+ 連線",
  Type: "類型",
  "Serial (UART)": "序列埠 (UART)",
  "Simulator console": "模擬器主控台",
  Port: "連接埠",
  "/dev/ttyUSB0 or COM3": "/dev/ttyUSB0 或 COM3",
  Baud: "鮑率",
  Host: "主機",
  User: "使用者",
  Password: "密碼",
  "empty: use SSH keys": "留空：使用 SSH 金鑰",
  Command: "指令",
  "empty: open a shell (e.g. logcat, dmesg -w)": "留空：開啟 shell（例如 logcat、dmesg -w）",
  Name: "名稱",
  "Trust a host key not in known_hosts": "信任不在 known_hosts 中的主機金鑰",
  "Roku developer builds also print debug output on port 8085.": "Roku 開發者版本也會在 8085 埠輸出除錯訊息。",
  Cancel: "取消",
  Connect: "連線",
  "Filter lines": "過濾",
  "Filter (text or /regex/)": "過濾（文字或 /regex/）",
  "Show when each line arrived": "顯示每一行的接收時間",
  Time: "時間",
  Pause: "暫停",
  Resume: "繼續",
  Download: "下載",
  Disconnect: "中斷連線",
  "Connect a serial port, Telnet, or SSH console to see its log here.":
    "連線序列埠、Telnet 或 SSH 主控台，即可在這裡看到日誌。",
  "Send a command (↑ for history)": "送出指令（↑ 叫出歷史）",
  connected: "已連線",
  "connecting…": "連線中…",
  "reconnecting…": "重新連線中…",
  closed: "已關閉",
  "Choose a serial port.": "請選擇序列埠。",
  "Enter the host.": "請輸入主機。",
  "{name}: {error} (retrying)": "{name}：{error}（重試中）",

  // issues
  Issues: "問題",
  "Issues ({count})": "問題 ({count})",
  Watching: "監看中",
  "Not watching": "未監看",
  "Start watching": "開始監看",
  "Stop watching": "停止監看",
  Patterns: "問題樣本",
  "Upload a video or image of a problem (a crash screen, a corrupted picture, a black screen). While watching, TVPilot compares the TV with it and saves an issue with the screenshot and the debug log whenever a similar screen appears.":
    "上傳問題的影片或圖片（當機畫面、花屏、黑畫面）。監看時，TVPilot 會拿電視畫面和它比對，一出現相似畫面，就連同截圖和除錯日誌存成一筆問題。",
  "Problem name": "問題名稱",
  "Problem name, e.g. Decoder crash": "問題名稱，例如：解碼器當機",
  "Video or image": "影片或圖片",
  "Use current screen": "使用目前畫面",
  Upload: "上傳",
  "Analyzing…": "分析中…",
  "Watch for this pattern": "監看這個樣本",
  Delete: "刪除",
  "Delete the pattern {name}?": "要刪除樣本「{name}」嗎？",
  "Remove this frame": "移除這張畫面",
  "Similarity to the current screen": "與目前畫面的相似度",
  Threshold: "門檻",
  "{count} frames from {source}": "{count} 張畫面，來自 {source}",
  "Loading…": "載入中…",
  "No debug log was open.": "當時沒有開啟除錯日誌。",
  Screen: "畫面",
  "Matched sample": "比對到的樣本",
  "No issues yet.": "目前沒有問題。",
  Details: "詳細",
  "Close issue": "關閉問題",
  Reopen: "重新開啟",
  "Delete issue #{number}?": "要刪除問題 #{number} 嗎？",
  open: "待處理",
  "{time} · similarity {score} · {lines} log lines": "{time} · 相似度 {score} · {lines} 行日誌",
  "Issue #{number}: {name}": "問題 #{number}：{name}",
  "A known problem appeared on the TV. Open TVPilot to see it.": "電視上出現了已知問題，打開 TVPilot 查看。",
  "Name the problem first.": "請先輸入問題名稱。",
  "Choose a video or an image.": "請選擇影片或圖片。",
  "Added {name}: {count} frames": "已新增「{name}」：{count} 張畫面",

  // model settings
  Model: "模型",
  "Model settings": "模型設定",
  "Model: {model}": "模型：{model}",
  "One vision model (it reads screenshots) does everything: goals, screen checks, writing specs from recordings, and chat.":
    "所有功能都使用同一個視覺模型（會看截圖）：目標、畫面檢查、從錄製產生規格，以及對話。",
  Provider: "服務商",
  "Base URL": "Base URL",
  "API key": "API Key",
  "Remember on this computer": "記住在這台電腦",
  'The key stays on this computer: the page never receives it back. "Remember" saves it in your user folder (':
    "Key 只會留在這台電腦上，網頁不會再拿到它。「記住」會把它存在你的使用者資料夾（",
  "), outside the project, so it cannot be committed by accident.": "），不在專案裡，所以不會被誤 commit。",
  Forget: "忘記",
  Test: "測試",
  Close: "關閉",
  "Google Gemini": "Google Gemini",
  "Ollama (local)": "Ollama（本機）",
  "Other (OpenAI-compatible)": "其他（OpenAI 相容）",
  "No model set up yet.": "尚未設定模型。",
  "In use: {model} ({source})": "使用中：{model}（{source}）",
  "set on this page": "在此頁設定",
  "from environment variables or .env": "來自環境變數或 .env",
  "saved on this computer": "已存在這台電腦",
  "Environment variables (.env) take precedence when TVPilot starts.": "TVPilot 啟動時，環境變數（.env）的設定優先。",
  "Not needed": "不需要",
  "Set ({hint}). Leave empty to keep it.": "已設定（{hint}）。留空即沿用。",
  "Paste your API key": "貼上你的 API Key",
  "e.g. {example}": "例如 {example}",
  "Testing…": "測試中…",
  "Test failed: {message}": "測試失敗：{message}",
  "It works: {model} saw the red square in the test image.": "成功：{model} 看到了測試圖片中的紅色方塊。",
  '{model} answered "{reply}" but may not read images. Choose a vision model.':
    "{model} 回答了「{reply}」，但可能看不懂圖片。請選擇視覺模型。",
  "Model settings saved.": "模型設定已儲存。",
  "Reload the list": "重新載入清單",
  "Model name": "模型名稱",
  "Other (type a name)…": "其他（自行輸入）…",
  "{model} (in use)": "{model}（使用中）",
  "{model} (not in the list)": "{model}（不在清單中）",
  "Loading models…": "載入模型清單中…",
  "Enter the API key to see the models": "輸入 API Key 後即可看到模型清單",
  "Cannot load the list": "無法載入清單",
  "Forget the key entered here and the saved settings?": "要忘記在此輸入的 Key 和已儲存的設定嗎？",

  // activity feed
  Activity: "活動",
  "Live updates": "即時更新",
  "Run a spec, start a goal, or record a session.": "執行規格、開始目標，或錄製一段操作。",
  run: "執行",
  goal: "目標",
  generate: "產生",
  PASS: "通過",
  FAIL: "失敗",
  SKIP: "略過",
  RUN: "執行",
  Reasoning: "推理",
  "Screen at turn {index}": "第 {index} 回合的畫面",
  "turn {index}: {action} · {duration}s": "第 {index} 回合：{action} · {duration} 秒",
  "Open report": "開啟報告",
  "Note: {note}": "備註：{note}",
  "Open in editor": "在編輯器中開啟",
  "Cannot reach TVPilot: {message}": "無法連線到 TVPilot：{message}",
};

const STRINGS = { "zh-TW": ZH };
const REVERSE = Object.fromEntries(Object.entries(ZH).map(([en, zh]) => [zh, en]));
export const LANGUAGES = ["en", "zh-TW"];
const STORAGE_KEY = "tvpilot.lang";
const ATTRIBUTES = ["placeholder", "title", "aria-label", "alt"];
const SKIP = "#log-view, #log-status, #log-session-list, #device, .msg, pre, code, kbd, script, style";

let current = "en";

export function language() {
  return current;
}

/** Translate an English string, filling in {placeholders}. */
export function t(text, values = {}) {
  const translated = STRINGS[current]?.[text] ?? text;
  return translated.replace(/\{(\w+)\}/g, (match, name) => (name in values ? String(values[name]) : match));
}

/** The language saved in this browser, else the browser's own preference. */
export function initialLanguage() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (LANGUAGES.includes(saved)) return saved;
  } catch {
    /* storage blocked */
  }
  const preferred = navigator.languages ?? [navigator.language];
  return preferred.some((lang) => lang?.toLowerCase().startsWith("zh")) ? "zh-TW" : "en";
}

export function setLanguage(lang) {
  current = LANGUAGES.includes(lang) ? lang : "en";
  document.documentElement.lang = current;
  try {
    localStorage.setItem(STORAGE_KEY, current);
  } catch {
    /* storage blocked */
  }
  translatePage();
}

// The English original of each translated text node and attribute, so switching back is exact
// even where two English strings share a translation.
const originals = new WeakMap();

function original(node, slot, text) {
  let slots = originals.get(node);
  if (!slots) originals.set(node, (slots = {}));
  if (!(slot in slots)) {
    const key = text.replace(/\s+/g, " ").trim();
    slots[slot] = key in ZH ? key : (REVERSE[key] ?? null);
  }
  return slots[slot];
}

/** ``text`` in the current language, keeping its surrounding whitespace; null if unknown. */
function convert(node, slot, text) {
  const english = original(node, slot, text);
  if (english == null) return null;
  const result = current === "en" ? english : ZH[english];
  const lead = text.match(/^\s*/)[0];
  const trail = text.match(/\s*$/)[0];
  return lead + result + trail;
}

/** Translate the page's own text and attributes (not user content such as logs or chat). */
export function translatePage(root = document.body) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: (node) =>
      node.nodeType === Node.ELEMENT_NODE && node.matches(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
  });
  for (let node = walker.currentNode; node; node = walker.nextNode()) {
    if (node.nodeType === Node.TEXT_NODE) {
      const converted = node.nodeValue.trim() ? convert(node, "text", node.nodeValue) : null;
      if (converted != null && converted !== node.nodeValue) node.nodeValue = converted;
      continue;
    }
    for (const name of ATTRIBUTES) {
      const value = node.getAttribute(name);
      const converted = value ? convert(node, name, value) : null;
      if (converted != null && converted !== value) node.setAttribute(name, converted);
    }
  }
}
