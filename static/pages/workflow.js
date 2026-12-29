"use strict";

(async () => {
  const user = await initWorkspace("workflow", "AI Workflow Monitoring");
  if (!user) return;

  const nodeGrid = document.getElementById("node-grid");
  const selectEl = document.getElementById("run-select");
  const traceEl = document.getElementById("run-trace");
  const metaEl = document.getElementById("run-meta");

  const NODES = [
    ["01 · START", "Contextualize Follow-up", ["contextualize", "read the question"]],
    ["02 · ROUTE", "Decide Retrieval", ["decide retrieval"]],
    ["03 · VECTOR", "Pinecone Retrieval", ["pinecone search"]],
    ["04 · GRADE", "Grade Relevance", ["grade relevance"]],
    ["05 · REWRITE", "Rewrite Query", ["rewrite query"]],
    ["06 · FALLBACK", "Tavily Search", ["tavily web search"]],
    ["07 · GRADE WEB", "Grade Web Evidence", ["grade web evidence"]],
    ["08 · GENERATE", "Gemini Generation", ["generate answer", "regenerate answer"]],
    ["09 · ISSUP", "IsSUP Grounding Check", ["issup:"]],
    ["10 · ISUSE", "IsUSE Usefulness Check", ["isuse:"]],
    ["11 · REVISE", "Revise Answer", ["revise answer"]],
    ["12 · END", "Final Grounded Response", ["final response"]],
  ];

  let runs = [];

  function renderRun(run) {
    const steps = run ? run.steps || [] : [];
    const lowerSteps = steps.map((s) => s.toLowerCase());
    nodeGrid.replaceChildren(...NODES.map(([tag, title, matches]) => {
      const hit = lowerSteps.find((s) => matches.some((m) => s.includes(m)));
      const isWarn = hit && (hit.includes("unsupported") || hit.includes("needs improvement") || hit.includes("failed") || hit.includes("skipped"));
      const cls = !run ? "" : isWarn ? "warn" : hit ? "hit" : "";
      const stateText = !run ? "Idle (No active run)" : hit ? hit : "Skipped";
      return el("div", { class: `node-card ${cls}` },
        el("span", { class: "n-tag", text: tag }),
        el("b", { text: title }),
        el("span", { class: "n-state", text: stateText }));
    }));

    if (!run) {
      metaEl.replaceChildren();
      traceEl.replaceChildren(el("div", { class: "empty-box" },
        el("h3", { text: "No LangGraph execution trace yet" }),
        el("p", { text: "Send a question in AI Copilot to inspect real node executions, retries, latency, and IsSUP/IsUSE checks." }),
        el("a", { href: "/copilot", class: "btn primary sm", text: "Open AI Copilot" })));
      return;
    }

    metaEl.replaceChildren(
      el("span", { class: `pill ${run.evidence_source === "runbooks" ? "orange" : run.evidence_source === "web" ? "warn" : ""}`, text: SOURCE_LABELS[run.evidence_source] || run.evidence_source }),
      el("span", { class: `pill ${run.supported ? "ok" : run.supported === false ? "bad" : ""}`, text: `IsSUP: ${run.supported === true ? "Passed" : run.supported === false ? "Failed" : "—"}` }),
      el("span", { class: `pill ${run.useful ? "ok" : run.useful === false ? "bad" : ""}`, text: `IsUSE: ${run.useful === true ? "Passed" : run.useful === false ? "Failed" : "—"}` }),
      el("span", { class: "pill", text: `${run.duration_ms} ms` }),
      el("span", { class: "pill", text: `Retries: ${run.retries} · Revisions: ${run.revisions}` }));

    traceEl.replaceChildren(
      el("p", { class: "muted small u-761d3a", text: `Question: ${run.question} · ${fmtDate(run.created_at)}` }),
      el("ol", { class: "timeline" }, ...steps.map((s) => el("li", { text: s }))));
  }

  try {
    const data = await api("/api/workflow/runs?limit=30");
    runs = data.runs || [];
    if (!runs.length) {
      selectEl.replaceChildren(el("option", { text: "No runs recorded" }));
      selectEl.disabled = true;
      renderRun(null);
      return;
    }
    selectEl.replaceChildren(...runs.map((r, i) =>
      el("option", { value: String(i), text: `#${r.id} · ${r.question.slice(0, 42)} (${r.duration_ms}ms)` })));
    selectEl.addEventListener("change", () => renderRun(runs[Number(selectEl.value)]));
    renderRun(runs[0]);
  } catch (err) {
    renderRun(null);
    traceEl.replaceChildren(el("div", { class: "alert error", text: err.message }));
  }
})();
