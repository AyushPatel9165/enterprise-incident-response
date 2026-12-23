"use strict";

(async () => {
  const user = await initWorkspace("settings", "Settings");
  if (!user) return;

  const toggle = document.getElementById("toggle-badges");
  const policyEl = document.getElementById("policy-rows");
  const alertEl = document.getElementById("set-alert");

  const showAlert = (msg, kind = "success") => {
    alertEl.className = `alert ${kind}`;
    alertEl.textContent = msg;
    alertEl.hidden = false;
  };

  try {
    const data = await api("/api/settings");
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
