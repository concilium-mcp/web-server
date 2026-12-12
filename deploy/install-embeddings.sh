#!/bin/sh
# Sobe um servidor de embeddings próprio e gratuito para o Concilium (plan-web-43):
#
#   curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install-embeddings.sh | sh
#
# Roda o text-embeddings-inference (TEI) do Hugging Face com o modelo BAAI/bge-m3 (1024 dimensões, o
# mesmo do provedor Hugging Face: dá para trocar entre os dois sem reindexar). Não precisa de conta nem
# de placa de vídeo, mas precisa de máquina:
#   - 5 GB de RAM livres só para ele (8 GB no total se o Concilium e o banco estiverem na mesma máquina)
#   - 2 núcleos de CPU ou mais, processador x86_64 (Intel/AMD)
#   - uns 6 GB de disco (o programa e o modelo, de 2,3 GB)
#
# Dois jeitos, escolhidos sozinhos:
#   - Na mesma máquina do Concilium instalado pelo install.sh (~/concilium): liga o serviço "embeddings"
#     do docker-compose.yml, só na rede interna (sem porta aberta, sem chave). Endereço: http://embeddings
#   - Em outra máquina: sobe um container avulso na porta 8080, com chave gerada aqui. Mostra o endereço
#     e a chave no fim. Proteja a porta (firewall, Tailscale ou VPN): a chave é a única barreira.
# Depois, no Concilium: Configurações (ou o assistente /setup) → Seu servidor → endereço (+ chave) → Salvar.
#
# Variáveis opcionais:
#   CONCILIUM_DIR=/opt/concilium     pasta do Concilium (padrão: ~/concilium)
#   EMBEDDINGS_PORT=8080             porta do container avulso (outra máquina)
#   EMBEDDINGS_STANDALONE=1          força o container avulso mesmo com o Concilium nesta máquina
#   EMBEDDINGS_SKIP_CHECKS=1         pula a conferência de RAM e disco (por sua conta)
set -eu

IMAGE="ghcr.io/huggingface/text-embeddings-inference:cpu-1.8"
MODEL="BAAI/bge-m3"
COMPOSE_URL="${CONCILIUM_COMPOSE_URL:-https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/docker-compose.yml}"
DIR="${CONCILIUM_DIR:-$HOME/concilium}"
PORT="${EMBEDDINGS_PORT:-8080}"
# o modelo ocupa uns 3 GB ao carregar; com menos folga a máquina inteira engasga
NEED_RAM_MB=5000
NEED_DISK_GB=6

say() { printf '%s\n' "$*"; }
fail() { printf 'Erro: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || fail "o Docker não está instalado. Veja https://docs.docker.com/engine/install/"
docker info >/dev/null 2>&1 || fail "não consegui falar com o Docker. Ele está rodando? Seu usuário está no grupo docker (ou use sudo)?"
command -v curl >/dev/null 2>&1 || fail "o curl não está instalado."

case "$(uname -m)" in
  x86_64 | amd64) ;;
  *) fail "a imagem do servidor de embeddings é só para processador x86_64 (Intel/AMD); esta máquina é $(uname -m). Use o Hugging Face (plano gratuito) no lugar." ;;
esac

# ---------------------------------------------------------------- RAM e disco
if [ "${EMBEDDINGS_SKIP_CHECKS:-}" != "1" ]; then
  if [ -r /proc/meminfo ]; then
    avail_mb=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)
    total_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)
    say "→ RAM: ${avail_mb} MB livres de ${total_mb} MB."
    if [ "${avail_mb:-0}" -lt "$NEED_RAM_MB" ]; then
      fail "o servidor de embeddings precisa de uns 5 GB de RAM livres e esta máquina tem ${avail_mb} MB. Com menos, a máquina trava ao carregar o modelo. Use uma máquina maior ou o Hugging Face (plano gratuito)."
    fi
  else
    say "→ Não consegui ler a RAM desta máquina: confira você que há 5 GB livres."
  fi
  root="$(docker info -f '{{.DockerRootDir}}' 2>/dev/null || echo /)"
  [ -d "$root" ] || root=/
  free_gb=$(df -Pk "$root" | awk 'NR == 2 {print int($4 / 1048576)}')
  say "→ Disco: ${free_gb} GB livres em $root."
  if [ "${free_gb:-0}" -lt "$NEED_DISK_GB" ]; then
    fail "faltam uns ${NEED_DISK_GB} GB de disco livres (o programa e o modelo). Libere espaço ou use EMBEDDINGS_SKIP_CHECKS=1."
  fi
fi

# tetos para o servidor de embeddings não tomar a máquina: metade dos núcleos (1 a 4) e 4 GB
cores=$(nproc 2>/dev/null || echo 2)
CPUS=$((cores / 2))
[ "$CPUS" -lt 1 ] && CPUS=1
[ "$CPUS" -gt 4 ] && CPUS=4
MEM_LIMIT="${EMBEDDINGS_MEM_LIMIT:-4g}"

