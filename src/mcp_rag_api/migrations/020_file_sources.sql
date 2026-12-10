-- Google Drive, OneDrive/SharePoint, Dropbox e Figma: arquivos viram notas.
ALTER TABLE integrations DROP CONSTRAINT IF EXISTS integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN
  ('trello', 'notion', 'webhook', 'n8n', 'make', 'zapier', 'slack', 'discord', 'teams', 'telegram',
   'github', 'gitlab', 'confluence', 'linear', 'jira', 'asana', 'clickup',
   'google-drive', 'onedrive', 'dropbox', 'figma'));
