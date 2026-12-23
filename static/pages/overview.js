"use strict";

(async () => {
  const user = await initWorkspace("overview", "Overview");
  if (!user) return;
  const kpiGrid = document.getElementById("kpi-grid");
  const recentEl = document.getElementById("recent-incidents");
  const healthEl = document.getElementById("health-list");

  try {
    const data = await api("/api/overview");
    const aiReady = data.missing_keys.length === 0;
    const kpis = [
      ["Total Incidents", String(data.total_incidents), "SQLite persisted", ""],
      ["Active Incidents", String(data.active_incidents), "Open / investigating", data.active_incidents ? "text-amber" : ""],
      ["Resolved Incidents", String(data.resolved_incidents), "Closed investigations", data.resolved_incidents ? "text-success" : ""],
      ["Indexed Documents", String(data.indexed_documents), `${data.total_chunks} chunks in Pinecone`, ""],
      ["AI Service Status", aiReady ? "Configured" : "Missing Keys", "Gemini + LangGraph", aiReady ? "text-success" : "text-amber"],
      ["Workflow Runs", String(data.recent_runs), "Recent Self-RAG traces", ""],
    ];
    kpiGrid.replaceChildren(...kpis.map(([label, val, sub, cls]) =>
      el("div", { class: "card tight kpi-card" },
        el("div", { class: "k-label", text: label }),
        el("div", { class: `k-val ${cls}`, text: val }),
        el("div", { class: "k-sub", text: sub }))));

    if (!data.recent_incidents.length) {
      recentEl.replaceChildren(
        el("div", { class: "empty-box" },
          el("h3", { text: "No incidents recorded yet" }),
          el("p", { text: "Create your first incident in the Command Center or start a grounded chat in AI Copilot." }),
          el("a", { href: "/command-center", class: "btn primary sm", text: "Open Command Center" })));
    } else {
      recentEl.replaceChildren(
        el("div", { class: "u-f6641f", },
          ...data.recent_incidents.map((inc) =>
            el("a", { href: `/command-center?id=${encodeURIComponent(inc.id)}`, class: "card tight card-hover u-249517" },
              el("div", { class: "u-3922d3", },
                el("div", { class: "mono small text-primary", text: inc.id }),
                el("div", { class: "u-270d6c", text: inc.title }),
                el("div", { class: "muted small", text: `${inc.status} · ${fmtDate(inc.updated_at)}` })),
              el("span", { class: `pill ${fmtSeverityClass(inc.severity)}`, text: inc.severity })))));
    }

    healthEl.replaceChildren(...data.integrations.map((item) => {
      const ok = item.verified ? item.verified.ok : item.configured;
      const label = item.verified ? (item.verified.ok ? "Connected" : "Check Failed") : (item.configured ? "Key Set" : "Key Required");
      return el("div", { class: "u-94df33", },
        el("span", { class: "u-02a2d3", text: item.name }),
        el("span", { class: `pill ${ok ? "ok" : "warn"}`, text: label }));
    }));
  } catch (err) {
    kpiGrid.replaceChildren(el("div", { class: "alert error", text: err.message }));
  }
})();
