import os
import secrets
import shutil
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .auth_guard import check_bind_host

# Dimensão fixa do vetor no schema (migrations/001_init.sql, embutida no pacote). Todos os
# provedores são configurados para ela.
EMBEDDING_DIM = 1024
if EMBEDDING_DIM <= 0:
    raise ValueError("EMBEDDING_DIM deve ser positiva")


def default_migrations_dir() -> Path:
    """Diretório das migrações embutido no pacote (o wheel inclui src/mcp_rag_api/migrations)."""
    return Path(str(files("mcp_rag_api").joinpath("migrations")))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # sem usuário/senha no default: a credencial vem sempre do .env (DATABASE_URL)
    database_url: str = "postgresql://localhost:5432/kb"
    public_url: str = "http://localhost:8000"
    # None = usar as migrações embutidas no pacote; MIGRATIONS_DIR sobrescreve (deploys antigos).
    migrations_dir: Path | None = None

    embedding_provider: Literal["voyage", "openai", "huggingface", "tei", "local", "fake"] = "voyage"
    embedding_model: str = ""
    voyage_api_key: str = ""
    openai_api_key: str = ""
    hf_api_key: str = ""
    # huggingface: URL do endpoint feature-extraction (vazio = derivada do EMBEDDING_MODEL)
    # tei: endereço do servidor próprio (text-embeddings-inference), ex.: http://embeddings
    embedding_api_url: str = ""
    # tei: chave do servidor próprio (o API_KEY dele); vazia = servidor sem chave (rede interna)
    embedding_api_key: str = ""
    # huggingface: reserva usada quando EMBEDDING_API_URL (um servidor próprio) falha; exige a chave dela
    embedding_fallback_url: str = ""
    embedding_fallback_key: str = ""
    # textos por requisição ao provedor (0 = padrão de cada provedor)
    embedding_batch_size: int = 0

    # OCR das páginas de PDF sem texto (plan-web-29): tesseract (local, padrão), openai (API de
    # visão compatível com OpenAI) ou none. OCR_LANGUAGES usa os códigos do tesseract (por+eng).
    ocr_provider: Literal["tesseract", "openai", "none"] = "tesseract"
    ocr_languages: str = "por+eng"
    ocr_max_pages: int = Field(default=200, ge=0)
    # openai: chave própria ou, vazia, a OPENAI_API_KEY; a URL aceita qualquer API compatível
    ocr_api_key: str = ""
    ocr_api_url: str = "https://api.openai.com/v1"
    ocr_model: str = "gpt-4o-mini"

    chunk_words: int = 450
    chunk_overlap_words: int = 60

    # Respostas enxutas para agentes (plan-web-33). snippet: um resultado por documento com trecho
    # curto; full: os trechos inteiros (formato antigo — rollback sem deploy de código).
    search_default_detail: Literal["snippet", "full"] = "snippet"
    search_snippet_words: int = Field(default=120, ge=20, le=1000)
    # get_document no MCP: acima disso (tokens estimados) e sem section/max_tokens, devolve o
    # outline e a dica em vez do texto inteiro. 0 desliga.
    doc_full_max_tokens: int = Field(default=6000, ge=0)
    # Medidor de economia de tokens no Painel (plan-web-35): só contadores diários, sem conteúdo.
    token_meter_enabled: bool = True
    # Resumo do projeto no início da sessão (plan-web-34): teto do texto da nota de resumo.
    brief_max_tokens: int = Field(default=800, ge=50)
    # Quadros (plan-web-37a): posse de um cartão por uma sessão, renovada a cada atualização dela.
    card_lease_minutes: int = Field(default=120, ge=5, le=24 * 60)
    # Integrações dos quadros (plan-web-37d): chave para cifrar as credenciais (Trello, Notion) no banco.
    # Sem ela, conectar uma integração é recusado (credencial nunca fica em texto puro).
    integrations_encryption_key: str = ""
    # Intervalo do worker que envia a fila de espelho (segundos).
    sync_interval_seconds: int = Field(default=5, ge=1, le=300)
    # Avisos de saída (webhook, n8n…): aceita destino em rede interna e http. Ligue só se o destino roda
    # na sua rede: o servidor passa a fazer POST em endereços internos escolhidos por um admin.
    outgoing_allow_private: bool = False
    # Base da API do Trello (troca só em teste local, apontando para um Trello falso).
    trello_api_url: str = "https://api.trello.com/1"

    duplicate_threshold: float = 0.92
    memory_duplicate_threshold: float = 0.90
    load_agent_memory_limit: int = 15

    kb_api_key: str = ""
    kb_auth_disabled: bool = False

    # Dashboard: falhas de login permitidas por (usuário, IP) antes do backoff exponencial.
    # 0 desliga o rate limit (só para dev/testes controlados).
    dash_login_rate_limit: int = 5
    # IP do cliente no rate limit vem do CF-Connecting-IP. Só é confiável se a origem recebe tráfego
    # apenas do Cloudflare; sem Cloudflare na frente, desligue (qualquer um forjaria o cabeçalho).
    trust_cf_connecting_ip: bool = True
    # Cifra os segredos do 2FA (TOTP) no banco com AES-256-GCM. Opcional: vazio = texto puro.
    # Gere com `openssl rand -base64 32` e guarde fora do banco; perder a chave = resetar o 2FA de todos.
    dash_totp_encryption_key: str = ""

    # OAuth do MCP (plan-web-17): clientes como o Claude conectam pela tela "Autorizar", sem copiar chave.
    # O issuer é o PUBLIC_URL (https em produção; http só em localhost).
    oauth_enabled: bool = True
    oauth_access_ttl_minutes: int = Field(default=60, gt=0)
    oauth_refresh_ttl_days: int = Field(default=30, gt=0)
    # redirect_uri https aceitos no registro dinâmico (plan-web-32): endereço exato, ou caminho fixo
    # terminado em "*" quando o cliente põe um código no fim (ChatGPT: um por conector). Sem subdomínios.
    # Loopback http (Claude Code, Inspector) segue sempre aceito.
    oauth_redirect_uris: str = ",".join(
        [
            "https://claude.ai/api/mcp/auth_callback",
            "https://claude.com/api/mcp/auth_callback",
            "https://chatgpt.com/connector/oauth/*",
            "https://chatgpt.com/connector_platform_oauth_redirect",
            "https://platform.openai.com/oauth/callback",
            "https://vscode.dev/redirect",
            "https://chat.mistral.ai/mcp/callback",
        ]
    )
    # obsoleto (até o plan-web-31): lista de hosts com qualquer subdomínio/caminho. Ignorado; só gera aviso.
    oauth_redirect_allowlist: str = ""
    # esquemas de app nativo aceitos como redirect_uri (ex.: cursor://anysphere.cursor-mcp/oauth/callback)
    oauth_redirect_schemes: str = "cursor,vscode,vscode-insiders"

    # Diretório gravável e persistente (volume) do servidor (plan-web-43). Com ele, as chaves de cifra
    # vazias (INTEGRATIONS_ENCRYPTION_KEY, DASH_TOTP_ENCRYPTION_KEY) são geradas no primeiro start e
    # guardadas aqui. Sem ele, nada é gerado: chave do 2FA em disco efêmero trancaria todos no redeploy.
    concilium_data_dir: Path | None = None

    kb_log_level: str = "INFO"
    # tempo de vida das sessões da dashboard, em horas (padrão: 7 dias)
    dash_session_ttl_hours: int = Field(default=168, gt=0)

    @field_validator("duplicate_threshold", "memory_duplicate_threshold")
    @classmethod
    def _thresholds_entre_0_e_1(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("threshold de duplicata deve estar em [0, 1]")
        return v

    @model_validator(mode="after")
    def _chunk_sem_conflito(self) -> "Settings":
        # Sem isso, chunk_text explodiria com ValueError no meio de uma requisição (500).
        if self.chunk_overlap_words >= self.chunk_words:
            raise ValueError("CHUNK_OVERLAP_WORDS deve ser menor que CHUNK_WORDS")
        return self


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# senhas de exemplo que já apareceram nos docs/compose do projeto
WEAK_DB_PASSWORDS = {"password", "senha", "change-me", "kb"}


def _csv(value: str) -> set[str]:
    return {item.strip().lower() for item in value.split(",") if item.strip()}


def oauth_redirect_uris(s: Settings) -> list[str]:
    # o caminho diferencia maiúsculas: só tira espaços
    return [item.strip() for item in s.oauth_redirect_uris.split(",") if item.strip()]


def oauth_redirect_schemes(s: Settings) -> set[str]:
    # http/https nunca entram por aqui: seguem as regras de loopback e de host
    return _csv(s.oauth_redirect_schemes) - {"http", "https"}


def oauth_issue() -> str | None:
    """Motivo pelo qual o OAuth não pode subir (None = pode). O SDK exige issuer https,
    exceto em localhost/127.0.0.1."""
    s = get_settings()
    if not s.oauth_enabled:
        return "OAUTH_ENABLED=false"
    url = urlparse(s.public_url)
    if url.scheme == "https" or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")):
        return None
    return f"PUBLIC_URL={s.public_url} não é https: OAuth do MCP desligado"


# Valores salvos pela dashboard (tabela app_settings, plan-web-43): valem sobre o .env.
# core/app_settings.py carrega no boot e troca aqui ao salvar; o .env continua sendo o padrão.
OVERRIDABLE = (
    "embedding_provider",
    "embedding_model",
    "voyage_api_key",
    "openai_api_key",
    "hf_api_key",
    "embedding_api_url",
    "embedding_api_key",
)
_overrides: dict[str, str] = {}

# chaves de cifra que o servidor gera sozinho quando há CONCILIUM_DATA_DIR: campo → arquivo
GENERATED_SECRETS = {
    "integrations_encryption_key": "integrations.key",
    "dash_totp_encryption_key": "totp.key",
}


def set_overrides(values: dict[str, str]) -> None:
    """Troca os valores vindos do banco e invalida o cache das configurações."""
    unknown = set(values) - set(OVERRIDABLE)
    if unknown:
        raise ValueError(f"configuração não editável pela tela: {sorted(unknown)}")
    _overrides.clear()
    _overrides.update(values)
    get_settings.cache_clear()


def overrides() -> dict[str, str]:
    return dict(_overrides)


def env_settings() -> Settings:
    """Configuração só do ambiente/.env, sem o que foi salvo pela tela."""
    return Settings()


def _read_or_create_secret(path: Path) -> str:
    """Lê a chave do arquivo ou cria uma nova (0600). O_EXCL: dois processos subindo juntos ficam com a mesma."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value + "\n")
    return value


def _generated_secrets(s: Settings) -> dict[str, str]:
    if s.concilium_data_dir is None:
        return {}
    s.concilium_data_dir.mkdir(parents=True, exist_ok=True)
    return {
        field: _read_or_create_secret(s.concilium_data_dir / name)
        for field, name in GENERATED_SECRETS.items()
        if not getattr(s, field)
    }


@lru_cache
def get_settings() -> Settings:
    base = Settings()
    update: dict[str, str] = {**_generated_secrets(base), **_overrides}
    return base.model_copy(update=update) if update else base


# provedor → (variável do .env, campo com a chave)
PROVIDER_KEYS = {
    "voyage": ("VOYAGE_API_KEY", "voyage_api_key"),
    "openai": ("OPENAI_API_KEY", "openai_api_key"),
    "huggingface": ("HF_API_KEY", "hf_api_key"),
}


def embeddings_issue(s: Settings | None = None) -> str | None:
    """Por que os embeddings não funcionam (None = configurados). Sem eles o servidor sobe, mas gravar
    e buscar respondem 503 até um admin escolher o provedor (assistente /setup ou Configurações)."""
    s = s or get_settings()
    if s.embedding_provider == "tei" and not s.embedding_api_url:
        return "EMBEDDING_PROVIDER=tei sem EMBEDDING_API_URL"
    env_name, field = PROVIDER_KEYS.get(s.embedding_provider, ("", ""))
    if field and not getattr(s, field):
        return f"EMBEDDING_PROVIDER={s.embedding_provider} sem {env_name}"
    return None


def check_config() -> list[str]:
    """Validações de boot: falha rápido com configuração inválida e devolve os avisos (PUBLIC_URL
    padrão, auth desligada, embeddings sem chave) para o lifespan logar.

    A falta da chave do provedor de embeddings não derruba mais o boot (plan-web-43): o servidor
    sobe para o admin configurar pela tela, e o que precisa de vetor responde 503 até lá.
    """
    s = get_settings()
    if s.embedding_fallback_url and not s.embedding_fallback_key:
        raise RuntimeError("EMBEDDING_FALLBACK_URL exige EMBEDDING_FALLBACK_KEY: defina a variável no .env")
    if s.ocr_provider == "openai" and not (s.ocr_api_key or s.openai_api_key):
        raise RuntimeError("OCR_PROVIDER=openai exige OCR_API_KEY ou OPENAI_API_KEY: defina a variável no .env")
    public = urlparse(s.public_url).hostname not in LOCAL_HOSTS
    # KB_BIND_HOST é gravado pelo `serve` e pelo CMD do Dockerfile: PUBLIC_URL local não garante
    # que o processo só escute em loopback (o padrão é 0.0.0.0, ou seja, a rede inteira)
    # vazio também recusa (uvicorn direto, sem declarar o host); o AuthDisabledGuard confere o socket
    check_bind_host(s.kb_auth_disabled)
    if s.kb_auth_disabled and public:
        # auth desligada com URL pública = API e MCP abertos como admin para a internet
        raise RuntimeError(
            f"KB_AUTH_DISABLED=true só é aceito com PUBLIC_URL local; PUBLIC_URL={s.public_url}. "
            "Desligue KB_AUTH_DISABLED em produção."
        )
    if s.dash_totp_encryption_key and len(s.dash_totp_encryption_key) < 32:
        raise RuntimeError(
            "DASH_TOTP_ENCRYPTION_KEY curta demais: use ao menos 32 caracteres (openssl rand -base64 32)"
        )
    warnings: list[str] = []
    if issue := embeddings_issue(s):
        # antes recusava subir; agora sobe e o admin escolhe o provedor pela tela (plan-web-43)
        warnings.append(
            f"Embeddings não configurados ({issue}): gravar e buscar respondem 503 até um admin "
            "escolher o provedor em /setup ou em Configurações"
        )
    if public and urlparse(s.database_url).password in WEAK_DB_PASSWORDS:
        warnings.append("DATABASE_URL usa uma senha de exemplo (ex.: 'password') — troque a senha do banco")
    if s.public_url == "http://localhost:8000":
        warnings.append("PUBLIC_URL é o padrão http://localhost:8000 — defina a URL pública em produção")
    if s.oauth_enabled and (issue := oauth_issue()):
        warnings.append(issue)
    if s.ocr_provider == "tesseract" and not shutil.which("tesseract"):
        warnings.append("OCR_PROVIDER=tesseract, mas o 'tesseract' não está instalado: PDF escaneado não será lido")
    if s.kb_auth_disabled:
        warnings.append("KB_AUTH_DISABLED=true: AUTENTICAÇÃO DESLIGADA — use apenas em desenvolvimento!")
    if s.oauth_redirect_allowlist.strip():
        warnings.append(
            "OAUTH_REDIRECT_ALLOWLIST não é mais usado (aceitava qualquer subdomínio): "
            "liste os endereços exatos em OAUTH_REDIRECT_URIS e apague a variável"
        )
    return warnings
