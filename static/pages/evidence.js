"use strict";

(async () => {
  const user = await initWorkspace("evidence", "Evidence Explorer");
  if (!user) return;

  const filters = document.getElementById("ev-filters");
  const countEl = document.getElementById("ev-count");
  const listEl = document.getElementById("ev-list");
  let active = "all";

  async function load() {
    const data = await api(`/api/evidence?filter=${encodeURIComponent(active)}`);
    countEl.textContent = `${data.total} item${data.total === 1 ? "" : "s"}`;
    if (!data.items.length) {
      listEl.replaceChildren(el("div", { class: "empty-box" },
        el("h3", { text: "No retrieved evidence yet" }),
        el("p", { text: "Run an investigation in AI Copilot to capture private runbook chunks and Tavily web citations here." }),
        el("a", { href: "/copilot", class: "btn primary sm", text: "Open AI Copilot" })));
      return;
    }
    listEl.replaceChildren(...data.items.map((item) => {
      const isWeb = item.type === "web";
      const safeUrl = item.url && /^https?:\/\//i.test(item.url) ? item.url : null;
      return el("article", { class: "card" },
        el("div", { class: "u-445e9d", },
          el("div", { class: "u-3b1d95", },
            el("span", { class: `pill ${isWeb ? "warn" : "orange"}`, text: isWeb ? "External Source (Tavily)" : "Private Runbook" }),
            safeUrl
              ? el("a", { href: safeUrl, target: "_blank", rel: "noopener noreferrer", class: "mono small u-7a3c62", text: item.title })
              : el("span", { class: "mono small u-7a3c62", text: `${item.title}${item.chunk !== null && item.chunk !== undefined ? ` · chunk ${item.chunk + 1}` : ""}` })),
          el("span", { class: `pill ${isWeb ? "warn" : "ok"}`, text: `Relevance: ${Number(item.score || 0).toFixed(2)}` })),
        el("p", { class: "u-cd5e53", text: item.snippet }),
        el("div", { class: "muted u-a96c91" },
          el("span", { text: `Query: ${item.question}` }),
          el("a", { href: `/copilot?thread_id=${encodeURIComponent(item.thread_id)}`, class: "mono", text: "Open Thread →" })));
    }));
  }

  filters.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-filter]");
    if (!btn) return;
    active = btn.dataset.filter;
    filters.querySelectorAll("button").forEach((b) => { b.className = `btn sm pill ${b === btn ? "primary" : "secondary"}`; });
    load().catch((err) => { listEl.replaceChildren(el("div", { class: "alert error", text: err.message })); });
  });

  load().catch((err) => { listEl.replaceChildren(el("div", { class: "alert error", text: err.message })); });
})();
