/* Cliente HTTP da dashboard — todas as chamadas vão para /dash/api. */
import { state } from "./state.js";
import { t } from "./i18n.js";
import { emit } from "./events.js";

const api = {
  async req(method, path, body) {
    const isForm = body instanceof FormData;
    const request = {
      method,
      // X-Requested-With é exigido pelo backend em toda mutação da dash (defesa CSRF);
      // multipart (upload) vai sem Content-Type manual: o browser define o boundary
      headers: { "X-Requested-With": "fetch", ...(body && !isForm ? { "Content-Type": "application/json" } : {}) },
      body: isForm ? body : body ? JSON.stringify(body) : undefined,
    };
    let r;
    try {
      r = await fetch(`/dash/api${path}`, request);
    } catch (cause) {
      // sem resposta (servidor parado, internet caiu): o texto do navegador ("Failed to fetch") não ajuda ninguém
      throw Object.assign(new Error(t("common.noConnection"), { cause }), { status: 0 });
    }
    if (r.status === 401 && state.user) {
      // sessão caiu (expirou/revogada): volta para o login (o handler é registrado no main)
      emit("session:end");
      throw Object.assign(new Error(t("common.sessionExpired")), { status: 401 });
    }
    if (!r.ok) throw Object.assign(new Error(t(r.status >= 500 ? "common.serverDown" : "common.opFailed")), { status: r.status, detail: (await r.json().catch(() => ({}))).detail });
    return r.status === 204 ? null : r.json();
  },
  get(path, params) {
    const qs = params ? "?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "")) : "";
    return this.req("GET", `${path}${qs}`);
  },
  post(path, body) {
    return this.req("POST", path, body ?? {});
  },
  put(path, body) {
    return this.req("PUT", path, body ?? {});
  },
  patch(path, body) {
    return this.req("PATCH", path, body ?? {});
  },
  del(path) {
    return this.req("DELETE", path);
  },
  upload(path, formData) {
    return this.req("POST", path, formData);
  },
};

export { api };
