/* 客服工作台：工单审批 / 会话接管 / 轮询。所有动态内容用 DOM API，禁止 innerHTML。 */
(function () {
  const { api, saveTokens, clear, logout: authLogout, setAuthLost, store, toast, fmtTime, roleLabel } = window.AM;
  const $ = (id) => document.getElementById(id);
  const show = (el, on = true) => el.classList.toggle("hidden", !on);
  const keys = store("admin");
  const STATUS = {
    PENDING: "待处理", WAIT_APPROVAL: "待审批", APPROVED: "已通过",
    REFUNDED: "已退款", REJECTED: "已驳回", REFUND_FAILED: "退款失败",
    EXECUTING: "执行中",
  };
  const state = { role: "", cid: null, ticketId: null, timer: null, polling: false };

  function badge(status) {
    const el = document.createElement("span");
    el.className = `badge ${String(status || "").toLowerCase()}`;
    el.textContent = STATUS[status] || status || "-";
    return el;
  }

  function cell(text) {
    const td = document.createElement("td");
    td.textContent = text ?? "-";
    return td;
  }

  function button(label, cls, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = cls || "ghost";
    b.textContent = label;
    b.addEventListener("click", onClick);
    return b;
  }

  function emptyRow(tbody, cols, text) {
    tbody.replaceChildren();
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = cols;
    td.className = "empty";
    td.textContent = text;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  async function me() {
    const r = await api("admin", "/v1/me");
    if (!r.ok) return null;
    const data = await r.json();
    state.role = data.role;
    $("roleChip").textContent = `${roleLabel(data.role)} · ${data.tenant_id.slice(0, 8)}`;
    return data;
  }

  function enterWork() {
    show($("login"), false);
    show($("work"), true);
    show($("logoutBtn"), true);
    refreshAll();
    if (!state.timer) {
      state.timer = setInterval(refreshAll, 10000);
    }
  }

  async function login() {
    const r = await fetch("/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: $("email").value.trim(), password: $("password").value }),
    });
    if (!r.ok) {
      toast("登录失败，请检查账号密码", "error");
      return;
    }
    saveTokens("admin", await r.json());
    const info = await me();
    if (!info || !["agent", "supervisor", "admin"].includes(info.role)) {
      clear("admin");
      toast("该账号没有工作台权限", "error");
      return;
    }
    enterWork();
  }

  async function refreshAll() {
    if (state.polling) return;
    state.polling = true;
    try {
      await Promise.all([loadTickets(), loadQueue()]);
    } finally {
      state.polling = false;
    }
  }

  async function logout() {
    await authLogout("admin");
    if (state.timer) clearInterval(state.timer);
    state.timer = null;
    state.cid = null;
    show($("work"), false);
    show($("logoutBtn"), false);
    show($("login"), true);
    $("roleChip").textContent = "";
  }

  async function loadTickets() {
    const r = await api("admin", "/v1/tickets?limit=50");
    if (!r.ok) {
      emptyRow($("ticketRows"), 6, "工单加载失败");
      return;
    }
    const rows = (await r.json()).items || [];
    if (!rows.length) {
      emptyRow($("ticketRows"), 6, "暂无工单");
      return;
    }
    const tbody = $("ticketRows");
    tbody.replaceChildren();
    for (const t of rows) {
      const tr = document.createElement("tr");
      tr.appendChild(cell(t.order_no));
      tr.appendChild(cell(t.type));
      const st = document.createElement("td");
      st.appendChild(badge(t.status));
      tr.appendChild(st);
      tr.appendChild(cell(`¥${Number(t.amount).toFixed(2)}`));
      tr.appendChild(cell(fmtTime(t.created_at)));
      const actions = document.createElement("td");
      actions.className = "actions";
      actions.appendChild(button("详情", "ghost", () => openTicket(t.id)));
      if (t.status === "WAIT_APPROVAL" && ["supervisor", "admin"].includes(state.role)) {
        actions.appendChild(button("批准", "", () => decide(t.id, "approve", "")));
        actions.appendChild(button("拒绝", "danger", () => decide(t.id, "reject", "")));
      }
      tr.appendChild(actions);
      tbody.appendChild(tr);
    }
  }

  async function openTicket(id) {
    const r = await api("admin", `/v1/tickets/${id}`);
    if (!r.ok) {
      toast("工单详情加载失败", "error");
      return;
    }
    const t = await r.json();
    state.ticketId = t.id;
    $("tdOrder").textContent = t.order_no || "-";
    $("tdType").textContent = t.type || "-";
    $("tdStatus").replaceChildren(badge(t.status));
    $("tdAmount").textContent = `¥${Number(t.amount).toFixed(2)}`;
    $("tdReason").textContent = t.reason || "-";
    $("tdCreated").textContent = fmtTime(t.created_at);
    const list = $("timeline");
    list.replaceChildren();
    for (const e of t.timeline || []) {
      const li = document.createElement("li");
      li.textContent = `${fmtTime(e.created_at)} ${e.from_state || "-"} → ${e.to_state} (${e.actor || "-"})`;
      list.appendChild(li);
    }
    show($("ticketDetail"), true);
    const canDecide = t.status === "WAIT_APPROVAL" && ["supervisor", "admin"].includes(state.role);
    $("approveBtn").classList.toggle("hidden", !canDecide);
    $("rejectBtn").classList.toggle("hidden", !canDecide);
    $("ticketNote").value = "";
  }

  async function decide(id, decision, note) {
    const r = await api("admin", `/v1/tickets/${id}/approve`, {
      method: "POST",
      json: { decision, note: note || "" },
    });
    if (!r.ok) {
      toast(`操作失败（${r.status}）`, "error");
      return;
    }
    toast(decision === "approve" ? "已批准" : "已驳回", "success");
    show($("ticketDetail"), false);
    loadTickets();
  }

  async function loadQueue() {
    const r = await api("admin", "/v1/handoff/queue");
    if (!r.ok) {
      emptyRow($("queueRows"), 4, "队列加载失败");
      return;
    }
    const rows = (await r.json()).items || [];
    if (!rows.length) {
      emptyRow($("queueRows"), 4, "暂无待接管会话");
      return;
    }
    const tbody = $("queueRows");
    tbody.replaceChildren();
    for (const q of rows) {
      const tr = document.createElement("tr");
      tr.appendChild(cell(q.title || q.id.slice(0, 8)));
      tr.appendChild(cell(q.msg_count ?? 0));
      tr.appendChild(cell(fmtTime(q.handoff_at)));
      const td = document.createElement("td");
      td.appendChild(button("查看", "ghost", () => openConversation(q.id)));
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
  }

  function renderMessages(messages) {
    const box = $("detailMsgs");
    box.replaceChildren();
    for (const m of messages || []) {
      const wrap = document.createElement("div");
      wrap.className = `msg ${m.sender_type === "user" ? "user" : m.sender_type === "system" ? "system" : "assistant"}`;
      const body = document.createElement("div");
      body.className = "msg-body";
      body.textContent = m.content;
      wrap.appendChild(body);
      const meta = document.createElement("div");
      meta.className = "msg-meta";
      meta.textContent = fmtTime(m.created_at);
      wrap.appendChild(meta);
      box.appendChild(wrap);
    }
    box.scrollTop = box.scrollHeight;
  }

  async function openConversation(cid) {
    state.cid = cid;
    const claim = await api("admin", `/v1/handoff/${cid}/claim`, { method: "POST" });
    if (!claim.ok) {
      toast("接管失败，可能已被其他客服接管", "error");
      loadQueue();
      return;
    }
    const r = await api("admin", `/v1/handoff/${cid}`);
    if (!r.ok) {
      toast("会话加载失败", "error");
      return;
    }
    const data = await r.json();
    show($("detail"), true);
    $("detailSummary").textContent = data.summary || "";
    renderMessages(data.messages);
    loadQueue();
  }

  async function reply() {
    if (!state.cid) return;
    const text = $("replyText").value.trim();
    if (!text) return;
    $("replyBtn").disabled = true;
    try {
      const r = await api("admin", "/v1/chat/agent-reply", {
        method: "POST",
        json: { conversation_id: state.cid, text },
      });
      if (!r.ok) throw new Error(String(r.status));
      $("replyText").value = "";
      const d = await api("admin", `/v1/handoff/${state.cid}`);
      if (d.ok) renderMessages((await d.json()).messages);
    } catch {
      toast("回复失败", "error");
    } finally {
      $("replyBtn").disabled = false;
    }
  }

  async function resume() {
    if (!state.cid) return;
    const r = await api("admin", `/v1/handoff/${state.cid}/resume`, { method: "POST" });
    if (!r.ok) {
      toast("交回失败", "error");
      return;
    }
    toast("已交回机器人", "success");
    show($("detail"), false);
    state.cid = null;
    loadQueue();
  }

  $("loginBtn").onclick = login;
  $("logoutBtn").onclick = logout;
  $("refreshTickets").onclick = loadTickets;
  $("refreshQueue").onclick = loadQueue;
  $("replyBtn").onclick = reply;
  $("resumeBtn").onclick = resume;
  $("approveBtn").onclick = () => state.ticketId &&
    decide(state.ticketId, "approve", $("ticketNote").value);
  $("rejectBtn").onclick = () => state.ticketId &&
    decide(state.ticketId, "reject", $("ticketNote").value);
  $("closeTicket").onclick = () => show($("ticketDetail"), false);
  $("replyText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      reply();
    }
  });

  setAuthLost(() => {
    logout();
    toast("会话已过期，请重新登录", "error");
  });

  (async function boot() {
    if (!localStorage.getItem(keys.token)) return;
    const info = await me();
    if (!info || !["agent", "supervisor", "admin"].includes(info.role)) {
      clear("admin");
      return;
    }
    enterWork();
  })();
})();
