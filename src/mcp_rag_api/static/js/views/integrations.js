/* Integrações (plan-web-37d) — grade de cartões; cada um abre um painel lateral com o passo a passo.
   Só admin. As credenciais vão cifradas para o servidor e nunca voltam para a tela. */
import { api } from "../api.js";
import { t } from "../i18n.js";
import { icon, loadIcons } from "../icons.js";
import { emit } from "../events.js";
import { openImportModal, openImportProgress } from "./import.js";
import { escHtml, fmtAgo, uiConfirm, uiError, helpTip, errorText, showLoadError } from "../ui.js";

const TRELLO_ADMIN_URL = "https://trello.com/power-ups/admin";

// marca oficial do Notion (cubo com o N), sempre preta sobre branco
const NOTION_MARK = '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M4.459 4.208c.746.606 1.026.56 2.428.466l13.215-.793c.28 0 .047-.28-.046-.326L17.86 1.968c-.42-.326-.981-.7-2.055-.607L3.01 2.295c-.466.046-.56.28-.374.466zm.793 3.08v13.904c0 .747.373 1.027 1.214.98l14.523-.84c.841-.046.935-.56.935-1.167V6.354c0-.606-.233-.933-.748-.887l-15.177.887c-.56.047-.747.327-.747.933zm14.337.745c.093.42 0 .84-.42.888l-.7.14v10.264c-.608.327-1.168.514-1.635.514-.748 0-.935-.234-1.495-.933l-4.577-7.186v6.952L12.21 19s0 .84-1.168.84l-3.222.186c-.093-.186 0-.653.327-.746l.84-.233V9.854L7.822 9.76c-.094-.42.14-1.026.793-1.073l3.456-.233 4.764 7.279v-6.44l-1.215-.139c-.093-.514.28-.887.747-.933zM1.936 1.035l13.31-.98c1.634-.14 2.055-.047 3.082.7l4.249 2.986c.7.513.934.653.934 1.213v16.378c0 1.026-.373 1.634-1.68 1.726l-15.458.934c-.98.047-1.448-.093-1.962-.747l-3.129-4.06c-.56-.747-.793-1.306-.793-1.96V2.667c0-.839.374-1.54 1.447-1.632z"/></svg>';

// marca em static/logos/<id>.svg (fundo branco, nas cores oficiais); sem marca própria, um ícone da dash
const brand = (id) => `<span class="int-logo brand" aria-hidden="true"><img src="static/logos/${id}.svg" alt="" /></span>`;
const glyph = (name) => `<span class="int-logo glyph" aria-hidden="true">${icon(name, 22)}</span>`;

// catálogo: uma integração nova entra aqui (cartão) e em DRAWERS (conteúdo do painel)
const CATALOG = [
  { id: "mcp", name: () => t("integrations.mcp.name"), logo: glyph("bot"), action: "configure" },
  { id: "claude-code", name: () => "Claude Code", logo: brand("claude-code"), action: "configure" },
  { id: "obsidian", name: () => "Obsidian", logo: brand("obsidian"), action: "import" },
  { id: "trello", name: () => "Trello", logo: '<span class="int-logo trello" aria-hidden="true"><span></span><span></span></span>', action: "connect" },
  { id: "notion", name: () => "Notion", logo: `<span class="int-logo notion" aria-hidden="true">${NOTION_MARK}</span>`, action: "connect" },
  { id: "confluence", name: () => "Confluence", logo: brand("confluence"), action: "connect" },
  { id: "linear", name: () => "Linear", logo: brand("linear"), action: "connect" },
  { id: "jira", name: () => "Jira", logo: brand("jira"), action: "connect" },
  { id: "asana", name: () => "Asana", logo: brand("asana"), action: "connect" },
  { id: "clickup", name: () => "ClickUp", logo: brand("clickup"), action: "connect" },
  { id: "github", name: () => "GitHub", logo: brand("github"), action: "connect" },
  { id: "gitlab", name: () => "GitLab", logo: brand("gitlab"), action: "connect" },
  { id: "slack", name: () => "Slack", logo: brand("slack"), action: "connect" },
  { id: "discord", name: () => "Discord", logo: brand("discord"), action: "connect" },
  { id: "teams", name: () => "Microsoft Teams", logo: brand("teams"), action: "connect" },
  { id: "telegram", name: () => "Telegram", logo: brand("telegram"), action: "connect" },
  { id: "webhook", name: () => t("integrations.webhook.name"), logo: glyph("webhook"), action: "connect" },
  { id: "n8n", name: () => "n8n", logo: brand("n8n"), action: "connect" },
  { id: "make", name: () => "Make", logo: brand("make"), action: "connect" },
  { id: "zapier", name: () => "Zapier", logo: brand("zapier"), action: "connect" },
  { id: "google-drive", name: () => "Google Drive", logo: brand("google-drive"), action: "connect" },
  { id: "onedrive", name: () => "OneDrive / SharePoint", logo: brand("onedrive"), action: "connect" },
  { id: "dropbox", name: () => "Dropbox", logo: brand("dropbox"), action: "connect" },
  { id: "email", name: () => t("integrations.email.name"), logo: glyph("mail"), action: "connect" },
  { id: "google-calendar", name: () => t("integrations.google-calendar.name"), logo: brand("google-calendar"), action: "connect" },
  { id: "sentry", name: () => "Sentry", logo: brand("sentry"), action: "connect" },
  { id: "figma", name: () => "Figma", logo: brand("figma"), action: "connect" },
];

// avisos de saída: campos de cada destino (o passo a passo vem do i18n, integrations.<id>.step1..2)
const URL_FIELD = { key: "url", type: "password" };
const OUTGOING = {
  slack: { fields: [URL_FIELD], docs: "https://api.slack.com/apps" },
  discord: { fields: [URL_FIELD] },
  teams: { fields: [URL_FIELD] },
  telegram: { fields: [{ key: "token", type: "password" }, { key: "chat_id", type: "text" }], docs: "https://t.me/BotFather" },
  email: {
    fields: [
      { key: "host", type: "text", placeholder: "smtp.gmail.com" },
      { key: "port", type: "number", value: 587 },
      { key: "user", type: "text" },
      { key: "password", type: "password" },
      { key: "sender", type: "email", optional: true },
      { key: "to", type: "text" },
    ],
  },
  webhook: { fields: [URL_FIELD], signed: true },
  n8n: { fields: [URL_FIELD], signed: true },
  make: { fields: [URL_FIELD], signed: true },
  zapier: { fields: [URL_FIELD], signed: true },
};
const EVENTS = ["card.created", "card.moved", "card.review", "card.done", "card.blocked", "note.created", "note.updated"];
// canal de conversa começa só com o que pede atenção; webhook começa com tudo
const CHAT_DEFAULT = ["card.review", "card.done", "card.blocked"];

