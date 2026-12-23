"use strict";

const $ = (selector) => document.querySelector(selector);
const ui = {
  layout: $("#layout"),
  tabs: document.querySelectorAll(".tabs button"),
  banner: $("#banner"),
  messages: $("#messages"),
  form: $("#chat-form"),
  input: $("#message"),
  send: $("#send"),
  newChat: $("#new-chat"),
  fileInput: $("#file-input"),
  dropzone: $("#dropzone"),
  uploadHint: $("#upload-hint"),
  uploadStatus: $("#upload-status"),
  documents: $("#documents"),
  history: $("#history"),
  evidence: $("#evidence"),
};

// Example questions for the three users in the architecture.
const EXAMPLES = [
  ["SRE / DevOps · Root cause analysis", "Our API gateway is returning 502 errors after a deployment. What are the likely causes and how do I troubleshoot?"],
  ["Platform / IT · Runbook lookup", "What is the procedure when a Kubernetes pod is stuck in CrashLoopBackOff?"],
  ["Incident Commander · Triage", "Checkout is failing because database connections are exhausted. How should we triage, and when should we escalate?"],
];
const SOURCE_LABELS = {
  runbooks: "Private runbooks",
  web: "Web search (Tavily)",
  conversation: "Conversation only",
  none: "No reliable evidence",
};

let threadId = readStorage("eir-thread");
let view = 0; // changes when the user switches conversation
let busy = false;

// --- Helpers ----------------------------------------------------------------

function readStorage(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function writeStorage(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch { /* storage is optional */ }
}

async function api(path, options) {
  const response = await fetch(path, options);
  let body = null;
  try { body = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) {
    const detail = body && (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

function setTab(name) {
  ui.layout.dataset.active = name;
  ui.tabs.forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
}

function showError(target, error) {
  target.replaceChildren(el("li", { class: "muted", text: error.message }));
}

// --- Markdown (escaped first, so model output cannot inject HTML) -------------

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function inlineMarkdown(text) {
  const codes = []; // set inline code aside so bold etc. also work around it
  const urls = []; // and link addresses, so a "[1]" inside one does not become a citation
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, (_, code) => `\u0000${codes.push(code) - 1}\u0000`)
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)\u0000]+)\)/g, (_, label, url) =>
      `<a href="\u0002${urls.push(url) - 1}\u0002" target="_blank" rel="noopener noreferrer">${label}</a>`)
    .replace(/\[([1-9]\d?(?:\s*,\s*[1-9]\d?)*)\]/g, (_, numbers) => numbers.split(",")
      .map((n) => `<button type="button" class="cite" data-n="${n.trim()}" title="Show source ${n.trim()}">${n.trim()}</button>`)
      .join(""))
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[\s(])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>")
    .replace(/\u0002(\d+)\u0002/g, (_, i) => urls[i])
    .replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[i]}</code>`);
}

// Cells of one table row; "|" inside inline code or written as "\|" does not split.
function tableCells(line) {
  return line.trim().replace(/^\||\|$/g, "").replace(/\\\|/g, "\u0001")
    .split(/\|(?=(?:[^`]*`[^`]*`)*[^`]*$)/)
    .map((cell) => cell.trim().replace(/\u0001/g, "|"));
}