random_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  else
    od -An -tx1 -N24 /dev/urandom | tr -d ' \n'
  fi
}

# ---------------------------------------------------------------- mesma máquina do Concilium
if [ "${EMBEDDINGS_STANDALONE:-}" != "1" ] && [ -f "$DIR/docker-compose.yml" ] && [ -f "$DIR/.env" ]; then
  if docker compose version >/dev/null 2>&1; then
    compose() { docker compose "$@"; }
  elif command -v docker-compose >/dev/null 2>&1; then
    compose() { docker-compose "$@"; }
  else
    fail "falta o Docker Compose (plugin 'docker compose')."
  fi
  cd "$DIR"
  say "→ Concilium encontrado em $DIR: o servidor de embeddings sobe junto, só na rede interna."
  if ! grep -q '^  embeddings:' docker-compose.yml; then
    curl -fsSL "$COMPOSE_URL" -o docker-compose.yml.new || fail "não consegui baixar $COMPOSE_URL"
    mv docker-compose.yml.new docker-compose.yml
    say "→ docker-compose.yml atualizado (tem o serviço embeddings)."
  fi
  grep -q '^EMBEDDINGS_CPUS=' .env || say "EMBEDDINGS_CPUS=$CPUS" >> .env
  grep -q '^EMBEDDINGS_MEM_LIMIT=' .env || say "EMBEDDINGS_MEM_LIMIT=$MEM_LIMIT" >> .env
  # liga o perfil de vez: um `docker compose up -d` depois (atualização) mantém os embeddings de pé
  if ! grep -q '^COMPOSE_PROFILES=' .env; then
    say "COMPOSE_PROFILES=embeddings" >> .env
  elif ! grep -q '^COMPOSE_PROFILES=.*embeddings' .env; then
    sed -i 's/^COMPOSE_PROFILES=\(.*\)$/COMPOSE_PROFILES=\1,embeddings/' .env
  fi
  say "→ Baixando o servidor e subindo…"
  compose --profile embeddings pull -q embeddings || say "  (não consegui baixar a imagem agora: sigo com a que já estiver aqui)"
  compose --profile embeddings up -d embeddings
  say "→ Baixando o modelo ($MODEL, 2,3 GB) no primeiro start. Pode levar alguns minutos…"
  i=0
  # a checagem sai do container do Concilium, pelo mesmo caminho que ele vai usar
  until compose exec -T api python -c "import urllib.request; urllib.request.urlopen('http://embeddings/health', timeout=5)" >/dev/null 2>&1; do
    i=$((i + 1))
    [ "$i" -ge 180 ] && fail "o servidor de embeddings não respondeu em 15 minutos. Veja: cd $DIR && docker compose logs embeddings"
    sleep 5
  done
  say ""
  say "✔ Servidor de embeddings no ar."
  say ""
  say "  No Concilium, em Configurações (ou no /setup), escolha \"Seu servidor\" e use:"
  say "    Endereço: http://embeddings"
  say "    Chave:    deixe em branco"
  say ""
  say "  Logs: cd $DIR && docker compose logs -f embeddings"
  exit 0
fi

# ---------------------------------------------------------------- outra máquina: container avulso
NAME="concilium-embeddings"
key=""
if docker container inspect "$NAME" >/dev/null 2>&1; then
  key="$(docker container inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | sed -n 's/^API_KEY=//p')"
  say "→ Já existe um $NAME: atualizo e mantenho a chave."
  docker rm -f "$NAME" >/dev/null
fi
key="${key:-$(random_secret)}"
say "→ Baixando o servidor…"
docker pull -q "$IMAGE" >/dev/null || say "  (não consegui baixar a imagem agora: sigo com a que já estiver aqui)"
docker run -d --name "$NAME" --restart unless-stopped \
  -p "$PORT:80" \
  --cpus "$CPUS" --memory "$MEM_LIMIT" \
  -e API_KEY="$key" \
  -v concilium-embeddings:/data \
  "$IMAGE" \
  --model-id "$MODEL" --max-batch-tokens 4096 --max-client-batch-size 32 --auto-truncate >/dev/null

say "→ Baixando o modelo ($MODEL, 2,3 GB) no primeiro start. Pode levar alguns minutos…"
i=0
until curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -ge 180 ] && fail "o servidor de embeddings não respondeu em 15 minutos. Veja: docker logs $NAME"
  sleep 5
done

ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
say ""
say "✔ Servidor de embeddings no ar."
say ""
say "  No Concilium, em Configurações (ou no /setup), escolha \"Seu servidor\" e use:"
say "    Endereço: http://${ip:-IP-DESTA-MAQUINA}:$PORT"
say "    Chave:    $key"
say ""
say "  A porta $PORT está aberta para a rede: feche-a no firewall para todos menos o servidor do Concilium"
say "  (ou use Tailscale/VPN). A chave protege as chamadas, mas não deixe a porta solta na internet."
say ""
say "  Logs: docker logs -f $NAME"
