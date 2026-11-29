/* 消费者端：登录 / 游客 / 会话 / SSE / 转人工。 */
(function () {
  const { api, saveTokens, clear, logout: authLogout, setAuthLost, store, toast, fmtTime, roleLabel } = window.AM;
  const $ = (id) => document.getElementById(id);
  const show = (el, on = true) => el.classList.toggle("hidden", !on);
  const keys = store("chat");

  const state = { cid: localStorage.getItem(keys.cid) || null, mode: "bot", sending: false, handing: false, lastSeq: 0, controller: null };

  function addMsg(text, who, meta) {
    const wrap = document.createElement("div");
    wrap.className = `msg ${who}`;
    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;
    wrap.appendChild(body);
    const foot = document.createElement("div");
    foot.className = "msg-meta";
    foot.textContent = fmtTime(meta?.created_at || new Date().toISOString());
    wrap.appendChild(foot);
    $("messages").appendChild(wrap);
    $("messages").scrollTop = $("messages").scrollHeight;
    return body;
  }

  function setStatus(text) {
    $("status").textContent = text || "";
  }

  async function me() {
    const r = await api("chat", "/v1/me");
    if (!r.ok) return null;
    const data = await r.json();
    $("roleChip").textContent = `${roleLabel(data.role)} · ${data.tenant_id.slice(0, 8)}`;
    return data;
  }

  function enterChat() {
    show($("login"), false);
    show($("chat"), true);
    show($("logoutBtn"), true);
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
    saveTokens("chat", await r.json());
    enterChat();
    await me();
    await loadHistory();
  }

  async function guest() {
    const r = await fetch("/v1/auth/guest", { method: "POST" });
    if (!r.ok) {
      toast("体验入口暂不可用，请稍后再试", "error");
      return;
    }
    saveTokens("chat", await r.json());
    localStorage.removeItem(keys.cid);
    state.cid = null;
    enterChat();
    await me();
    addMsg("已为你创建独立体验店铺，订单 A1001 / A1003 可直接查询。", "system");
  }

  function logoutLocal() {
    clear("chat");
    state.cid = null;
    state.lastSeq = 0;
    $("messages").replaceChildren();
    show($("chat"), false);
    show($("logoutBtn"), false);
    show($("login"), true);
    $("roleChip").textContent = "";
  }

  async function logout() {
    await authLogout("chat");
    logoutLocal();
  }

  async function loadHistory() {
    if (!state.cid) return;
    const r = await api("chat", `/v1/chat/${state.cid}/messages`);
    if (!r.ok) return;
    const items = (await r.json()).items || [];
    for (const m of items) {
      const who = m.sender_type === "user" ? "user" : m.sender_type === "system" ? "system" : "assistant";
      addMsg(m.content, who, m);
      if (m.seq) state.lastSeq = Math.max(state.lastSeq, m.seq);
    }
  }

  async function readStream(url, target) {
    state.controller = new AbortController();
    const timer = setTimeout(() => state.controller.abort(), 120000);
    try {
      const r = await api("chat", url, { signal: state.controller.signal });
      if (!r.ok) throw new Error(`stream ${r.status}`);
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          let event = "message";
          let data = "";
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            else if (line.startsWith("data:")) data += line.slice(5).trim();
          }
          if (!data) continue;
          let payload;
          try {
            payload = JSON.parse(data);
          } catch {
            continue;
          }
          if (event === "token" && payload.text) target.textContent += payload.text;
          if (event === "stage" && payload.stage) setStatus(payload.stage);
          if (event === "done") {
            if (payload.seq) state.lastSeq = payload.seq;
            $("messages").scrollTop = $("messages").scrollHeight;
          }
        }
      }
    } catch (e) {
      if (e.name === "AbortError") {
        setStatus("已停止");
      } else {
        toast("回答中断，可重试", "error");
        setStatus("连接中断");
      }
    } finally {
      clearTimeout(timer);
      state.controller = null;
    }
  }

  async function send(textOverride) {
    if (state.sending) return;
    const input = $("input");
    const text = (textOverride ?? input.value).trim();
    if (!text) return;

    state.sending = true;
    $("sendBtn").disabled = true;
    $("stopBtn").classList.remove("hidden");
    input.value = "";
    const userBody = addMsg(text, "user");
    const userWrap = userBody.parentElement;
    const bubble = addMsg("", "assistant");
    setStatus("发送中…");

    try {
      const r = await api("chat", "/v1/chat/messages", {
        method: "POST",
        json: { conversation_id: state.cid, text },
      });
      if (!r.ok) throw new Error(`send ${r.status}`);
      const data = await r.json();
      state.cid = data.conversation_id;
      localStorage.setItem(keys.cid, state.cid);
      state.mode = data.mode || "bot";
      if (data.seq) state.lastSeq = data.seq;
      setStatus(data.intent || "");
      if (data.mode === "human") {
        $("banner").textContent = "人工客服已接入，请稍候";
        show($("banner"), true);
      }
      if (data.answer) {
        bubble.textContent = data.answer;
        return;
      }
      await readStream(data.stream_url, bubble);
    } catch {
      userWrap.remove();
      bubble.parentElement.remove();
      if (!input.value) input.value = text;
      toast("发送失败，请重试", "error");
    } finally {
      state.sending = false;
      $("sendBtn").disabled = false;
      $("stopBtn").classList.add("hidden");
    }
  }

  async function handoff() {
    if (state.handing) return;
    if (!state.cid) {
      toast("先发一条消息", "info");
      return;
    }
    state.handing = true;
    $("handoffBtn").disabled = true;
    let r;
    try {
      r = await api("chat", `/v1/handoff/${state.cid}/request`, { method: "POST" });
    } finally {
      state.handing = false;
      $("handoffBtn").disabled = false;
    }
    if (!r.ok) {
      toast("转人工失败", "error");
      return;
    }
    state.mode = "human";
    $("banner").textContent = "已进入人工队列，请稍候";
    show($("banner"), true);
    addMsg("已请求人工客服，正在排队。", "system");
  }

  $("loginBtn").onclick = login;
  $("guestBtn").onclick = guest;
  $("sendBtn").onclick = () => send();
  $("stopBtn").onclick = () => state.controller?.abort();
  $("handoffBtn").onclick = handoff;
  $("logoutBtn").onclick = logout;
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });

  setAuthLost(() => {
    logoutLocal();
    toast("会话已过期，请重新登录", "error");
  });

  (async function boot() {
    if (!localStorage.getItem(keys.token)) return;
    enterChat();
    const info = await me();
    if (!info) {
      logout();
      return;
    }
    await loadHistory();
  })();
})();
