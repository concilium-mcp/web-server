/* Formulário "Como gerar os embeddings" (plan-web-43) — usado no assistente /setup e na tela Configurações.
   Cards de provedor, chave (nunca volta do servidor: só "já definida"), modelo opcional, Testar e Salvar.
   Salvar testa antes no servidor: chave errada não é gravada. */
import { api } from "./api.js";
import { t } from "./i18n.js";
import { icon, loadIcons } from "./icons.js";
import { escHtml } from "./ui.js";

// modelo padrão de cada provedor (o servidor usa o mesmo quando o campo fica vazio)
const DEFAULT_MODEL = {
  huggingface: "BAAI/bge-m3",
  tei: "BAAI/bge-m3",
  voyage: "voyage-3.5",
  openai: "text-embedding-3-small",
  local: "BAAI/bge-m3",
};
// onde criar a chave de cada provedor
const KEY_URL = {
  huggingface: "https://huggingface.co/settings/tokens",
  voyage: "https://dashboard.voyageai.com/organization/api-keys",
  openai: "https://platform.openai.com/api-keys",
};
// marca de cada provedor (static/logos, vendorizadas) ou ícone da dash
const LOGO = { huggingface: "huggingface", voyage: "voyage", openai: "openai" };
const GLYPH = { tei: "server", local: "server" };
// provedores sem custo: o servidor próprio e o local
const FREE = new Set(["tei", "local"]);
// script que sobe o servidor de embeddings (deploy/install-embeddings.sh)
const TEI_INSTALL = "curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install-embeddings.sh | sh";

const providerMark = (p) =>
  LOGO[p]
    ? `<span class="emb-logo" aria-hidden="true"><img src="static/logos/${LOGO[p]}.svg" alt="" /></span>`
    : `<span class="emb-logo glyph" aria-hidden="true">${icon(GLYPH[p] || "server", 18)}</span>`;

function embeddingFormHtml(view) {
  const selected = view.configured && view.providers.includes(view.provider) ? view.provider : view.providers[0];
  const card = (p) => `
    <label class="emb-card">
      ${providerMark(p)}
      <span class="emb-card-text">
        <span class="emb-card-name">${t(`emb.p.${p}`)}${FREE.has(p) ? `<span class="emb-badge">${t("emb.free")}</span>` : ""}</span>
        <span class="emb-card-desc">${t(`emb.p.${p}Desc`)}</span>
      </span>
      <input type="radio" name="emb-provider" value="${p}" ${p === selected ? "checked" : ""} />
    </label>`;
  return `
    <div class="emb-form" data-selected="${selected}">
      <div class="emb-providers" role="radiogroup" aria-label="${t("emb.providers")}">${view.providers.map(card).join("")}</div>
      <div class="emb-tei hidden" id="emb-tei">
        <div class="emb-req">
          <div class="emb-req-title">${icon("info", 14)}<span>${t("emb.tei.reqTitle")}</span></div>
          <ul>
            <li>${t("emb.tei.reqRam")}</li>
            <li>${t("emb.tei.reqCpu")}</li>
            <li>${t("emb.tei.reqDisk")}</li>
          </ul>
          <p>${t("emb.tei.reqSpeed")}</p>
        </div>
        <div class="emb-field">
          <span class="form-label">${t("emb.tei.install")}</span>
          <div class="connect-url setup-code">
            <code id="emb-tei-cmd">${escHtml(TEI_INSTALL)}</code>
            <button class="btn sm" type="button" id="emb-tei-copy">${icon("copy", 14)}<span>${t("common.copy")}</span></button>
          </div>
          <p class="emb-hint">${t("emb.tei.installHint")}</p>
        </div>
        <div class="emb-field">
          <label class="form-label" for="emb-url">${t("emb.tei.url")}</label>
          <input class="input" id="emb-url" type="url" autocomplete="off" spellcheck="false" placeholder="http://embeddings" />
          <p class="emb-hint">${t("emb.tei.urlHint")}</p>
        </div>
      </div>
      <div class="emb-key-row" id="emb-key-row">
        <label class="form-label" for="emb-key">${t("emb.key")}</label>
        <input class="input" id="emb-key" type="password" autocomplete="off" spellcheck="false" />
        <p class="muted emb-hint" id="emb-key-hint"></p>
      </div>
      <p class="muted emb-hint hidden" id="emb-local-hint">${t("emb.localHint")}</p>
      <details class="emb-model" id="emb-advanced">
        <summary>${icon("chevron-right", 14)}<span>${t("emb.modelToggle")}</span></summary>
        <div class="emb-model-body">
          <label class="form-label" for="emb-model">${t("emb.model")}</label>
          <input class="input" id="emb-model" type="text" autocomplete="off" spellcheck="false" />
          <p class="muted emb-hint hidden" id="emb-custom-url">${t("emb.customUrl")}</p>
        </div>
      </details>
      <div class="form-error hidden" id="emb-error" role="alert"></div>
      <p class="emb-ok hidden" id="emb-ok" role="status"></p>
      <div class="emb-actions">
        ${view.saved && view.allowReset ? `<button class="btn ghost" type="button" id="emb-reset">${icon("history", 14)}<span>${t("emb.reset")}</span></button>` : ""}
        <span class="grow"></span>
        <button class="btn" type="button" id="emb-test">${icon("activity", 14)}<span>${t("emb.test")}</span></button>
        <button class="btn primary" type="button" id="emb-save">${icon("check", 14)}<span>${t("emb.save")}</span></button>
      </div>
    </div>`;
}

