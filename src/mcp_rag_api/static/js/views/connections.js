/* Tela Conexões — apps autorizados pelo OAuth do MCP (Claude etc.), com Revogar (plan-web-17). */
import { api } from "../api.js";
import { t } from "../i18n.js";
import { icon, loadIcons } from "../icons.js";
import { escHtml, fmtDate, fmtAgo, uiConfirm, uiError, showLoadError } from "../ui.js";
import { state } from "../state.js";
import { accessChips } from "../access.js";
import { clientsHtml, bindClients } from "../ai-clients.js";

// endereço do conector MCP com botão de copiar (plan-web-36)
const connectUrlHtml = () => `
  <div class="connect-url">
    <code>${escHtml(location.origin)}/mcp</code>
    <button class="btn sm" type="button" data-copy-url>${icon("copy", 14)}<span>${t("common.copy")}</span></button>
  </div>`;

function grantRow(g, showUser) {
  const who = g.agent_slug
    ? `<span class="chip">${icon("bot", 12)}<span class="chip-text">${escHtml(g.agent_name || g.agent_slug)}</span></span>`
    : `<span class="tcell-who">${icon("circle-user-round", 14)}<span class="chip-text">${escHtml(showUser ? g.username : t("connections.asYou"))}</span></span>`;
  const folders = g.collections.length ? g.collections.join(", ") : t("connections.allFolders");
  // "Eu mesmo" de admin: agentes que a conexão pode assumir com agent_slug (plan-web-44)
  const acting = g.acting
    ? ` · ${escHtml(g.acting.all ? t("connections.actingAll") : t("connections.actingSome", { agents: g.acting.agents.join(", ") }))}`
    : "";
  return `
    <div class="trow">
      <div class="tcell-main">
        <span class="row-icon">${icon("plug")}</span>
        <div class="grow">
          <div class="row-title">${escHtml(g.client_name)}</div>
          <div class="muted" title="${escHtml(folders)}">${escHtml(g.redirect_host || "")} · ${escHtml(folders)}${acting}</div>
        </div>
      </div>
      <div class="tcell">${g.agent_slug ? `<span class="muted">${t("connections.agentProfile")}</span>` : accessChips(g.scopes)}</div>
      <div class="tcell">${who}</div>
      <div class="tcell" title="${fmtDate(g.created_at)}">${fmtAgo(g.created_at)}</div>
      <div class="tcell ${g.last_used_at ? "" : "muted"}" title="${g.last_used_at ? fmtDate(g.last_used_at) : t("keys.neverUsed")}">${g.last_used_at ? fmtAgo(g.last_used_at) : t("keys.neverUsed")}</div>
      <div class="tcell-actions">
        <button class="btn sm ghost danger-text" data-revoke-grant="${g.id}" data-name="${escHtml(g.client_name)}">${icon("ban", 14)}<span>${t("keys.revoke")}</span></button>
      </div>
    </div>`;
}

async function renderConnectionsList() {
  const body = document.getElementById("page-body");
  const isAdmin = state.user.role === "admin";
  const all = isAdmin && state.connectionsAll === true;
  let grants;
  try {
    grants = await api.get("/oauth/grants", all ? { all: "true" } : undefined);
  } catch (err) {
    showLoadError(body, { title: t("connections.loadFailed"), err, retry: () => renderConnectionsList() });
    return;
  }
  body.innerHTML = `
    <div class="page-col">
      <div class="section-head">
        <span class="muted">${t("connections.count", { count: grants.length })}</span>
        ${isAdmin ? `<label class="consent-perm"><input type="checkbox" id="connections-all" ${all ? "checked" : ""} /><span>${t("connections.showAll")}</span></label>` : ""}
      </div>
      ${
        grants.length
          ? `<div class="data-table">
               <div class="trow thead">
                 <div>${t("connections.col.app")}</div><div>${t("keys.col.scopes")}</div><div>${t("connections.col.as")}</div><div>${t("connections.col.connected")}</div><div>${t("keys.col.lastUsed")}</div><div></div>
               </div>
               ${grants.map((g) => grantRow(g, all)).join("")}
             </div>
             <div class="connect-foot">${connectUrlHtml()}</div>`
          : `<div class="empty-hero">
               <span class="empty-hero-icon">${icon("plug", 22)}</span>
               <strong>${t("connections.empty")}</strong>
               <span class="muted">${t("connections.emptyHint")}</span>
               ${connectUrlHtml()}
             </div>`
      }
      <section class="connect-ai">
        <h2 class="section-title">${t("connections.addTitle")}</h2>
        ${clientsHtml()}
      </section>
    </div>`;
  await loadIcons(body);
  // o mesmo catálogo do assistente /setup; login pelo navegador só com https público e PUBLIC_URL certo
  const status = await fetch("/setup/api/status").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  bindClients(body.querySelector(".connect-ai"), {
    origin: location.origin,
    oauth: Boolean(status?.oauth && status.public_url === location.origin),
    canMakeKey: isAdmin,
  });
  body.querySelector("[data-copy-url]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    await navigator.clipboard.writeText(`${location.origin}/mcp`);
    btn.querySelector("span:not([data-icon])").textContent = t("common.copied");
  });
  body.querySelector("#connections-all")?.addEventListener("change", (e) => {
    state.connectionsAll = e.target.checked;
    renderConnectionsList();
  });
  for (const btn of body.querySelectorAll("[data-revoke-grant]")) {
    btn.addEventListener("click", async () => {
      const ok = await uiConfirm({
        title: t("connections.revokeTitle"),
        message: t("connections.revokeMsg", { app: btn.dataset.name }),
        confirmLabel: t("keys.revoke"),
        tone: "danger",
      });
      if (!ok) return;
      try {
        await api.post(`/oauth/grants/${btn.dataset.revokeGrant}/revoke`);
        await renderConnectionsList();
      } catch (err) {
        await uiError(t("connections.revokeFailed"), err);
      }
    });
  }
}

export { renderConnectionsList };