// recebem commits, MR/PR e CI por webhook: só o segredo gerado aqui, nenhum token deles
const GIT = ["github", "gitlab"];
// conectado, mas o repositório ainda não mandou nada (webhook por criar ou segredo errado)
const gitWaiting = (acc) =>
  (GIT.includes(acc?.provider) && !Object.keys(acc.account?.repos || {}).length) ||
  (acc?.provider === "google-calendar" && !acc.account?.read_at) ||
  (acc?.provider === "sentry" && !acc.account?.received_at);

// páginas viram notas e tarefas viram cartões: um token, um destino e a importação (que também atualiza)
// pick: rota que lista o que dá para escolher (espaços, times, projetos)
const ATLASSIAN = { url: "https://id.atlassian.com/manage/api-tokens", site: "Atlassian", fields: ["site", "email", "token"] };
// arquivos: em vez de uma lista, a pessoa cola os endereços das pastas (links)
const FILES = { kind: "pages", texts: "files", links: true, ownLabels: true };
const SECRETS = ["token", "secret"];
const IMPORTS = {
  notion: { kind: "pages", url: "https://app.notion.com/developers/connections", site: "Notion", fields: ["token"], extraStep: true },
  confluence: { kind: "pages", pick: "spaces", ...ATLASSIAN },
  linear: { kind: "tasks", pick: "projects", url: "https://linear.app/settings/account/security", site: "Linear", fields: ["token"] },
  jira: { kind: "tasks", pick: "projects", ...ATLASSIAN },
  asana: { kind: "tasks", pick: "projects", url: "https://app.asana.com/0/my-apps", site: "Asana", fields: ["token"] },
  clickup: { kind: "tasks", pick: "projects", url: "https://app.clickup.com/settings/apps", site: "ClickUp", fields: ["token"] },
  "google-drive": { ...FILES, url: "https://console.cloud.google.com/iam-admin/serviceaccounts", site: "Google Cloud", fields: ["token"], extraStep: true },
  onedrive: { ...FILES, url: "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade", site: "Microsoft Entra", fields: ["tenant", "client_id", "secret"], extraStep: true },
  dropbox: { ...FILES, url: "https://www.dropbox.com/developers/apps", site: "Dropbox", fields: ["client_id", "secret", "token"] },
  figma: { ...FILES, url: "https://www.figma.com/settings", site: "Figma", fields: ["token"] },
};

const DRAWERS = {
  mcp: { html: mcpDrawer, bind: bindMcp },
  "claude-code": { html: claudeCodeDrawer, bind: bindClaudeCode },
  "google-calendar": { html: calendarDrawer, bind: bindCalendar },
  sentry: { html: sentryDrawer, bind: bindSentry },
  obsidian: { html: obsidianDrawer, bind: bindObsidian },
  trello: { html: trelloDrawer, bind: bindTrello },
  ...Object.fromEntries(Object.keys(IMPORTS).map((id) => [id, { html: (opts) => importDrawer(id, opts), bind: (root) => bindImport(id, root) }])),
  ...Object.fromEntries(GIT.map((id) => [id, { html: (opts) => gitDrawer(id, opts), bind: (root) => bindGit(id, root) }])),
  ...Object.fromEntries(Object.keys(OUTGOING).map((id) => [id, { html: (opts) => outgoingDrawer(id, opts), bind: (root) => bindOutgoing(id, root) }])),
};

const view = { data: null, folders: [], tab: "all", query: "" };

const accountOf = (id) => view.data.items.find((i) => i.provider === id);
const normalize = (s) => s.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

async function renderIntegrations(main) {
  Object.assign(view, { data: null, tab: "all", query: "" });
  main.innerHTML = `
    <section class="page integrations-page">
      <header class="page-header"><h1>${icon("zap", 18)} ${t("integrations.title")}</h1><span class="sub">${t("integrations.sub")}</span></header>
      <div class="boards-col" id="int-body"><div class="muted">${t("common.loading")}</div></div>
    </section>`;
  await loadIcons(main);
  const body = document.getElementById("int-body");
  try {
    const [data, tree] = await Promise.all([api.get("/integrations"), api.get("/folders").catch(() => ({ collections: [] }))]);
    view.data = data;
    view.folders = tree.collections || [];
  } catch (err) {
    showLoadError(body, { title: t("integrations.loadFailed"), err, retry: () => renderIntegrations(main) });
    return;
  }
  body.innerHTML = `
    <div class="int-toolbar">
      <div class="seg" id="int-tabs" role="group" aria-label="${t("integrations.title")}"></div>
      <label class="field int-search">${icon("search", 15)}<input type="text" id="int-query" placeholder="${t("integrations.search")}" aria-label="${t("integrations.search")}" spellcheck="false" autocomplete="off" /></label>
    </div>
    <div class="int-grid" id="int-grid"></div>`;
  document.getElementById("int-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tab]");
    if (!btn) return;
    view.tab = btn.dataset.tab;
    paintGrid();
  });
  document.getElementById("int-query").addEventListener("input", (e) => {
    view.query = e.target.value;
    paintGrid();
  });
  document.getElementById("int-grid").addEventListener("click", (e) => {
    const card = e.target.closest("[data-open]");
    if (card) openDrawer(card.dataset.open);
  });
  paintGrid();
  await loadIcons(body);
}

/* ---------------------------------------------------------------- grade */

function cardHtml(item) {
  const acc = accountOf(item.id);
  const badge = item.soon
    ? `<span class="int-cta soon">${t("integrations.soon")}</span>`
    : acc
      ? `<span class="int-cta ${acc.last_error ? "error" : gitWaiting(acc) ? "wait" : "ok"}"><span class="status-dot"></span>${t(acc.last_error ? "integrations.attention" : gitWaiting(acc) ? "integrations.waiting" : "integrations.connected")}</span>`
      : `<span class="int-cta go">${icon("plug", 14)}${t(`integrations.${item.action}`)}</span>`;
  const inner = `
    <span class="int-card-top">${item.logo}${badge}</span>
    <span class="int-card-name">${item.name()}</span>
    <span class="int-card-desc">${t(`integrations.${item.id}.desc`)}</span>`;
  return item.soon
    ? `<div class="int-card soon">${inner}</div>`
    : `<button class="int-card" type="button" data-open="${item.id}" aria-haspopup="dialog">${inner}</button>`;
}

