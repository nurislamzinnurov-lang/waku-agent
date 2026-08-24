/* GORD window logic: tabs, SSE, sessions, chat stream, agents, ops,
   model switching, memory, search, terminal, skills, settings. */

"use strict";

const $ = (sel) => document.querySelector(sel);

/* Live UI refresh: F5 / Ctrl+R reload the window in place. A reload is
   session-safe BY DESIGN: history + busy + live_full come back from
   /api/state and /api/history, and the SSE stream reconnects with resync
   (see connectSSE.onopen). The turn itself lives server-side. */
document.addEventListener("keydown", (e) => {
  if (e.key === "F5" || (e.ctrlKey && (e.key === "r" || e.key === "R"))) {
    e.preventDefault();
    location.reload();
  }
});

/* Loopback auth (23.08 audit): the backend mints a per-boot token and hands
   it to us via ?t= in the window URL. Every /api call must carry it — wrap
   fetch once so all existing call sites stay untouched, and append it to
   the EventSource URL too (EventSource cannot set headers). */
const AUTH = new URLSearchParams(location.search).get("t") || "";
const authQ = () => (AUTH ? "t=" + encodeURIComponent(AUTH) : "");
const _origFetch = window.fetch.bind(window);
window.fetch = function (input, init) {
  try {
    if (typeof input === "string" && input.startsWith("/api/") && !input.includes("t=")) {
      input = input + (input.includes("?") ? "&" : "?") + authQ();
    }
  } catch (_) { /* never break a request over the wrapper */ }
  return _origFetch(input, init);
};

const state = {
  busySessions: {},  // sid -> bool: a turn is running in that chat
  session: "",
  sessions: [],
  agents: [],
  model: null,       // /api/model payload
  started: false,    // a conversation has been opened -> hide Home
  usage: null,
};

/* Every chat keeps its own rendered buffer. SSE events are tagged with a sid;
   an event for a chat you're not looking at still lands in ITS buffer, so
   switching there shows everything that happened meanwhile. Buffers are
   capped (CHAT_BUF_MAX): a session running for weeks must not hold endless
   message DOMs in RAM — past the cap the oldest items are dropped and the
   chat flag `dropped`, so reopening it reloads the tail from history. */
const chatBuf = {};  // sid -> {items:[{kind,html|t|who|when}], stream:{full}|null, dropped}
const CHAT_BUF_MAX = 200;

function activeSid() { return state.session; }

function bufFor(sid) {
  if (!chatBuf[sid]) chatBuf[sid] = { items: [], stream: null };
  return chatBuf[sid];
}

function isActive(sid) { return sid === state.session; }

function busyFor(sid) { return !!state.busySessions[sid]; }

// the last tool a session was seen working on — restored when the user
// switches back to it, so a busy chat never looks idle
const lastToolBySid = {};

/* ------------------------------------------------------------ tabs */

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".pane").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    $("#pane-" + tab.dataset.tab).classList.add("active");
    if (tab.dataset.tab === "memory") loadMemory();
    if (tab.dataset.tab === "monitor") loadMonitor();
    if (tab.dataset.tab === "tasks") loadTasks();
    if (tab.dataset.tab === "skills") loadSkills();
    if (tab.dataset.tab === "settings") { loadModelInfo(); loadSystemInfo(); }
  });
});

/* --------------------------------------------------------- markdown */

