/* GORD window logic: tabs, SSE, sessions, chat stream, agents, ops. */

"use strict";

const $ = (sel) => document.querySelector(sel);

const state = {
  busy: false,
  session: "",
  sessions: [],
  agents: [],
};

/* ------------------------------------------------------------ tabs */

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".pane").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    $("#pane-" + tab.dataset.tab).classList.add("active");
  });
});

/* --------------------------------------------------------- markdown */

const esc = (s) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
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
  if (/^\s*>/ .test(line)) return `<blockquote>${inlineMd(line.replace(/^\s*>\s*/, ""))}</blockquote>`;
  if (/^\s*---+$/.test(line.trim())) return "<hr>";
  return `<p>${inlineMd(line)}</p>`;
}

function mdToHtml(text) {
  const lines = String(text).replace(/\r/g, "").split("\n");
  const out = [];
  let inCode = false;
  let codeBuf = [];
  let inList = null;
  for (const raw of lines) {
    if (raw.trim().startsWith("```")) {
      if (inCode) {
        out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
        codeBuf = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) { codeBuf.push(raw); continue; }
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
  if (inCode) out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
  if (inList) out.push(`<${inList}>${listBuf.join("")}</${inList}>`);
  return out.join("");
}
let listBuf = [];

/* ------------------------------------------------------------ chat */

const msgs = $("#msgs");

function addMsg(who, html, when) {
  const el = document.createElement("div");
  el.className = "msg " + (who === "user" ? "user" : "gord");
  el.innerHTML =
    `<div class="msg-head"><span class="msg-who">${who === "user" ? "Вы" : "GORD"}</span>` +
    `<span class="msg-when">${when || new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</span></div>` +
    `<div class="msg-body">${html}</div>`;
  msgs.appendChild(el);
  msgs.scrollTop = msgs.scrollHeight;
  return el;
}

function addEvent(text) {
  const el = document.createElement("div");
  el.className = "event";
  el.innerHTML = text;
  msgs.appendChild(el);
  msgs.scrollTop = msgs.scrollHeight;
  return el;
}

let curMsg = null;       // streaming GORD bubble
let typingEl = null;

function startBubble() {
  if (typingEl) typingEl.remove();
  curMsg = addMsg("gord", "");
}

function streamDelta(full) {
  if (!curMsg) startBubble();
  curMsg.querySelector(".msg-body").innerHTML = mdToHtml(full);
  msgs.scrollTop = msgs.scrollHeight;
}

function showTyping() {
  if (!typingEl) {
    typingEl = document.createElement("div");
    typingEl.className = "typing";
    typingEl.textContent = "GORD печатает…";
    msgs.appendChild(typingEl);
  }
  msgs.scrollTop = msgs.scrollHeight;
}

function finishBubble() {
  curMsg = null;
}

/* ---------------------------------------------------------- sessions */

function renderSessions() {
  const list = $("#session-list");
  list.innerHTML = "";
  state.sessions.forEach((s) => {
    const b = document.createElement("button");
    b.className = "session" + (s.current ? " current" : "");
    b.innerHTML =
      `<div class="s-name">${esc(s.id)}</div>` +
      `<div class="s-time">${esc(s.when)} · ${s.count} сообщ.</div>`;
    b.addEventListener("click", () => switchSession(s.id));
    list.appendChild(b);
  });
}

async function switchSession(sid) {
  if (sid === state.session) return;
  await post("/api/session", { action: "switch", sid });
}

$("#btn-new").addEventListener("click", () => post("/api/session", { action: "new" }));

/* ----------------------------------------------------------- agents */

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
    box.innerHTML = '<div class="empty-hint">Нет зарегистрированных агентов.' +
      ' Добавь их в <code>.waku/aggregators.json</code> — и они появятся здесь.</div>';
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
         <button class="btn" id="ag-${esc(a.name)}" data-action="start">Запустить</button>
         <button class="btn" data-action="stop">Остановить</button>
       </div>`;
    card.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () =>
        post("/api/agent", { action: btn.dataset.action, name: a.name }));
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
  if (!text || state.busy) return;
  input.value = "";
  autoGrow();
  addMsg("user", mdToHtml(text));
  showTyping();
  const r = await post("/api/chat", { text });
  if (r && r.command) {
    finishTyping();
    addEvent(`— ${esc(r.command)}`);
  } else if (r && !r.ok) {
    finishTyping();
    addEvent(`— ${esc(r.error)}`);
  }
}

function finishTyping() {
  if (typingEl) { typingEl.remove(); typingEl = null; }
}

$("#btn-stop").addEventListener("click", () => post("/api/stop"));

function setBusy(busy) {
  state.busy = busy;
  $("#btn-send").classList.toggle("hidden", busy);
  $("#btn-stop").classList.toggle("hidden", !busy);
}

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

function connectSSE() {
  const es = new EventSource("/api/stream");
  es.onmessage = (e) => {
    let ev;
    try { ev = JSON.parse(e.data); } catch (_) { return; }
    handle(ev);
  };
  es.onerror = () => { es.close(); setTimeout(connectSSE, 2000); };
}

function handle(ev) {
  switch (ev.kind) {
    case "busy":
      setBusy(ev.busy);
      break;
    case "turn_start":
      break;
    case "text":
      finishTyping();
      if (!curMsg) startBubble();
      streamDelta(ev.full);
      break;
    case "tool":
      addEvent(`— <code>${esc(ev.text)}</code>`);
      break;
    case "gate":
      addEvent(`— память · ${esc(ev.decision)}${ev.reason ? " — " + esc(String(ev.reason).slice(0, 120)) : ""}`);
      break;
    case "consolidation":
      addEvent(`— память · консолидировано фактов: ${ev.new_facts}`);
      break;
    case "stream_fallback":
      addEvent(`— фолбэк стрима · ${esc(ev.error)}`);
      break;
    case "done":
      finishBubble();
      break;
    case "stopped":
      finishBubble();
      addEvent("— остановлено, частичный ответ не сохранён");
      break;
    case "error":
      finishBubble();
      addEvent(`— ошибка · ${esc(ev.error)}`);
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
    case "op_line":
      opLine(ev.line);
      break;
    case "op_done":
      opLine(`[exit ${ev.code}]`);
      break;
  }
}

/* ------------------------------------------------------------ boot */

async function loadState() {
  try {
    const r = await fetch("/api/state");
    const s = await r.json();
    state.session = s.session;
    state.sessions = s.sessions || [];
    renderSessions();
    setBusy(s.busy);
    if (s.busy) showTyping();
  } catch (_) {}
}

loadState();
refreshAgents();
connectSSE();
setInterval(refreshAgents, 3000);
$("#input").focus();