function paintGrid() {
  const connected = CATALOG.filter((i) => accountOf(i.id));
  const tab = (id, label) => `<button type="button" data-tab="${id}" class="${view.tab === id ? "active" : ""}" aria-pressed="${view.tab === id}">${label}</button>`;
  document.getElementById("int-tabs").innerHTML =
    tab("all", t("integrations.tab.all")) + tab("connected", `${t("integrations.tab.connected")}${connected.length ? ` <span class="muted">${connected.length}</span>` : ""}`);
  const q = normalize(view.query.trim());
  const items = (view.tab === "connected" ? connected : CATALOG).filter((i) => !q || normalize(`${i.name()} ${t(`integrations.${i.id}.desc`)}`).includes(q));
  const grid = document.getElementById("int-grid");
  grid.innerHTML = items.length
    ? items.map(cardHtml).join("")
    : `<div class="int-empty muted">${t(q ? "integrations.noMatch" : "integrations.noneConnected")}</div>`;
  loadIcons(grid);
}

async function refresh() {
  view.data = await api.get("/integrations");
  if (document.getElementById("int-grid")) paintGrid();
}

/* ---------------------------------------------------------------- painel lateral */

// Fica dentro do #main: trocar de tela ou cair a sessão leva o painel junto.
function openDrawer(id) {
  const item = CATALOG.find((i) => i.id === id);
  document.getElementById("int-drawer")?.remove();
  const root = document.createElement("div");
  root.className = "int-drawer-backdrop";
  root.id = "int-drawer";
  root.innerHTML = `
    <aside class="int-drawer" role="dialog" aria-modal="true" aria-labelledby="int-drawer-title" tabindex="-1">
      <header class="int-drawer-head">
        ${item.logo}
        <div class="grow"><h2 id="int-drawer-title">${item.name()}</h2><span class="muted">${t(`integrations.${id}.desc`)}</span></div>
        <button class="icon-btn" type="button" data-close title="${t("common.closeEsc")}" aria-label="${t("common.closeEsc")}">${icon("x", 18)}</button>
      </header>
      <div class="int-drawer-content"></div>
    </aside>`;
  document.getElementById("main").appendChild(root);
  const panel = root.querySelector(".int-drawer");

  const close = () => {
    document.removeEventListener("keydown", onKey);
    root.classList.add("closing");
    setTimeout(() => root.remove(), 180);
    document.querySelector(`[data-open="${id}"]`)?.focus();
  };
  const onKey = (e) => {
    if (!root.isConnected) return document.removeEventListener("keydown", onKey);
    if (document.querySelector(".dialog-backdrop")) return; // confirmação aberta por cima
    if (e.key === "Escape") return close();
    if (e.key !== "Tab") return;
    // o foco dá a volta dentro do painel
    const focusable = [...panel.querySelectorAll("a[href], button:not(:disabled), input")].filter((el) => el.offsetParent && el.tabIndex >= 0);
    const edge = e.shiftKey ? focusable[0] : focusable.at(-1);
    if (document.activeElement === edge || !panel.contains(document.activeElement) || (e.shiftKey && document.activeElement === panel)) {
      e.preventDefault();
      (e.shiftKey ? focusable.at(-1) : focusable[0]).focus();
    }
  };
  document.addEventListener("keydown", onKey);
  root.querySelector("[data-close]").addEventListener("click", close);
  // só fecha se o clique começou no fundo (não ao arrastar seleção de texto para fora)
  let downOnBackdrop = false;
  root.addEventListener("mousedown", (e) => (downOnBackdrop = e.target === root));
  root.addEventListener("click", (e) => downOnBackdrop && e.target === root && close());

  paintDrawer(id);
  loadIcons(root);
  panel.focus();
}

function paintDrawer(id, opts) {
  const content = document.querySelector("#int-drawer .int-drawer-content");
  if (!content) return;
  content.innerHTML = DRAWERS[id].html(opts);
  DRAWERS[id].bind(content);
  loadIcons(content);
}

const copyBox = (text) =>
  `<div class="int-copy"><code>${escHtml(text)}</code><button class="btn sm" type="button" data-copy="${escHtml(text)}">${icon("copy", 14)}<span data-label>${t("common.copy")}</span></button></div>`;

function bindCopy(root) {
  root.querySelectorAll("[data-copy]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(btn.dataset.copy);
      btn.querySelector("[data-label]").textContent = t("common.copied");
    }),
  );
}

const step = (title, body) => `<li><div class="int-step"><strong>${title}</strong>${body}</div></li>`;

/* ---------------------------------------------------------------- assistente de IA (MCP) */

function mcpDrawer() {
  return `
    <div class="int-drawer-body">
      <ol class="int-steps">
        ${step(
          t("integrations.mcp.step1"),
          copyBox(`${location.origin}/mcp`),
        )}
        ${step(t("integrations.mcp.step2"), `<p>${t("integrations.mcp.step2Help")}</p>`)}
        ${step(t("integrations.mcp.step3"), `<p>${t("integrations.mcp.step3Help")}</p>`)}
      </ol>
    </div>
    <footer class="int-drawer-foot"><button class="btn" type="button" data-connections>${t("integrations.mcp.manage")}</button></footer>`;
}

function bindMcp(root) {
  bindCopy(root);
  root.querySelector("[data-connections]").addEventListener("click", () => emit("navigate", { screen: "connections" }));
}

/* ---------------------------------------------------------------- Claude Code e Obsidian */

function claudeCodeDrawer() {
  return `
    <div class="int-drawer-body">
      <ol class="int-steps">
        ${step(t("integrations.claude-code.step1"), copyBox("/plugin marketplace add concilium-mcp/web-server") + copyBox("/plugin install concilium@concilium"))}
        ${step(t("integrations.claude-code.step2"), `<p>${t("integrations.claude-code.step2Help")}</p>${copyBox("export CONCILIUM_API_KEY=kb_sk_...")}`)}
        ${step(t("integrations.claude-code.step3"), `<p>${t("integrations.claude-code.step3Help")}</p>${copyBox("/concilium-init")}${copyBox(location.origin)}`)}
      </ol>
    </div>
    <footer class="int-drawer-foot"><button class="btn" type="button" data-keys>${t("integrations.claude-code.keys")}</button></footer>`;
}

function bindClaudeCode(root) {
  bindCopy(root);
  root.querySelector("[data-keys]").addEventListener("click", () => emit("navigate", { screen: "keys" }));
}

function obsidianDrawer() {
  return `
    <div class="int-drawer-body">
      <ol class="int-steps">
        ${step(t("integrations.obsidian.step1"), `<p>${t("integrations.obsidian.step1Help")}</p>`)}
        ${step(t("integrations.obsidian.step2"), `<p>${t("integrations.obsidian.step2Help")}</p>`)}
      </ol>
    </div>
    <footer class="int-drawer-foot"><button class="btn primary" type="button" data-import>${icon("folder-input", 14)}<span>${t("integrations.obsidian.start")}</span></button></footer>`;
}

