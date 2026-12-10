-- Linear e Jira: projetos viram quadros (o mapa fica em board_links e external_refs, como no Trello).
ALTER TABLE integrations DROP CONSTRAINT IF EXISTS integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN
  ('trello', 'notion', 'webhook', 'n8n', 'make', 'zapier', 'slack', 'discord', 'teams', 'telegram',
   'github', 'gitlab', 'confluence', 'linear', 'jira'));

-- Importação em lote não avisa nota por nota (mil páginas virariam mil mensagens).
DROP TRIGGER IF EXISTS audit_log_outgoing_note ON audit_log;
CREATE TRIGGER audit_log_outgoing_note AFTER INSERT ON audit_log
  FOR EACH ROW WHEN (NEW.action IN ('document.create', 'document.update') AND NEW.actor NOT LIKE 'integration:%')
  EXECUTE FUNCTION outgoing_enqueue_note();