const esc = (s) =>
  String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
   .replace(/"/g, "&quot;");

function inlineMd(s) {
  let out = esc(s);
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank">$1</a>');
  return out;
}

function mdLine(line) {
  const h = line.match(/^(#{1,4})\s+(.*)/);
  if (h) return `<h${h[1].length}>${inlineMd(h[2])}</h${h[1].length}>`;
  if (/^\s*[-*]\s+/.test(line))
    return `<li>${inlineMd(line.replace(/^\s*[-*]\s+/, ""))}</li>`;
  if (/^\s*\d+\.\s+/.test(line))
    return `<li>${inlineMd(line.replace(/^\s*\d+\.\s+/, ""))}</li>`;
  if (/^\s*>\s*/.test(line)) return `<blockquote>${inlineMd(line.replace(/^\s*>\s*/, ""))}</blockquote>`;
  if (/^\s*---+$/.test(line.trim())) return "<hr>";
  return `<p>${inlineMd(line)}</p>`;
}

let listBuf = [];
let codeLang = "";

function codeBlock(codeHtml) {
  // code blocks carry a copy button; clicks are handled by one delegated
  // listener on #msgs (the chat is re-rendered constantly, so per-node
  // listeners would leak and stale-node click handlers would go nowhere)
  return `<div class="code-wrap"><button class="code-copy" title="скопировать">Копировать</button><pre><code>${codeHtml}</code></pre></div>`;
}

const HL_KEYWORDS = {
  py: "def|class|return|if|elif|else|for|while|import|from|as|with|try|except|finally|raise|pass|break|continue|lambda|yield|global|nonlocal|in|is|not|and|or|None|True|False|async|await|self|match|case|del|assert",
  js: "function|return|if|else|for|while|break|continue|const|let|var|new|typeof|instanceof|class|extends|super|this|async|await|import|export|from|try|catch|finally|throw|switch|case|default|null|undefined|true|false|of|in",
  bash: "if|then|else|elif|fi|for|while|do|done|case|esac|function|return|local|export|echo|exit|cd|sudo",
  json: "true|false|null",
  py2: null,
};

function highlightCode(code, lang) {
  const h = esc(code);
  const kw = HL_KEYWORDS[lang] || "";
  if (!kw && lang !== "py") return h;
  const strRe = /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)/g;
  const strs = [];
  let out = h.replace(strRe, (m) => {
    strs.push(m);
    return "\u0000" + (strs.length - 1) + "\u0000";
  });
  out = out.replace(/(#.*$|(?:\/\/)[^\n]*$)/gm, (m) => `<span class="tok-com">${m}</span>`);
  if (kw) out = out.replace(new RegExp("\\b(" + kw + ")\\b", "g"), '<span class="tok-kw">$1</span>');
  if (lang !== "bash") out = out.replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="tok-num">$1</span>');
  out = out.replace(/\u0000(\d+)\u0000/g, (_, i) => `<span class="tok-str">${strs[+i]}</span>`);
  return out;
}

function mdTable(block) {
  const split = (s) => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  const head = split(block[0]);
  const rows = block.slice(2).map(split);
  const n = head.length;
  const tr = (cells) => {
    const pad = cells.concat([]);
    while (pad.length < n) pad.push("");
    return `<tr>${pad.slice(0, n).map((c) => `<td>${inlineMd(c)}</td>`).join("")}</tr>`;
  };
  return `<table><thead><tr>${head.map((c) => `<th>${inlineMd(c)}</th>`).join("")}</tr></thead>` +
    `<tbody>${rows.map(tr).join("")}</tbody></table>`;
}

function mdToHtml(text, lite) {
  // [tools used: ...] is working memory for the model (so it doesn't re-run
  // tools next turn) — never show it as chat content.
  const raw = String(text).replace(/\s*\[tools used:[\s\S]*$/, "");
  const lines = raw.replace(/\r/g, "").split("\n");
  const out = [];
  let inCode = false;
  let codeBuf = [];
  let inList = null;
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    if (raw.trim().startsWith("```")) {
      if (inCode) {
        // lite mode (mid-stream flushes): skip syntax highlighting — it is the
        // most expensive pass and the highlight lands with the final render
        out.push(codeBlock(lite ? esc(codeBuf.join("\n")) : highlightCode(codeBuf.join("\n"), codeLang)));
        codeBuf = [];
        inCode = false;
        codeLang = "";
      } else {
        inCode = true;
        codeLang = (raw.trim().slice(3) || "").trim().split(/\s+/)[0].toLowerCase();
      }
      continue;
    }
    if (inCode) { codeBuf.push(raw); continue; }
    if (raw.trim().startsWith("|")) {
      const block = [raw];
      let j = i + 1;
      while (j < lines.length && lines[j].trim().startsWith("|")) { block.push(lines[j]); j++; }
      if (block.length >= 2 && /-/.test(block[1])) {
        out.push(mdTable(block));
        i = j - 1;
        continue;
      }
    }
    if (inList && !/^\s*[-*]\s+/.test(raw) && !/^\s*\d+\.\s+/.test(raw)) {
      out.push(`<${inList}>${listBuf.join("")}</${inList}>`);
      inList = null;
    }
    if (/^\s*[-*]\s+/.test(raw)) {
      if (!inList) { inList = "ul"; listBuf = []; }
      listBuf.push(mdLine(raw));
      continue;
    }
    if (/^\s*\d+\.\s+/.test(raw)) {
      if (!inList) { inList = "ol"; listBuf = []; }
      listBuf.push(mdLine(raw));
      continue;
    }
    if (raw.trim() === "") { out.push(""); continue; }
    out.push(mdLine(raw));
  }
    if (inCode) {
      out.push(codeBlock(lite ? esc(codeBuf.join("\n")) : highlightCode(codeBuf.join("\n"), codeLang)));
    }
  if (inList) out.push(`<${inList}>${listBuf.join("")}</${inList}>`);
  return out.join("");
}

/* ------------------------------------------------------------ chat */

const msgs = $("#msgs");
const autoscrollBox = $("#autoscroll");

function scrollBottom() {
  if (autoscrollBox.checked) msgs.scrollTop = msgs.scrollHeight;
}

function addMsg(who, html, when) {
  const el = document.createElement("div");
  el.className = "msg " + (who === "user" ? "user" : "gord");
  el.innerHTML =
    `<div class="msg-head">` +
    `<span class="msg-avatar">${who === "user" ? "В" : "G"}</span>` +
    `<span class="msg-who">${who === "user" ? "Вы" : "GORD"}</span>` +
    `<span class="msg-when">${when || new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</span></div>` +
    `<div class="msg-body">${html}</div>`;
  msgs.appendChild(el);
  scrollBottom();
  return el;
}

function addEvent(text) {
  const el = document.createElement("div");
  el.className = "event";
  el.innerHTML = text;
  msgs.appendChild(el);
  scrollBottom();
  return el;
}

function addToolBox(t) {
  if (typingEl) typingEl.remove();
  const el = document.createElement("div");
  el.className = "toolbox";
  const body = (t.full && t.full.trim()) ? t.full : (t.preview || "…");
  el.innerHTML =
    `<div class="toolbox-head">
       <span class="tb-toggle">▶</span>
       <span class="tb-name">${esc(t.tool)}</span>
       <span class="tb-args">${esc(t.args || "")}</span>
     </div>
     <div class="toolbox-body">${esc(body)}</div>`;
  el.querySelector(".toolbox-head").addEventListener("click", () =>
    el.classList.toggle("open"));
  msgs.appendChild(el);
  scrollBottom();
  return el;
}

/* ------------------------------------------------ shell (tool wrapper)
   One compact panel per turn instead of a pile of boxes: the panel shows a
   live counter + the current step while GORD works, and the whole list of
   steps when clicked. Full bodies are kept only for the last few tools. */

function addToolToShell(sid, t) {
  const b = bufFor(sid);
  let shell = b.items[b.items.length - 1];
  if (!shell || shell.kind !== "shell" || shell.done) {
    shell = { kind: "shell", tools: [], fulls: [], open: false, done: false };
    b.items.push(shell);
    // Keep at most 3 shell panels in the buffer: without a cap, every turn
    // adds one more panel forever ("the little bars keep piling up") and
    // each re-render of the chat drags all of them along.
    const shells = [];
    b.items.forEach((it, i) => { if (it.kind === "shell") shells.push(i); });
    if (shells.length > 3) b.items.splice(shells[0], 1);
  }
  shell.tools.push({ tool: t.tool, args: t.args || "" });
  shell.fulls.push(t.full && t.full.trim() ? t.full : (t.preview || ""));
  if (shell.fulls.length > 3) shell.fulls.splice(0, shell.fulls.length - 3);
  if (isActive(sid)) renderShell(shell);
}

function renderShell(shell) {
  const el = document.createElement("div");
  el.className = "toolbox shell" + (shell.open ? " open" : "");
  const last = shell.tools[shell.tools.length - 1];
  const rows = shell.tools.map((x, i) => {
    const body = shell.fulls[i] || "…";
    return `<div class="shell-row">
        <span class="tb-toggle">▶</span>
        <span class="tb-name">${esc(x.tool)}</span>
        <span class="tb-args">${esc(String(x.args).slice(0, 120))}</span>
        <div class="toolbox-body">${esc(body)}</div>
      </div>`;
  }).join("");
  el.innerHTML =
    `<div class="toolbox-head shell-head">
       <span class="tb-toggle">${shell.open ? "▼" : "▶"}</span>
       <span class="tb-name">Оболочка · инструменты (${shell.tools.length})</span>
       <span class="tb-args">${shell.done ? "готово" : "работаю: " + esc(last.tool)}</span>
     </div>
     <div class="shell-body">${rows}</div>`;
  el.querySelector(".shell-head").addEventListener("click", () => {
    shell.open = !shell.open;
    renderShell(shell);
  });
  el.querySelectorAll(".shell-row").forEach((row, i) => {
    row.addEventListener("click", (e) => {
      e.stopPropagation();
      row.classList.toggle("open");
    });
  });
  msgs.querySelectorAll(".toolbox.shell").forEach((n) => n.remove());
  msgs.appendChild(el);
  scrollBottom();
}

function closeShell(sid) {
  const b = bufFor(sid);
  const shell = b.items[b.items.length - 1];
  if (shell && shell.kind === "shell") shell.done = true;
}

$("#btn-collapse-tools").addEventListener("click", () => {
  document.querySelectorAll(".toolbox.open").forEach((t) => t.classList.remove("open"));
});

/* ------------------------------------------------ copy code blocks (delegated) */

function copyFallback(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); done(); } catch (_) {}
  ta.remove();
}

msgs.addEventListener("click", (e) => {
  const btn = e.target.closest(".code-copy");
  if (!btn) return;
  const code = btn.parentElement && btn.parentElement.querySelector("code");
  const text = code ? code.textContent : "";
  const done = () => {
    btn.textContent = "Скопировано";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.textContent = "Копировать";
      btn.classList.remove("copied");
    }, 1400);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done, () => copyFallback(text, done));
  } else {
    copyFallback(text, done);
  }
});

/* ------------------------------------------------ toasts */

function toast(msg, type) {
  const box = $("#toasts");
  if (!box) return;
  const el = document.createElement("div");
  el.className = "toast" + (type ? " " + type : "");
  el.textContent = msg;
  box.appendChild(el);
  while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => {
    el.classList.add("out");
    setTimeout(() => el.remove(), 200);
  }, 2800);
}

/* ------------------------------------------- per-chat buffering */

function renderItem(item) {
  if (item.kind === "msg") return addMsg(item.who, item.html, item.when);
  if (item.kind === "event") return addEvent(item.html);
  if (item.kind === "toolbox") return addToolBox(item.t);
  if (item.kind === "shell") return renderShell(item);
  if (item.kind === "stream") {
    curMsg = addMsg("gord", mdToHtml(item.html));
    return curMsg;
  }
  return null;
}

function addItemTo(sid, item) {
  const b = bufFor(sid);
  b.items.push(item);
  if (b.items.length > CHAT_BUF_MAX) {
    b.items.splice(0, b.items.length - CHAT_BUF_MAX);
    b.dropped = true;
  }
  if (isActive(sid)) renderItem(item);
}

function lastStream(b) {
  // the live reply bubble is not necessarily the LAST buffer item: tool
  // shells and one-line events (consolidation) get appended between text
  // deltas. Skip them and keep updating the same bubble, otherwise every
  // delta after a tool would spawn a NEW bubble holding the WHOLE text so
  // far — the "duplicated wall of messages" bug.
  for (let i = b.items.length - 1; i >= 0; i--) {
    const it = b.items[i];
    if (it.kind === "stream") return it;
    if (it.kind !== "shell" && it.kind !== "event") return null;
  }
  return null;
}