function renderMarkdown(source) {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const html = [];
  let paragraph = [];
  let list = null;
  let quote = [];
  let code = null; // { indent, lines } while inside a ``` block

  const flushParagraph = () => {
    if (paragraph.length) html.push(`<p>${paragraph.map(inlineMarkdown).join("<br>")}</p>`);
    paragraph = [];
  };
  const flushQuote = () => {
    if (quote.length) html.push(`<blockquote>${quote.map(inlineMarkdown).join("<br>")}</blockquote>`);
    quote = [];
  };
  // A list item holds its first line, then any indented sub-bullets, lines and code blocks.
  const renderBlock = (block) => {
    if (block.sub) return `<ul>${block.sub.map((s) => `<li>${inlineMarkdown(s)}</li>`).join("")}</ul>`;
    return block.html ?? `<div>${inlineMarkdown(block.text)}</div>`;
  };
  const flushList = () => {
    if (!list) return;
    const items = list.items
      .map((item) => `<li>${inlineMarkdown(item.text)}${item.blocks.map(renderBlock).join("")}</li>`)
      .join("");
    html.push(list.type === "ol" ? `<ol start="${list.start}">${items}</ol>` : `<ul>${items}</ul>`);
    list = null;
  };
  const flushAll = () => { flushParagraph(); flushQuote(); flushList(); };
  const closeCode = () => {
    const block = `<pre><code>${escapeHtml(code.lines.join("\n"))}</code></pre>`;
    // An indented code block belongs to the current step, so numbering stays in one list.
    if (list && code.indent >= 2) list.items[list.items.length - 1].blocks.push({ html: block });
    else html.push(block);
    code = null;
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (code !== null) {
      if (/^\s*```/.test(line)) closeCode();
      else code.lines.push(line.replace(new RegExp(`^ {0,${code.indent}}`), ""));
      continue;
    }
    let match;
    if ((match = line.match(/^(\s*)```/))) {
      const indent = match[1].length;
      if (list && indent >= 2) { flushParagraph(); flushQuote(); } else flushAll();
      code = { indent, lines: [] };
    } else if (!line.trim()) {
      flushParagraph();
      flushQuote();
    } else if (line.includes("|") && /^\s*\|?(\s*:?-+:?\s*\|)+(\s*:?-+:?\s*)?$/.test(lines[i + 1] || "")) {
      flushAll();
      const row = (text, tag) => `<tr>${tableCells(text).map((c) => `<${tag}>${inlineMarkdown(c)}</${tag}>`).join("")}</tr>`;
      const rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|"); i += 1) rows.push(row(lines[i], "td"));
      i -= 1;
      html.push(`<div class="table-wrap"><table><thead>${row(line, "th")}</thead><tbody>${rows.join("")}</tbody></table></div>`);
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      flushAll();
      html.push("<hr>");
    } else if ((match = line.match(/^(#{1,6})\s+(.*)$/))) {
      flushAll();
      const level = match[1].length <= 2 ? 3 : 4;
      html.push(`<h${level}>${inlineMarkdown(match[2])}</h${level}>`);
    } else if ((match = line.match(/^>\s?(.*)$/))) {
      flushParagraph();
      flushList();
      quote.push(match[1]);
    } else if ((match = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/))) {
      flushParagraph();
      flushQuote();
      const [, indent, marker, text] = match;
      const type = /\d/.test(marker) ? "ol" : "ul";
      if (list && indent.length >= 2) {
        const { blocks } = list.items[list.items.length - 1];
        if (!blocks[blocks.length - 1]?.sub) blocks.push({ sub: [] });
        blocks[blocks.length - 1].sub.push(text);
        continue;
      }
      if (!list || list.type !== type) {
        flushList();
        list = { type, start: type === "ol" ? parseInt(marker, 10) : 1, items: [] };
      }
      list.items.push({ text, blocks: [] });
    } else if (list && /^\s+/.test(line)) {
      const item = list.items[list.items.length - 1];
      if (item.blocks.length) item.blocks.push({ text: line.trim() });
      else item.text += ` ${line.trim()}`;
    } else {
      flushQuote();
      flushList();
      paragraph.push(line);
    }
  }
  if (code !== null) closeCode();
  flushAll();
  return html.join("");
}

// --- Chat ---------------------------------------------------------------------

function showEmptyState() {
  const examples = EXAMPLES.map(([role, question]) =>
    el("button", { type: "button", onclick: () => { ui.input.value = question; ui.input.focus(); } },
      el("b", { text: role }), question));
  ui.messages.replaceChildren(
    el("div", { class: "empty" },
      el("h2", { text: "Start an incident investigation" }),
      el("p", { text: "Answers are grounded in your uploaded runbooks, with web search as a fallback." }),
      ...examples));
}

function checkChip(label, value) {
  if (value === true) return el("span", { class: "chip ok", text: `${label} ✓` });
  if (value === false) return el("span", { class: "chip bad", text: `${label} ✗` });
  return null;
}

function messageFooter(details) {
  const count = details.sources.length;
  return el("div", { class: "message-footer" },
    el("span", { class: `chip ${details.evidence_source}`, text: SOURCE_LABELS[details.evidence_source] }),
    checkChip("IsSUP", details.checks.supported),
    checkChip("IsUSE", details.checks.useful),
    el("button", {
      type: "button",
      class: "link-button",
      text: count ? `View ${count} source${count > 1 ? "s" : ""}` : "View details",
      onclick: () => showEvidence(details, null, true),
    }));
}

function addMessage(role, content, details) {
  ui.messages.querySelector(".empty")?.remove();
  const body = el("div", { class: "body" });
  if (role === "assistant") {
    body.innerHTML = renderMarkdown(content);
    body.addEventListener("click", (event) => {
      const cite = event.target.closest(".cite");
      if (cite && details) showEvidence(details, cite.dataset.n, true);
    });
  } else {
    body.textContent = content;
  }
  const message = el("article", { class: `message ${role}` },
    el("div", { class: "who", text: role === "user" ? "You" : "Incident Copilot" }),
    body,
    role === "assistant" && details ? messageFooter(details) : null);
  ui.messages.append(message);
  return message;
}

function scrollToMessage(message) {
  ui.messages.scrollTo({ top: message.offsetTop - 8 });
}

function addPending() {
  const label = el("span", { text: "Investigating…" });
  const node = el("article", { class: "message assistant pending" },
    el("div", { class: "body" }, el("span", { class: "spinner" }), label));
  const started = Date.now();
  const timer = setInterval(() => {
    label.textContent = `Investigating: retrieving, grading and verifying… ${Math.round((Date.now() - started) / 1000)}s`;
  }, 1000);
  ui.messages.querySelector(".empty")?.remove();
  ui.messages.append(node);
  return { node, stop: () => { clearInterval(timer); node.remove(); } };
}

async function send(text) {
  const message = text.trim();
  if (!message || busy) return;
  busy = true;
  ui.send.disabled = true;
  ui.input.value = "";
  const currentView = view;
  const sentThread = threadId;
  scrollToMessage(addMessage("user", message));
  const pending = addPending();
  try {
    const reply = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, thread_id: threadId }),
    });
    pending.stop();
    if (currentView === view) {
      threadId = reply.thread_id;
      writeStorage("eir-thread", threadId);
      scrollToMessage(addMessage("assistant", reply.answer, reply));
      showEvidence(reply);
    } else if (threadId === reply.thread_id) {
      openConversation(threadId); // switched away and back while it was running
    }
    loadHistory();
  } catch (error) {
    pending.stop();
    if (currentView === view || (sentThread && threadId === sentThread)) {
      addMessage("error", error.message).querySelector(".who").textContent = "Error";
      ui.messages.scrollTo({ top: ui.messages.scrollHeight });
      if (!ui.input.value) ui.input.value = message;
    }
  } finally {
    busy = false;
    ui.send.disabled = false;
  }
}

