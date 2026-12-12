/* Conectar uma IA ao Concilium (plan-web-43): grade com as IAs que falam MCP e, para a escolhida, o
   passo a passo e os comandos prontos. Usado no assistente /setup e na tela Conexões.

   Formatos conferidos na documentação de cada uma em 2026-12. Com https público (ctx.oauth), quem sabe
   fazer o login MCP (OAuth) usa só o endereço; sem ele, ou na IA que só aceita chave, o comando leva
   "Authorization: Bearer <chave>" e o botão Gerar chave cria uma (aparece uma vez só). */
import { api } from "./api.js";
import { t } from "./i18n.js";
import { icon, loadIcons } from "./icons.js";
import { escHtml } from "./ui.js";

const KEY_SLOT = "SUA_CHAVE";

// auth: "both" = login pelo navegador com https, chave sem; "key" = só chave; "oauth" = só login.
// cloud: a IA roda na nuvem do fornecedor e precisa alcançar o servidor por https público.
const CLIENTS = [
  {
    id: "claude-code",
    name: "Claude Code",
    logo: "claude",
    auth: "both",
    blocks: ({ url, key }) =>
      key
        ? [{ label: "run", code: `claude mcp add --transport http concilium ${url} --header "Authorization: Bearer ${key}"` }]
        : [{ label: "run", code: `claude mcp add --transport http concilium ${url}`, note: "claude-code.login" }],
  },
  {
    id: "claude",
    name: "Claude",
    logo: "claude",
    auth: "oauth",
    cloud: true,
    steps: "claude",
    blocks: ({ url }) => [{ label: "url", code: url, note: "claude.team" }],
  },
  {
    id: "chatgpt",
    name: "ChatGPT",
    logo: "openai",
    auth: "oauth",
    cloud: true,
    steps: "chatgpt",
    blocks: ({ url }) => [{ label: "url", code: url, note: "chatgpt.plans" }],
  },
  {
    id: "codex",
    name: "Codex CLI",
    logo: "codex",
    auth: "both",
    blocks: ({ url, key }) =>
      key
        ? [
            {
              label: "file",
              file: "~/.codex/config.toml",
              code: `[mcp_servers.concilium]\nurl = "${url}"\nbearer_token_env_var = "CONCILIUM_API_KEY"`,
            },
            { label: "env", code: `export CONCILIUM_API_KEY=${key}` },
          ]
        : [{ label: "run", code: `codex mcp add concilium --url ${url}\ncodex mcp login concilium` }],
  },
  {
    id: "cursor",
    name: "Cursor",
    logo: "cursor",
    auth: "both",
    blocks: ({ url, key }) => [
      { label: "file", file: "~/.cursor/mcp.json", code: json({ mcpServers: { concilium: server(url, key) } }) },
    ],
  },
  {
    id: "vscode",
    name: "VS Code",
    logo: "githubcopilot",
    auth: "key",
    blocks: ({ url, key }) => [
      {
        label: "file",
        file: ".mcp.json",
        code: json({ mcpServers: { concilium: { type: "http", ...server(url, key) } } }),
        note: "vscode.where",
      },
    ],
  },
  {
    id: "gemini",
    name: "Gemini CLI",
    logo: "gemini-cli",
    auth: "both",
    blocks: ({ url, key }) =>
      key
        ? [{ label: "run", code: `gemini mcp add --transport http --header "Authorization: Bearer ${key}" concilium ${url}` }]
        : [{ label: "run", code: `gemini mcp add --transport http concilium ${url}`, note: "gemini.login" }],
  },
  {
    id: "cline",
    name: "Cline",
    logo: "cline",
    auth: "key",
    steps: "cline",
    blocks: ({ url, key }) => [
      {
        label: "file",
        file: "cline_mcp_settings.json",
        code: json({ mcpServers: { concilium: { type: "streamableHttp", ...server(url, key) } } }),
      },
    ],
  },
  {
    id: "roo",
    name: "Roo Code",
    logo: "roocode",
    auth: "key",
    steps: "roo",
    blocks: ({ url, key }) => [
      {
        label: "file",
        file: ".roo/mcp.json",
        code: json({ mcpServers: { concilium: { type: "streamable-http", ...server(url, key) } } }),
      },
    ],
  },
  {
    id: "zed",
    name: "Zed",
    glyph: "terminal",
    auth: "both",
    blocks: ({ url, key }) => [
      { label: "file", file: "settings.json", code: json({ context_servers: { concilium: server(url, key) } }) },
    ],
  },
  {
    id: "lmstudio",
    name: "LM Studio",
    logo: "lmstudio",
    auth: "key",
    steps: "lmstudio",
    blocks: ({ url, key }) => [
      { label: "file", file: "mcp.json", code: json({ mcpServers: { concilium: server(url, key) } }) },
    ],
  },
  {
    id: "mistral",
    name: "Le Chat",
    logo: "mistral",
    auth: "oauth",
    cloud: true,
    steps: "mistral",
    blocks: ({ url }) => [{ label: "url", code: url }],
  },
  {
    id: "n8n",
    name: "n8n",
    logo: "n8n",
    auth: "key",
    steps: "n8n",
    blocks: ({ url, key }) => [
      { label: "endpoint", code: url },
      { label: "bearer", code: key },
    ],
  },
  {
    id: "goose",
    name: "Goose",
    logo: "goose",
    auth: "oauth",
    blocks: ({ url }) => [
      { label: "run", code: `goose session --with-streamable-http-extension "${url}"`, note: "goose.keep" },
    ],
  },
  {
    id: "opencode",
    name: "opencode",
    logo: "opencode",
    auth: "both",
    blocks: ({ url, key }) =>
      key
        ? [
            {
              label: "file",
              file: "opencode.jsonc",
              code: json({
                $schema: "https://opencode.ai/config.json",
                mcp: {
                  servers: {
                    concilium: { type: "remote", url, oauth: false, headers: { Authorization: `Bearer ${key}` } },
                  },
                },
              }),
            },
          ]
        : [{ label: "run", code: `opencode mcp add concilium --url ${url} --global\nopencode mcp auth concilium` }],
  },
  {
    id: "other",
    glyph: "ellipsis",
    auth: "key",
    steps: "other",
    blocks: ({ url, key, origin }) => [
      { label: "otherRemote", code: `${url}\nAuthorization: Bearer ${key}` },
      {
        label: "otherStdio",
        code: json({
          mcpServers: {
            concilium: {
              command: "npx",
              args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH_HEADER}", "--no-oauth"],
              env: { AUTH_HEADER: `Bearer ${key}` },
            },
          },
        }),
      },
      {
        label: "otherRest",
        code: `curl -X POST ${origin}/search \\\n  -H "Authorization: Bearer ${key}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"query": "o que decidimos sobre preços?"}'`,
      },
    ],
  },
];

