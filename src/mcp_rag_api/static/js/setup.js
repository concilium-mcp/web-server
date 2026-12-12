/* Assistente de primeira execução (plan-web-43) — servido em /setup, fora da SPA.
   Passo 1: conta de admin (só sem nenhum usuário; exige o código de instalação do log, que chega no
   fragmento #token=). Passo 2: embeddings. Passo 3: conectar o Claude. Depois, a dashboard. */
import { api } from "./api.js";
import { t } from "./i18n.js";
import { icon, loadIcons } from "./icons.js";
import { brandLogo, enhancePasswordFields, escHtml } from "./ui.js";
import { syncFavicon } from "./brand.js";
import { embeddingFormHtml, bindEmbeddingForm } from "./embedding-form.js";
import { clientsHtml, bindClients } from "./ai-clients.js";

const app = document.getElementById("app");
syncFavicon();

// o código vem no fragmento (não vai ao servidor nem a log de proxy); some da barra de endereço
let setupToken = "";
function readToken() {
  const token = new URLSearchParams(location.hash.slice(1)).get("token");
  if (token) setupToken = token;
  if (location.hash) history.replaceState(null, "", location.pathname);
  return Boolean(token);
}
readToken();
// link colado numa aba que já estava no /setup: só o fragmento muda, sem recarregar a página
window.addEventListener("hashchange", () => readToken() && load());