// --- Evidence panel -------------------------------------------------------------

function resetEvidence() {
  ui.evidence.replaceChildren(el("p", { class: "muted", text: "Evidence, sources and quality checks for an answer appear here." }));
}

function checkRow(label, value, empty = "Not needed") {
  const [cls, text] = value === true ? ["ok", "Passed"] : value === false ? ["bad", "Failed"] : ["", empty];
  return el("div", { class: "check" }, el("span", { text: label }), el("span", { class: `chip ${cls}`, text }));
}

function sourceItem(source) {
  const safeUrl = source.url && /^https?:\/\//i.test(source.url) ? source.url : null;
  const where = source.type === "web" ? "Web" : `Runbook · chunk ${source.chunk + 1}`;
  return el("li", { class: "source", "data-source": source.index },
    el("div", { class: "source-title" },
      el("span", { class: "num", text: `[${source.index}]` }),
      safeUrl ? el("a", { href: safeUrl, target: "_blank", rel: "noopener noreferrer", text: source.title }) : el("span", { text: source.title })),
    el("div", { class: "muted", text: `${where} · score ${source.score.toFixed(2)}` }),
    el("details", {}, el("summary", { text: "Show passage" }), el("pre", { class: "passage", text: source.snippet })));
}

function showEvidence(details, highlight, focus) {
  const sources = details.sources.length
    ? el("ul", { class: "sources" }, ...details.sources.map(sourceItem))
    : el("p", { class: "muted", text: "No sources were used for this answer." });
  ui.evidence.replaceChildren(
    el("span", { class: `chip ${details.evidence_source}`, text: SOURCE_LABELS[details.evidence_source] }),
    el("div", { class: "checks" },
      checkRow("IsSUP · supported by evidence", details.checks.supported),
      // IsUSE does not run when IsSUP still fails after the last revision.
      checkRow("IsUSE · useful and actionable", details.checks.useful,
        details.checks.supported === false ? "Not reached" : "Not needed")),
    el("p", { class: "muted", text: `Query rewrites: ${details.checks.retries} · Answer revisions: ${details.checks.revisions}` }),
    el("h3", { text: "Sources" }),
    sources,
    el("h3", { text: "Investigation steps" }),
    el("ol", { class: "workflow" }, ...details.steps.map((step) => el("li", { text: step }))));

  if (focus && window.matchMedia("(max-width: 900px)").matches) setTab("evidence");
  if (highlight) {
    const node = ui.evidence.querySelector(`[data-source="${highlight}"]`);
    if (node) {
      node.classList.add("highlight");
      node.querySelector("details").open = true;
      node.scrollIntoView({ block: "nearest" });
    }
  }
}

