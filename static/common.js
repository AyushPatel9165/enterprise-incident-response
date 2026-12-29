"use strict";

/* Shared helpers, shell renderer, auth guard, and safe Markdown renderer (zero external deps, CSP-safe). */

const NAV_ITEMS = [
  ["overview", "/overview", "Overview", "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"],
  ["command-center", "/command-center", "Incident Command Center", "M12 22c5.5 0 10-4.5 10-10S17.5 2 12 2 2 6.5 2 12s4.5 10 10 10zm0-14v4m0 4h.01"],
  ["copilot", "/copilot", "AI Copilot", "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"],
  ["documents", "/documents", "Documents", "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6"],
  ["knowledge-base", "/knowledge-base", "Knowledge Base", "M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"],
  ["evidence", "/evidence", "Evidence Explorer", "M9 11l3 3L22 4M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"],
  ["workflow", "/workflow", "AI Workflow", "M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9"],
  ["audit", "/audit", "Audit Logs", "M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M9 5a2 2 0 0 0 2 2h2a2 2 0 0 0 2-2M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2"],
  ["integrations", "/integrations", "Integrations", "M12 2v4m0 12v4M4.93 4.93l2.83 2.83m8.48 8.48 2.83 2.83M2 12h4m12 0h4"],
  ["settings", "/settings", "Settings", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01A1.65 1.65 0 0 0 9 3.09V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"],
];

const SOURCE_LABELS = {
  runbooks: "Private runbooks",
  web: "Web search (Tavily)",
  conversation: "Conversation only",
  none: "No reliable evidence",
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function svgPath(d, size = 18, stroke = "currentColor", fill = "none", width = 1.9) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", d);
  p.setAttribute("fill", fill);
  p.setAttribute("stroke", stroke);
  p.setAttribute("stroke-width", String(width));
  p.setAttribute("stroke-linecap", "round");
  p.setAttribute("stroke-linejoin", "round");
  svg.append(p);
  return svg;
}

function shieldLogo(size = 24) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");
  const outer = document.createElementNS(ns, "path");
  outer.setAttribute("d", "M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5l-8-3Z");
  outer.setAttribute("fill", "#FF6B2C");
  const check = document.createElementNS(ns, "path");
  check.setAttribute("d", "m8.5 12 2.4 2.4 4.8-4.9");
  check.setAttribute("fill", "none");
  check.setAttribute("stroke", "#050505");
  check.setAttribute("stroke-width", "2.4");
  check.setAttribute("stroke-linecap", "round");
  check.setAttribute("stroke-linejoin", "round");
  svg.append(outer, check);
  return svg;
}

async function api(path, options) {
  const res = await fetch(path, { credentials: "same-origin", ...options });
  let body = null;
  try { body = await res.json(); } catch { /* empty or non-JSON */ }
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    const next = encodeURIComponent(location.pathname + location.search);
    location.href = `/login?next=${next}`;
    throw new Error("Sign in required.");
  }
  if (!res.ok) {
    let detail = "";
    if (body && typeof body.detail === "string") {
      detail = body.detail;
    } else if (body && Array.isArray(body.detail)) {
      detail = body.detail
        .map((item) => {
          const field = Array.isArray(item?.loc) ? item.loc.filter((p) => p !== "body").join(".") : "";
          const msg = item?.msg || "Invalid value";
          return field ? `${field}: ${msg}` : msg;
        })
        .join("; ");
    } else if (body && body.detail) {
      detail = JSON.stringify(body.detail);
    }
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return body;
}

function safeNext(fallback = "/overview") {
  const raw = new URLSearchParams(location.search).get("next") || "";
  if (raw.startsWith("/") && !raw.startsWith("//") && !raw.includes("\\")) return raw;
  return fallback;
}

function fmtDate(iso) {
  if (!iso) return "—";
  try { return new Date(iso).toLocaleString(); } catch { return iso; }
}

function fmtSeverityClass(sev) {
  return sev === "Critical" ? "bad" : sev === "High" ? "warn" : sev === "Medium" ? "orange" : "";
}

function fmtStatusClass(status) {
  return status === "Resolved" || status === "success" ? "ok" : status === "Contained" ? "orange" : status === "failed" ? "bad" : "warn";
}

