"use strict";

(async () => {
  const user = await initWorkspace("copilot", "AI Copilot");
  if (!user) return;

  const threadList = document.getElementById("thread-list");
  const messagesEl = document.getElementById("chat-messages");
  const quickEl = document.getElementById("quick-prompts");
  const form = document.getElementById("copilot-form");
  const input = document.getElementById("copilot-input");
  const sendBtn = document.getElementById("copilot-send");

  const EXAMPLES = [
    ["SRE / DevOps", "Our API gateway is returning 502 errors after a deployment. What are the likely causes and how do I troubleshoot?"],
    ["Platform / IT", "What is the procedure when a Kubernetes pod is stuck in CrashLoopBackOff?"],
    ["Incident Commander", "Checkout is failing because database connections are exhausted. How should we triage, and when should we escalate?"],
  ];

  const params = new URLSearchParams(location.search);
  let threadId = params.get("thread_id");
  const incidentId = params.get("incident_id");
  let showBadges = true;
  let busy = false;

  try {
    const s = await api("/api/settings");
    showBadges = Boolean(s.settings?.show_verification_badges ?? true);
  } catch { /* default true */ }

  quickEl.replaceChildren(...EXAMPLES.map(([label, q]) =>
    el("button", { type: "button", class: "btn secondary sm pill", text: label, onclick: () => { input.value = q; input.focus(); } })));

  function renderEmpty() {
    messagesEl.replaceChildren(
      el("div", { class: "card u-890478" },
        el("span", { class: "pill orange u-761d3a", text: "LangGraph Self-RAG" }),
        el("h2", { class: "u-9e5c33", text: "Grounded Incident Copilot" }),
        el("p", { class: "muted u-905d8b", text: "Ask an incident question grounded in your private Pinecone runbooks with Tavily web fallback and IsSUP/IsUSE verification." }),
        el("div", { class: "u-f6641f", },
          ...EXAMPLES.map(([role, q]) =>
            el("button", { type: "button", class: "card tight card-hover u-a9b6cb", onclick: () => { input.value = q; input.focus(); } },
              el("div", { class: "mono small text-primary u-d44f6d", text: role }),
              el("div", { class: "u-5e0faa", text: q }))))));
  }

  function addMsg(role, content, details) {
    if (role === "user") {
      messagesEl.append(el("article", { class: "msg user" }, el("div", { class: "bubble", text: content })));
      return;
    }
    if (role === "error") {
      messagesEl.append(el("article", { class: "msg" }, el("div", { class: "alert error", text: content })));
      return;
    }
    const body = el("div", { class: "resp-body" });
    body.innerHTML = renderMarkdown(content);
    const drawer = el("div", { class: "citations-drawer", hidden: true });
    const sources = details?.sources || [];

    const populateDrawer = (highlightN) => {
      drawer.hidden = false;
      drawer.replaceChildren(
        sources.length
          ? el("div", { class: "u-f6641f", }, ...sources.map((s) =>
              el("div", { class: `citation-card ${String(s.index) === String(highlightN) ? "hl" : ""}` },
                el("div", { class: "u-2b3395", },
                  el("strong", { class: "text-primary mono", text: `[${s.index}] ${s.title}` }),
                  el("span", { class: "pill ok", text: Number(s.score || 0).toFixed(2) })),
                s.url && /^https?:\/\//i.test(s.url) ? el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", class: "small mono", text: s.url }) : null,
                el("pre", { text: s.snippet || "" }))))
          : el("p", { class: "muted small", text: "No external or runbook sources were used." }));
    };

    body.addEventListener("click", (e) => {
      const cp = e.target.closest(".copy-btn");
      if (cp) { copyCodeButton(cp); return; }
      const cite = e.target.closest(".cite");
      if (cite && details) populateDrawer(cite.dataset.n);
    });

    const checks = details?.checks || {};
    const headPills = [];
    if (showBadges && details) {
      if (checks.supported !== null && checks.supported !== undefined) {
        headPills.push(el("span", { class: `pill ${checks.supported ? "ok" : "bad"}`, text: `IsSUP: ${checks.supported ? "Verified" : "Failed"}` }));
      }
      if (checks.useful !== null && checks.useful !== undefined) {
        headPills.push(el("span", { class: `pill ${checks.useful ? "ok" : "bad"}`, text: `IsUSE: ${checks.useful ? "Passed" : "Failed"}` }));
      }
    }

    const steps = details?.steps || [];
    const stepsDrawer = el("div", { class: "steps-drawer", hidden: true },
      steps.length
        ? el("ol", { class: "timeline" }, ...steps.map((s) => el("li", { text: s })))
        : el("p", { class: "muted small", text: "No workflow trace recorded." }));

    const card = el("div", { class: "resp-card" },
      el("div", { class: "resp-head" },
        el("span", { class: "resp-head-title" }, shieldLogo(18), "Grounded Investigation Response"),
        el("div", { class: "u-8baf0a", }, ...headPills)),
      body,
      details ? el("div", { class: "resp-foot" },
        el("span", { class: `pill ${details.evidence_source === "runbooks" ? "orange" : details.evidence_source === "web" ? "warn" : ""}`, text: SOURCE_LABELS[details.evidence_source] || details.evidence_source }),
        el("div", { class: "action-pair" },
          steps.length ? el("button", { type: "button", class: "btn ghost sm", text: `Workflow trace (${steps.length})`, onclick: () => { stepsDrawer.hidden = !stepsDrawer.hidden; } }) : null,
          el("button", { type: "button", class: "btn ghost sm text-primary", text: `View ${sources.length} grounded citation${sources.length === 1 ? "" : "s"} →`, onclick: () => { if (!drawer.hidden) drawer.hidden = true; else populateDrawer(null); } }))) : null,
      stepsDrawer,
      drawer);
    messagesEl.append(el("article", { class: "msg" }, card));
  }

  async function loadThreads() {
    const data = await api("/api/history");
    threadList.replaceChildren(...(data.conversations.length
      ? data.conversations.map((c) => el("li", {},
          el("button", { type: "button", class: c.thread_id === threadId ? "active" : null, onclick: () => openThread(c.thread_id) },
            el("span", { class: "t-title", text: c.title }),
            el("span", { class: "t-date", text: fmtDate(c.updated_at) }))))
      : [el("li", { class: "muted small", text: "No threads yet." })]));
  }

  async function openThread(id) {
    threadId = id;
    const data = await api(`/api/history?thread_id=${encodeURIComponent(id)}`);
    messagesEl.replaceChildren();
    data.messages.forEach((m) => addMsg(m.role, m.content, m.role === "assistant" ? m : null));
    messagesEl.scrollTop = messagesEl.scrollHeight;
    loadThreads();
  }

  document.getElementById("new-thread").addEventListener("click", () => {
    threadId = null;
    renderEmpty();
    loadThreads();
    input.focus();
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const message = input.value.trim();
    if (!message || busy) return;
    busy = true;
    sendBtn.disabled = true;
    input.value = "";
    if (messagesEl.querySelector(".card") && !messagesEl.querySelector(".msg")) messagesEl.replaceChildren();
    addMsg("user", message);
    const pending = el("article", { class: "msg" }, el("div", { class: "card tight mono small muted" }, el("span", { class: "spinner" }), "Investigating: retrieve → grade → verify…"));
    messagesEl.append(pending);
    messagesEl.scrollTop = messagesEl.scrollHeight;
    try {
      const reply = await api("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, thread_id: threadId, incident_id: incidentId || null }),
      });
      pending.remove();
      threadId = reply.thread_id;
      addMsg("assistant", reply.answer, reply);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      loadThreads();
    } catch (err) {
      pending.remove();
      addMsg("error", err.message);
      input.value = message;
    } finally {
      busy = false;
      sendBtn.disabled = false;
    }
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });

  if (threadId) openThread(threadId).catch(() => renderEmpty());
  else { renderEmpty(); loadThreads(); }
})();
