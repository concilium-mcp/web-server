/* Tela Configurações (plan-web-43, só admin) — provedor de embeddings e reindexação com progresso.
   O formulário é o mesmo do assistente /setup (embedding-form.js). O valor salvo aqui vale sobre o .env. */
import { api } from "../api.js";
import { t } from "../i18n.js";
import { icon, loadIcons } from "../icons.js";
import { showLoadError, uiConfirm } from "../ui.js";
import { state } from "../state.js";
import { embeddingFormHtml, bindEmbeddingForm } from "../embedding-form.js";

const POLL_MS = 1000;

const sourceLabel = (source) => t(`settings.source.${source}`);

async function renderSettingsPage() {
  const body = document.getElementById("page-body");
  let view;
  let job;
  try {
    [view, job] = await Promise.all([api.get("/settings/embeddings"), api.get("/settings/reindex")]);
  } catch (err) {
    showLoadError(body, { title: t("settings.loadFailed"), err, retry: () => renderSettingsPage() });
    return;
  }
  view.allowReset = true;
  const current = view.configured
    ? t("settings.current", { provider: t(`emb.p.${view.provider}`), source: sourceLabel(view.sources.provider) })
    : t("settings.notConfigured");
  body.innerHTML = `
    <div class="page-col settings-page">
      <section class="settings-section">
        <h2>${icon("sliders-horizontal", 16)} ${t("settings.embeddings")}</h2>
        <p class="muted">${t("settings.embeddingsIntro")}</p>
        <p class="settings-current ${view.configured ? "" : "danger-text"}">${current}</p>
        <div id="settings-emb">${embeddingFormHtml(view)}</div>
      </section>
      <section class="settings-section">
        <h2>${icon("refresh-cw", 16)} ${t("settings.reindex")}</h2>
        <p class="muted">${t("settings.reindexIntro", { count: view.documents })}</p>
        <div id="settings-reindex"></div>
      </section>
    </div>`;
  await loadIcons(body);
  bindEmbeddingForm(body.querySelector("#settings-emb"), view, {
    onSaved: async (result) => {
      if (result.needs_reindex && (await uiConfirm({ title: t("settings.reindexNow"), message: t("settings.reindexAsk"), confirmLabel: t("settings.reindexStart") }))) {
        await startReindex();
      }
      await renderSettingsPage();
    },
    onReset: () => renderSettingsPage(),
  });
  renderReindex(job, view);
}

function renderReindex(job, view) {
  const box = document.getElementById("settings-reindex");
  if (!box) return;
  const running = job.status === "running";
  const pct = job.total ? Math.round((100 * job.done) / job.total) : 0;
  let line = "";
  if (running) line = t("settings.reindexRunning", { done: job.done || 0, total: job.total ?? "…" });
  else if (job.status === "done") line = t("settings.reindexDone", { count: job.result?.documents ?? 0 });
  else if (job.status === "error") line = t("settings.reindexError", { error: job.error || "" });
  box.innerHTML = `
    ${running ? `<div class="import-progress-row"><div class="import-progress"><div class="import-progress-bar" style="width:${pct}%"></div></div><span class="muted">${pct}%</span></div>` : ""}
    ${line ? `<p class="${job.status === "error" ? "form-error" : "muted"}">${line}</p>` : ""}
    <button class="btn" type="button" id="settings-reindex-start" ${running || !view.configured ? "disabled" : ""}>${icon("refresh-cw", 14)}<span>${t("settings.reindexStart")}</span></button>`;
  loadIcons(box);
  box.querySelector("#settings-reindex-start").addEventListener("click", async () => {
    if (await uiConfirm({ title: t("settings.reindexNow"), message: t("settings.reindexConfirm"), confirmLabel: t("settings.reindexStart") })) {
      await startReindex();
    }
  });
  if (running) {
    clearTimeout(state.reindexTimer);
    state.reindexTimer = setTimeout(async () => {
      if (state.screen !== "settings") return;
      try {
        renderReindex(await api.get("/settings/reindex"), view);
      } catch {
        // sem resposta agora: a próxima abertura da tela mostra o estado
      }
    }, POLL_MS);
  }
}

async function startReindex() {
  const job = await api.post("/settings/reindex");
  const view = await api.get("/settings/embeddings");
  renderReindex(job, view);
}

export { renderSettingsPage };