function bindObsidian(root) {
  root.querySelector("[data-import]").addEventListener("click", () => {
    document.querySelector("#int-drawer [data-close]").click();
    void openImportModal({ vaultOnly: true });
  });
}

// roda a ação com o botão travado; o erro aparece no próprio painel
const runner = (root) => async (btn, fn) => {
  const box = root.querySelector("#out-error");
  box.classList.add("hidden");
  btn.disabled = true;
  try {
    await fn();
  } catch (ex) {
    box.textContent = errorText(ex);
    box.classList.remove("hidden");
    box.scrollIntoView({ block: "nearest" });
  } finally {
    btn.disabled = false;
  }
};

const secretBox = (title, help, secret) => `<div class="int-secret"><strong>${title}</strong><p>${help}</p>${copyBox(secret)}</div>`;

/* ---------------------------------------------------------------- GitHub e GitLab */

const gitOptions = (settings) =>
  ["review", "done"].map((k) => `<label class="check-row"><input type="checkbox" name="${k}" ${settings?.[k] ? "checked" : ""} /><span>${t(`integrations.git.${k}`)}</span></label>`).join("");

const readGit = (root) => Object.fromEntries(["review", "done"].map((k) => [k, root.querySelector(`[name="${k}"]`).checked]));

function gitDrawer(id, { secret = "" } = {}) {
  const acc = accountOf(id);
  const warnings = `${view.data.encryption ? "" : warn(t("integrations.noKey"))}${view.data.webhooks ? "" : warn(t("integrations.git.noHttps"), "soft")}`;
  const error = `<div class="form-error hidden" id="out-error" role="alert"></div>`;
  const options = `<fieldset class="int-events"><legend class="form-label">${t("integrations.git.move")}</legend>${gitOptions(acc?.settings)}</fieldset>`;
  if (!acc) {
    return `
      <form class="int-drawer-form" data-mode="connect">
        <div class="int-drawer-body">
          ${warnings}
          <p class="int-lead">${t("integrations.git.lead")}</p>
          <ul class="int-points">${["commits", "mr", "ci"].map((k) => `<li>${t(`integrations.git.point.${k}`)}</li>`).join("")}</ul>
          <div class="int-notices">${options}</div>
          <p class="int-note">${t("integrations.git.privacy")}</p>
          ${error}
        </div>
        <footer class="int-drawer-foot"><button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${icon("plug", 14)}<span>${t("integrations.git.generate")}</span></button></footer>
      </form>`;
  }
  const repos = Object.entries(acc.account?.repos || {}).sort((a, b) => b[1].localeCompare(a[1]));
  const url = `${location.origin}/integrations/${id}/webhook`;
  const steps = `
    <ol class="int-steps">
      ${step(t(`integrations.${id}.step1`), `<p>${t(`integrations.${id}.step1Help`)}</p>`)}
      ${step(t("integrations.git.url"), copyBox(url))}
      ${step(t("integrations.git.secret"), secret ? `<p>${t("integrations.git.secretOnce")}</p>${copyBox(secret)}` : `<p>${t("integrations.git.secretGone")}</p>`)}
      ${step(t("integrations.git.pick"), `<p>${t(`integrations.${id}.events`)}</p>`)}
    </ol>`;
  return `
    <form class="int-drawer-form" data-mode="settings">
      <div class="int-drawer-body">
        ${warnings}
        ${acc.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
        ${
          repos.length
            ? `<dl class="int-facts">${repos.map(([name, at]) => `<div><dt>${escHtml(name)}</dt><dd>${fmtAgo(at)}</dd></div>`).join("")}</dl>`
            : `<p class="int-lead">${t("integrations.git.waitingHelp")}</p>`
        }
        ${secret || !repos.length ? steps : `<details class="advanced"><summary>${icon("chevron-right", 14)}<span>${t("integrations.git.addRepo")}</span></summary><div class="advanced-body">${steps}</div></details>`}
        <div class="int-notices">${options}</div>
        <p class="int-note">${t("integrations.git.match")}</p>
        <div class="int-links">
          <button class="btn sm" type="button" data-rotate>${t("integrations.git.rotate")}</button>
          <button class="btn sm ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
        </div>
        ${error}
      </div>
      <footer class="int-drawer-foot"><button class="btn primary" type="submit">${t("common.save")}</button></footer>
    </form>`;
}

function bindGit(id, root) {
  bindCopy(root);
  const form = root.querySelector("form");
  const run = runner(root);
  const submit = form.querySelector('button[type="submit"]');
  const connect = async () => {
    const out = await api.post(`/integrations/git/${id}`, readGit(root));
    await refresh();
    paintDrawer(id, { secret: out.secret });
  };
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void run(submit, async () => {
      if (form.dataset.mode === "connect") return connect();
      await api.put(`/integrations/${accountOf(id).id}/git`, readGit(root));
      await refresh();
      submit.textContent = t("integrations.out.saved");
    });
  });
  form.addEventListener("change", () => {
    if (form.dataset.mode === "settings") submit.textContent = t("common.save");
  });
  root.querySelector("[data-rotate]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.git.rotateQ"), message: t("integrations.git.rotateHelp"), confirmLabel: t("integrations.git.rotate"), tone: "danger" });
    if (ok) void run(btn, connect);
  });
  root.querySelector("[data-disconnect]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.git.disconnectQ"), message: t("integrations.git.disconnectHelp"), confirmLabel: t("integrations.disconnect"), tone: "danger" });
    if (!ok) return;
    void run(btn, async () => {
      await api.del(`/integrations/${accountOf(id).id}`);
      await refresh();
      paintDrawer(id);
    });
  });
}

/* ---------------------------------------------------------------- Google Agenda e Sentry */

const publicWarnings = () => `${view.data.encryption ? "" : warn(t("integrations.noKey"))}${view.data.webhooks ? "" : warn(t("integrations.git.noHttps"), "soft")}`;

function bindDisconnect(id, root, run) {
  root.querySelector("[data-disconnect]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.git.disconnectQ"), message: t(`integrations.${id}.disconnectHelp`), confirmLabel: t("integrations.disconnect"), tone: "danger" });
    if (!ok) return;
    void run(btn, async () => {
      await api.del(`/integrations/${accountOf(id).id}`);
      await refresh();
      paintDrawer(id);
    });
  });
}

