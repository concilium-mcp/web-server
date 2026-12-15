-- plan-web-44: agentes que uma conexão "Eu mesmo" pode assumir (agent_slug em cada chamada).
-- Vazio = todos os agentes que o dono gere, inclusive os criados depois da autorização.
-- UUID, não slug: renomear um agente não muda a lista.
ALTER TABLE oauth_grants ADD COLUMN allowed_agents UUID[] NOT NULL DEFAULT '{}';

-- Eventos de cartão feitos por uma pessoa agindo como agente: quem estava do outro lado.
ALTER TABLE board_events ADD COLUMN via TEXT;
