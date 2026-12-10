-- Avisos de saída: quando um cartão ou nota muda, avisa um webhook (n8n, Make, Zapier ou outro sistema)
-- ou um canal (Slack, Discord, Teams, Telegram). A conexão fica em integrations, com a URL/token cifrados.
ALTER TABLE integrations DROP CONSTRAINT IF EXISTS integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN
  ('trello', 'notion', 'webhook', 'n8n', 'make', 'zapier', 'slack', 'discord', 'teams', 'telegram'));

-- Sem segredo: {"events": ["card.done", ...], "collection_id": "uuid" | null (todas as pastas)}
ALTER TABLE integrations ADD COLUMN IF NOT EXISTS settings JSONB NOT NULL DEFAULT '{}';

-- Fila de envio: uma linha por aviso e por destino. Só título, nomes e quem mudou; nunca o conteúdo.
CREATE TABLE IF NOT EXISTS outgoing_queue (
  id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  delivery_id    UUID NOT NULL DEFAULT gen_random_uuid(),
  integration_id UUID NOT NULL REFERENCES integrations(id) ON DELETE CASCADE,
  event          TEXT NOT NULL,
  target_id      TEXT NOT NULL,
  actor          TEXT NOT NULL,
  data           JSONB NOT NULL,
  attempts       INT NOT NULL DEFAULT 0,
  next_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  done_at        TIMESTAMPTZ,
  error          TEXT,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS outgoing_queue_pending_idx ON outgoing_queue (next_at) WHERE done_at IS NULL;
CREATE INDEX IF NOT EXISTS outgoing_queue_done_idx ON outgoing_queue (done_at) WHERE done_at IS NOT NULL;

-- Notas: sai da auditoria, na mesma transação. Assim o core de documentos (igual ao do repo server) não
-- precisa conhecer os avisos. O salvamento automático do editor gera várias edições seguidas: a edição
-- espera 5 min e, enquanto houver um aviso pendente da mesma nota, não entra outro.
CREATE OR REPLACE FUNCTION outgoing_enqueue_note() RETURNS trigger
    LANGUAGE plpgsql AS $$
DECLARE
  topic TEXT := CASE NEW.action WHEN 'document.create' THEN 'note.created' ELSE 'note.updated' END;
BEGIN
  INSERT INTO outgoing_queue (integration_id, event, target_id, actor, data, next_at)
  SELECT i.id, topic, d.id::text, NEW.actor,
         jsonb_build_object('title', d.title, 'collection', c.name),
         now() + CASE topic WHEN 'note.updated' THEN interval '5 minutes' ELSE interval '0' END
  FROM integrations i
  JOIN documents d ON d.id::text = NEW.target
  JOIN collections c ON c.id = d.collection_id
  WHERE i.disabled_at IS NULL
    AND i.settings->'events' ? topic
    AND (i.settings->>'collection_id' IS NULL OR i.settings->>'collection_id' = c.id::text)
    AND NOT EXISTS (
      SELECT 1 FROM outgoing_queue q
      WHERE q.integration_id = i.id AND q.target_id = NEW.target AND q.done_at IS NULL AND q.attempts = 0
        AND q.event IN ('note.created', 'note.updated'));
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS audit_log_outgoing_note ON audit_log;
CREATE TRIGGER audit_log_outgoing_note AFTER INSERT ON audit_log
  FOR EACH ROW WHEN (NEW.action IN ('document.create', 'document.update'))
  EXECUTE FUNCTION outgoing_enqueue_note();
