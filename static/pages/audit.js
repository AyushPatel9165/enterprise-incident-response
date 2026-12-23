"use strict";

(async () => {
  const user = await initWorkspace("audit", "Audit Logs");
  if (!user) return;

  const tbody = document.getElementById("audit-tbody");
  const retEl = document.getElementById("audit-ret");
  const refreshBtn = document.getElementById("audit-refresh");

  async function load() {
    const data = await api("/api/audit?limit=150");
    retEl.textContent = `${data.retention_days} days retention`;
    const logs = data.logs || [];
    if (!logs.length) {
      tbody.replaceChildren(el("tr", {}, el("td", { colspan: "7", class: "muted u-3d1fcd", text: "No audit records yet." })));
      return;
    }
    tbody.replaceChildren(...logs.map((row) => {
      const details = row.details || {};
      const detailSummary = details.error
        ? details.error
        : details.duration_ms !== undefined
          ? `${details.evidence_source || "—"} · ${details.duration_ms} ms`
          : details.chunks !== undefined
            ? `${details.chunks} chunks`
            : details.status || details.role || "—";
      return el("tr", {},
        el("td", { class: "mono muted small u-86abda", text: fmtDate(row.timestamp) }),
        el("td", { class: "mono u-712e3a", text: row.action.toUpperCase() }),
        el("td", { class: "small", text: row.user_email || "—" }),
        el("td", { class: "mono small text-primary", text: row.thread_id ? row.thread_id.slice(0, 12) : "—" }),
        el("td", { class: "small u-9bf35c", text: row.query || "—" }),
        el("td", {}, el("span", { class: `pill ${fmtStatusClass(row.status)}`, text: row.status === "failed" ? "Failed" : "Success" })),
        el("td", { class: "mono muted small u-7ebcb9", text: detailSummary }));
    }));
  }

  refreshBtn.addEventListener("click", () => load().catch(() => {}));
  load().catch((err) => { tbody.replaceChildren(el("tr", {}, el("td", { colspan: "7", class: "text-critical", text: err.message }))); });
})();