let streamDirty = null;   // {sid, full} awaiting a render tick
let streamTimer = null;

function flushStreamRender() {
  if (streamTimer) { clearTimeout(streamTimer); streamTimer = null; }
  const p = streamDirty;
  streamDirty = null;
  if (!p || !isActive(p.sid)) return;
  finishTyping();
  if (!curMsg) startBubble();
  // lite render: no syntax highlighting mid-stream (the final done/stop
  // flush re-renders with highlighting). Long replies stay O(1)-ish per tick.
  curMsg.querySelector(".msg-body").innerHTML = mdToHtml(p.full, true);
  scrollBottom();
}

function streamTo(sid, full) {
  const b = bufFor(sid);
  const last = lastStream(b);
  if (last) last.html = full;
  else b.items.push({ kind: "stream", html: full });
  // DOM updates are throttled: repainting the whole markdown on EVERY token
  // made long replies janky and the window unresponsive. The buffer is
  // always up to date; the bubble repaints at most every ~120ms (220ms for
  // very long texts — the md parse is O(len)) and flushes once more on
  // done/stop — smooth, no lag at the tail.
  streamDirty = { sid, full };
  if (!streamTimer) {
    streamTimer = setTimeout(flushStreamRender, full.length > 6000 ? 220 : 120);
  }
}

function streamDone(sid) {
  const b = bufFor(sid);
  const last = lastStream(b);
  if (last) {
    last.html = mdToHtml(last.html);
    last.kind = "msg";
  }
  b.stream = null;
}

function streamReset(sid) {
  // drop the partially streamed reply; the retry re-sends it from scratch
  if (streamDirty && streamDirty.sid === sid) {
    if (streamTimer) { clearTimeout(streamTimer); streamTimer = null; }
    streamDirty = null;
  }
  const b = bufFor(sid);
  while (b.items.length) {
    const it = b.items[b.items.length - 1];
    if (it.kind === "stream") { b.items.pop(); continue; }
    if (it.kind === "shell" || it.kind === "event") { b.items.pop(); continue; }
    break;
  }
  if (isActive(sid)) {
    const nodes = document.querySelectorAll(".msg.gord");
    const last = nodes[nodes.length - 1];
    if (last) last.remove();
    curMsg = null;
    finishTyping();
  }
}

function renderBuf(sid) {
  msgs.innerHTML = "";
  curMsg = null;
  typingEl = null;
  bufFor(sid).items.forEach(renderItem);
  setBusyUI(sid);
  scrollBottom();
  syncDownBtn();
}

/* ------------------------------------------------ jump-to-bottom */

const btnDown = $("#btn-down");

function syncDownBtn() {
  if (!btnDown) return;
  const nearBottom = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 120;
  btnDown.classList.toggle("hidden", autoscrollBox.checked && nearBottom);
}

msgs.addEventListener("scroll", syncDownBtn, { passive: true });

btnDown.addEventListener("click", () => {
  autoscrollBox.checked = true;
  msgs.scrollTop = msgs.scrollHeight;
  syncDownBtn();
});

let curMsg = null;
let typingEl = null;
let typingSince = 0;
let typingTimer = null;

function startBubble() {
  if (typingEl) typingEl.remove();
  curMsg = addMsg("gord", "");
}

function streamDelta(full) {
  if (!curMsg) startBubble();
  curMsg.querySelector(".msg-body").innerHTML = mdToHtml(full);
  scrollBottom();
}

