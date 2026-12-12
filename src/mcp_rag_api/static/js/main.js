/* Bootstrap da dashboard — login, observers e inicialização. Módulo de entrada. */
import { api } from "./api.js";
import { syncFavicon } from "./brand.js";
import { t } from "./i18n.js";
import { icon, loadIcons, preloadErrorIcons } from "./icons.js";
import { brandLogo, enhancePasswordFields } from "./ui.js";
import { mfaStepHtml, bindMfaStep } from "./mfa-step.js";
import { state, store } from "./state.js";
import { on } from "./events.js";
import { notes, editedNote, DRAFT_PREFIX } from "./views/notes.js";
import { matchNoteRoute, renderShell, renderScreen } from "./router.js";

/* ---------------------------------------------------------------- login */

function renderLogin(message = "") {
  const app = document.getElementById("app");
  app.innerHTML = `
    <div class="login-wrap">
      <form class="login-card login-min" id="login-form">
        <div class="login-mark">${brandLogo(34)}</div>
        <h1 class="login-title">Concilium</h1>
        <label class="sr-only" for="login-user">${t("login.username")}</label>
        <input class="input" id="login-user" type="text" autocomplete="username" placeholder="${t("login.username")}" required />
        <label class="sr-only" for="login-pass">${t("login.password")}</label>
        <input class="input" id="login-pass" type="password" autocomplete="current-password" placeholder="${t("login.password")}" required />
        <div class="form-error ${message ? "" : "hidden"}" id="login-error"></div>
        <button class="btn primary login-submit" type="submit">${t("login.submit")}</button>
      </form>
    </div>`;
  loadIcons(app);
  const form = document.getElementById("login-form");
  const error = document.getElementById("login-error");
  error.textContent = message;
  const enter = async (user) => {
    // admin entrando num servidor ainda sem embeddings: termina a configuração no assistente
    if (user.role === "admin" && (await setupPending(user))) {
      location.replace("/setup");
      return;
    }
    state.user = user;
    renderShell();
    renderScreen();
  };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    error.classList.add("hidden");
    try {
      const result = await api.post("/auth/login", {
        username: document.getElementById("login-user").value,
        password: document.getElementById("login-pass").value,
      });
      if (result.mfa_required) renderMfaStep(result.mfa_token, enter);
      else enter(result);
    } catch (err) {
      error.textContent = err.status === 401 ? t("login.invalid") : err.status === 429 ? err.detail : err.status === 0 || err.status >= 500 ? err.message : t("login.failed");
      error.classList.remove("hidden");
    }
  });
}

function renderMfaStep(mfaToken, enter) {
  // o cartão do login é um <form>: o passo do código entra num cartão novo no lugar dele
  // (form dentro de form é descartado pelo parser e o envio cairia no form da senha)
  const card = document.createElement("div");
  card.className = "login-card login-min login-mfa";
  card.innerHTML = `
    <div class="login-mark">${brandLogo(34)}</div>
    <h1 class="login-title">${t("mfa.loginTitle")}</h1>
    ${mfaStepHtml()}`;
  document.getElementById("login-form").replaceWith(card);
  bindMfaStep(card, {
    mfaToken,
    post: (body) => api.post("/auth/login/mfa", body),
    onDone: enter,
    onBack: renderLogin,
  });
  card.querySelector("#mfa-code")?.focus();
}

// alterações pendentes ao fechar a aba: só persiste o rascunho local (store = localStorage).
// o salvamento no servidor não acontece aqui — ele fica com o botão Salvar/autosave.
window.addEventListener("pagehide", () => {
  if (notes.dirty && notes.current) {
    store.set(DRAFT_PREFIX + notes.current.id, { base_version: notes.current.version, at: new Date().toISOString(), ...editedNote() });
  }
});

// Só varre a árvore quando entra um campo de senha novo (coalescido por requestAnimationFrame):
// digitar no editor de notas (Toast UI) dispara mutação a cada tecla, e uma querySelectorAll
// no documento a cada tecla travava a digitação.
let pwScanQueued = false;
function queuePasswordScan() {
  if (pwScanQueued) return;
  pwScanQueued = true;
  requestAnimationFrame(() => {
    pwScanQueued = false;
    enhancePasswordFields();
  });
}

new MutationObserver((mutations) => {
  for (const m of mutations) {
    for (const node of m.addedNodes) {
      if (!(node instanceof HTMLElement)) continue;
      if (
        node.matches('input[type="password"]:not([data-pw])') ||
        node.querySelector('input[type="password"]:not([data-pw])')
      ) {
        queuePasswordScan();
        return;
      }
    }
  }
}).observe(document.body, { childList: true, subtree: true });

/* ---------------------------------------------------------------- boot */

preloadErrorIcons();
syncFavicon(); // ícone da aba na cor do tema aplicado pelo boot.js

// primeira execução (plan-web-43): sem admin, ou admin sem embeddings, o assistente /setup assume
async function setupPending(user) {
  try {
    const r = await fetch("/setup/api/status", { cache: "no-store" });
    if (!r.ok) return false;
    const status = await r.json();
    return status.needs_admin || (user?.role === "admin" && !status.embeddings_configured);
  } catch {
    return false;
  }
}

(async function boot() {
  try {
    state.user = await api.get("/auth/me");
  } catch {
    state.user = null;
  }
  if ((!state.user || state.user.role === "admin") && (await setupPending(state.user))) {
    location.replace("/setup");
    return;
  }
  if (!state.user) {
    renderLogin();
    return;
  }
  const deep = matchNoteRoute(location.hash);
  if (deep) {
    // link direto para uma nota abre a nota, não o Painel
    state.screen = "notes";
    notes.openId = deep[1];
  }
  renderShell();
  await renderScreen();
  await loadIcons(document);
})();

// sessão encerrada (logout no menu ou 401 da API): volta para o login
on("session:end", () => {
  state.user = null;
  renderLogin();
});