function calendarDrawer({ url = "" } = {}) {
  const acc = accountOf("google-calendar");
  const folder = `
    <div class="int-notices">
      <label class="form-label" for="cal-folder">${t("integrations.out.folder")}</label>
      <select class="input" id="cal-folder">
        <option value="">${t("boards.allPlaces")}</option>
        ${view.folders.map((f) => `<option value="${f.id}" ${acc?.settings?.collection_id === f.id ? "selected" : ""}>${escHtml(f.name)}</option>`).join("")}
      </select>
    </div>`;
  const steps = `
    <ol class="int-steps">
      ${step(t("integrations.google-calendar.step1"), `<p>${t("integrations.google-calendar.step1Help")}</p>${copyBox(url)}`)}
      ${step(
        t("integrations.google-calendar.step2"),
        `<p>${t("integrations.google-calendar.step2Help")}</p><a class="btn sm" href="https://calendar.google.com/calendar/u/0/r/settings/addbyurl" target="_blank" rel="noopener noreferrer">${icon("external-link", 14)}<span>${t("integrations.out.open", { name: t("integrations.google-calendar.name") })}</span></a>`,
      )}
    </ol>`;
  return `
    <form class="int-drawer-form" data-mode="${acc ? "settings" : "connect"}">
      <div class="int-drawer-body">
        ${publicWarnings()}
        ${acc?.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
        ${acc ? "" : `<p class="int-lead">${t("integrations.google-calendar.lead")}</p>`}
        ${url ? steps : ""}
        ${acc && !url ? `<dl class="int-facts"><div><dt>${t("integrations.google-calendar.lastRead")}</dt><dd>${acc.account?.read_at ? fmtAgo(acc.account.read_at) : t("integrations.waiting")}</dd></div></dl>` : ""}
        ${folder}
        <p class="int-note">${t("integrations.google-calendar.privacy")}</p>
        ${
          acc
            ? `<div class="int-links">
                <button class="btn sm" type="button" data-rotate>${t("integrations.google-calendar.rotate")}</button>
                <button class="btn sm ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
              </div>`
            : ""
        }
        <div class="form-error hidden" id="out-error" role="alert"></div>
      </div>
      <footer class="int-drawer-foot"><button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${acc ? t("common.save") : `${icon("plug", 14)}<span>${t("integrations.google-calendar.generate")}</span>`}</button></footer>
    </form>`;
}

function bindCalendar(root) {
  bindCopy(root);
  const id = "google-calendar";
  const form = root.querySelector("form");
  const run = runner(root);
  const submit = form.querySelector('button[type="submit"]');
  const body = () => ({ collection_id: root.querySelector("#cal-folder").value || null });
  const connect = async () => {
    const out = await api.post("/integrations/calendar", body());
    await refresh();
    paintDrawer(id, { url: out.url });
  };
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void run(submit, async () => {
      if (form.dataset.mode === "connect") return connect();
      await api.put(`/integrations/${accountOf(id).id}/calendar`, body());
      await refresh();
      submit.textContent = t("integrations.out.saved");
    });
  });
  form.addEventListener("change", () => {
    if (form.dataset.mode === "settings") submit.textContent = t("common.save");
  });
  root.querySelector("[data-rotate]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.google-calendar.rotateQ"), message: t("integrations.google-calendar.rotateHelp"), confirmLabel: t("integrations.google-calendar.rotate"), tone: "danger" });
    if (ok) void run(btn, connect);
  });
  bindDisconnect(id, root, run);
}

function sentryDrawer({ editing = false } = {}) {
  const acc = accountOf("sentry");
  const connecting = !acc || editing;
  const options = `
    <label class="form-label" for="sn-board">${t("integrations.sentry.board")}</label>
    <select class="input" id="sn-board" required disabled><option value="">${t("common.loading")}</option></select>
    <label class="check-row"><input type="checkbox" id="sn-follow" ${acc?.settings?.follow === false ? "" : "checked"} /><span>${t("integrations.sentry.follow")}</span></label>`;
  return `
    <form class="int-drawer-form" data-mode="${connecting ? "connect" : "settings"}" autocomplete="off">
      <div class="int-drawer-body">
        ${publicWarnings()}
        ${acc?.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
        ${
          connecting
            ? `<ol class="int-steps">
                ${step(
                  t("integrations.sentry.step1"),
                  `<p>${t("integrations.sentry.step1Help")}</p>${copyBox(`${location.origin}/integrations/sentry/webhook`)}<a class="btn sm" href="https://sentry.io/orgredirect/organizations/:orgslug/settings/developer-settings/" target="_blank" rel="noopener noreferrer">${icon("external-link", 14)}<span>${t("integrations.out.open", { name: "Sentry" })}</span></a>`,
                )}
                ${step(
                  t("integrations.sentry.step2"),
                  `<p>${t("integrations.sentry.step2Help")}</p><label class="form-label" for="sn-secret">Client Secret</label><input class="input" id="sn-secret" type="password" required spellcheck="false" autocomplete="new-password" />`,
                )}
                ${step(t("integrations.sentry.step3"), options)}
              </ol>`
            : `<dl class="int-facts"><div><dt>${t("integrations.sentry.lastReceived")}</dt><dd>${acc.account?.received_at ? fmtAgo(acc.account.received_at) : t("integrations.waiting")}</dd></div></dl>
               <div class="int-notices">${options}</div>`
        }
        <p class="int-note">${t("integrations.sentry.privacy")}</p>
        ${
          connecting
            ? ""
            : `<div class="int-links">
                <button class="btn sm" type="button" data-edit>${t("integrations.replace")}</button>
                <button class="btn sm ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
              </div>`
        }
        <div class="form-error hidden" id="out-error" role="alert"></div>
      </div>
      <footer class="int-drawer-foot">
        <button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${connecting ? `${icon("plug", 14)}<span>${t("integrations.connect")}</span>` : t("common.save")}</button>
        ${acc && editing ? `<button class="btn ghost" type="button" data-cancel>${t("common.cancel")}</button>` : ""}
      </footer>
    </form>`;
}

async function paintBoards(select, chosen) {
  try {
    const boards = await api.get("/boards");
    select.innerHTML =
      `<option value="">${t(boards.length ? "integrations.sentry.pickBoard" : "integrations.sentry.noBoard")}</option>` +
      boards.map((b) => `<option value="${escHtml(b.id)}" ${b.id === chosen ? "selected" : ""}>${escHtml(b.name)} · ${escHtml(b.collection)}</option>`).join("");
    select.disabled = false;
  } catch (err) {
    select.innerHTML = `<option value="">${escHtml(errorText(err))}</option>`;
  }
}