// --- Upload, documents and history -----------------------------------------------

async function loadDocuments() {
  try {
    const data = await api("/api/documents");
    ui.uploadHint.textContent = `PDF, TXT, MD, DOCX · max ${data.max_upload_mb} MB each`;
    ui.banner.hidden = data.missing_keys.length === 0;
    ui.banner.textContent = data.missing_keys.length
      ? `Setup needed: ${data.missing_keys.join(", ")} missing. Add to .env and restart. Gemini and Pinecone are required for chat and upload; Tavily is used for web fallback.`
      : "";
    ui.documents.replaceChildren(...(data.documents.length
      ? data.documents.map((doc) => el("li", {},
          el("span", { class: "name", text: doc.filename }),
          el("span", { class: "muted", text: `${doc.chunks} chunk${doc.chunks > 1 ? "s" : ""}` })))
      : [el("li", { class: "muted", text: "No documents yet." })]));
  } catch (error) {
    showError(ui.documents, error);
  }
}

function showUploadStatus(results) {
  ui.uploadStatus.replaceChildren(...results.map((result) => {
    const text = result.status === "ingested" ? `✓ ${result.filename}: ${result.chunks} chunks added`
      : result.status === "failed" ? `✗ ${result.filename}: ${result.error}`
      : `Uploading ${result.filename}…`;
    return el("li", { class: result.status, text });
  }));
}

async function upload(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  showUploadStatus(files.map((file) => ({ filename: file.name, status: "uploading" })));
  try {
    const data = await api("/api/upload", { method: "POST", body: form });
    showUploadStatus(data.results);
    loadDocuments();
  } catch (error) {
    showUploadStatus(files.map((file) => ({ filename: file.name, status: "failed", error: error.message })));
  } finally {
    ui.fileInput.value = "";
  }
}

async function loadHistory() {
  try {
    const data = await api("/api/history");
    ui.history.replaceChildren(...(data.conversations.length
      ? data.conversations.map((item) => el("li", {},
          el("button", {
            type: "button",
            class: item.thread_id === threadId ? "active" : null,
            onclick: () => openConversation(item.thread_id),
          },
          el("span", { class: "title", text: item.title }),
          el("span", { class: "muted", text: new Date(item.updated_at).toLocaleString() }))))
      : [el("li", { class: "muted", text: "No conversations yet." })]));
  } catch (error) {
    showError(ui.history, error);
  }
}

async function openConversation(id) {
  const currentView = ++view;
  try {
    const data = await api(`/api/history?thread_id=${encodeURIComponent(id)}`);
    if (currentView !== view) return;
    threadId = id;
    writeStorage("eir-thread", id);
    ui.messages.replaceChildren();
    let lastDetails = null;
    for (const message of data.messages) {
      const details = message.role === "assistant" ? message : null;
      addMessage(message.role, message.content, details);
      lastDetails = details || lastDetails;
    }
    ui.messages.scrollTo({ top: ui.messages.scrollHeight });
    if (lastDetails) showEvidence(lastDetails);
    else resetEvidence();
    setTab("chat");
    loadHistory();
  } catch {
    if (currentView === view) newIncident();
  }
}

function newIncident() {
  view += 1;
  threadId = null;
  writeStorage("eir-thread", null);
  showEmptyState();
  resetEvidence();
  setTab("chat");
  loadHistory();
  ui.input.focus();
}

// --- Events -----------------------------------------------------------------------

ui.form.addEventListener("submit", (event) => {
  event.preventDefault();
  send(ui.input.value);
});
ui.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    send(ui.input.value);
  }
});
ui.newChat.addEventListener("click", newIncident);
ui.tabs.forEach((tab) => tab.addEventListener("click", () => setTab(tab.dataset.tab)));
ui.fileInput.addEventListener("change", () => upload(ui.fileInput.files));
["dragenter", "dragover"].forEach((type) => ui.dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  ui.dropzone.classList.add("dragging");
}));
["dragleave", "drop"].forEach((type) => ui.dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  ui.dropzone.classList.remove("dragging");
}));
ui.dropzone.addEventListener("drop", (event) => upload(event.dataTransfer.files));

showEmptyState();
resetEvidence();
loadDocuments();
if (threadId) openConversation(threadId);
else loadHistory();
