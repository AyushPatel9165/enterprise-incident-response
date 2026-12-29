"use strict";

(async () => {
  const user = await initWorkspace("command-center", "Incident Command Center");
  if (!user) return;

  const incList = document.getElementById("inc-list");
  const incCount = document.getElementById("inc-count");
  const incDetail = document.getElementById("inc-detail");
  const incSearch = document.getElementById("inc-search");
  const sevFilters = document.getElementById("sev-filters");
  const fullLink = document.getElementById("full-copilot-link");
  const queryForm = document.getElementById("icc-query-form");
  const queryInput = document.getElementById("icc-query");
  const queryBtn = document.getElementById("icc-query-btn");
  const copilotOut = document.getElementById("icc-copilot-out");
  const modal = document.getElementById("inc-modal");
  const createForm = document.getElementById("inc-create-form");
  const modalErr = document.getElementById("inc-modal-err");

  let incidents = [];
  let severity = "All";
  let selectedId = new URLSearchParams(location.search).get("id");

  async function loadIncidents() {
    const q = new URLSearchParams();
    if (severity !== "All") q.set("severity", severity);
    if (incSearch.value.trim()) q.set("search", incSearch.value.trim());
    const data = await api(`/api/incidents?${q.toString()}`);
    incidents = data.incidents;
    const active = incidents.filter((i) => i.status !== "Resolved").length;
    incCount.textContent = `${active} active`;
    if (!incidents.length) {
      incList.replaceChildren(el("div", { class: "empty-box u-56f435", text: "No incidents yet. Create one to start triage." }));
      renderDetail(null);
      return;
    }
    if (!selectedId || !incidents.some((i) => i.id === selectedId)) selectedId = incidents[0].id;
    incList.replaceChildren(...incidents.map((inc) =>
      el("button", {
        type: "button",
        class: `inc-item ${inc.id === selectedId ? "active" : ""}`,
        onclick: () => { selectedId = inc.id; loadIncidents(); },
      },
      el("div", { class: "inc-top" },
        el("span", { class: "inc-id", text: inc.id }),
        el("span", { class: `pill ${fmtSeverityClass(inc.severity)}`, text: inc.severity })),
      el("div", { class: "inc-title", text: inc.title }),
      el("div", { class: "inc-meta", text: `${inc.status} · ${fmtDate(inc.updated_at)}` }))));
    renderDetail(incidents.find((i) => i.id === selectedId) || null);
  }

  async function renderDetail(inc) {
    if (!inc) {
      incDetail.replaceChildren(el("div", { class: "empty-box" },
        el("h3", { text: "Select or create an incident" }),
        el("p", { text: "Investigate real cloud incidents with grounded Self-RAG recommendations." }),
        el("button", { type: "button", class: "btn primary sm", text: "+ New Incident", onclick: () => { modal.hidden = false; } })));
      fullLink.href = "/copilot";
      return;
    }
    fullLink.href = inc.thread_id ? `/copilot?thread_id=${encodeURIComponent(inc.thread_id)}` : `/copilot?incident_id=${encodeURIComponent(inc.id)}`;
    queryInput.placeholder = `Ask Copilot about ${inc.id}…`;

    const canEdit = user.role === "admin" || !inc.owner_id || inc.owner_id === user.id;
    const actionErr = el("div", { class: "alert error u-87c136", hidden: true });
    const statusSelect = el("select", { class: "select u-30e741", disabled: !canEdit },
      ...["Triage", "Investigating", "Contained", "Resolved"].map((s) => el("option", { value: s, selected: s === inc.status, text: s })));
    statusSelect.addEventListener("change", async () => {
      actionErr.hidden = true;
      try {
        await api(`/api/incidents/${encodeURIComponent(inc.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: statusSelect.value }),
        });
        loadIncidents();
      } catch (err) {
        statusSelect.value = inc.status;
        actionErr.textContent = err.message;
        actionErr.hidden = false;
      }
    });

    const deleteBtn = canEdit
      ? el("button", {
        type: "button",
        class: "btn ghost sm",
        text: "Delete",
        onclick: async () => {
          if (!window.confirm(`Delete incident ${inc.id} ("${inc.title}")?`)) return;
          actionErr.hidden = true;
          try {
            await api(`/api/incidents/${encodeURIComponent(inc.id)}`, { method: "DELETE" });
            selectedId = null;
            loadIncidents();
          } catch (err) {
            actionErr.textContent = err.message;
            actionErr.hidden = false;
          }
        },
      })
      : null;

    const timelineBox = el("div", { class: "card u-1b0f49" },
      el("h3", { class: "u-538e4e", text: "Investigation Timeline" }),
      el("p", { class: "muted small", text: "Loading…" }));

    incDetail.replaceChildren(
      el("div", { class: "u-127f05", },
        el("span", { class: "mono text-primary u-eed0f8", text: inc.id }),
        el("div", { class: "u-015a5e", },
          el("span", { class: `pill ${fmtSeverityClass(inc.severity)}`, text: inc.severity }),
          statusSelect,
          deleteBtn)),
      actionErr,
      el("h1", { class: "u-22ab60", text: inc.title }),
      el("p", { class: "muted small", text: `Owner: ${inc.owner_name || user.name} · Created: ${fmtDate(inc.created_at)} · Status: ${inc.status}` }),
      el("div", { class: "card u-1b0f49" },
        el("h3", { class: "u-a0e53e", text: "Incident Summary" }),
        el("p", { class: "u-0382fb", text: inc.description || "No description provided yet." })),
      timelineBox);

    try {
      const detail = await api(`/api/incidents/${encodeURIComponent(inc.id)}`);
      const runs = detail.runs || [];
      if (!runs.length) {
        timelineBox.replaceChildren(
          el("h3", { class: "u-a0e53e", text: "Investigation Timeline" }),
          el("p", { class: "muted small", text: "No AI investigation linked yet. Run a grounded query on the right to attach a Self-RAG trace." }));
      } else {
        timelineBox.replaceChildren(
          el("h3", { class: "u-538e4e", text: "Investigation Timeline" }),
          el("ol", { class: "timeline" },
            ...runs[0].steps.map((s) => el("li", { text: s }))));
        renderSources(runs[0].sources);
      }
    } catch { /* non-fatal */ }
  }

  function renderSources(sources, answerText) {
    const nodes = [];
    if (answerText) {
      const body = el("div", { class: "resp-body" });
      body.innerHTML = renderMarkdown(answerText);
      body.addEventListener("click", (e) => { const c = e.target.closest(".copy-btn"); if (c) copyCodeButton(c); });
      nodes.push(el("div", { class: "resp-card u-da12f2" }, body));
    }
    nodes.push(el("h3", { class: "u-4c0679", text: `Source References (${sources.length})` }));
    if (!sources.length) {
      nodes.push(el("p", { class: "muted small", text: "No external or runbook sources cited." }));
    } else {
      nodes.push(...sources.map((s) => el("div", { class: "citation-card u-fdf33f" },
        el("div", { class: "u-ca5849", },
          el("span", { class: "text-primary mono", text: `[${s.index}] ${s.title}` }),
          el("span", { class: "pill ok", text: Number(s.score || 0).toFixed(2) })),
        el("pre", { text: s.snippet || "" }))));
    }
    copilotOut.replaceChildren(...nodes);
  }

  sevFilters.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sev]");
    if (!btn) return;
    severity = btn.dataset.sev;
    sevFilters.querySelectorAll("button").forEach((b) => { b.className = `btn sm pill ${b === btn ? "primary" : "secondary"}`; });
    loadIncidents();
  });
  let searchTimer;
  incSearch.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadIncidents, 200); });

  queryForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const message = queryInput.value.trim();
    if (!message || !selectedId) return;
    const inc = incidents.find((i) => i.id === selectedId);
    queryBtn.disabled = true;
    copilotOut.replaceChildren(el("div", { class: "card tight mono small muted" }, el("span", { class: "spinner" }), "Running LangGraph Self-RAG…"));
    try {
      const reply = await api("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, thread_id: inc?.thread_id || null, incident_id: selectedId }),
      });
      renderSources(reply.sources, reply.answer);
      loadIncidents();
    } catch (err) {
      copilotOut.replaceChildren(el("div", { class: "alert error", text: err.message }));
    } finally {
      queryBtn.disabled = false;
    }
  });

  document.getElementById("new-inc-btn").addEventListener("click", () => { modalErr.hidden = true; modal.hidden = false; });
  document.getElementById("inc-cancel").addEventListener("click", () => { modal.hidden = true; });
  createForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    modalErr.hidden = true;
    try {
      const data = await api("/api/incidents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: document.getElementById("inc-title").value,
          severity: document.getElementById("inc-severity").value,
          description: document.getElementById("inc-desc").value,
        }),
      });
      selectedId = data.incident.id;
      createForm.reset();
      modal.hidden = true;
      loadIncidents();
    } catch (err) {
      modalErr.textContent = err.message;
      modalErr.hidden = false;
    }
  });

  loadIncidents().catch((err) => { incList.replaceChildren(el("div", { class: "alert error", text: err.message })); });
})();