function bindSentry(root) {
  bindCopy(root);
  const id = "sentry";
  const form = root.querySelector("form");
  const run = runner(root);
  const submit = form.querySelector('button[type="submit"]');
  void paintBoards(root.querySelector("#sn-board"), accountOf(id)?.settings?.board_id);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void run(submit, async () => {
      const body = { board_id: root.querySelector("#sn-board").value, follow: root.querySelector("#sn-follow").checked };
      if (form.dataset.mode === "connect") {
        await api.post("/integrations/sentry", { ...body, secret: root.querySelector("#sn-secret").value });
        await refresh();
        return paintDrawer(id);
      }
      await api.put(`/integrations/${accountOf(id).id}/sentry`, body);
      await refresh();
      submit.textContent = t("integrations.out.saved");
    });
  });
  form.addEventListener("change", () => {
    if (form.dataset.mode === "settings") submit.textContent = t("common.save");
  });
  root.querySelector("[data-edit]")?.addEventListener("click", () => paintDrawer(id, { editing: true }));
  root.querySelector("[data-cancel]")?.addEventListener("click", () => paintDrawer(id));
  bindDisconnect(id, root, run);
}

/* ---------------------------------------------------------------- importações: notas, tarefas e arquivos */

function importDrawer(id, { editing = false } = {}) {
  const acc = accountOf(id);
  const { kind, texts = kind, links, ownLabels, pick, url, site, fields, extraStep } = IMPORTS[id];
  const keyWarning = view.data.encryption ? "" : warn(t("integrations.noKey"));
  const error = `<div class="form-error hidden" id="out-error" role="alert"></div>`;
  if (acc && !editing) {
    const chosen = acc.settings?.collection;
    return `
      <form class="int-drawer-form" data-mode="import">
        <div class="int-drawer-body">
          ${keyWarning}
          ${acc.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
          <dl class="int-facts"><div><dt>${t("integrations.account")}</dt><dd>${escHtml(acc.account?.name || acc.label)}</dd></div></dl>
          ${id === "google-drive" ? `<p class="int-note">${t("integrations.google-drive.share")}</p>${copyBox(acc.account?.name || "")}` : ""}
          <div class="int-notices">
            ${links ? `<label class="form-label" for="pg-links">${t(`integrations.${id}.links`)}</label>
              <textarea class="input" id="pg-links" rows="3" required spellcheck="false" aria-describedby="pg-links-help">${escHtml((acc.settings?.links || []).join("\n"))}</textarea>
              <p class="int-note" id="pg-links-help">${t(`integrations.${id}.linksHelp`)}</p>` : ""}
            ${pick ? `<fieldset class="int-events"><legend class="form-label">${t(`integrations.${id}.pick`)}</legend><div id="pg-pick" class="int-spaces"><span class="muted">${t("common.loading")}</span></div></fieldset>` : ""}
            <label class="form-label" for="pg-dest">${t("integrations.pages.dest")}</label>
            <select class="input" id="pg-dest" required>
              ${view.folders.map((f) => `<option value="${escHtml(f.name)}" ${f.name === chosen ? "selected" : ""}>${escHtml(f.name)}</option>`).join("")}
            </select>
          </div>
          ${view.folders.length ? "" : warn(t("integrations.pages.noFolder"), "soft")}
          <p class="int-note">${t(`integrations.${texts}.again`)}</p>
          <div class="int-links">
            <button class="btn sm" type="button" data-edit>${t("integrations.replace")}</button>
            <button class="btn sm ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
          </div>
          ${error}
        </div>
        <footer class="int-drawer-foot"><button class="btn primary" type="submit" ${view.folders.length ? "" : "disabled"}>${icon("folder-input", 14)}<span>${t(`integrations.${texts}.start`)}</span></button></footer>
      </form>`;
  }
  const label = (f) => `<label class="form-label" for="pg-${f}">${t(`integrations.${ownLabels ? id : "pages"}.${f}`)}</label>`;
  const input = (f) =>
    id === "google-drive"
      ? `${label(f)}<textarea class="input" id="pg-${f}" rows="5" required spellcheck="false" autocomplete="off" placeholder='{ "type": "service_account", … }'></textarea>`
      : `${label(f)}<input class="input" id="pg-${f}" name="${f}" type="${SECRETS.includes(f) ? "password" : "text"}" required spellcheck="false" autocomplete="${SECRETS.includes(f) ? "new-password" : "off"}" ${f === "site" ? 'placeholder="empresa.atlassian.net"' : ""} />`;
  // o Dropbox só dá o código depois que o app existe: o link de autorizar leva a App key digitada
  const paste =
    id === "dropbox"
      ? step(t("integrations.dropbox.paste"), fields.slice(0, 2).map(input).join("")) +
        step(t("integrations.dropbox.step3"), `<p>${t("integrations.dropbox.step3Help")}</p><button class="btn sm" type="button" data-authorize>${icon("external-link", 14)}<span>${t("integrations.dropbox.authorize")}</span></button>${input("token")}`)
      : step(t(`integrations.${id}.paste`), fields.map(input).join(""));
  return `
    <form class="int-drawer-form" data-mode="connect" autocomplete="off">
      <div class="int-drawer-body">
        ${keyWarning}
        <ol class="int-steps">
          ${step(
            t(`integrations.${id}.step1`),
            `<p>${t(`integrations.${id}.step1Help`)}</p><a class="btn sm" href="${url}" target="_blank" rel="noopener noreferrer">${icon("external-link", 14)}<span>${t("integrations.out.open", { name: site })}</span></a>`,
          )}
          ${extraStep ? step(t(`integrations.${id}.step2`), `<p>${t(`integrations.${id}.step2Help`)}</p>`) : ""}
          ${paste}
        </ol>
        <p class="int-note">${t(`integrations.${texts}.privacy`)}</p>
        ${error}
      </div>
      <footer class="int-drawer-foot">
        <button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${icon("plug", 14)}<span>${t("integrations.testConnect")}</span></button>
        ${acc ? `<button class="btn ghost" type="button" data-cancel>${t("common.cancel")}</button>` : ""}
      </footer>
    </form>`;
}

