/* Roteador da dashboard — troca de telas e hash routing (#/notes/<id>, ex-#/notas/). */
import { t } from "./i18n.js";
import { icon, loadIcons } from "./icons.js";
import { state } from "./state.js";
import { on } from "./events.js";
import { renderShell } from "./shell.js";
import { notes, notesLeave, openNote, renderNotesScreen } from "./views/notes.js";
import { renderOverview, hideTip } from "./views/insights.js";
import { graphTemplate, bindGraphControls, loadGraph, destroyGraph } from "./views/graph.js";
import { searchTemplate, bindSearch, renderSearchResults } from "./views/search.js";
import { renderKeysList } from "./views/keys.js";
import { renderConnectionsList } from "./views/connections.js";
import { renderAgentsList } from "./views/agents.js";
import { renderUsersList } from "./views/users.js";
import { renderSecurityPage } from "./views/security.js";
import { closePanel } from "./views/docpanel.js";
import { renderBoardsScreen, leaveBoards } from "./views/boards.js";
import { renderIntegrations } from "./views/integrations.js";
import { renderSettingsPage } from "./views/settings.js";

// troca de tela: a de notas guarda o endereço da nota aberta (#/notes/<id>), as outras limpam
// rota de nota: #/notes/<id>; aceita também #/notas/<id> (links compartilhados antes da troca de nome)
function matchNoteRoute(hash) {
  return hash.match(/^#\/(?:notes|notas)\/([0-9a-f-]{36})$/);
}

// transição entre telas (plan-web-36): a atual sai em ~120 ms (desce um pouco e esmaece) e a nova
// entra com os blocos em cascata (CSS .page-enter). Sem animação para quem pede menos movimento.
const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

async function leaveScreen() {
  const current = document.getElementById("main");
  if (!current?.childElementCount || reduceMotion()) return;
  current.classList.add("page-leave");
  await new Promise((resolve) => setTimeout(resolve, 120));
}

function enterScreen(main) {
  if (reduceMotion()) return;
  main.classList.remove("page-enter");
  void main.offsetWidth; // reinicia a animação
  main.classList.add("page-enter");
  clearTimeout(main.__enterTimer);
  // a cascata vale para o que chega logo depois (listas carregadas da API); depois para de animar
  main.__enterTimer = setTimeout(() => main.classList.remove("page-enter"), 1200);
}

async function goTo(screen, openId = null) {
  if (notes.editor) await notesLeave();
  await leaveScreen();
  state.screen = screen;
  notes.openId = openId;
  if (screen !== "notes" && location.hash) history.replaceState(null, "", location.pathname);
  renderShell();
  await renderScreen();
}

window.addEventListener("hashchange", () => {
  const m = matchNoteRoute(location.hash);
  if (!m || !state.user) return;
  if (state.screen === "notes" && notes.tree) openNote(m[1]);
  else goTo("notes", m[1]);
});

async function renderScreen() {
  const main = document.getElementById("main");
  main.classList.remove("page-leave");
  enterScreen(main);
  closePanel();
  destroyGraph();
  leaveBoards();
  hideTip();
  if (state.screen === "notes") {
    await renderNotesScreen(main, notes.openId);
  } else if (state.screen === "overview") {
    await renderOverview(main);
  } else if (state.screen === "graph") {
    main.innerHTML = graphTemplate();
    bindGraphControls();
    await loadIcons(main);
    await loadGraph();
  } else if (state.screen === "search") {
    main.innerHTML = searchTemplate();
    await loadIcons(main);
    bindSearch();
    await renderSearchResults();
  } else if (state.screen === "keys") {
    main.innerHTML = pageTemplate("key-round", t("keys.title"), t("keys.sub"));
    await loadIcons(main);
    await renderKeysList();
  } else if (state.screen === "connections") {
    main.innerHTML = pageTemplate("plug", t("connections.title"), t("connections.sub"));
    await loadIcons(main);
    await renderConnectionsList();
  } else if (state.screen === "agents") {
    main.innerHTML = pageTemplate("bot", t("agents.title"), t("agents.sub"));
    await loadIcons(main);
    await renderAgentsList();
  } else if (state.screen === "security") {
    main.innerHTML = pageTemplate("shield-check", t("mfa.pageTitle"), t("mfa.pageSub"));
    await loadIcons(main);
    await renderSecurityPage();
  } else if (state.screen === "boards") {
    await renderBoardsScreen(main);
  } else if (state.screen === "integrations") {
    await renderIntegrations(main);
  } else if (state.screen === "settings") {
    main.innerHTML = pageTemplate("sliders-horizontal", t("settings.title"), t("settings.sub"));
    await loadIcons(main);
    await renderSettingsPage();
  } else if (state.screen === "users") {
    main.innerHTML = pageTemplate("users", t("users.title"), t("users.sub"));
    await loadIcons(main);
    await renderUsersList();
  }
}

function pageTemplate(iconName, title, sub) {
  return `
    <section class="page">
      <header class="page-header">
        <h1>${icon(iconName, 18)} ${title}</h1>
        <span class="sub">${sub}</span>
      </header>
      <div id="page-body"></div>
    </section>`;
}

// navegação pedida por outros módulos (menu do usuário, Painel, busca) sem criar ciclos de import
on("navigate", ({ screen, openId = null }) => goTo(screen, openId));
on("screen:show", async (screen) => {
  await leaveScreen();
  state.screen = screen;
  renderShell();
  renderScreen();
});

export { goTo, renderShell, renderScreen, matchNoteRoute };
