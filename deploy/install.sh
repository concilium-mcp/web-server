#!/bin/sh
# Instala o Concilium (web-server) com Docker em um comando (plan-web-43):
#
#   curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install.sh | sh
#
# Cria ~/concilium com o docker-compose.yml e um .env (senha do banco gerada aqui), sobe o app + Postgres
# com pgvector e mostra o endereço do assistente /setup, onde você cria o admin e escolhe os embeddings.
# Rodar de novo atualiza a imagem e mantém o .env e os dados.
#
# Variáveis opcionais:
#   CONCILIUM_DIR=/opt/concilium     pasta da instalação (padrão: ~/concilium)
#   CONCILIUM_URL=https://kb.ex.com  endereço público (pula a pergunta). Com https, o Claude conecta por OAuth
#   CONCILIUM_PORT=8000              porta no servidor
set -eu

COMPOSE_URL="${CONCILIUM_COMPOSE_URL:-https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/docker-compose.yml}"
DIR="${CONCILIUM_DIR:-$HOME/concilium}"
PORT="${CONCILIUM_PORT:-8000}"

say() { printf '%s\n' "$*"; }
fail() { printf 'Erro: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || fail "o Docker não está instalado. Veja https://docs.docker.com/engine/install/"
if docker compose version >/dev/null 2>&1; then
  compose() { docker compose "$@"; }
elif command -v docker-compose >/dev/null 2>&1; then
  compose() { docker-compose "$@"; }
else
  fail "falta o Docker Compose (plugin 'docker compose')."
fi
docker info >/dev/null 2>&1 || fail "não consegui falar com o Docker. Ele está rodando? Seu usuário está no grupo docker (ou use sudo)?"
command -v curl >/dev/null 2>&1 || fail "o curl não está instalado."

random_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  else
    od -An -tx1 -N24 /dev/urandom | tr -d ' \n'
  fi
}

mkdir -p "$DIR"
cd "$DIR"
say "→ Pasta da instalação: $DIR"
curl -fsSL "$COMPOSE_URL" -o docker-compose.yml.new || fail "não consegui baixar $COMPOSE_URL"
mv docker-compose.yml.new docker-compose.yml

if [ ! -f .env ]; then
  url="${CONCILIUM_URL:-}"
  if [ -z "$url" ] && [ -r /dev/tty ] && [ -w /dev/tty ]; then
    printf 'Endereço público com https (ex.: https://concilium.suaempresa.com), ou Enter para usar o IP: ' > /dev/tty
    read -r url < /dev/tty || url=""
  fi
  if [ -z "$url" ]; then
    ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
    url="http://${ip:-localhost}:$PORT"
  fi
  umask 077
  {
    say "# Gerado pelo install.sh. Embeddings e o resto se configuram pelo navegador, em /setup."
    say "POSTGRES_PASSWORD=$(random_secret)"
    say "PUBLIC_URL=${url%/}"
    say "CONCILIUM_PORT=$PORT"
    say "# Sem Cloudflare na frente, o IP do cliente não vem do cabeçalho CF-Connecting-IP"
    say "TRUST_CF_CONNECTING_IP=false"
  } > .env
  say "→ .env criado (senha do banco gerada)."
else
  say "→ .env já existe: mantido."
fi
# numa reinstalação vale a porta da instalação (o .env), não o padrão
env_port="$(sed -n 's/^CONCILIUM_PORT=//p' .env | tail -n 1)"
PORT="${CONCILIUM_PORT:-${env_port:-$PORT}}"
url="$(sed -n 's/^PUBLIC_URL=//p' .env | tail -n 1)"
url="${url:-http://localhost:$PORT}"

say "→ Baixando a imagem e subindo (app + Postgres com pgvector)…"
compose pull -q || say "  (não consegui baixar a imagem agora: sigo com a que já estiver aqui)"
compose up -d

say "→ Esperando o servidor responder…"
i=0
until curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -ge 90 ] && fail "o servidor não respondeu em 3 minutos. Veja: cd $DIR && docker compose logs api"
  sleep 2
done

token=""
# o código só serve enquanto não há admin; o log pode guardar o de um boot anterior
if curl -fsS "http://127.0.0.1:$PORT/setup/api/status" 2>/dev/null | grep -q '"needs_admin":true'; then
  token="$(compose logs api 2>/dev/null | grep -o 'setup#token=[A-Za-z0-9_-]*' | tail -n 1 | cut -d= -f2)"
fi
say ""
say "✔ Concilium no ar."
if [ -n "$token" ]; then
  say ""
  say "  Abra no navegador para criar a conta de admin e escolher os embeddings:"
  say "  ${url%/}/setup#token=$token"
else
  say "  Abra ${url%/}/dashboard"
fi
say ""
say "  Logs:      cd $DIR && docker compose logs -f api"
say "  Atualizar: rode este instalador de novo"
say ""
say "  Embeddings grátis nesta máquina (precisa de 5 GB de RAM livres):"
say "  curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install-embeddings.sh | sh"