function bindImport(id, root) {
  const { kind, texts = kind, links, pick, fields } = IMPORTS[id];
  bindCopy(root);
  const form = root.querySelector("form");
  const run = runner(root);
  const pickBox = root.querySelector("#pg-pick");
  if (pickBox) void paintPick(pickBox, pick, accountOf(id));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void run(form.querySelector('button[type="submit"]'), async () => {
      if (form.dataset.mode === "connect") {
        await api.post(`/integrations/${kind}/${id}`, Object.fromEntries(fields.map((f) => [f, root.querySelector(`#pg-${f}`).value])));
        await refresh();
        return paintDrawer(id);
      }
      try {
        const job = await api.post(`/integrations/${accountOf(id).id}/${kind === "tasks" ? "import-tasks" : "import"}`, {
          collection: root.querySelector("#pg-dest").value,
          ...(pick ? { [pick]: [...pickBox.querySelectorAll("input:checked")].map((i) => i.value) } : {}),
          ...(links ? { links: root.querySelector("#pg-links").value.split("\n").map((l) => l.trim()).filter(Boolean) } : {}),
        });
        document.querySelector("#int-drawer [data-close]")?.click();
        await openImportProgress(job.job_id, kind);
      } finally {
        await refresh().catch(() => {}); // o selo do cartão reflete o resultado da listagem
      }
    });
  });
  root.querySelector("[data-authorize]")?.addEventListener("click", () => {
    const key = root.querySelector("#pg-client_id");
    if (!key.reportValidity()) return;
    const query = new URLSearchParams({ client_id: key.value.trim(), response_type: "code", token_access_type: "offline" });
    window.open(`https://www.dropbox.com/oauth2/authorize?${query}`, "_blank", "noopener,noreferrer");
  });
  root.querySelector("[data-edit]")?.addEventListener("click", () => paintDrawer(id, { editing: true }));
  root.querySelector("[data-cancel]")?.addEventListener("click", () => paintDrawer(id));
  root.querySelector("[data-disconnect]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.git.disconnectQ"), message: t(`integrations.${texts}.disconnectHelp`), confirmLabel: t("integrations.disconnect"), tone: "danger" });
    if (!ok) return;
    void run(btn, async () => {
      await api.del(`/integrations/${accountOf(id).id}`);
      await refresh();
      paintDrawer(id);
    });
  });
}

async function paintPick(box, pick, acc) {
  try {
    const list = await api.get(`/integrations/${acc.id}/${pick}`);
    const chosen = acc.settings?.[pick] || [];
    box.innerHTML = list.length
      ? list.map((s) => `<label class="check-row"><input type="checkbox" value="${escHtml(s.id)}" ${chosen.includes(s.id) ? "checked" : ""} /><span>${escHtml(s.name)}</span></label>`).join("")
      : `<span class="muted">${t("integrations.pages.noneToPick")}</span>`;
  } catch (err) {
    box.innerHTML = `<div class="form-error">${escHtml(errorText(err))}</div>`;
  }
}

/* ---------------------------------------------------------------- avisos de saída */

function noticesFields(id, settings) {
  const chosen = settings?.events || (OUTGOING[id].signed ? EVENTS : CHAT_DEFAULT);
  return `
    <fieldset class="int-events"><legend class="form-label">${t("integrations.out.events")}</legend>
      ${EVENTS.map((e) => `<label class="check-row"><input type="checkbox" name="event" value="${e}" ${chosen.includes(e) ? "checked" : ""} /><span>${t(`integrations.event.${e}`)}</span></label>`).join("")}
    </fieldset>
    <label class="form-label" for="out-folder">${t("integrations.out.folder")}</label>
    <select class="input" id="out-folder">
      <option value="">${t("boards.allPlaces")}</option>
      ${view.folders.map((f) => `<option value="${f.id}" ${settings?.collection_id === f.id ? "selected" : ""}>${escHtml(f.name)}</option>`).join("")}
    </select>`;
}

const readNotices = (root) => ({
  events: [...root.querySelectorAll('input[name="event"]:checked')].map((i) => i.value),
  collection_id: root.querySelector("#out-folder").value || null,
});

function outgoingDrawer(id, { editing = false, secret = "" } = {}) {
  const acc = accountOf(id);
  const { fields, docs, signed } = OUTGOING[id];
  const keyWarning = view.data.encryption ? "" : warn(t("integrations.noKey"));
  const error = `<div class="form-error hidden" id="out-error" role="alert"></div>`;
  if (acc && !editing) {
    return `
      <form class="int-drawer-form" data-mode="settings">
        <div class="int-drawer-body">
          ${keyWarning}
          ${acc.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
          ${secret ? secretBox(t("integrations.out.secret"), t("integrations.out.secretHelp"), secret) : ""}
          <dl class="int-facts">
            <div><dt>${t("integrations.out.dest")}</dt><dd>${escHtml(acc.account?.name || acc.label)}</dd></div>
            <div><dt>${t("integrations.out.lastSent")}</dt><dd>${fmtAgo(acc.last_ok_at)}</dd></div>
          </dl>
          <div class="int-notices">${noticesFields(id, acc.settings)}</div>
          <div class="int-links">
            <button class="btn sm" type="button" data-test>${t("integrations.out.test")}</button>
            <button class="btn sm" type="button" data-edit>${t("integrations.out.replace")}</button>
            <button class="btn sm ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
          </div>
          ${error}
        </div>
        <footer class="int-drawer-foot"><button class="btn primary" type="submit">${t("common.save")}</button></footer>
      </form>`;
  }
  const input = (f) => `
    <label class="form-label" for="out-${f.key}">${t(`integrations.out.${f.key}`)}</label>
    <input class="input" id="out-${f.key}" name="${f.key}" type="${f.type}" ${f.optional ? "" : "required"} ${f.placeholder ? `placeholder="${f.placeholder}"` : ""} ${f.value ? `value="${f.value}"` : ""} spellcheck="false" autocomplete="${f.type === "password" ? "new-password" : "off"}" />`;
  return `
    <form class="int-drawer-form" data-mode="connect" autocomplete="off">
      <div class="int-drawer-body">
        ${keyWarning}
        <ol class="int-steps">
          ${step(
            t(`integrations.${id}.step1`),
            `<p>${t(`integrations.${id}.step1Help`)}</p>${docs ? `<a class="btn sm" href="${docs}" target="_blank" rel="noopener noreferrer">${icon("external-link", 14)}<span>${t("integrations.out.open", { name: id === "telegram" ? "BotFather" : CATALOG.find((i) => i.id === id).name() })}</span></a>` : ""}`,
          )}
          ${step(t(["telegram", "email"].includes(id) ? `integrations.${id}.step2` : "integrations.out.pasteUrl"), `${id === "telegram" ? `<p>${t("integrations.telegram.step2Help")}</p>` : ""}${fields.map(input).join("")}`)}
          ${step(t("integrations.out.choose"), `<p>${t("integrations.out.privacy")}</p>${noticesFields(id, acc?.settings)}`)}
        </ol>
        ${signed ? `<p class="int-note">${t("integrations.out.signed")}</p>` : ""}
        ${error}
      </div>
      <footer class="int-drawer-foot">
        <button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${icon("plug", 14)}<span>${t("integrations.testConnect")}</span></button>
        ${acc ? `<button class="btn ghost" type="button" data-cancel>${t("common.cancel")}</button>` : ""}
      </footer>
    </form>`;
}

