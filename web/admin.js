const state = { token: localStorage.getItem("token") || "", cid: null };
const $ = (id) => document.getElementById(id);
const show = (el, on = true) => el.classList.toggle("hidden", !on);
const headers = () => ({ "Content-Type": "application/json", Authorization: `Bearer ${state.token}` });

async function guard() {
  const r = await fetch("/v1/me", { headers: headers() });
  if (!r.ok) return false;
  const me = await r.json();
  return ["agent", "supervisor", "admin"].includes(me.role);
}

async function login() {
  const r = await fetch("/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: $("email").value, password: $("password").value }),
  });
  if (!r.ok) { alert("登录失败"); return; }
  state.token = (await r.json()).access_token;
  localStorage.setItem("token", state.token);
  if (!(await guard())) {
    alert("该账号没有工作台权限（需要客服或主管角色）");
    location.href = "/";
    return;
  }
  show($("login"), false); show($("work"), true);
  loadTickets(); loadQueue();
}

async function loadTickets() {
  const r = await fetch("/v1/tickets?limit=50", { headers: headers() });
  const rows = (await r.json()).items || [];
  $("ticketRows").innerHTML = rows.map((t) => `
    <tr><td>${t.order_no}</td><td>${t.status}</td><td>¥${t.amount}</td>
    <td>${t.status === "WAIT_APPROVAL"
      ? `<button data-approve="${t.id}">批准</button>` : ""}</td></tr>`).join("");
  $("ticketRows").querySelectorAll("[data-approve]").forEach((b) => {
    b.onclick = async () => {
      const id = b.getAttribute("data-approve");
      const res = await fetch(`/v1/tickets/${id}/approve`, {
        method: "POST", headers: headers(), body: JSON.stringify({ decision: "approve", note: "" }),
      });
      if (!res.ok) alert("审批失败：" + (await res.text()).slice(0, 120));
      loadTickets();
    };
  });
}

async function loadQueue() {
  const r = await fetch("/v1/handoff/queue", { headers: headers() });
  const rows = (await r.json()).items || [];
  $("queueRows").innerHTML = rows.map((q) => `
    <tr><td>${q.title || q.id.slice(0, 8)}</td><td>${q.msg_count}</td>
    <td><button class="ghost" data-open="${q.id}">查看</button></td></tr>`).join("");
  $("queueRows").querySelectorAll("[data-open]").forEach((b) => {
    b.onclick = () => openConversation(b.getAttribute("data-open"));
  });
}

async function openConversation(cid) {
  state.cid = cid;
  await fetch(`/v1/handoff/${cid}/claim`, { method: "POST", headers: headers() });
  const r = await fetch(`/v1/handoff/${cid}`, { headers: headers() });
  const data = await r.json();
  show($("detail"), true);
  $("detailSummary").textContent = data.summary || "";
  $("detailMsgs").innerHTML = (data.messages || []).map((m) =>
    `<div class="msg ${m.sender_type === "user" ? "user" : "assistant"}">${m.content}</div>`).join("");
  loadQueue();
}

async function reply() {
  if (!state.cid) return;
  const text = $("replyText").value.trim();
  if (!text) return;
  const r = await fetch("/v1/chat/agent-reply", {
    method: "POST", headers: headers(),
    body: JSON.stringify({ conversation_id: state.cid, text }),
  });
  if (!r.ok) { alert("回复失败：" + (await r.text()).slice(0, 120)); return; }
  $("replyText").value = "";
  const d = await (await fetch(`/v1/handoff/${state.cid}`, { headers: headers() })).json();
  $("detailMsgs").innerHTML = (d.messages || []).map((m) =>
    `<div class="msg ${m.sender_type === "user" ? "user" : "assistant"}">${m.content}</div>`).join("");
}

async function resume() {
  if (!state.cid) return;
  await fetch(`/v1/handoff/${state.cid}/resume`, { method: "POST", headers: headers() });
  alert("已交回机器人");
  $("detail").classList.add("hidden");
  loadQueue();
}

$("loginBtn").onclick = login;
$("refreshTickets").onclick = loadTickets;
$("refreshQueue").onclick = loadQueue;
$("replyBtn").onclick = reply;
$("replyText").addEventListener("keydown", (e) => { if (e.key === "Enter") reply(); });
$("resumeBtn").onclick = resume;

if (state.token) {
  guard().then((ok) => {
    if (ok) { show($("login"), false); show($("work"), true); loadTickets(); loadQueue(); }
    else { localStorage.removeItem("token"); }
  });
}
