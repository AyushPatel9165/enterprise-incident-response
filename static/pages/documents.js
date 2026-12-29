"use strict";

(async () => {
  const user = await initWorkspace("documents", "Document Management");
  if (!user) return;

  const pipelineEl = document.getElementById("pipeline-7");
  const dropzone = document.getElementById("dropzone-lg");
  const input = document.getElementById("doc-file-input");
  const hint = document.getElementById("doc-hint");
  const nsBadge = document.getElementById("upload-ns");
  const resultsEl = document.getElementById("upload-results");
  const tbody = document.getElementById("doc-tbody");

  function setStage(mode, idx = -1) {
    pipelineEl.querySelectorAll("[data-s]").forEach((s, i) => {
      s.className = "";
      if (mode === "running") {
        if (i < idx) s.classList.add("done");
        else if (i === idx) s.classList.add("active");
      } else if (mode === "done") s.classList.add("done");
      else if (mode === "error") s.classList.add("error");
    });
  }

  async function loadDocs() {
    const data = await api("/api/documents");
    nsBadge.textContent = data.namespace || "runbooks";
    hint.textContent = `Supports PDF, TXT, MD, and DOCX up to ${data.max_upload_mb} MB per file. Processed server-side in an isolated extractor.`;
    if (!data.documents.length) {
      tbody.replaceChildren(el("tr", {}, el("td", { colspan: "7", class: "muted u-3d1fcd", text: "No documents uploaded yet." })));
      return;
    }
    const isAdmin = user.role === "admin";
    tbody.replaceChildren(...data.documents.map((doc) => {
      const ext = doc.filename.includes(".") ? doc.filename.split(".").pop().toUpperCase() : "FILE";
      const actionCell = isAdmin
        ? el("button", {
          type: "button",
          class: "btn ghost sm",
          text: "Delete",
          onclick: async () => {
            if (!window.confirm(`Delete "${doc.filename}" and its ${doc.chunks} Pinecone chunk(s)?`)) return;
            try {
              await api(`/api/documents/${encodeURIComponent(doc.doc_id)}`, { method: "DELETE" });
              resultsEl.replaceChildren(el("div", { class: "alert success", text: `✓ Deleted ${doc.filename}` }));
              await loadDocs();
            } catch (err) {
              resultsEl.replaceChildren(el("div", { class: "alert error", text: err.message }));
            }
          },
        })
        : el("span", { class: "muted small", text: "Admin only" });
      return el("tr", {},
        el("td", { class: "mono u-02a2d3", text: doc.filename }),
        el("td", { class: "mono muted", text: ext }),
        el("td", {}, el("span", { class: "pill ok", text: "Complete" })),
        el("td", { class: "mono muted", text: `${Math.max(1, Math.round(doc.size_bytes / 1024))} KB` }),
        el("td", { class: "mono", text: String(doc.chunks) }),
        el("td", { class: "mono muted small", text: fmtDate(doc.uploaded_at) }),
        el("td", {}, actionCell));
    }));
  }

  async function handleFiles(fileList) {
    const files = [...fileList];
    if (!files.length) return;
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    resultsEl.replaceChildren(el("div", { class: "alert warn" }, el("span", { class: "spinner" }), `Ingesting ${files.length} file(s)…`));
    let stage = 0;
    setStage("running", stage);
    const ticker = setInterval(() => { stage = Math.min(stage + 1, 5); setStage("running", stage); }, 900);
    try {
      const data = await api("/api/upload", { method: "POST", body: form });
      const anyOk = data.results.some((r) => r.status === "ingested");
      const anyFail = data.results.some((r) => r.status === "failed");
      setStage(anyFail && !anyOk ? "error" : "done");
      resultsEl.replaceChildren(...data.results.map((r) =>
        el("div", { class: `alert ${r.status === "ingested" ? "success" : "error"}`, text: r.status === "ingested" ? `✓ ${r.filename}: ${r.chunks} chunks embedded & indexed in Pinecone` : `✗ ${r.filename}: ${r.error}` })));
      loadDocs();
    } catch (err) {
      setStage("error");
      resultsEl.replaceChildren(el("div", { class: "alert error", text: err.message }));
    } finally {
      clearInterval(ticker);
      input.value = "";
    }
  }

  input.addEventListener("change", () => handleFiles(input.files));
  ["dragenter", "dragover"].forEach((t) => dropzone.addEventListener(t, (e) => { e.preventDefault(); dropzone.classList.add("dragging"); }));
  ["dragleave", "drop"].forEach((t) => dropzone.addEventListener(t, (e) => { e.preventDefault(); dropzone.classList.remove("dragging"); }));
  dropzone.addEventListener("drop", (e) => handleFiles(e.dataTransfer.files));

  loadDocs().catch((err) => { tbody.replaceChildren(el("tr", {}, el("td", { colspan: "6", class: "text-critical", text: err.message }))); });
})();