function bindOutgoing(id, root) {
  bindCopy(root);
  const form = root.querySelector("form");
  const run = runner(root);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const btn = form.querySelector('button[type="submit"]');
    void run(btn, async () => {
      if (form.dataset.mode === "settings") {
        await api.put(`/integrations/${accountOf(id).id}/notices`, readNotices(root));
        await refresh();
        btn.textContent = t("integrations.out.saved");
        return;
      }
      const creds = Object.fromEntries(OUTGOING[id].fields.map((f) => [f.key, root.querySelector(`#out-${f.key}`).value]));
      const out = await api.post(`/integrations/outgoing/${id}`, { ...creds, ...readNotices(root) });
      await refresh();
      paintDrawer(id, { secret: out.signing_secret });
    });
  });
  form.addEventListener("change", () => {
    if (form.dataset.mode === "settings") form.querySelector('button[type="submit"]').textContent = t("common.save");
  });
  root.querySelector("[data-edit]")?.addEventListener("click", () => paintDrawer(id, { editing: true }));
  root.querySelector("[data-cancel]")?.addEventListener("click", () => paintDrawer(id));
  root.querySelector("[data-test]")?.addEventListener("click", (e) => {
    const btn = e.currentTarget;
    void run(btn, async () => {
      await api.post(`/integrations/${accountOf(id).id}/test`);
      await refresh();
      btn.textContent = t("integrations.out.sent");
    });
  });
  root.querySelector("[data-disconnect]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await uiConfirm({ title: t("integrations.out.disconnectQ"), message: t("integrations.out.disconnectHelp"), confirmLabel: t("integrations.disconnect"), tone: "danger" });
    if (!ok) return;
    void run(btn, async () => {
      await api.del(`/integrations/${accountOf(id).id}`);
      await refresh();
      paintDrawer(id);
    });
  });
}

/* ---------------------------------------------------------------- Trello */

const warn = (text, tone = "") => `<div class="int-warn ${tone}">${icon("triangle-alert", 16)}<span>${text}</span></div>`;

function trelloDrawer({ editing = false } = {}) {
  const acc = accountOf("trello");
  const warnings = `${view.data.encryption ? "" : warn(t("integrations.noKey"))}${view.data.webhooks ? "" : warn(t("integrations.noWebhooks"), "soft")}`;
  if (acc && !editing) {
    return `
      <div class="int-drawer-body">
        ${warnings}
        ${acc.last_error ? `<div class="form-error">${escHtml(acc.last_error)}</div>` : ""}
        <dl class="int-facts">
          <div><dt>${t("integrations.account")}</dt><dd>${escHtml(acc.account?.name || acc.label)}${acc.account?.username ? ` <span class="muted">@${escHtml(acc.account.username)}</span>` : ""}</dd></div>
          <div><dt>${t("nav.boards")}</dt><dd>${t("integrations.boardsLinked", { count: acc.boards })}</dd></div>
          <div><dt>${t("integrations.sync")}</dt><dd>${t("integrations.lastOk", { when: fmtAgo(acc.last_ok_at) })}</dd></div>
        </dl>
      </div>
      <footer class="int-drawer-foot">
        <button class="btn" type="button" data-edit>${t("integrations.replace")}</button>
        <button class="btn ghost danger-text" type="button" data-disconnect>${t("integrations.disconnect")}</button>
      </footer>`;
  }
  return `
    <form class="int-drawer-form" autocomplete="off">
      <div class="int-drawer-body">
        ${warnings}
        <ol class="int-steps">
          ${step(
            t("integrations.trello.step1"),
            `<p>${t("integrations.trello.step1Help")}</p>
             <a class="btn sm" href="${TRELLO_ADMIN_URL}" target="_blank" rel="noopener noreferrer">${icon("external-link", 14)}<span>${t("integrations.trello.openAdmin")}</span></a>`,
          )}
          ${step(
            t("integrations.trello.step2"),
            `<label class="form-label" for="tr-key">API key</label>
             <input class="input" id="tr-key" type="text" required spellcheck="false" />
             <label class="form-label" for="tr-secret">Secret ${helpTip(t("integrations.trello.secretHelp"))}</label>
             <input class="input" id="tr-secret" type="password" required spellcheck="false" autocomplete="new-password" />`,
          )}
          ${step(
            t("integrations.trello.step3"),
            `<p>${t("integrations.trello.step3Help")}</p>
             <button class="btn sm" type="button" data-token>${icon("external-link", 14)}<span>${t("integrations.trello.getToken")}</span></button>
             <label class="form-label" for="tr-token">Token ${helpTip(t("integrations.trello.tokenHelp"))}</label>
             <input class="input" id="tr-token" type="password" required spellcheck="false" autocomplete="new-password" />`,
          )}
        </ol>
        <div class="form-error hidden" id="tr-error" role="alert"></div>
      </div>
      <footer class="int-drawer-foot">
        <button class="btn primary" type="submit" ${view.data.encryption ? "" : "disabled"}>${icon("plug", 14)}<span>${t("integrations.testConnect")}</span></button>
        ${acc ? `<button class="btn ghost" type="button" data-cancel>${t("common.cancel")}</button>` : ""}
      </footer>
    </form>`;
}

function bindTrello(root) {
  const field = (id) => root.querySelector(`#${id}`);
  root.querySelector("[data-edit]")?.addEventListener("click", () => paintDrawer("trello", { editing: true }));
  root.querySelector("[data-cancel]")?.addEventListener("click", () => paintDrawer("trello"));
  root.querySelector("[data-disconnect]")?.addEventListener("click", async () => {
    const ok = await uiConfirm({ title: t("integrations.disconnectQ"), message: t("integrations.disconnectHelp"), confirmLabel: t("integrations.disconnect"), tone: "danger" });
    if (!ok) return;
    try {
      await api.del(`/integrations/${accountOf("trello").id}`);
      await refresh();
      paintDrawer("trello");
    } catch (err) {
      uiError(t("integrations.failed"), err);
    }
  });
  root.querySelector("[data-token]")?.addEventListener("click", () => {
    const key = field("tr-key").value.trim();
    if (!key) return field("tr-key").reportValidity();
    const url = `https://trello.com/1/authorize?expiration=never&scope=read,write&response_type=token&name=Concilium&key=${encodeURIComponent(key)}`;
    window.open(url, "_blank", "noopener,noreferrer");
  });
  root.querySelector("form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const error = field("tr-error");
    error.classList.add("hidden");
    const btn = root.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
      await api.post("/integrations/trello", { key: field("tr-key").value, token: field("tr-token").value, secret: field("tr-secret").value });
      await refresh();
      paintDrawer("trello");
    } catch (ex) {
      error.textContent = ex.detail || ex.message;
      error.classList.remove("hidden");
      error.scrollIntoView({ block: "nearest" });
      btn.disabled = false;
    }
  });
}

export { renderIntegrations };
