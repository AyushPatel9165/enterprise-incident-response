"use strict";

(async () => {
  const user = await initWorkspace("settings", "Settings");
  if (!user) return;

  const toggle = document.getElementById("toggle-badges");
  const policyEl = document.getElementById("policy-rows");
  const profileEl = document.getElementById("profile-rows");
  const profileRole = document.getElementById("profile-role");
  const alertEl = document.getElementById("set-alert");
  const adminCard = document.getElementById("admin-users-card");
  const usersBody = document.getElementById("users-tbody");
  const resetOut = document.getElementById("reset-link-out");

  const showAlert = (msg, kind = "success") => {
    alertEl.className = `alert ${kind}`;
    alertEl.textContent = msg;
    alertEl.hidden = false;
  };

  function renderProfile(u) {
    profileRole.textContent = u.role;
    profileRole.className = `pill ${u.role === "admin" ? "orange" : "ok"}`;
    const pRows = [
      ["Name", u.name],
      ["Email", u.email],
      ["Role", u.role],
      ["Member Since", fmtDate(u.created_at)],
    ];
    profileEl.replaceChildren(...pRows.map(([k, v]) =>
      el("div", { class: "u-1ffb83" },
        el("span", { class: "u-c4f362", text: k }),
        el("span", { class: "mono small muted", text: v }))));
  }

  async function loadUsers() {
    if (user.role !== "admin") return;
    adminCard.hidden = false;
    const data = await api("/api/users");
    usersBody.replaceChildren(...(data.users || []).map((u) => {
      const roleSelect = el("select", { class: "select role-select", "aria-label": `Role for ${u.email}` },
        el("option", { value: "analyst", selected: u.role === "analyst", text: "analyst" }),
        el("option", { value: "admin", selected: u.role === "admin", text: "admin" }));
      const saveRoleBtn = el("button", {
        type: "button",
        class: "btn secondary sm",
        text: "Save",
        onclick: async () => {
          try {
            await api(`/api/users/${encodeURIComponent(u.id)}/role`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ role: roleSelect.value }),
            });
            showAlert(`Updated ${u.email} role to ${roleSelect.value}.`);
            loadUsers();
          } catch (err) {
            roleSelect.value = u.role;
            showAlert(err.message, "error");
          }
        },
      });
      const resetBtn = el("button", {
        type: "button",
        class: "btn ghost sm",
        text: "Reset Link",
        onclick: async () => {
          try {
            const res = await api(`/api/users/${encodeURIComponent(u.id)}/reset-link`, { method: "POST" });
            const fullUrl = `${location.origin}${res.reset_path}`;
            const copyBtn = el("button", {
              type: "button",
              class: "btn secondary sm",
              text: "Copy Link",
              onclick: async () => {
                try {
                  await navigator.clipboard.writeText(fullUrl);
                  copyBtn.textContent = "Copied";
                  setTimeout(() => { copyBtn.textContent = "Copy Link"; }, 1400);
                } catch { copyBtn.textContent = "Copy Link"; }
              },
            });
            resetOut.replaceChildren(
              el("div", { class: "reset-link-row" },
                el("div", {},
                  el("strong", { text: `One-time reset link for ${res.email} (valid ${res.ttl_minutes} min): ` }),
                  el("code", { class: "mono small", text: res.reset_path })),
                copyBtn));
            resetOut.hidden = false;
          } catch (err) {
            showAlert(err.message, "error");
          }
        },
      });
      return el("tr", {},
        el("td", { text: u.name }),
        el("td", { class: "mono small", text: u.email }),
        el("td", {}, roleSelect),
        el("td", { class: "mono muted small", text: fmtDate(u.created_at) }),
        el("td", {}, el("div", { class: "action-pair" }, saveRoleBtn, resetBtn)));
    }));
  }

  try {
    const data = await api("/api/settings");
    renderProfile(data.user || user);
    toggle.checked = Boolean(data.settings.show_verification_badges);
    const p = data.policy;
    const rows = [
      ["LLM Model", p.model],
      ["Embedding Model", p.embedding_model],
      ["Pinecone Namespace", p.pinecone_namespace],
      ["SQLite Audit Retention", `${p.audit_retention_days} days (server-enforced)`],
      ["GEMINI_API_KEY", p.env_keys_configured.GEMINI_API_KEY ? "Configured (env)" : "Not set"],
      ["PINECONE_API_KEY", p.env_keys_configured.PINECONE_API_KEY ? "Configured (env)" : "Not set"],
      ["TAVILY_API_KEY", p.env_keys_configured.TAVILY_API_KEY ? "Configured (env)" : "Not set"],
    ];
    policyEl.replaceChildren(...rows.map(([k, v]) =>
      el("div", { class: "u-1ffb83", },
        el("span", { class: "u-c4f362", text: k }),
        el("span", { class: "mono small muted", text: v }))));
    await loadUsers();
  } catch (err) {
    showAlert(err.message, "error");
  }

  toggle.addEventListener("change", async () => {
    try {
      await api("/api/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ show_verification_badges: toggle.checked }),
      });
      showAlert("Preferences saved to SQLite.");
    } catch (err) {
      showAlert(err.message, "error");
    }
  });
})();
