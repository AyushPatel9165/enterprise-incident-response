"use strict";

(async () => {
  const user = await initWorkspace("knowledge-base", "Knowledge Base");
  if (!user) return;

  const docsEl = document.getElementById("kb-docs");
  const previewEl = document.getElementById("kb-preview");
  const nsEl = document.getElementById("kb-ns");
  const form = document.getElementById("kb-search-form");
  const queryInput = document.getElementById("kb-query");
  const btn = document.getElementById("kb-search-btn");

  async function loadDocs() {
    const data = await api("/api/documents");
    nsEl.textContent = data.namespace || "runbooks";
    if (!data.documents.length) {
      docsEl.replaceChildren(el("div", { class: "empty-box u-068a8d" },
        el("h3", { text: "Knowledge base is empty" }),
        el("p", { text: "Upload runbooks, SOPs, or postmortems to index them in Pinecone." }),
        el("a", { href: "/documents", class: "btn primary sm", text: "Go to Documents" })));
      return;
    }
    docsEl.replaceChildren(...data.documents.map((doc) =>
      el("article", { class: "card tight" },
        el("div", { class: "u-71729c", },
          el("span", { class: "mono small text-primary", text: doc.doc_id.slice(0, 10) }),
          el("span", { class: "pill ok", text: "Indexed" })),
        el("h3", { class: "u-da22b6", text: doc.filename }),
        el("p", { class: "muted small mono", text: `Namespace: ${data.namespace} · ${doc.chunks} chunk${doc.chunks > 1 ? "s" : ""}` }))));
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const query = queryInput.value.trim();
    if (!query) return;
    btn.disabled = true;
    previewEl.replaceChildren(el("p", { class: "mono small" }, el("span", { class: "spinner" }), "Searching Pinecone…"));
    try {
      const data = await api("/api/kb/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query }),
      });
      if (!data.results.length) {
        previewEl.replaceChildren(el("p", { class: "muted small", text: "No matching chunks returned from Pinecone." }));
        return;
      }
      previewEl.replaceChildren(
        el("p", { class: "mono small muted u-761d3a", text: `namespace: "${data.namespace}" · model: "${data.model}" · top_k: ${data.top_k}` }),
        el("div", { class: "u-f6641f", },
          ...data.results.map((hit, i) =>
            el("div", { class: "citation-card" },
              el("div", { class: "u-ca5849", },
                el("span", { class: "text-primary mono", text: `[${i + 1}] ${hit.source} · chunk ${hit.chunk + 1}` }),
                el("span", { class: "pill ok", text: hit.score.toFixed(2) })),
              el("pre", { text: hit.text })))));
    } catch (err) {
      previewEl.replaceChildren(el("div", { class: "alert error", text: err.message }));
    } finally {
      btn.disabled = false;
    }
  });

  loadDocs().catch((err) => { docsEl.replaceChildren(el("div", { class: "alert error", text: err.message })); });
})();
