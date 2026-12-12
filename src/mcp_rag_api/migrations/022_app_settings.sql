-- Configurações editáveis pela dashboard (plan-web-43): o valor salvo aqui vale sobre o .env.
-- Hoje: provedor e modelo de embeddings e as chaves dos provedores (cifradas quando há chave de cifra).
CREATE TABLE IF NOT EXISTS app_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_by TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
