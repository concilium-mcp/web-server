-- E-mail (avisos de saída), Google Agenda (prazos em iCalendar) e Sentry (erros viram cartões).
ALTER TABLE integrations DROP CONSTRAINT IF EXISTS integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN
  ('trello', 'notion', 'webhook', 'n8n', 'make', 'zapier', 'slack', 'discord', 'teams', 'telegram',
   'github', 'gitlab', 'confluence', 'linear', 'jira', 'asana', 'clickup',
   'google-drive', 'onedrive', 'dropbox', 'figma', 'email', 'google-calendar', 'sentry'));