function showTyping() {
  if (!typingEl) {
    typingEl = document.createElement("div");
    typingEl.className = "typing";
    typingEl.innerHTML =
      '<span class="td"></span><span class="td"></span><span class="td"></span>' +
      '<span class="typing-txt">GORD печатает</span>' +
      '<span class="typing-detail"></span>' +
      '<span class="typing-elapsed"></span>';
    msgs.appendChild(typingEl);
  }
  if (!typingSince) typingSince = Date.now();
  if (!typingTimer) {
    typingTimer = setInterval(() => {
      const el = typingEl && typingEl.querySelector(".typing-elapsed");
      if (!el) return;
      const s = Math.floor((Date.now() - typingSince) / 1000);
      el.textContent = ` · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }, 1000);
  }
  scrollBottom();
}

function toolLabel(ev) {
  const t = ev.tool || "";
  const args = String(ev.args || ev.preview || "").replace(/\s+/g, " ").trim();
  return t + (args ? ": " + args.slice(0, 60) : "");
}

function updateTypingDetail(sid, label) {
  if (!isActive(sid)) return;
  showTyping();
  const el = typingEl && typingEl.querySelector(".typing-detail");
  if (el) el.textContent = label ? ` · ${label}` : "";
}

function finishTyping() {
  if (typingTimer) { clearInterval(typingTimer); typingTimer = null; }
  typingSince = 0;
  if (typingEl) { typingEl.remove(); typingEl = null; }
}

function finishBubble() { curMsg = null; }

/* ---------------------------------------------------------- sessions */

function groupLabel(iso) {
  const d = iso ? iso.slice(0, 10) : "";
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  if (!d) return "Ранее";
  if (d === today) return "Сегодня";
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  const yest = `${y.getFullYear()}-${pad(y.getMonth() + 1)}-${pad(y.getDate())}`;
  if (d === yest) return "Вчера";
  const mon = new Date(now);
  mon.setDate(now.getDate() - ((now.getDay() + 6) % 7));  // Monday
  const week = `${mon.getFullYear()}-${pad(mon.getMonth() + 1)}-${pad(mon.getDate())}`;
  return d >= week ? "На этой неделе" : "Ранее";
}

function sessionItem(s) {
  const wrap = document.createElement("div");
  wrap.className = "session" + (s.current ? " current" : "");
  wrap.innerHTML =
    `<div class="s-row">
       <div class="s-cols">
         <div class="s-name">${busyFor(s.id) && s.id !== state.session
             ? '<span class="s-busy-dot" title="работает прямо сейчас"></span>' : ""}${esc(s.title)}</div>
         <div class="s-time">${busyFor(s.id) && s.id !== state.session
             ? "работает · " : ""}${esc(s.when)} · ${s.count} сообщ.</div>
       </div>
       <div class="s-btns">
         <button class="s-rename" title="переименовать">✎</button>
         <button class="s-del" title="удалить этот чат">✕</button>
       </div>
     </div>`;
  wrap.addEventListener("click", (e) => {
    if (e.target.closest(".s-del") || e.target.closest(".s-rename")) return;
    if (s.id === state.session) return;
    openSession(s.id);
  });
  wrap.querySelector(".s-rename").addEventListener("click", async () => {
    const title = prompt("Название чата:", s.title);
    if (!title) return;
    await post("/api/session", { action: "rename", sid: s.id, title });
  });
  wrap.querySelector(".s-del").addEventListener("click", async () => {
    if (!confirm(`Удалить чат «${s.id}» (${s.count} сообщений)? Это действие необратимо.`)) return;
    await post("/api/session", { action: "delete", sid: s.id });
    delete chatBuf[s.id];
    if (s.id === state.session) {
      msgs.innerHTML = "";
      curMsg = typingEl = null;
      state.started = false;
      $("#home").classList.remove("hidden");
    }
  });
  return wrap;
}

let _sessionsSig = "";

function renderSessions() {
  const list = $("#session-list");
  // diff guard: the server pushes "sessions" after every turn/busy flip in
  // EVERY chat; rebuilding 40 DOM rows each time is wasted work when the
  // payload didn't change (busy dot is rendered via .sess-busy class below,
  // so a same-payload skip is always safe).
  const sig = JSON.stringify(state.sessions);
  if (sig === _sessionsSig) return;
  _sessionsSig = sig;
  list.innerHTML = "";
  const q = ($("#session-filter") ? $("#session-filter").value : "").trim().toLowerCase();
  const match = (s) => !q || s.title.toLowerCase().includes(q) || s.id.toLowerCase().includes(q);
  const groups = {};
  (state.sessions || []).forEach((s) => {
    if (!match(s)) return;
    const g = groupLabel(s.last_at);
    (groups[g] = groups[g] || []).push(s);
  });
  ["Сегодня", "Вчера", "На этой неделе", "Ранее"].forEach((g) => {
    const items = groups[g];
    if (!items || !items.length) return;
    const h = document.createElement("div");
    h.className = "sess-group";
    h.textContent = g;
    list.appendChild(h);
    items.forEach((s) => list.appendChild(sessionItem(s)));
  });
  if (!list.children.length) {
    const e = document.createElement("div");
    e.className = "empty-hint";
    e.textContent = q ? "ничего не найдено" : "чатов ещё нет";
    list.appendChild(e);
  }
}

if ($("#session-filter")) {
  $("#session-filter").addEventListener("input", debounce(renderSessions, 150));
}

async function openSession(sid) {
  closeHome();
  if (sid !== state.session) await post("/api/session", { action: "switch", sid });
  state.session = sid;
  const b = bufFor(sid);
  if (b.items.length && !b.dropped) { renderBuf(sid); return; }
  const wasDropped = b.dropped;
  b.items = [];
  b.dropped = false;
  msgs.innerHTML = "";
  curMsg = typingEl = null;
  try {
    const r = await fetch("/api/history?sid=" + encodeURIComponent(sid));
    const data = await r.json();
    (data.rows || []).forEach((row) => {
      const when = fmtWhen(row.when);
      b.items.push({ kind: "msg", who: row.role === "user" ? "user" : "gord",
                     html: mdToHtml(row.content), when });
      addMsg(row.role === "user" ? "user" : "gord", mdToHtml(row.content), when);
    });
    if (wasDropped) {
      addEvent("— ранние события чата скрыты (буфер переполнен) · полная история в state.db — ищи во вкладке «Поиск»");
    }
    if (data.live_full && busyFor(sid)) {
      // the turn is still streaming in this chat: seed the buffer with its
      // accumulated reply (RAW text — renderItem/streamTo convert via
      // mdToHtml, so re-renders and deltas stay consistent) so switching
      // back mid-turn shows it and the next SSE delta updates the SAME
      // bubble instead of wiping it and waiting for history
      b.items.push({ kind: "stream", html: data.live_full });
      renderItem(b.items[b.items.length - 1]);
    }
  } catch (_) {}
  setBusyUI(sid);
  // the turn may be running in this chat while the user was elsewhere:
  // bring back the typing indicator + the exact tool it works on
  if (busyFor(sid) && lastToolBySid[sid]) {
    showTyping();
    updateTypingDetail(sid, lastToolBySid[sid]);
  }
}

function fmtWhen(ts) {
  if (!ts) return "";
  const m = String(ts).match(/^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})/);
  return m ? m[2] : String(ts).slice(0, 16);
}

function closeHome() {
  state.started = true;
  $("#home").classList.add("hidden");
}

async function switchSession(sid) {
  if (sid === state.session) return;
  await post("/api/session", { action: "switch", sid });
}

$("#btn-new").addEventListener("click", async () => {
  await post("/api/session", { action: "new" });
  msgs.innerHTML = "";
  curMsg = typingEl = null;
  closeHome();
  addEvent("— новая сессия");
});

$("#btn-home-new").addEventListener("click", () => $("#btn-new").click());

$("#btn-home-continue").addEventListener("click", () => {
  const s = (state.sessions || []).find((x) => x.current) || (state.sessions || [])[0];
  if (s) openSession(s.id);
  else $("#btn-new").click();
});

$("#btn-clear-chat").addEventListener("click", async () => {
  if (!state.started && !msgs.children.length) return;
  if (!confirm("Очистить этот чат (история останется в state.db)?")) return;
  await post("/api/session", { action: "clear" });
  chatBuf[state.session] = { items: [], stream: null };
  msgs.innerHTML = "";
  curMsg = typingEl = null;
  addEvent("— чат очищен");
});

/* ------------------------------------------------------------ model */

function fillProviderSelect(sel) {
  const provs = (state.model && state.model.providers) || [];
  sel.innerHTML = "";
  const cur = state.model ? state.model.provider : "";
  if (!provs.includes(cur)) provs.unshift(cur);
  provs.filter(Boolean).forEach((p) => {
    const o = document.createElement("option");
    o.value = p;
    o.textContent = p;
    sel.appendChild(o);
  });
  sel.value = cur;
}

function fillModelSelect(sel, model, smallOnly) {
  sel.innerHTML = "";
  const m = state.model || { catalog: {} };
  const prov = m.provider;
  const ids = m.catalog[prov] || [];
  const active = smallOnly ? m.small_model : m.model;
  const list = smallOnly
    ? [active, ...ids.filter((x) => x !== active)].slice(0, 200)
    : [active, ...ids.filter((x) => x !== active)];
  list.forEach((id) => {
    const o = document.createElement("option");
    o.value = id;
    o.textContent = id.length > 48 ? id.slice(0, 45) + "…" : id;
    o.title = id;
    sel.appendChild(o);
  });
  if (sel === $("#set-model") || sel === $("#home-model")) {
    sel.value = active;
    const full = document.createElement("option");
    full.value = "§custom";
    full.textContent = "— ввести своё название —";
    sel.appendChild(full);
  } else {
    sel.value = active;
  }
}

/* ---------------------------------------------------- system info block */

let _sysTimer = null;

async function loadSystemInfo() {
  try {
    const [h, st] = await Promise.all([
      fetch("/api/health").then((r) => r.json()),
      fetch("/api/state").then((r) => r.json()).catch(() => ({})),
    ]);
    $("#sys-version").textContent = h.version || "—";
    $("#sys-python").textContent = h.python ? "Python " + h.python : "—";
    $("#sys-platform").textContent = h.platform || "—";
    $("#sys-platform").title = h.platform || "";
    $("#sys-db").innerHTML = h.db
      ? '<span class="sys-ok">OK (SQLite)</span>'
      : '<span class="sys-bad">недоступна</span>';
    $("#sys-sessions").textContent = String(h.sessions_total ?? "—");
    $("#sys-model").textContent =
      `${st.model || h.model || "?"} · ${st.small_model || h.small_model || "?"}`;
    $("#sys-key").textContent = h.key_set
      ? `задан (${h.key_env})`
      : `НЕ задан (${h.key_env}) — вкладка выше`;
    const m = Math.floor((h.uptime_s || 0) / 60);
    $("#sys-uptime").textContent = "аптайм " + (m >= 60
      ? `${Math.floor(m / 60)} ч ${m % 60} мин`
      : `${m} мин`);
    if (!_sysTimer) {
      _sysTimer = setInterval(() => {
        if (document.hidden ||
            !$("#pane-settings") || !$("#pane-settings").classList.contains("active")) return;
        loadSystemInfo();
      }, 30000);
    }
  } catch (_) {}
}

async function loadModelInfo() {
  try {
    const r = await fetch("/api/model");
    state.model = await r.json();
    ["#home-provider", "#set-provider"].forEach((s) => fillProviderSelect($(s)));
    ["#home-model", "#set-model"].forEach((s) => fillModelSelect($(s), null, false));
    fillModelSelect($("#set-small"), null, true);
    fillModelSelect($("#quick-model"), null, false);
    $("#env-path").textContent = state.model.env_path;
    $("#home-path").textContent = state.model.home;
    renderModelChips();
    renderCheckStatus();
    loadKeyInfo();
    if (!state.model.checked && !state.model.check.running) startModelCheck();
  } catch (_) {}
}

function renderCheckStatus() {
  const c = state.model && state.model.check;
  const el = $("#check-status");
  if (!c) return;
  if (c.running) {
    el.textContent = `проверяю… ${c.done}/${c.total} (живых: ${c.up})`;
    el.classList.add("primary");
  } else if (c.total) {
    el.textContent = `проверено: ${c.up} живых из ${c.total}`;
    el.classList.remove("primary");
  } else {
    el.textContent = "не проверено — меню покажет всё";
    el.classList.remove("primary");
  }
}

const KEY_HINTS = {
  "DASHSCOPE_API_KEYS": "DashScope: создай ключ на bailian.console.aliyun.com (вкладка API-KEY). Бесплатные модели qwen-серии.",
  "OPENROUTER_API_KEY": "OpenRouter: openrouter.ai → Keys. Один ключ на сотни моделей, есть бесплатные.",
  "ANTHROPIC_API_KEY": "Anthropic: console.anthropic.com → API Keys. Модели Claude.",
  "GEMINI_API_KEY": "Google AI Studio: aistudio.google.com → Get API key. Модели Gemini.",
  "DEEPSEEK_API_KEY": "DeepSeek: platform.deepseek.com → API Keys.",
  "OPENAI_API_KEY": "OpenAI: platform.openai.com → API keys.",
};

async function loadKeyInfo() {
  try {
    const r = await fetch("/api/key");
    const k = await r.json();
    $("#key-status").textContent = k.set ? `ключ задан (${k.env})` : `ключ не задан (${k.env})`;
    $("#key-hint").textContent = KEY_HINTS[k.env] || "";
    renderHomeTips(!!k.set);
  } catch (_) {}
}

$("#btn-key-save").addEventListener("click", async () => {
  const value = $("#set-key").value.trim();
  if (!value) {
    $("#key-status").textContent = "вставь ключ в поле выше";
    return;
  }
  $("#key-status").textContent = "сохраняю…";
  const r = await post("/api/key", { value });
  if (r && r.set) {
    $("#key-status").textContent = r.text;
    $("#set-key").value = "";
    state.model = { ...state.model, ...r };
    renderHomeTips(true);
    toast("Ключ сохранён — GORD готов к работе", "ok");
  } else {
    $("#key-status").textContent = (r && r.text) || (r && r.error) || "ошибка";
  }
});

$("#btn-model-check").addEventListener("click", () => {
  startModelCheck();
  $("#check-status").textContent = "запускаю…";
});

async function startModelCheck() {
  try {
    const r = await fetch("/api/model/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await r.json();
    if (data.ok) $("#check-status").textContent = data.text;
  } catch (_) {}
}

function renderModelChips() {
  const m = state.model;
  if (!m) return;
  $("#model-chip").textContent = m.model;
  $("#model-chip").classList.add("primary");
  $("#quick-model").value = m.model;
}

async function applyModel(provider, model, small) {
  $("#model-status").textContent = "применяю…";
  $("#set-status").textContent = "применяю…";
  const r = await post("/api/model", { provider, model, small });
  if (r && r.provider) {
    state.model = { provider: r.provider, model: r.model, small_model: r.small_model,
                    env_path: r.env_path, home: r.home, pinned: r.pinned,
                    providers: r.providers, catalog: r.catalog };
    renderModelChips();
    toast(`Модель применена: ${r.model}`, "ok");
  }
  const txt = (r && r.text) || "ошибка";
  $("#model-status").textContent = txt;
  $("#set-status").textContent = txt;
}

$("#btn-home-apply").addEventListener("click", () =>
  applyModel($("#home-provider").value, $("#home-model").value === "§custom"
    ? prompt("Название модели:") || state.model.model : $("#home-model").value));

$("#btn-set-apply").addEventListener("click", () =>
  applyModel($("#set-provider").value,
    $("#set-model").value === "§custom" ? prompt("Название модели:") || state.model.model : $("#set-model").value,
    $("#set-small").value));

$("#quick-model").addEventListener("change", () => {
  if (!$("#quick-model").value || state.model.provider) {
    applyModel(state.model.provider, $("#quick-model").value === "§custom"
      ? prompt("Название модели:") || state.model.model : $("#quick-model").value, "");
  }
});

/* ---------------------------------------------------------- usage */

let _luTimer = 0;
async function loadUsage() {
  if (_luTimer) return;
  _luTimer = setTimeout(() => { _luTimer = 0; }, 5000);
  try {
    const r = await fetch("/api/usage");
    const u = await r.json();
    state.usage = u;
    $("#usage-chip").textContent = `токены: ${fmtNum(u.today_in + u.today_out)} сегодня / ${fmtNum(u.in + u.out)} всего`;
    $("#usage-line").textContent = `${fmtNum(u.in)} входа + ${fmtNum(u.out)} выхода · ${u.rows} ходов (сегодня: ${fmtNum(u.today_in)} + ${fmtNum(u.today_out)})`;
  } catch (_) {}
}

function fmtNum(n) {
  if (n >= 1000000) return (n / 1000000).toFixed(1) + "M";
  if (n >= 1000) return (n / 1000).toFixed(1) + "k";
  return String(n);
}

/* ---------------------------------------------------------- tasks */

async function loadTasks() {
  try {
    const r = await fetch("/api/tasks");
    const data = await r.json();
    renderTasks(data.tasks || []);
  } catch (_) {}
}

function renderTasks(tasks) {
  const box = $("#tasks-list");
  box.innerHTML = "";
  if (!tasks.length) {
    box.innerHTML = emptyState("tasks", "Задач нет",
      "Попроси GORD сделать что-то большое — он сам распишет план на шаги и будет отмечать прогресс.");
    return;
  }
  tasks.forEach((t) => {
    const row = document.createElement("div");
    row.className = "task-row" + (t.status === "done" ? " done" : "");
    const label = { todo: "в очереди", in_progress: "выполняю", done: "готово", blocked: "застряло" }[t.status] || t.status;
    row.innerHTML =
      `<div class="t-id">#${esc(String(t.id))}</div>
       <div class="t-main">
         <div class="t-title">${esc(t.title || "")}</div>
         ${t.detail ? `<div class="t-detail">${esc(String(t.detail).slice(0, 300))}</div>` : ""}
         <div class="t-meta">${esc(t.created || "")}</div>
       </div>
       <div class="t-actions">
         <select class="select t-status" title="статус">
           <option value="todo" ${t.status === "todo" ? "selected" : ""}>в очереди</option>
           <option value="in_progress" ${t.status === "in_progress" ? "selected" : ""}>выполняю</option>
           <option value="done" ${t.status === "done" ? "selected" : ""}>готово</option>
           <option value="blocked" ${t.status === "blocked" ? "selected" : ""}>застряло</option>
         </select>
         <button class="s-del t-del" title="удалить">✕</button>
       </div>`;
    row.querySelector(".t-status").addEventListener("change", async (e) => {
      await post("/api/tasks", { action: "set", id: t.id, status: e.target.value });
      loadTasks();
    });
    row.querySelector(".t-del").addEventListener("click", async () => {
      await post("/api/tasks", { action: "del", id: t.id });
      loadTasks();
    });
    box.appendChild(row);
  });
}

$("#btn-task-add").addEventListener("click", async () => {
  const title = $("#task-title").value.trim();
  if (!title) { $("#tasks-status").textContent = "введи название"; return; }
  $("#tasks-status").textContent = "добавляю…";
  const r = await post("/api/tasks", { action: "add", title });
  $("#task-title").value = "";
  $("#tasks-status").textContent = (r && r.text) || "ошибка";
  loadTasks();
  if (r && r.ok) toast("Задача добавлена", "ok");
});
$("#task-title").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btn-task-add").click(); });

/* ------------------------------------------------ tasks mini-panel (chat) */

let tpCache = [];
let tpTimer = 0;

async function refreshTasksMini(throttle) {
  if (throttle) {
    if (tpTimer) return;
    tpTimer = setTimeout(() => { tpTimer = 0; }, 4000);
  }
  try {
    const r = await fetch("/api/tasks");
    const data = await r.json();
    tpCache = data.tasks || [];
    renderTasksMini();
  } catch (_) {}
}

function renderTasksMini() {
  const list = $("#tp-list");
  if (!list) return;
  const open = tpCache.filter((t) => t.status !== "done");
  const doneCount = tpCache.length - open.length;
  if (!tpCache.length) {
    list.innerHTML = '<div class="tp-empty">Задач пока нет. Дай GORD многошаговую просьбу — он сам распишет план сюда.</div>';
    return;
  }
  const label = { todo: "в очереди", in_progress: "выполняю", done: "готово", blocked: "застряло" };
  const rows = open.slice(0, 10).map((t) =>
    `<div class="tp-item${t.status === "in_progress" ? " run" : ""}">
       <div class="tp-title">${esc(t.title || "")}</div>
       <div class="tp-status">#${esc(String(t.id))} — ${label[t.status] || t.status}</div>
     </div>`).join("");
  const tail = open.length > 10 ? `<div class="tp-empty">+ ещё ${open.length - 10}… (вкладка «Задачи»)</div>` : "";
  const doneRow = doneCount ? `<div class="tp-empty">✓ готово: ${doneCount}</div>` : "";
  list.innerHTML = rows + tail + doneRow;
}

$("#btn-tasks-panel").addEventListener("click", () => {
  const panel = $("#tasks-panel");
  panel.classList.toggle("hidden");
  localStorage.setItem("tp_visible", panel.classList.contains("hidden") ? "0" : "1");
  refreshTasksMini();
});
$("#btn-tp-refresh").addEventListener("click", () => refreshTasksMini());
document.addEventListener("DOMContentLoaded", () => {
  if (localStorage.getItem("tp_visible") === "1") {
    $("#tasks-panel").classList.remove("hidden");
  }
  refreshTasksMini();
});

const EMPTY_ICONS = {
  search: '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
  tasks: '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>',
  agents: '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/></svg>',
  skills: '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>',
};

function emptyState(icon, title, sub) {
  return `<div class="empty-state">${EMPTY_ICONS[icon] || EMPTY_ICONS.tasks}` +
    `<div class="es-title">${esc(title)}</div>` +
    (sub ? `<div class="es-sub">${esc(sub)}</div>` : "") + `</div>`;
}

/* ---------------------------------------------------------- search */

$("#btn-search").addEventListener("click", doSearch);
$("#search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
$("#search-input").addEventListener("input", debounce(() => {
  if ($("#search-input").value.trim().length >= 2) doSearch();
}, 250));

function debounce(fn, ms) {
  let t = 0;
  return () => { clearTimeout(t); t = setTimeout(fn, ms); };
}

async function doSearch() {
  const q = $("#search-input").value.trim();
  const out = $("#search-results");
  if (!q) { out.innerHTML = ""; return; }
  out.innerHTML = '<div class="empty-state" style="padding:18px"><div class="es-sub">ищу…</div></div>';
  try {
    const r = await fetch("/api/search?q=" + encodeURIComponent(q));
    const data = await r.json();
    const res = data.results || [];
    out.innerHTML = "";
    if (!res.length) {
      out.innerHTML = emptyState("search", "Ничего не нашлось",
        `По «${q}» нет результатов ни в чатах GORD, ни в архиве opencode. Попробуй короче или иначе.`);
      return;
    }
    res.forEach((hit) => {
      const div = document.createElement("div");
      div.className = "result";
      div.innerHTML =
        `<div class="r-head">
           <span class="r-src">${hit.source === "gord" ? "GORD" : "opencode"}</span>
           <span class="r-sid">${esc(hit.sid || "")}</span>
           <span class="r-when">${esc(hit.when || "")}</span>
         </div>` +
        (hit.snippet ? `<div class="r-snip">${esc(hit.snippet)}</div>` : "");
      div.addEventListener("click", () => {
        if (hit.source === "gord") {
          $("#tabs").querySelector('[data-tab="chat"]').click();
          openSession(hit.sid);
        } else {
          div.querySelector(".r-snip").textContent =
            "архив opencode — открывается только из сайдбара GORD по другим сессиям";
        }
      });
      out.appendChild(div);
    });
  } catch (_) { out.innerHTML = '<div class="empty-hint">ошибка поиска</div>'; }
}

/* ---------------------------------------------------------- memory */

let memFiles = [];

async function loadMemory() {
  try {
    const r = await fetch("/api/memory");
    const data = await r.json();
    memFiles = data.files || [];
    const nav = $("#memory-files");
    nav.innerHTML = "";
    memFiles.forEach((f) => {
      const b = document.createElement("button");
      b.className = "mem-file" + (f.name === "SOUL.md" ? " active" : "");
      b.textContent = `${f.name} (${Math.round(f.size / 1024)}кб)`;
      b.addEventListener("click", () => {
        nav.querySelectorAll(".mem-file").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        $("#memory-content").textContent = f.content || "(файл пуст)";
      });
      nav.appendChild(b);
    });
    if (memFiles.length) {
      $("#memory-files .mem-file.active").click();
    }
  } catch (_) {}
}

$("#btn-memory-save").addEventListener("click", async () => {
  const file = $("#memory-files .mem-file.active");
  const text = $("#memory-note").value.trim();
  if (!file || !text) { $("#memory-status").textContent = "выбери файл и напиши что-нибудь"; return; }
  const r = await post("/api/memory", { file: file.textContent.split(" ")[0], text });
  $("#memory-status").textContent = (r && r.text) || "ошибка";
  $("#memory-note").value = "";
  loadMemory();
  if (r && r.ok) toast("Файл памяти дополнен", "ok");
});

/* ---------------------------------------------------------- skills */

async function loadSkills() {
  try {
    const r = await fetch("/api/skills");
    const data = await r.json();
    const box = $("#skill-list");
    box.innerHTML = "";
    if (!(data.skills || []).length) {
      box.innerHTML = emptyState("skills", "Скиллов пока нет",
        "Скиллы — процедурная память GORD в skills/<имя>/SKILL.md. Добавишь — появятся здесь.");
      return;
    }
    (data.skills || []).forEach((s) => {
      const card = document.createElement("button");
      card.className = "skill-card";
      card.innerHTML =
        `<div class="s-title">${esc(s.name)}</div>` +
        `<div class="s-desc">${esc(s.description || "—")}</div>` +
        `<div class="s-size">${s.size} симв. · SKILL.md</div>`;
      card.addEventListener("click", () => showSkill(s));
      box.appendChild(card);
    });
  } catch (_) {}
}

function showSkill(s) {
  $("#skill-list").classList.add("hidden");
  $("#skill-detail").classList.remove("hidden");
  $("#skill-name").textContent = s.name;
  $("#skill-content").textContent = s.content || "";
}

$("#btn-skill-back").addEventListener("click", () => {
  $("#skill-detail").classList.add("hidden");
  $("#skill-list").classList.remove("hidden");
});

/* ---------------------------------------------------------- terminal */

$("#btn-term-run").addEventListener("click", runTerm);
$("#term-input").addEventListener("keydown", (e) => { if (e.key === "Enter") runTerm(); });
$("#btn-term-stop").addEventListener("click", () => post("/api/term/stop"));

function runTerm() {
  const cmd = $("#term-input").value;
  if (!cmd.trim()) return;
  $("#term-input").value = "";
  post("/api/term", { cmd });
}

function termLine(line) {
  const pre = $("#term-lines");
  if (pre.textContent === "$ команда появится здесь…") pre.textContent = "";
  pre.textContent += line + "\n";
  pre.scrollTop = pre.scrollHeight;
}

/* ------------------------------------------------------------ agents */

async function refreshAgents() {
  try {
    const r = await fetch("/api/agents");
    const data = await r.json();
    state.agents = data.agents || [];
    renderAgents();
  } catch (_) {}
}

function renderAgents() {
  const box = $("#agent-cards");
  box.innerHTML = "";
  if (!state.agents.length) {
    box.innerHTML = emptyState("agents", "Нет зарегистрированных агентов",
      "Добавь процессы в .waku/aggregators.json — и они появятся здесь со статусами и кнопками.");
    return;
  }
  state.agents.forEach((a) => {
    const card = document.createElement("div");
    card.className = "agent-card";
    const up = a.status === "UP";
    const down = a.status.startsWith("DOWN");
    const dot = up ? "up" : down ? "down" : "probe";
    const cmd = a.command ? `<div class="a-cmd">${esc(a.command)}</div>` : "";
    card.innerHTML =
      `<h3><span class="status-dot ${dot}"></span>${esc(a.name)}</h3>` +
      `<div class="a-status">${esc(a.title)} — ${esc(a.status)}${a.pid ? " · pid " + esc(a.pid) : ""}</div>` +
      cmd +
      `<div class="card-btns">
         <button class="btn" data-action="start">Запустить</button>
         <button class="btn" data-action="stop">Остановить</button>
       </div>`;
    card.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const r = await post("/api/agent", { action: btn.dataset.action, name: a.name });
        toast(`Агент ${a.name}: ${btn.dataset.action === "start" ? "запущен" : "остановлен"}`,
          r && r.ok ? "ok" : "err");
      });
    });
    box.appendChild(card);
  });
}

/* ------------------------------------------------------------ ops */

$("#op-cards").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-op]");
  if (!btn) return;
  post("/api/op", {
    op: btn.dataset.op,
    goal: $("#goal-input") ? $("#goal-input").value : "",
  });
  toast("Операция запущена — вывод появится ниже");
});

function opLine(line) {
  const pre = $("#op-lines");
  if (pre.textContent === "$ запусти операцию, чтобы увидеть вывод…") pre.textContent = "";
  pre.textContent += line + "\n";
  pre.scrollTop = pre.scrollHeight;
}

/* ------------------------------------------------------ composer */

const input = $("#input");

function autoGrow() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
}
input.addEventListener("input", autoGrow);

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});

$("#btn-send").addEventListener("click", send);

async function send() {
  const text = input.value.trim();
  const sid = state.session;
  if (!text) return;
  if (busyFor(sid)) {
    // never drop a message silently: the user typed it, they must SEE that
    // it didn't go anywhere, and what to do about it
    addEvent("— GORD ещё отвечает: сообщение не отправлено. Нажми «Остановить», чтобы прервать.");
    return;
  }
  closeHome();
  input.value = "";
  autoGrow();
  addItemTo(sid, { kind: "msg", who: "user", html: mdToHtml(text) });
  showTyping();
  const r = await post("/api/chat", { text, sid });
  if (r && r.command) {
    finishTyping();
    addEvent(`— ${esc(r.command)}`);
  } else if (r && !r.ok) {
    finishTyping();
    addEvent(`— ${esc(r.error)}`);
  }
}

$("#btn-stop").addEventListener("click", () => {
  const btn = $("#btn-stop");
  btn.disabled = true;              // instant feedback: the click was heard
  btn.textContent = "Останавливаю…";
  // stop ALL busy sessions, not just the open one: turns may run in another
  // chat while this window shows something else ("кнопка не работает" fix)
  post("/api/stop", { sid: state.session, all: true }).then((res) => {
    const n = (res && res.stopped && res.stopped.length) || 0;
    btn.textContent = n > 1 ? `Остановлено: ${n}` : "Останавливаю…";
    setTimeout(() => { btn.disabled = false; btn.textContent = "Стоп"; }, 3000);
  });
});

function setBusyUI(sid) {
  const busy = busyFor(sid);
  $("#btn-send").classList.toggle("hidden", busy);
  $("#btn-stop").classList.toggle("hidden", !busy);
  $("#chat-head").classList.toggle("busy", busy);
  if (busy) showTyping(); else finishTyping();
}

function setBusy(sid, busy) {
  state.busySessions[sid] = busy;
  if (busy) {
    _sessionsSig = "";   // busy dot lives in the row markup — force redraw
    renderSessions();    // the sidebar dot: another chat started working
  } else {
    delete lastToolBySid[sid];
    _sessionsSig = "";   // …and its removal too
    renderSessions();
  }
  if (isActive(sid)) setBusyUI(sid);

}

/* --------------------------------------------------------- monitor */

let _monBusy = false;

async function loadMonitor() {
  if (_monBusy) return;
  _monBusy = true;
  try {
    const r = await fetch("/api/monitor");
    const data = await r.json();
    renderMonitor(data.sessions || [], data.model || "", data.provider || "");
  } catch (_) {}
  _monBusy = false;
}

function renderMonitor(rows, model, provider) {
  const grid = $("#mon-grid");
  if (!grid) return;
  grid.innerHTML = "";
  rows.forEach((s) => {
    const card = document.createElement("button");
    card.className = "mon-card" + (s.busy ? " busy" : "") + (s.current ? " current" : "");
    card.title = "открыть чат";
    const who = s.who === "user" ? "ты" : "GORD";
    const preview = s.busy
      ? `<span class="mon-typing"><i></i><i></i><i></i> работает…</span>`
      : esc(s.preview || "пусто");
    card.innerHTML =
      `<div class="mon-head">` +
      `<span class="mon-dot"></span>` +
      `<span class="mon-title">${esc(s.title)}</span>` +
      `<span class="mon-when">${esc(s.when)}</span>` +
      `</div>` +
      `<div class="mon-preview">${preview}</div>` +
      `<div class="mon-foot"><span>${s.busy ? "работает" : "спит"}</span>` +
      `<span>${who} · ${s.count} сообщ.</span></div>`;
    card.addEventListener("click", async () => {
      document.querySelector('[data-tab="chat"]').click();
      openSession(s.id);
    });
    grid.appendChild(card);
  });
  if (!rows.length) {
    grid.innerHTML = '<div class="empty-hint">чатов ещё нет — напиши что-нибудь в Чате</div>';
  }
}

/* live refresh while the tab is open and the window is visible; one fetch
   at a time (a background/hidden window must not poll for nothing) */
setInterval(() => {
  if (document.hidden) return;
  if ($("#pane-monitor") && $("#pane-monitor").classList.contains("active")) loadMonitor();
}, 3000);

async function post(url, body) {
  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    return await r.json();
  } catch (_) {
    return { ok: false, error: "сеть недоступна" };
  }
}

/* ------------------------------------------------------------ SSE */

let sseRetryDelay;

function connectSSE() {
  const es = new EventSource("/api/stream" + (AUTH ? "?" + authQ() : ""));
  es.onmessage = (e) => {
    let ev;
    try { ev = JSON.parse(e.data); } catch (_) { return; }
    handle(ev);
  };
  es.onopen = () => {
    sseRetryDelay = undefined;
    // Resync after ANY (re)connect: events missed during the gap are gone
    // forever — without this a "GORD печатает" indicator could stick or a
    // done/error state never arrive. /api/state restores the truth.
    loadState();
  };
  es.onerror = () => {
    es.close();
    if (sseRetryDelay === undefined) sseRetryDelay = 2000;
    setTimeout(connectSSE, sseRetryDelay);
    sseRetryDelay = Math.min(sseRetryDelay * 1.5, 15000);
  };
}

function handle(ev) {
  const sid = ev.sid || state.session;
  switch (ev.kind) {
    case "busy":
      setBusy(sid, ev.busy);
      break;
    case "pre_call":
      lastToolBySid[sid] = "думает (шаг " + ev.iteration + "/" + ev.max_iterations + ")";
      updateTypingDetail(sid, lastToolBySid[sid]);
      break;
    case "text":
      streamTo(sid, ev.full);
      break;
    case "tool":
      addToolToShell(sid, ev);
      refreshTasksMini(true);
      lastToolBySid[sid] = toolLabel(ev);
      updateTypingDetail(sid, lastToolBySid[sid]);
      addItemTo(sid, { kind: "event", html: `— ${esc(lastToolBySid[sid])}` });
      break;
    case "heartbeat": {
      const hbMin = Math.floor(ev.secs / 60);
      const hbStr = ev.secs < 60
        ? `${ev.secs} сек`
        : `${hbMin} мин ${ev.secs - hbMin * 60} сек`;
      let label = `${ev.tool || "работаю"} · ${hbStr}`;
      if (ev.limit > 0) {
        const lm = Math.floor(ev.limit / 60);
        label += ` / ${lm} мин`;
      }
      if (ev.cmd) label += ` · ${ev.cmd}`;
      lastToolBySid[sid] = label;
      // CRITICAL: never touch the typing indicator of the OPEN chat with
      // events from another sid — the busy chat 1's ticks must not fake a
      // running status in chat 2. Update only its in-memory record (which
      // openSession restores when the user actually returns there).
      if (isActive(sid)) updateTypingDetail(sid, lastToolBySid[sid]);
      break;
    }
    case "reset":
      streamReset(sid);
      if (isActive(sid)) addEvent("— стрим перезапущен (фолбэк), дописываю ответ…");
      break;
    case "gate":
      if (ev.decision === "skip") break;  // skip = instant, no status needed
      lastToolBySid[sid] = "проверяю память…";
      if (isActive(sid)) updateStatusLine(sid);
      break;
    case "consolidation":
      addItemTo(sid, { kind: "event", html: `— память · консолидировано фактов: ${ev.new_facts}` });
      break;
    case "done":
      closeShell(sid);
      flushStreamRender();
      streamDone(sid);
      if (isActive(sid)) finishBubble();
      loadUsage();
      checkAsk();
      break;
    case "stopped":
      closeShell(sid);
      flushStreamRender();
      streamDone(sid);
      if (isActive(sid)) {
        finishBubble();
        addEvent("— остановлено · черновик сохранён, скажи «продолжай»");
      }
      checkAsk();
      break;
    case "error":
      flushStreamRender();
      streamDone(sid);
      if (isActive(sid)) {
        finishBubble();
        addEvent(`— ошибка · ${esc(ev.error)}`);
      }
      break;
    case "sessions":
      state.sessions = ev.sessions || [];
      renderSessions();
      break;
    case "session_changed":
      loadState();
      break;
    case "agent":
      state.agents = ev.agents || [];
      renderAgents();
      break;
    case "model_changed":
      if (state.model) {
        state.model.provider = ev.provider;
        state.model.model = ev.model;
        state.model.small_model = ev.small_model;
        renderModelChips();
        loadModelInfo();
      }
      break;
    case "model_check":
      if (state.model) state.model.check = ev;
      renderCheckStatus();
      break;
    case "model_check_done":
      if (state.model) {
        state.model.check = ev;
        state.model.checked = true;
      }
      renderCheckStatus();
      loadModelInfo();
      break;
    case "op_line":
      opLine(ev.line);
      break;
    case "op_done":
      opLine(`[exit ${ev.code}]`);
      break;
    case "term_line":
      termLine(ev.line);
      break;
    case "term_done":
      termLine(`[exit ${ev.code}]`);
      break;
  }
}

/* ----------------------------------------------- ask_user (модалка) */

let _askId = null;

let _caLast = 0;
function checkAsk() {
  const now = Date.now();
  if (now - _caLast < 2000) return;
  _caLast = now;
  fetch("/api/ask")
    .then((r) => r.json())
    .then((a) => {
      if (a && a.status === "pending") showAsk(a);
    })
    .catch(() => {});
}

function showAsk(a) {
  _askId = a.id;
  const ov = document.getElementById("ask-overlay");
  document.getElementById("ask-text").textContent = a.question || "";
  const opts = document.getElementById("ask-options");
  opts.innerHTML = "";
  (a.options || []).forEach((o) => {
    const b = document.createElement("button");
    b.className = "btn ask-opt";
    b.textContent = o;
    b.onclick = () => submitAsk(o);
    opts.appendChild(b);
  });
  document.getElementById("ask-input").value = "";
  ov.classList.remove("hidden");
}

function submitAsk(answer) {
  const text = (answer || document.getElementById("ask-input").value || "").trim();
  if (!_askId) return;
  const id = _askId;
  _askId = null;
  document.getElementById("ask-overlay").classList.add("hidden");
  if (!text) return;
  post("/api/ask", { id, answer: text }).catch(() => {});
}

document.getElementById("ask-send").onclick = () => submitAsk("");
document.getElementById("ask-cancel").onclick = () => {
  _askId = null;
  document.getElementById("ask-overlay").classList.add("hidden");
};
document.getElementById("ask-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    submitAsk("");
  }
});

/* ------------------------------------------------------------ boot */

document.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  if (!mod || e.altKey) return;
  const digit = parseInt(e.key, 10);
  if (digit >= 1 && digit <= 9) {
    const tab = document.querySelectorAll(".tab")[digit - 1];
    if (tab) { tab.click(); e.preventDefault(); }
    return;
  }
  const k = e.key.toLowerCase();
  if (k === "k") {  // Ctrl+K: jump to search
    const tab = document.querySelector('[data-tab="search"]');
    if (tab) tab.click();
    $("#search-input").focus();
    e.preventDefault();
  } else if (k === "l") {  // Ctrl+L: chat composer
    const tab = document.querySelector('[data-tab="chat"]');
    if (tab) tab.click();
    $("#input").focus();
    e.preventDefault();
  } else if (k === "n") {  // Ctrl+N: new chat
    $("#btn-new").click();
    e.preventDefault();
  }
});

$("#btn-health").addEventListener("click", async () => {
  $("#health-status").textContent = "проверяю…";
  try {
    const r = await fetch("/api/health");
    const h = await r.json();
    const up = `${Math.floor(h.uptime_s / 60)} мин работы`;
    const db = h.db ? "БД ок" : "БД В ПРОБЛЕМЕ";
    const key = h.key_set ? "ключ задан" : "ключ не задан";
    $("#health-status").textContent = `${up} · ${db} · ${h.model} · ${key}`;
    $("#health-status").classList.toggle("primary", h.db && h.key_set);
  } catch (_) {
    $("#health-status").textContent = "овер недоступен";
  }
});

function renderHomeTips(keySet) {
  const box = $("#home-tips");
  if (!box) return;
  const tips = [];
  if (!keySet) {
    tips.push({ warn: true, text: "API-ключ не задан — GORD не сможет отвечать.",
                action: "Открыть настройки", on: () => document.querySelector('[data-tab="settings"]').click() });
  }
  if (state.model && state.model.checked && state.model.check && state.model.check.up === 0) {
    tips.push({ warn: true, text: "Проверка моделей не нашла живых — попробуй другой провайдер или ключ.",
                action: "Проверить", on: () => startModelCheck() });
  }
  box.innerHTML = tips.map((t) =>
    `<div class="home-tip${t.warn ? " warn" : ""}"><span class="tip-dot"></span>` +
    `<span>${esc(t.text)}</span><button>${esc(t.action)}</button></div>`).join("");
  tips.forEach((t, i) => {
    const btn = box.querySelectorAll(".home-tip button")[i];
    btn.addEventListener("click", t.on);
  });
  box.classList.toggle("hidden", tips.length === 0);
}

async function loadState() {
  try {
    const r = await fetch("/api/state");
    const s = await r.json();
    state.session = s.session;
    state.sessions = s.sessions || [];
    state.busySessions = s.busy_sessions || {};
    renderSessions();
    if (s.session) setBusyUI(s.session);
    const cur = (state.sessions || []).find((x) => x.current);
    $("#session-label").textContent = "чат: " + (cur && cur.title ? cur.title : s.session);
    if (s.model) {
      $("#model-chip").textContent = s.model;
      $("#model-chip").classList.add("primary");
    }
  } catch (_) {}
}

/* ------------------------------------------------ sidebar status (footer) */

async function refreshSidebarStatus() {
  const dot = $("#st-dot");
  const txt = $("#st-text");
  if (!dot || !txt) return;
  try {
    const r = await fetch("/api/health");
    const h = await r.json();
    const ok = !!(h.db && h.key_set);
    dot.classList.toggle("alive", ok);
    dot.classList.toggle("down", !ok);
    txt.textContent = `${h.model || "модель не задана"} · ${Math.floor((h.uptime_s || 0) / 60)} мин`;
  } catch (_) {
    dot.classList.remove("alive", "down");
    txt.textContent = "сервер недоступен";
  }
}

loadState();
loadModelInfo();
loadUsage();
refreshAgents();
connectSSE();
refreshSidebarStatus();
// agents get live updates via SSE ('agent' events); this interval is only a
// reconnect safety net — every 3s it hammered /api/agents + network probes
setInterval(refreshAgents, 30000);
setInterval(loadUsage, 60000);
setInterval(refreshSidebarStatus, 30000);
$("#input").focus();