// opts: { onSaved(result), onReset(view) }
function bindEmbeddingForm(root, view, opts = {}) {
  const $ = (sel) => root.querySelector(sel);
  const keyInput = $("#emb-key");
  const modelInput = $("#emb-model");
  const urlInput = $("#emb-url");
  urlInput.value = view.api_url || "";
  $("#emb-tei-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(TEI_INSTALL);
    } catch {
      // sem permissão de área de transferência (http): seleciona o texto para a pessoa copiar
      getSelection().selectAllChildren($("#emb-tei-cmd"));
    }
  });
  const error = $("#emb-error");
  const ok = $("#emb-ok");
  const provider = () => root.querySelector('input[name="emb-provider"]:checked')?.value;

  const sync = () => {
    const p = provider();
    const key = view.keys[p];
    $("#emb-key-row").classList.toggle("hidden", !key);
    $("#emb-tei").classList.toggle("hidden", p !== "tei");
    $(".emb-key-row .form-label").textContent = p === "tei" ? t("emb.tei.key") : t("emb.key");
    $("#emb-local-hint").classList.toggle("hidden", p !== "local");
    $("#emb-custom-url").classList.toggle("hidden", !(p === "huggingface" && view.custom_api_url));
    if (key) {
      keyInput.placeholder = key.set ? t("emb.keyKeep") : p === "tei" ? t("emb.tei.keyPlaceholder") : t("emb.keyPlaceholder");
      const link = KEY_URL[p] ? `<a href="${KEY_URL[p]}" target="_blank" rel="noopener noreferrer">${t("emb.getKey")}</a>` : "";
      $("#emb-key-hint").innerHTML = `${t(`emb.p.${p}KeyHint`)} ${link}`;
    }
    modelInput.placeholder = DEFAULT_MODEL[p] || "";
    // o modelo salvo só vale para o provedor dele: trocar de provedor começa do padrão
    modelInput.value = p === view.provider ? view.model || "" : "";
    if (modelInput.value) $("#emb-advanced").open = true;
    error.classList.add("hidden");
    ok.classList.add("hidden");
  };
  for (const radio of root.querySelectorAll('input[name="emb-provider"]')) radio.addEventListener("change", sync);
  sync();

  const body = () => ({
    provider: provider(),
    api_key: keyInput.value.trim() || null,
    model: modelInput.value.trim(),
    api_url: provider() === "tei" ? urlInput.value.trim() : null,
  });
  const buttons = () => root.querySelectorAll(".emb-actions .btn");
  const busy = (on, label) => {
    for (const b of buttons()) b.disabled = on;
    if (on) {
      ok.textContent = label;
      ok.classList.remove("hidden");
    }
  };
  const fail = (err) => {
    ok.classList.add("hidden");
    error.textContent = err.detail || err.message || t("common.opFailed");
    error.classList.remove("hidden");
  };

  $("#emb-test").addEventListener("click", async () => {
    error.classList.add("hidden");
    busy(true, t("emb.testing"));
    try {
      const result = await api.post("/settings/embeddings/test", body());
      ok.innerHTML = `${icon("check", 14)} ${escHtml(t("emb.testOk", { ms: result.ms }))}`;
      loadIcons(ok);
    } catch (err) {
      fail(err);
    } finally {
      busy(false);
    }
  });

  $("#emb-save").addEventListener("click", async () => {
    error.classList.add("hidden");
    busy(true, t("emb.saving"));
    try {
      const result = await api.put("/settings/embeddings", body());
      keyInput.value = "";
      ok.innerHTML = `${icon("check", 14)} ${escHtml(t("emb.saved"))}`;
      loadIcons(ok);
      await opts.onSaved?.(result);
    } catch (err) {
      fail(err);
    } finally {
      busy(false);
    }
  });

  $("#emb-reset")?.addEventListener("click", async () => {
    busy(true, t("emb.saving"));
    try {
      const fresh = await api.del("/settings/embeddings");
      await opts.onReset?.(fresh);
    } catch (err) {
      fail(err);
    } finally {
      busy(false);
    }
  });
}

export { embeddingFormHtml, bindEmbeddingForm };
