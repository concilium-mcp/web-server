/* Helpers de UI — escape, datas, debounce, moldura de modal, diálogos e campos de senha. */
import { t, locale } from "./i18n.js";
import { brandSvg } from "./brand.js";
import { icon, loadIcons } from "./icons.js";

const escHtml = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// sanitização do HTML renderizado pelo Toast UI (conteúdo de notas vem de editores
// humanos e de agentes/chaves com escopo write — é entrada não confiável).
// DOMPurify 3.x vendored em static/vendor/dompurify/ substitui o 2.3.3 embutido
// no bundle do Toast UI via customHTMLSanitizer.
// FORBID_TAGS espelha a postura do sanitizer padrão do Toast UI (sem form/button/
// select/textarea/style etc.), mas sem proibir "input": task lists do markdown
// precisam de <input type="checkbox" disabled>.
const NOTE_FORBID_TAGS = ["form", "button", "select", "textarea", "meta", "style", "link", "title", "object", "base"];

const sanitizeNoteHtml = (html) => {
  if (window.DOMPurify) return window.DOMPurify.sanitize(String(html ?? ""), { FORBID_TAGS: NOTE_FORBID_TAGS });
  console.error("[dashboard] DOMPurify não carregado; HTML da nota foi neutralizado");
  return "";
};

const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString(locale()) : "—");

function fmtAgo(iso) {
  if (!iso) return t("ago.never");
  const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return t("ago.now");
  const m = Math.round(s / 60);
  if (m < 60) return t("ago.minutes", { count: m });
  const h = Math.round(m / 60);
  if (h < 24) return t("ago.hours", { count: h });
  const d = Math.round(h / 24);
  return d < 30 ? t("ago.days", { count: d }) : new Date(iso).toLocaleDateString(locale());
}

function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

/* ---------------------------------------------------------------- modais de formulário */

// Moldura padrão: cabeçalho (ícone, título, subtítulo, fechar), corpo rolável e rodapé com ações.
// (?) com a explicação no hover/foco (plan-web-36): descrição longa sai da tela e fica aqui
const helpTip = (text) =>
  `<span class="help-tip" tabindex="0" role="note" aria-label="${escHtml(text)}" data-tip="${escHtml(text)}">?</span>`;

function modalShell({ id, iconName, title, subtitle = "", help = "", body, submitLabel, submitIcon = "plus", width = 880, lead = "" }) {
  return `
    <div class="modal-backdrop hidden" id="${id}-modal">
      <form class="modal" id="${id}-form" role="dialog" aria-modal="true" aria-labelledby="${id}-title" style="width:min(${width}px, 100%)">
        <header class="modal-head">
          ${lead ? `<span class="modal-lead">${lead}</span>` : `<span class="row-icon">${icon(iconName)}</span>`}
          <div class="grow">
            <h2 id="${id}-title">${title}${help ? ` ${helpTip(help)}` : ""}</h2>
            ${subtitle ? `<span class="muted">${subtitle}</span>` : ""}
          </div>
          <button class="icon-btn" type="button" data-close-modal title="${t("common.closeEsc")}">${icon("x", 18)}</button>
        </header>
        <div class="modal-body">${body}</div>
        <footer class="modal-foot">
          <button class="btn" type="button" data-close-modal>${t("common.cancel")}</button>
          <button class="btn primary" type="submit">${icon(submitIcon)}<span>${submitLabel}</span></button>
        </footer>
      </form>
    </div>`;
}

