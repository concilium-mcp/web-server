-- GitHub e GitLab: avisam por webhook assinado (push, MR/PR e CI) e o cartão da branch é atualizado.
ALTER TABLE integrations DROP CONSTRAINT IF EXISTS integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN
  ('trello', 'notion', 'webhook', 'n8n', 'make', 'zapier', 'slack', 'discord', 'teams', 'telegram',
   'github', 'gitlab'));

-- Um commit pode ter vários workflows: o ci_status do cartão é o resumo deles (um falhou = vermelho).
-- Só guarda as execuções do commit mais novo de cada repositório.
CREATE TABLE IF NOT EXISTS card_ci (
  card_id UUID   NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
  repo    TEXT   NOT NULL,
  name    TEXT   NOT NULL,
  sha     TEXT   NOT NULL,
  run_id  BIGINT NOT NULL,
  attempt INT,
  state   TEXT   NOT NULL CHECK (state IN ('running', 'ok', 'failed', 'canceled', 'skipped')),
  PRIMARY KEY (card_id, repo, name)
);

CREATE INDEX IF NOT EXISTS cards_branch_idx ON cards (branch) WHERE branch IS NOT NULL AND archived_at IS NULL;
CREATE INDEX IF NOT EXISTS cards_mr_url_idx ON cards (mr_url) WHERE mr_url IS NOT NULL AND archived_at IS NULL;
