/* 公共：命名空间存储、带 refresh 的请求、toast、格式化。 */
(function () {
  const KEYS = {
    chat: { token: "am.chat.token", refresh: "am.chat.refresh", cid: "am.chat.cid" },
    admin: { token: "am.admin.token", refresh: "am.admin.refresh" },
  };

  function store(page) {
    return KEYS[page];
  }

  function saveTokens(page, data) {
    const k = store(page);
    if (data.access_token) localStorage.setItem(k.token, data.access_token);
    if (data.refresh_token) localStorage.setItem(k.refresh, data.refresh_token);
  }

  function clear(page) {
    const k = store(page);
    Object.values(k).forEach((key) => localStorage.removeItem(key));
  }

  async function refresh(page) {
    const k = store(page);
    const rt = localStorage.getItem(k.refresh);
    if (!rt) return false;
    const r = await fetch("/v1/auth/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: rt }),
    });
    if (!r.ok) return false;
    saveTokens(page, await r.json());
    return true;
  }

  async function api(page, path, options = {}) {
    const k = store(page);
    const opts = { ...options, headers: { ...(options.headers || {}) } };
    if (options.json !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.json);
    }
    const token = localStorage.getItem(k.token);
    if (token) opts.headers.Authorization = `Bearer ${token}`;
    let r = await fetch(path, opts);
    if (r.status === 401 && (await refresh(page))) {
      opts.headers.Authorization = `Bearer ${localStorage.getItem(k.token)}`;
      r = await fetch(path, opts);
    }
    return r;
  }

  function toast(message, kind = "info") {
    let host = document.getElementById("toastHost");
    if (!host) {
      host = document.createElement("div");
      host.id = "toastHost";
      host.className = "toast-host";
      host.setAttribute("role", "status");
      host.setAttribute("aria-live", "polite");
      document.body.appendChild(host);
    }
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    host.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function fmtTime(value) {
    if (!value) return "-";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value);
    return d.toLocaleString("zh-CN", { hour12: false });
  }

  const ROLE = { customer: "消费者", agent: "客服", supervisor: "主管", admin: "管理员" };
  const roleLabel = (role) => ROLE[role] || role || "-";

  window.AM = { store, saveTokens, clear, api, toast, fmtTime, roleLabel };
})();