/* Shared sidebar + topbar shell for all 10 workspace screens */
async function initWorkspace(activeKey, crumbLabel, rightNodes = []) {
  const shell = document.getElementById("shell");
  if (!shell) return null;

  let me;
  try {
    me = await api("/api/auth/me");
  } catch {
    location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
    return null;
  }
  if (!me.authenticated || !me.user) {
    location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
    return null;
  }

  const sidebar = el("aside", { class: "sidebar", "aria-label": "Workspace Navigation" },
    el("div", { class: "sidebar-top-row" },
      el("a", { class: "sidebar-brand", href: "/overview" }, shieldLogo(24), "EIR Copilot"),
      el("button", {
        type: "button",
        class: "btn ghost sm drawer-close",
        "aria-label": "Close navigation menu",
        text: "×",
        onclick: () => shell.classList.remove("nav-open"),
      })),
    el("nav", { class: "sidebar-nav" },
      ...NAV_ITEMS.map(([key, href, label, icon]) =>
        el("a", { href, class: key === activeKey ? "active" : null, "aria-current": key === activeKey ? "page" : null },
          svgPath(icon, 17), label))),
    el("div", { class: "sidebar-user" },
      el("div", { class: "u-3922d3", },
        el("div", { class: "name", text: me.user.name }),
        el("div", { class: "role", text: me.user.role })),
      el("button", {
        type: "button",
        class: "btn ghost sm",
        title: "Sign out",
        "aria-label": "Sign out",
        onclick: async () => {
          try { await api("/api/auth/logout", { method: "POST" }); } finally { location.href = "/login"; }
        },
      }, svgPath("M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9", 16))));

  const topbar = el("header", { class: "workspace-top" },
    el("div", { class: "crumb" },
      el("button", {
        type: "button",
        class: "menu-btn",
        "aria-label": "Toggle menu",
        text: "Menu",
        onclick: () => shell.classList.toggle("nav-open"),
      }),
      el("span", { text: "Workspace /" }),
      el("b", { text: crumbLabel })),
    el("div", { class: "top-right" },
      el("span", { class: "pill ok" }, el("span", { class: "dot" }), me.user.role),
      ...rightNodes));

  shell.prepend(sidebar);
  const main = shell.querySelector(".workspace-main");
  if (main) main.prepend(topbar);
  main?.addEventListener("click", (event) => {
    if (shell.classList.contains("nav-open") && !event.target.closest(".menu-btn")) {
      shell.classList.remove("nav-open");
    }
  });
  return me.user;
}

/* Safe HTML-escaped Markdown renderer with inline citations + copyable code blocks */
function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function inlineMarkdown(text) {
  const codes = [];
  const urls = [];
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

function renderMarkdown(source) {
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  const html = [];
  let para = [];
  let list = null;
  let quote = [];
  let code = null;

  const flushP = () => { if (para.length) html.push(`<p>${para.map(inlineMarkdown).join("<br>")}</p>`); para = []; };
  const flushQ = () => { if (quote.length) html.push(`<blockquote>${quote.map(inlineMarkdown).join("<br>")}</blockquote>`); quote = []; };
  const flushL = () => {
    if (!list) return;
    const tag = list.type === "ol" ? "ol" : "ul";
    html.push(`<${tag}>${list.items.map((it) => `<li>${inlineMarkdown(it.text)}${it.blocks.join("")}</li>`).join("")}</${tag}>`);
    list = null;
  };
  const flushAll = () => { flushP(); flushQ(); flushL(); };
  const closeCode = () => {
    const block = `<div class="code-block"><pre><code>${escapeHtml(code.lines.join("\n"))}</code></pre><button type="button" class="copy-btn">Copy</button></div>`;
    if (list && code.indent >= 2) list.items[list.items.length - 1].blocks.push(block);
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
    let m;
    if ((m = line.match(/^(\s*)```/))) {
      const indent = m[1].length;
      if (list && indent >= 2) { flushP(); flushQ(); } else flushAll();
      code = { indent, lines: [] };
    } else if (!line.trim()) { flushP(); flushQ(); }
    else if (line.includes("|") && /^\s*\|?(\s*:?-+:?\s*\|)+(\s*:?-+:?\s*)?$/.test(lines[i + 1] || "")) {
      flushAll();
      const cells = (r, tag) => `<tr>${r.trim().replace(/^\||\|$/g, "").split("|").map((c) => `<${tag}>${inlineMarkdown(c.trim())}</${tag}>`).join("")}</tr>`;
      const rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|"); i += 1) rows.push(cells(lines[i], "td"));
      i -= 1;
      html.push(`<div class="table-wrap"><table><thead>${cells(line, "th")}</thead><tbody>${rows.join("")}</tbody></table></div>`);
    } else if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { flushAll(); html.push(`<h3>${inlineMarkdown(m[2])}</h3>`); }
    else if ((m = line.match(/^>\s?(.*)$/))) { flushP(); flushL(); quote.push(m[1]); }
    else if ((m = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/))) {
      flushP(); flushQ();
      const type = /\d/.test(m[2]) ? "ol" : "ul";
      if (!list || list.type !== type) { flushL(); list = { type, items: [] }; }
      list.items.push({ text: m[3], blocks: [] });
    } else { flushQ(); flushL(); para.push(line); }
  }
  if (code !== null) closeCode();
  flushAll();
  return html.join("");
}

async function copyCodeButton(btn) {
  const txt = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
  if (!txt) return;
  try {
    await navigator.clipboard.writeText(txt);
    btn.textContent = "Copied";
    btn.classList.add("copied");
    setTimeout(() => { btn.textContent = "Copy"; btn.classList.remove("copied"); }, 1400);
  } catch { btn.textContent = "Copy"; }
}

/* Password strength helper for Register & Reset Password */
function bindPasswordStrength(input, barsEl, rulesEl, labelEl) {
  const update = () => {
    const v = input.value;
    const checks = {
      len: v.length >= 12,
      case: /[A-Z]/.test(v) && /[a-z]/.test(v),
      num: /\d/.test(v),
      sym: /[^A-Za-z0-9]/.test(v),
    };
    const score = Object.values(checks).filter(Boolean).length;
    [...barsEl.children].forEach((b, i) => b.classList.toggle("on", i < score));
    barsEl.classList.toggle("strong", score === 4);
    Object.entries(checks).forEach(([k, ok]) => {
      rulesEl.querySelector(`[data-rule="${k}"]`)?.classList.toggle("ok", ok);
    });
    labelEl.textContent = !v ? "Enter password" : score === 4 ? "Strong" : score >= 2 ? "Fair" : "Weak";
  };
  input.addEventListener("input", update);
  update();
}
