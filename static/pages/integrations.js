"use strict";

(async () => {
  const user = await initWorkspace("integrations", "Integrations");
  if (!user) return;

  const grid = document.getElementById("int-grid");
  const verifyBtn = document.getElementById("verify-btn");
  const alertEl = document.getElementById("int-alert");
  if (user.role === "admin") verifyBtn.hidden = false;

  function render(items) {
    grid.replaceChildren(...items.map((item) => {
      const v = item.verified;
      const cls = v ? (v.ok ? "ok" : "bad") : (item.configured ? "warn" : "bad");
      const label = v ? (v.ok ? "Verified" : "Failed") : (item.configured ? "Configured" : "Missing Key");
      return el("article", { class: "card" },
        el("div", { class: "u-71729c", },
          el("h2", { class: "u-1444c6", text: item.name }),
          el("span", { class: `pill ${cls}`, text: label })),
        el("p", { class: "muted small u-761d3a", text: item.description }),
        el("p", { class: "mono small muted", text: v ? `${v.detail}${v.checked_at ? ` · ${fmtDate(v.checked_at)}` : ""}` : "Last verified: Not run yet" }));
    }));
  }

  verifyBtn.addEventListener("click", async () => {
    verifyBtn.disabled = true;
    alertEl.className = "alert warn";
    alertEl.textContent = "Verifying Gemini, Pinecone, and Tavily connections…";
    alertEl.hidden = false;
    try {
      const data = await api("/api/integrations/verify", { method: "POST" });
      render(data.integrations);
      alertEl.className = "alert success";
      alertEl.textContent = "Live connection verification completed.";
    } catch (err) {
      alertEl.className = "alert error";
      alertEl.textContent = err.message;
    } finally {
      verifyBtn.disabled = false;
    }
  });

  try {
    const data = await api("/api/integrations");
    render(data.integrations);
  } catch (err) {
    alertEl.className = "alert error";
    alertEl.textContent = err.message;
    alertEl.hidden = false;
  }
})();