// Liga abrir/fechar (botão, ×, Cancelar, Esc, clique fora). Devolve setOpen(bool).
function bindModal(id, { trigger, onOpen } = {}) {
  const modal = document.getElementById(`${id}-modal`);
  const onEsc = (e) => e.key === "Escape" && setOpen(false);
  function setOpen(open) {
    modal.classList.toggle("hidden", !open);
    if (open) {
      document.addEventListener("keydown", onEsc);
      onOpen?.();
      modal.querySelector("input, textarea, select")?.focus();
    } else {
      document.removeEventListener("keydown", onEsc);
    }
  }
  trigger?.addEventListener("click", () => setOpen(true));
  modal.querySelectorAll("[data-close-modal]").forEach((b) => b.addEventListener("click", () => setOpen(false)));
  // só fecha se o clique começou no fundo (não ao arrastar seleção de texto para fora)
  let downOnBackdrop = false;
  modal.addEventListener("mousedown", (e) => (downOnBackdrop = e.target === modal));
  modal.addEventListener("click", (e) => {
    if (downOnBackdrop && e.target === modal) setOpen(false);
  });
  return setOpen;
}

/* ---------------------------------------------------------------- diálogos (substituem alert/confirm) */

// Abre um diálogo no tema da dash e resolve true (confirmou) / false (cancelou, Esc, clique fora).
function uiDialog({ title, message = "", confirmLabel = t("common.ok"), cancelLabel = null, tone = "default", iconName = null }) {
  return new Promise((resolve) => {
    const prevFocus = document.activeElement;
    const root = document.createElement("div");
    root.className = "modal-backdrop dialog-backdrop";
    const ico = iconName || (tone === "danger" ? "triangle-alert" : null);
    root.innerHTML = `
      <div class="modal dialog" role="${cancelLabel ? "alertdialog" : "dialog"}" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-msg">
        <div class="dialog-body">
          ${ico ? `<span class="dialog-icon ${tone}">${icon(ico, 18)}</span>` : ""}
          <div class="grow">
            <h2 id="dlg-title">${escHtml(title)}</h2>
            ${message ? `<p id="dlg-msg">${escHtml(message)}</p>` : ""}
          </div>
        </div>
        <footer class="modal-foot">
          ${cancelLabel ? `<button class="btn" type="button" data-answer="0">${escHtml(cancelLabel)}</button>` : ""}
          <button class="btn ${tone === "danger" ? "danger-solid" : "primary"}" type="button" data-answer="1">${escHtml(confirmLabel)}</button>
        </footer>
      </div>`;
    document.body.appendChild(root);
    loadIcons(root);

    const close = (answer) => {
      window.removeEventListener("keydown", onKey, true);
      root.remove();
      prevFocus?.focus?.();
      resolve(answer);
    };
    // captura: o Esc fecha só o diálogo, não o modal que estiver por baixo
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        e.preventDefault();
        close(false);
      }
    };
    window.addEventListener("keydown", onKey, true);
    root.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-answer]");
      if (btn) close(btn.dataset.answer === "1");
      else if (e.target === root) close(false);
    });
    root.querySelector('[data-answer="1"]').focus();
  });
}

const uiConfirm = (opts) => uiDialog({ cancelLabel: t("common.cancel"), ...opts });
const uiAlert = (title, message) => uiDialog({ title, message });
// texto do erro para a pessoa: a explicação do servidor, se houver; senão a mensagem já traduzida do api.js
const errorText = (err) =>
  (typeof err?.detail === "string" && err.detail) || err?.detail?.message || err?.message || String(err);
const uiError = (title, err) => uiDialog({ title, message: errorText(err), tone: "danger" });

// A tela não carregou: o aviso fica no lugar do conteúdo, com "Tentar de novo" (sem janela por cima).
// retry refaz a carga da tela; sem retry (ex.: sem permissão) o botão não aparece.
function showLoadError(box, { title, err, retry = null }) {
  if (!box) return;
  box.innerHTML = `
    <div class="empty-hero load-error" role="alert">
      <span class="empty-hero-icon">${icon("triangle-alert", 22)}</span>
      <strong>${escHtml(title.replace(/\.$/, ""))}</strong>
      ${err ? `<span class="muted">${escHtml(errorText(err))}</span>` : ""}
      ${retry ? `<button class="btn" type="button" data-retry>${icon("refresh-cw", 14)}<span>${t("common.retry")}</span></button>` : ""}
    </div>`;
  loadIcons(box);
  box.querySelector("[data-retry]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.classList.add("spinning");
    try {
      await retry();
    } finally {
      btn.disabled = false;
      btn.classList.remove("spinning");
    }
  });
}