function server(url, key) {
  return key ? { url, headers: { Authorization: `Bearer ${key}` } } : { url };
}

function json(value) {
  return JSON.stringify(value, null, 2);
}

const mark = (c) =>
  c.logo
    ? `<span class="emb-logo ai-logo" aria-hidden="true"><img src="static/logos/${c.logo}.svg" alt="" /></span>`
    : `<span class="emb-logo ai-logo glyph" aria-hidden="true">${icon(c.glyph, 16)}</span>`;

const clientName = (c) => c.name || t(`clients.${c.id}.name`);

// arquivo de configuração rola de lado (quebrar o JSON confunde); comando quebra nos espaços
function codeBlock(id, code, isFile = false) {
  return `
    <div class="connect-url setup-code${isFile ? " is-file" : ""}">
      <code id="${id}">${escHtml(code)}</code>
      <button class="btn sm" type="button" data-copy="${id}">${icon("copy", 14)}<span>${t("common.copy")}</span></button>
    </div>`;
}

// ctx: { origin, oauth, canMakeKey } — oauth = o servidor tem https público e faz o login MCP;
// canMakeKey = false para quem não é admin (só admin cria chave)
function clientsHtml() {
  return `
    <div class="ai-clients">
      <div class="ai-grid" role="tablist" aria-label="${t("clients.pick")}">
        ${CLIENTS.map(
          (c, i) => `
          <button class="ai-tile" type="button" role="tab" data-client="${c.id}" aria-selected="${i === 0}">
            ${mark(c)}<span class="ai-tile-name">${escHtml(clientName(c))}</span>
          </button>`,
        ).join("")}
      </div>
      <div class="ai-panel" id="ai-panel" role="tabpanel"></div>
    </div>`;
}

