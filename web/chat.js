const state = {
  token: localStorage.getItem("token") || "",
  cid: localStorage.getItem("cid") || null,
  mode: "bot",
};

const $ = (id) => document.getElementById(id);
const show = (el, on = true) => el.classList.toggle("hidden", !on);

function authHeaders() {
  return { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` };
}

function addMsg(text, who) {
  const div = document.createElement("div");
  div.className = `msg ${who}`;
  div.textContent = text;
  $("messages").appendChild(div);
  $("messages").scrollTop = $("messages").scrollHeight;
  return div;
}

async function login() {
  const r = await fetch("/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: $("email").value, password: $("password").value }),
  });
  if (!r.ok) { alert("登录失败：" + (await r.text()).slice(0, 120)); return; }
  const data = await r.json();
  state.token = data.access_token;
  localStorage.setItem("token", state.token);
  show($("login"), false);
  show($("chat"), true);
  await loadHistory();
}

async function loadHistory() {
  if (!state.cid) return;
  const r = await fetch(`/v1/chat/${state.cid}/messages`, { headers: authHeaders() });
  if (!r.ok) return;
  const items = (await r.json()).items || [];
  for (const m of items) {
    if (m.sender_type === "system") addMsg(m.content, "system");
    else addMsg(m.content, m.sender_type === "user" ? "user" : "assistant");
  }
}

function readStream(streamUrl, target) {
  return fetch(streamUrl, { headers: { Authorization: `Bearer ${state.token}` } }).then(async (resp) => {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
        let event = "message"; let data = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        const payload = JSON.parse(data);
        if (event === "token") target.textContent += payload.text;
        if (event === "done") $("messages").scrollTop = $("messages").scrollHeight;
        if (event === "stage" && payload.stage) $("status").textContent = payload.stage;
      }
    }
  });
}

async function send() {
  const text = $("input").value.trim();
  if (!text) return;
  $("input").value = "";
  addMsg(text, "user");
  const bubble = addMsg("", "assistant");
  const r = await fetch("/v1/chat/messages", {
    method: "POST", headers: authHeaders(),
    body: JSON.stringify({ conversation_id: state.cid, text }),
  });
  if (!r.ok) { bubble.textContent = "发送失败：" + (await r.text()).slice(0, 160); return; }
  const data = await r.json();
  state.cid = data.conversation_id;
  localStorage.setItem("cid", state.cid);
  state.mode = data.mode || "bot";
  $("status").textContent = data.intent || "";
  if (data.mode === "human") {
    $("banner").textContent = "人工客服已接入，请稍候";
    show($("banner"), true);
  }
  if (data.answer) { bubble.textContent = data.answer; return; }
  await readStream(data.stream_url, bubble);
}

async function handoff() {
  if (!state.cid) { alert("先发一条消息"); return; }
  const r = await fetch(`/v1/handoff/${state.cid}/request`, { method: "POST", headers: authHeaders() });
  if (!r.ok) { alert("转人工失败"); return; }
  state.mode = "human";
  $("banner").textContent = "已进入人工队列，请稍候";
  show($("banner"), true);
  addMsg("用户请求人工客服，已进入人工队列。", "system");
}

async function guest() {
  const r = await fetch("/v1/auth/guest", { method: "POST" });
  if (!r.ok) { alert("体验入口暂不可用：" + (await r.text()).slice(0, 120)); return; }
  const data = await r.json();
  state.token = data.access_token;
  state.cid = null;
  localStorage.setItem("token", state.token);
  localStorage.removeItem("cid");
  show($("login"), false);
  show($("chat"), true);
  addMsg("已为你创建独立体验店铺，订单 A1001 / A1003 可直接查询。", "system");
}

$("loginBtn").onclick = login;
$("guestBtn").onclick = guest;
$("sendBtn").onclick = send;
$("handoffBtn").onclick = handoff;
$("input").addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });

if (state.token) {
  show($("login"), false);
  show($("chat"), true);
  if (state.cid) loadHistory();
}
