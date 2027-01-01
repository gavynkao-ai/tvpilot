// English and Traditional Chinese for the web UI. English text is the key: a missing translation
// falls back to English. Text in the page is translated in place (see translatePage); text built
// by app.js goes through t().

const ZH = {
  // what the chat can use (features.py)
  "Read TVPilot's status": "讀取 TVPilot 狀態",
  "List the TV's apps": "列出電視的 App",
  "Read the connection": "讀取連線設定",
  "Look for TVs on the network": "尋找網路上的電視",
  "Look for cameras": "尋找相機",
  "Connect to another TV": "連線到另一台電視",
  "Change the screen source": "更換畫面來源",
  "Read the camera settings": "讀取相機設定",
  "Change a camera setting": "調整相機設定",
  "Reset the camera settings": "還原相機設定",
  "Read a saved spec": "讀取已儲存的規格",
  "Save a spec file": "儲存規格檔",
  "Stop recording and write a spec": "停止錄製並產生規格",
  "Read the remembered menus": "讀取已記住的選單",
  "Forget an app's menus": "忘記 App 的選單",
  "Read the watch status": "讀取監看狀態",
  "Set the frozen-screen time": "設定畫面停住的時間",
  "List the issues found": "列出發現的問題",
  "Read an issue": "讀取問題",
  "Read an issue's log": "讀取問題的日誌",
  "Update an issue": "更新問題",
  "Delete an issue": "刪除問題",
  "List the screen patterns": "列出畫面樣本",
  "Change a screen pattern": "修改畫面樣本",
  "Delete a screen pattern": "刪除畫面樣本",
  "List the log triggers": "列出日誌觸發條件",
  "Change a log trigger": "修改日誌觸發條件",
  "Delete a log trigger": "刪除日誌觸發條件",
  "List the open debug logs": "列出開啟中的除錯日誌",
  "List the serial ports": "列出序列埠",
  "Open a debug log": "開啟除錯日誌",
  "Look for keywords in the debug logs": "監控除錯日誌的關鍵字",
  "Search the debug logs": "搜尋除錯日誌",
  "Read a debug log": "讀取除錯日誌",
  "Close a debug log": "關閉除錯日誌",
  "Clear a debug log": "清除除錯日誌",
  "Save a debug log to a file": "將除錯日誌存成檔案",
  "Send a command to the TV's console": "傳送指令到電視的主控台",
  "List the saved commands": "列出已儲存的指令",
  "Save a console command": "儲存主控台指令",
  "Run a saved command on the TV's console": "在電視的主控台執行已儲存的指令",
  "Delete a saved command": "刪除已儲存的指令",
  "Set a console's line ending": "設定主控台的換行字元",
  "Read the serial settings": "讀取序列埠設定",
  "Set the serial speed": "設定序列埠速度",
  "Send a serial break": "傳送序列埠 break 訊號",
  "Set the serial DTR and RTS lines": "設定序列埠 DTR 與 RTS",
  "List the feature requests": "列出功能需求",
  "Open or close a feature request": "開啟或關閉功能需求",
  "Delete a feature request": "刪除功能需求",
  "Do it": "執行",
  "Working…": "執行中…",

  // the check after each step (spec/runner.py)
  "Checked: {text}": "已驗證：{text}",
  "Not confirmed: {text}": "未能確認：{text}",
  "the TV reports that the app is open": "電視回報 App 已開啟",
  "the TV reports the home screen": "電視回報已在首頁",
  "the TV did not answer which app is open": "電視沒有回應目前開啟的 App",
  "the screen changed": "畫面有變化",
  "the screen did not change": "畫面沒有變化",
  "the screen stayed the same, as expected": "畫面如預期沒有變化",
  "the screen keeps moving, so a change cannot be told apart": "畫面一直在動，無法判斷按鍵有沒有作用",
  "no picture to compare": "沒有畫面可以比對",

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
  "Go to {item} in {app}, checking every key": "前往 {app} 的「{item}」（每一步都驗證）",
  "Go to {item}, checking every key": "前往「{item}」（每一步都驗證）",
  "Go": "前往",
  "Learn the menus of {app}": "掃描並記住 {app} 的選單",
  "Scan menus": "掃描選單",
  "Run goal": "執行目標",
  "Open the app {app}": "開啟 App：{app}",
  "Open app": "開啟 App",
  "Press {keys}": "按下 {keys}",
  Press: "按下",
  "Apply to editor": "套用到編輯器",
  "Done.": "完成。",
  "Do these in order:": "依序執行：",
  "Run all": "全部執行",
  "Stopped at step {n}; the rest was not done.": "在第 {n} 步停止，後面的步驟沒有執行。",
  "passed": "通過",
  "failed": "失敗",
  "stopped": "已停止",
  "error": "錯誤",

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
  "Serial port": "序列埠",
  "Other (type a port)…": "其他（自行輸入）…",
  "No serial port found — type one…": "找不到序列埠，請自行輸入…",
  "Enter the host.": "請輸入主機。",
  "{name}: {error} (retrying)": "{name}：{error}（重試中）",

  // issues
  Issues: "問題",
  "Issues ({count})": "問題 ({count})",
  Watching: "監看中",

  // feature requests and the coding agent
  Requests: "功能需求",
  "Requests ({count})": "功能需求（{count}）",
  "What you asked the chat for that TVPilot cannot do yet. Save one from the chat, or add it here. A coding agent can then add it: it works on a separate copy, its change must pass every check, and nothing changes until you merge it.":
    "你在對話中提出、但 TVPilot 目前還做不到的事。可以從對話儲存，或直接在這裡新增。之後可以交給寫程式的 AI 實作：它在另一份副本上修改，修改必須通過全部檢查，在你按「合併」之前什麼都不會改變。",
  "New request": "新需求",
  "What should TVPilot be able to do?": "希望 TVPilot 能做到什麼？",
  "No requests yet. When the chat cannot do something, it offers to save it here.": "還沒有需求。對話遇到做不到的事時，會提議存到這裡。",
  "working…": "AI 實作中…",
  "ready to merge": "可以合併",
  failed: "失敗",
  merged: "已合併",
  "You asked: {text}": "你說的：{text}",
  "Changes: {files}": "修改的檔案：{files}",
  "Merged into TVPilot. Restart TVPilot to use it.": "已合併到 TVPilot。重新啟動 TVPilot 後即可使用。",
  "Delete request #{number}?": "要刪除需求 #{number} 嗎？",
  "Implement with AI": "請 AI 實作",
  "Show change": "查看修改",
  Merge: "合併",
  "Merge this change into TVPilot? Restart TVPilot afterwards to use it.": "要把這個修改合併到 TVPilot 嗎？合併後要重新啟動 TVPilot 才會生效。",
  "Discard change": "放棄修改",
  "Coding agent log": "AI 實作紀錄",
  "Coding agent": "寫程式的 AI",
  "Enter the API key of a model that is good at writing code. It goes only to the coding agent for this run and is never saved. The agent works on its own git branch; TVPilot then runs ruff, mypy, and every test, and you read the change before anything is merged.":
    "請輸入適合寫程式的模型的 API Key。它只會交給這次執行的寫程式 AI，不會被儲存。AI 會在自己的 git branch 上修改，之後 TVPilot 會跑 ruff、mypy 和全部測試，合併前你可以先看過修改內容。",
  "No coding agent is installed: install Claude Code (claude) or Codex (codex) on this computer.":
    "這台電腦沒有安裝寫程式的 AI：請安裝 Claude Code（claude）或 Codex（codex）。",
  "Enter the API key first.": "請先輸入 API Key。",
  "Report an issue when a log line matches /{pattern}/ ({name})": "log 出現符合 /{pattern}/ 的內容時回報（{name}）",
  "Add log trigger": "新增 log 觸發條件",
  "Remember this screen as a problem: {name}": "把目前的畫面記成問題畫面：{name}",
  "Add pattern": "新增問題畫面",
  "TVPilot cannot do this yet: {summary}": "TVPilot 目前還做不到：{summary}",
  "Save as a feature request": "存成功能需求",

  // chat: attachments, watching for a screen, loop tests
  "Run picture_mode.yaml 10 times": "把 picture_mode.yaml 循環測試 10 回",
  "Report it when the log shows a kernel panic": "log 出現 kernel panic 時回報",
  "Report it if the screen does not change for 30 minutes": "畫面超過 30 分鐘沒變化就回報",
  "Attach an image or a video (📎, paste, or drop it here) to have it watched for.":
    "附上圖片或影片（📎、貼上或拖曳到這裡），就能請它監控。",
  "Attach an image or a video": "附加圖片或影片",
  "Attach an image or a video.": "請附加圖片或影片。",
  "At most 4 attachments per message.": "每則訊息最多 4 個附件。",
  "Cannot attach {name}": "無法附加 {name}",
  Remove: "移除",
  Attachment: "附件",
  "the attached file": "附加的檔案",
  "the screen showing now": "目前的畫面",
  ", press {keys}": "，按下 {keys}",
  "Watch for {name} (from {source}): when it appears{keys}, save the screen and the log":
    "監控「{name}」（來自{source}）：出現時{keys}，並保存畫面與 log",
  "Add and start watching": "新增並開始監控",
  "the spec in the editor": "編輯器裡的 spec",
  " (stop at the first failure)": "（第一次失敗就停止）",
  "Run {spec} {n} times{until}": "執行 {spec} {n} 回{until}",
  "Run {spec}": "執行 {spec}",
  " · pressed {keys}": " · 已按下 {keys}",
  " · presses {keys} when seen": " · 出現時按下 {keys}",
  "Report a frozen screen after": "畫面靜止超過",
  min: "分鐘就回報",
  "(0 = off) The issue keeps the screen and the debug log from when it stopped changing.":
    "（0 = 關閉）問題報告會保存畫面，以及畫面開始靜止時的 debug log。",
  "Screen unchanged for {time}": "畫面已 {time} 沒有變化",
  "Watch the screen and report it when it has not changed for {minutes} min": "監看畫面，超過 {minutes} 分鐘沒有變化就回報",
  "{n} s": "{n} 秒",
  "{n} min": "{n} 分鐘",
  "Enter 0 to 1440 minutes.": "請輸入 0 到 1440 分鐘。",
  "The screen that stopped changing": "靜止的畫面",
  "{time} · {lines} log lines": "{time} · {lines} 行 log",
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
  "Text: {text} / Vision: {vision}": "文字：{text} / 視覺：{vision}",
  "Text model: writing and editing specs. Vision model: goals, chat, and screen checks.":
    "文字模型：撰寫與編輯規格。視覺模型：目標、對話與畫面檢查。",
  "Text model": "文字模型",
  "Vision model": "視覺模型",
  "Text model name": "文字模型名稱",
  "Vision model name": "視覺模型名稱",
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
  "In use: text {text}, vision {vision} ({source})": "使用中：文字 {text}、視覺 {vision}（{source}）",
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
  "It works: {model} answered READY.": "成功：{model} 回答了 READY。",
  "It works: {model} saw the red square in the test image.": "成功：{model} 看到了測試圖片中的紅色方塊。",
  '{model} answered "{reply}" but may not read images. Choose a vision model.':
    "{model} 回答了「{reply}」，但可能看不懂圖片。請選擇視覺模型。",
  "Model settings saved.": "模型設定已儲存。",
  "Reload the list": "重新載入清單",
  "Other (type a name)…": "其他（自行輸入）…",
  "{model} (in use)": "{model}（使用中）",
  "{model} (not in the list)": "{model}（不在清單中）",
  "Loading models…": "載入模型清單中…",
  "Enter the API key to see the models": "輸入 API Key 後即可看到模型清單",
  "Cannot load the list": "無法載入清單",
  "Forget the key entered here and the saved settings?": "要忘記在此輸入的 Key 和已儲存的設定嗎？",

  // connection
  Connection: "連線",

  // log tools
  "Find (Enter: next)": "搜尋（Enter：下一筆）",
  "Previous match (Shift+Enter)": "上一筆（Shift+Enter）",
  "Next match (Enter)": "下一筆（Enter）",
  "Previous match": "上一筆",
  "Next match": "下一筆",
  "no match": "找不到",
  "Highlight…": "上色…",
  "Color the lines that contain a word": "替含有某個字的行上色",
  "Text to highlight": "要上色的文字",
  "Text or /regex/ to color": "要上色的文字或 /regex/",
  Color: "顏色",
  "Kept in this browser. Lines that match get the color.": "設定存在這個瀏覽器，符合的行會套上顏色。",
  Remove: "移除",
  "Enter text, or a valid /regex/.": "請輸入文字或有效的 /regex/。",
  "Save to file": "存成檔案",
  "Write every line to a file on this computer": "把每一行寫進這台電腦上的檔案",
  "Saving to {path}": "正在存到 {path}",
  Hex: "Hex",
  "Show the bytes received, in hex": "用 hex 顯示收到的原始 bytes",
  "Nothing received yet.": "還沒收到任何資料。",

  // serial port controls
  "Serial…": "序列埠…",
  Framing: "格式",
  "Data bits": "資料位元",
  Parity: "同位元",
  "Stop bits": "停止位元",
  "Flow control": "流量控制",
  None: "無",
  Even: "偶同位",
  Odd: "奇同位",
  Mark: "Mark",
  Space: "Space",
  "No flow control": "無流量控制",
  Baud: "Baud",
  Apply: "套用",
  "Send break": "送出 Break",
  "Hold the line low for 250 ms; many boards stop or reset on it": "把訊號線拉低 250 毫秒；很多板子會因此中斷或重開機",
  "Data Terminal Ready: often wired to a board's reset": "DTR（Data Terminal Ready）：常接到板子的 reset",
  "Request To Send: often wired to a board's boot pin": "RTS（Request To Send）：常接到板子的開機模式腳位",
  "Lines the board drives": "由板子控制的訊號線",
  "Now {label}": "現在是 {label}",
  "Break sent.": "已送出 Break。",

  // terminal
  Terminal: "終端機",
  "Send every key to the console, like a terminal": "像終端機一樣，把每個按鍵都送到 console",
  Enter: "Enter 送出",
  "What Enter sends": "按 Enter 時送出的字元",
  "What the Backspace key sends": "按 Backspace 時送出的字元",
  "Terminal: click the log, then type. Every key goes to the console: Ctrl+C interrupts (or copies, when text is selected), Tab completes, arrows recall history, and Ctrl+V pastes.":
    "終端機模式：點一下 log 區再打字，每個按鍵都會送到 console。Ctrl+C 中斷（有選取文字時是複製）、Tab 補全、方向鍵叫出歷史指令、Ctrl+V 貼上。",

  // log triggers
  "Log triggers": "Log 觸發條件",
  "While watching, a debug log line that matches one of these raises an issue with the screen at that moment, so a crash seen only in the UART log gets its screenshot too. Open the log in the Logs tab first.":
    "監看時，只要 debug log 有一行符合條件，就會建立 issue 並截下當時的畫面，所以只出現在 UART log 裡的當機也會有截圖。請先在 Logs 分頁連上 log。",
  "Problem name, e.g. Kernel panic": "問題名稱，例如 Kernel panic",
  "Regular expression": "正規表示式",
  "Regular expression (any case), e.g. kernel panic|oops": "正規表示式（不分大小寫），例如 kernel panic|oops",
  Add: "新增",
  "No log triggers yet.": "還沒有 log 觸發條件。",
  "Watch the log for this": "監看 log 是否出現這個",
  "Delete the log trigger {name}?": "要刪除 log 觸發條件「{name}」嗎？",
  "Enter the regular expression.": "請輸入正規表示式。",
  "Screen when the line arrived": "這行 log 出現時的畫面",
  "{time} · log: {line} · {lines} log lines": "{time} · log：{line} · {lines} 行 log",

  // saved commands
  "Saved commands": "常用指令",
  "Save the command line below as a button": "把下方輸入的指令存成按鈕",
  "+ Save command": "+ 儲存指令",
  "Kernel messages": "Kernel 訊息",
  "One command per line; the lines are sent in order": "一行一個指令，會依序送出",
  "Saved in your user folder (": "存在你的使用者資料夾（",
  "), for every console and for": "），所有 console 都能用，也可用於",
  "(an empty line)": "（空白行）",
  "Edit {name}": "編輯「{name}」",
  "Commands you type often can be saved here as buttons.": "常打的指令可以存成按鈕放在這裡。",
  "Name the command first.": "請先輸入指令名稱。",
  "Delete the saved command {name}?": "要刪除常用指令「{name}」嗎？",
  "nothing received yet: the console may be quiet until something happens; press Enter below to wake it":
    "尚未收到任何資料：console 可能要等有事件發生才會輸出；可在下方按 Enter 喚醒它",
  "Screen: {screen}": "畫面來源：{screen}",
  "Change screen…": "更換畫面來源…",
  "No screen source.": "沒有畫面來源。",
  "Choose a capture card": "選擇擷取卡",
  "The Roku's IP address is on the TV under Settings > Network > About. The TV also needs Settings > System > Advanced system settings > Control by mobile apps turned on.":
    "Roku 的 IP 位址在電視的「設定 > 網路 > 關於」。電視還需要開啟「設定 > 系統 > 進階系統設定 > 行動應用程式控制」。",
  "TV address": "電視位址",
  Find: "搜尋",
  Connect: "連線",
  Screen: "畫面",
  "The capture card shows the TV here. A laptop's own camera is listed too: the preview tells them apart.":
    "擷取卡會把電視畫面顯示在這裡。筆電內建的鏡頭也會列出，可以用預覽分辨。",
  "Screen source": "畫面來源",
  Scan: "掃描",
  Use: "使用",
  "Preview of the chosen camera": "所選相機的預覽",
  "no screen": "無畫面",
  "the simulator": "模擬器",
  "camera {index}": "相機 {index}",
  "TV: {device} · Screen: {screen}": "電視：{device} · 畫面：{screen}",
  "No screen": "無畫面",
  "Simulator picture": "模擬器畫面",
  "Camera {index}": "相機 {index}",
  "black (no signal?)": "全黑（沒有訊號？）",
  "in use": "使用中",
  "Looking for cameras… (a camera's light may blink)": "尋找相機中…（相機的燈可能會閃一下）",
  "No camera found. Is the capture card plugged in?": "找不到相機。擷取卡有插上嗎？",
  "Found {count} camera(s): choose one in the list, then press Use.": "找到 {count} 台相機：請在清單中選擇，再按「使用」。",
  "Searching the network…": "在網路上搜尋中…",
  Simulator: "模擬器",
  "No Roku answered on this network. Type its address.": "這個網路上沒有 Roku 回應，請直接輸入位址。",
  "Connecting to {address}…": "正在連線到 {address}…",
  "Connected to {device}.": "已連線到 {device}。",
  "Opening…": "開啟中…",
  "Showing {screen}.": "正在顯示{screen}。",

  // camera settings
  "Camera settings…": "相機設定…",
  "Camera settings": "相機設定",
  "Changes show right away and are remembered for this camera. More sharpness can make small text easier to read. If manual exposure is too dark, go back to automatic.":
    "調整會立即生效，並為這台相機記住。提高銳利度可以讓小字更容易看清楚。手動曝光如果太暗，請改回自動。",
  "Camera defaults": "還原相機預設值",
  "This camera has no settings to change.": "這台相機沒有可調整的設定。",
  "Exposure mode": "曝光模式",
  "Exposure time": "曝光時間",
  Gain: "增益",
  "Auto white balance": "自動白平衡",
  "White balance": "白平衡",
  Autofocus: "自動對焦",
  Focus: "對焦",
  Brightness: "亮度",
  Contrast: "對比",
  Saturation: "飽和度",
  Sharpness: "銳利度",
  Gamma: "Gamma 值",
  "Backlight compensation": "背光補償",
  "Anti-flicker": "防閃爍",
  "Manual Mode": "手動",
  "Aperture Priority Mode": "自動",
  Disabled: "關閉",
  "50 Hz": "50 赫茲",
  "60 Hz": "60 赫茲",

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