function bindClients(root, ctx) {
  const url = `${ctx.origin}/mcp`;
  let current = CLIENTS[0];
  let apiKey = "";

  const render = () => {
    const c = current;
    const panel = root.querySelector("#ai-panel");
    // IA na nuvem do fornecedor não alcança localhost nem http: precisa de https público
    const blocked = c.cloud && !(ctx.oauth && ctx.origin.startsWith("https://"));
    const useKey = c.auth === "key" || (c.auth === "both" && !ctx.oauth);
    if (blocked || (c.auth === "oauth" && !ctx.oauth)) {
      panel.innerHTML = `
        <div class="ai-panel-head">${mark(c)}<strong>${escHtml(clientName(c))}</strong></div>
        <p class="setup-warn">${icon("triangle-alert", 14)}<span>${t("clients.needsHttps")}</span></p>`;
      loadIcons(panel);
      return;
    }
    const key = useKey ? apiKey || KEY_SLOT : "";
    const blocks = c.blocks({ url, key, origin: ctx.origin });
    panel.innerHTML = `
      <div class="ai-panel-head">${mark(c)}<strong>${escHtml(clientName(c))}</strong>
        <span class="ai-auth">${icon(useKey ? "key-round" : "globe", 12)}<span>${t(useKey ? "clients.byKey" : "clients.byLogin")}</span></span>
      </div>
      ${c.steps ? `<p class="setup-hint">${t(`clients.${c.steps}.steps`)}</p>` : ""}
      ${
        useKey
          ? `<div class="ai-key">${
              apiKey
                ? `<p class="setup-hint">${icon("check", 12)} ${t("clients.keyFilled")}</p>`
                : ctx.canMakeKey === false
                  ? `<p class="setup-hint">${t("clients.askAdmin", { slot: `<code>${KEY_SLOT}</code>` })}</p>`
                  : `<p class="setup-hint">${t("clients.keyNeeded", { slot: `<code>${KEY_SLOT}</code>` })}</p>
                     <button class="btn sm" type="button" id="ai-make-key">${icon("key-round", 14)}<span>${t("clients.makeKey")}</span></button>`
            }</div>`
          : ""
      }
      ${blocks
        .map(
          (b, i) => `
        <div class="setup-field">
          <div class="form-label">${t(`clients.label.${b.label}`, { file: b.file ? `<code>${escHtml(b.file)}</code>` : "" })}</div>
          ${codeBlock(`ai-code-${i}`, b.code, Boolean(b.file) || b.label === "otherStdio")}
          ${b.note ? `<p class="setup-hint">${t(`clients.${b.note}`)}</p>` : ""}
        </div>`,
        )
        .join("")}`;
    loadIcons(panel);
    panel.querySelector("#ai-make-key")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const created = await api.post("/keys", { label: clientName(current).slice(0, 60), scopes: ["read", "write"] });
        apiKey = created.api_key;
        render();
      } catch (err) {
        btn.disabled = false;
        btn.insertAdjacentHTML(
          "afterend",
          `<p class="form-error" role="alert">${escHtml(err.detail || err.message || t("common.opFailed"))}</p>`,
        );
      }
    });
  };

  for (const tile of root.querySelectorAll(".ai-tile")) {
    tile.addEventListener("click", () => {
      current = CLIENTS.find((c) => c.id === tile.dataset.client);
      for (const other of root.querySelectorAll(".ai-tile")) other.setAttribute("aria-selected", String(other === tile));
      render();
    });
  }
  root.addEventListener("click", async (e) => {
    const btn = e.target.closest(".ai-panel [data-copy]");
    if (!btn) return;
    const text = document.getElementById(btn.dataset.copy).textContent;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      getSelection().selectAllChildren(document.getElementById(btn.dataset.copy));
      return;
    }
    btn.querySelector("span:not([data-icon])").textContent = t("common.copied");
  });
  render();
}

export { clientsHtml, bindClients };