// personagem da marca em SVG inline: pinta com a cor de destaque do tema (.brand-logo { color: var(--accent) })
const brandLogo = (size = 22) => brandSvg("currentColor", `class="brand-logo" width="${size}" height="${size}" aria-hidden="true" focusable="false"`);

/* ---------------------------------------------------------------- campos de senha: botão de mostrar/ocultar */

// Envolve todo input[type=password] (inclusive os criados depois) com o botão de olho.
function enhancePasswordFields(root = document) {
  for (const input of root.querySelectorAll('input[type="password"]:not([data-pw])')) {
    input.dataset.pw = "1";
    const wrap = document.createElement("span");
    wrap.className = "pw-field";
    input.replaceWith(wrap);
    wrap.appendChild(input);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pw-toggle";
    btn.tabIndex = -1; // Tab segue do campo para o próximo controle do formulário
    btn.title = t("password.show");
    btn.setAttribute("aria-label", t("password.show"));
    btn.innerHTML = icon("eye");
    wrap.appendChild(btn);
    loadIcons(btn);
    btn.addEventListener("click", () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.title = show ? t("password.hide") : t("password.show");
      btn.setAttribute("aria-label", btn.title);
      btn.innerHTML = icon(show ? "eye-off" : "eye");
      loadIcons(btn);
      input.focus();
    });
  }
}

/* ---------------------------------------------------------------- "Ver mais" */

// Bloco recolhido com o que é técnico/avançado: a tela fica simples por padrão e quem precisa abre.
function disclosure({ id, hint = "", body }) {
  return `
    <details class="advanced" id="${id}">
      <summary>${icon("chevron-right", 14)}<span class="more">${t("common.showMore")}</span><span class="less">${t("common.showLess")}</span>${hint ? `<span class="muted">· ${hint}</span>` : ""}</summary>
      <div class="advanced-body">${body}</div>
    </details>`;
}

// Faixa com rolagem lateral (filtros do grafo no celular): bolinha com seta em cada ponta, só do lado
// em que ainda há conteúdo escondido. O pai da faixa precisa ser .strip-wrap (position: relative).
function scrollArrows(strip) {
  const wrap = strip.parentElement;
  const arrow = (side) =>
    `<button class="strip-arrow ${side} hidden" type="button" data-strip="${side}" title="${t(`common.scroll.${side}`)}" aria-label="${t(`common.scroll.${side}`)}">${icon(`chevron-${side}`, 16)}</button>`;
  wrap.insertAdjacentHTML("beforeend", arrow("left") + arrow("right"));
  loadIcons(wrap);
  const left = wrap.querySelector('[data-strip="left"]');
  const right = wrap.querySelector('[data-strip="right"]');
  const update = () => {
    const max = strip.scrollWidth - strip.clientWidth;
    left.classList.toggle("hidden", strip.scrollLeft <= 2);
    right.classList.toggle("hidden", max <= 2 || strip.scrollLeft >= max - 2);
  };
  const step = (dir) => strip.scrollBy({ left: dir * strip.clientWidth * 0.7, behavior: "smooth" });
  left.addEventListener("click", () => step(-1));
  right.addEventListener("click", () => step(1));
  strip.addEventListener("scroll", update, { passive: true });
  new ResizeObserver(update).observe(strip);
  update();
}

export { helpTip, escHtml, sanitizeNoteHtml, fmtDate, fmtAgo, debounce, modalShell, bindModal, uiDialog, uiConfirm, uiAlert, uiError, errorText, showLoadError, brandLogo, enhancePasswordFields, disclosure, scrollArrows };