async function call(method, path, body) {
  const r = await fetch(path, {
    method,
    headers: { "X-Requested-With": "fetch", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(String(r.status)), { status: r.status, detail: data.detail });
  return data;
}

const STEPS = ["admin", "embeddings", "connect"];

function shell(step, inner) {
  const current = STEPS.indexOf(step);
  // barra de progresso em três partes, com o nome do passo embaixo de cada uma
  const steps = STEPS.map((id, i) => {
    const cls = i < current ? "done" : i === current ? "active" : "";
    return `
      <li class="${cls}" ${i === current ? 'aria-current="step"' : ""}>
        <span class="setup-step-bar"></span>
        <span class="setup-step-label">${i < current ? icon("check", 12) : `<span class="setup-step-num">${i + 1}</span>`}${t(`setup.step.${id}`)}</span>
      </li>`;
  }).join("");
  app.innerHTML = `
    <div class="login-wrap consent-wrap setup-wrap">
      <div class="login-card consent-card setup-card">
        <div class="brand">${brandLogo(26)}<span>Concilium</span></div>
        ${step ? `<ol class="setup-steps">${steps}</ol>` : ""}
        <div class="setup-body">${inner}</div>
      </div>
    </div>`;
  loadIcons(app);
  enhancePasswordFields(app);
}

function renderMessage(title, text, { button = true } = {}) {
  shell(
    null,
    `<h1 class="consent-title">${title}</h1>
     <p class="muted">${text}</p>
     ${button ? `<a class="btn primary" href="/dashboard">${t("setup.openDashboard")}</a>` : ""}`,
  );
}

/* ---------------------------------------------------------------- passo 1: admin */

function renderAdmin() {
  shell(
    "admin",
    `<h1 class="consent-title">${t("setup.admin.title")}</h1>
     <p class="muted">${t("setup.admin.intro")}</p>
     <form id="setup-admin" class="setup-form" novalidate>
       <div class="setup-field ${setupToken ? "hidden" : ""}" id="setup-token-field">
         <label class="form-label" for="setup-token">${t("setup.admin.token")}</label>
         <input class="input" id="setup-token" type="text" autocomplete="off" spellcheck="false" value="${escHtml(setupToken)}" />
         <p class="setup-hint">${t("setup.admin.tokenHint")}</p>
       </div>
       <div class="setup-field">
         <label class="form-label" for="setup-user">${t("login.username")}</label>
         <input class="input" id="setup-user" type="text" autocomplete="username" maxlength="254" />
       </div>
       <div class="setup-field">
         <label class="form-label" for="setup-pass">${t("setup.admin.password")}</label>
         <input class="input" id="setup-pass" type="password" autocomplete="new-password" maxlength="1024" />
       </div>
       <div class="setup-field">
         <label class="form-label" for="setup-pass2">${t("setup.admin.repeat")}</label>
         <input class="input" id="setup-pass2" type="password" autocomplete="new-password" maxlength="1024" />
       </div>
       <div class="form-error hidden" id="setup-error" role="alert"></div>
       <button class="btn primary setup-submit" type="submit">${icon("check")}<span>${t("setup.admin.submit")}</span></button>
     </form>`,
  );
  const error = document.getElementById("setup-error");
  document.getElementById("setup-admin").addEventListener("submit", async (e) => {
    e.preventDefault();
    error.classList.add("hidden");
    // validação própria (form novalidate): o balão nativo do navegador cobria o formulário
    const showError = (message, field) => {
      error.textContent = message;
      error.classList.remove("hidden");
      for (const el of document.querySelectorAll("#setup-admin .input")) el.classList.toggle("invalid", el === field);
      field?.focus();
    };
    const tokenInput = document.getElementById("setup-token");
    const userInput = document.getElementById("setup-user");
    const passInput = document.getElementById("setup-pass");
    const password = passInput.value;
    if (!tokenInput.value.trim()) {
      document.getElementById("setup-token-field").classList.remove("hidden");
      return showError(t("setup.admin.tokenMissing"), tokenInput);
    }
    if (!userInput.value.trim()) return showError(t("setup.admin.userMissing"), userInput);
    if (password.length < 8) return showError(t("setup.admin.short"), passInput);
    if (password !== document.getElementById("setup-pass2").value) {
      return showError(t("setup.admin.mismatch"), document.getElementById("setup-pass2"));
    }
    const button = e.submitter;
    button.disabled = true;
    try {
      setupToken = document.getElementById("setup-token").value.trim();
      await call("POST", "/setup/api/admin", {
        token: setupToken,
        username: document.getElementById("setup-user").value,
        password,
      });
      await load();
    } catch (err) {
      button.disabled = false;
      // o token errado volta a aparecer para a pessoa colar o do log
      if (String(err.detail || "").includes("Código")) document.getElementById("setup-token-field").classList.remove("hidden");
      error.textContent = err.detail || t("common.opFailed");
      error.classList.remove("hidden");
    }
  });
}

/* ---------------------------------------------------------------- passo 2: embeddings */

async function renderEmbeddings() {
  const view = await api.get("/settings/embeddings");
  shell(
    "embeddings",
    `<h1 class="consent-title">${t("setup.emb.title")}</h1>
     <p class="muted">${t("setup.emb.intro")}</p>
     <div id="setup-emb">${embeddingFormHtml(view)}</div>`,
  );
  bindEmbeddingForm(document.getElementById("setup-emb"), view, { onSaved: () => load() });
}

/* ---------------------------------------------------------------- passo 3: conectar */

// navigator.clipboard só existe em https/localhost: em http puro, copia pelo caminho antigo
function renderConnect(status) {
  const origin = location.origin;
  const mismatch = status.public_url !== origin;
  shell(
    "connect",
    `<h1 class="consent-title">${t("setup.connect.title")}</h1>
     <p class="muted">${t("setup.connect.intro")}</p>
     ${mismatch ? `<p class="setup-warn">${icon("triangle-alert", 14)}<span>${t("setup.connect.publicUrl", { url: `<code>PUBLIC_URL=${escHtml(origin)}</code>`, current: `<code>${escHtml(status.public_url)}</code>` })}</span></p>` : ""}
     ${clientsHtml()}
     <a class="btn primary" href="/dashboard">${t("setup.openDashboard")}</a>`,
  );
  // login pelo navegador (OAuth) só com https público e o PUBLIC_URL certo; sem isso, as IAs entram com chave
  bindClients(app, { origin, oauth: status.oauth && !mismatch });
}

/* ---------------------------------------------------------------- qual passo */

async function load() {
  document.title = t("setup.pageTitle");
  let status;
  try {
    status = await call("GET", "/setup/api/status");
  } catch {
    renderMessage(t("common.opFailed"), t("common.serverDown"), { button: false });
    return;
  }
  if (status.needs_admin) return renderAdmin();
  const me = await call("GET", "/dash/api/auth/me").catch(() => null);
  if (!me) return renderMessage(t("setup.done.title"), t("setup.loginFirst"));
  if (me.role !== "admin") return renderMessage(t("setup.done.title"), t("setup.adminOnly"));
  try {
    if (!status.embeddings_configured) return await renderEmbeddings();
    renderConnect(status);
  } catch (err) {
    renderMessage(t("common.opFailed"), escHtml(err.detail || err.message));
  }
}

load();
