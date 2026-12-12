import pytest
from pydantic import ValidationError

from mcp_rag_api.config import EMBEDDING_DIM, Settings, check_config, get_settings


def test_embedding_dim_positiva():
    assert EMBEDDING_DIM > 0


def test_defaults_sao_validos():
    s = Settings()
    assert s.chunk_overlap_words < s.chunk_words
    assert 0.0 <= s.duplicate_threshold <= 1.0
    assert 0.0 <= s.memory_duplicate_threshold <= 1.0
    assert s.kb_log_level == "INFO"
    assert s.dash_session_ttl_hours == 168


@pytest.mark.parametrize("overlap", [450, 500])
def test_overlap_maior_ou_igual_ao_chunk_rejeitado(overlap):
    with pytest.raises(ValidationError):
        Settings(chunk_words=450, chunk_overlap_words=overlap)


@pytest.mark.parametrize("campo", ["duplicate_threshold", "memory_duplicate_threshold"])
@pytest.mark.parametrize("valor", [-0.1, 1.01])
def test_threshold_fora_de_0_a_1_rejeitado(campo, valor):
    with pytest.raises(ValidationError):
        Settings(**{campo: valor})


@pytest.mark.parametrize("valor", [0, -1])
def test_ttl_de_sessao_deve_ser_positivo(valor):
    with pytest.raises(ValidationError):
        Settings(dash_session_ttl_hours=valor)


@pytest.fixture
def settings_env(monkeypatch):
    """Troca o settings lendo variáveis de ambiente, limpando o lru_cache ao final."""
    get_settings.cache_clear()
    try:
        yield monkeypatch
    finally:
        get_settings.cache_clear()


def test_check_config_sobe_sem_chave_do_provider_e_avisa(monkeypatch, settings_env):
    # plan-web-43: sem a chave o servidor sobe (o admin escolhe o provedor pela tela) e o boot avisa
    monkeypatch.setenv("EMBEDDING_PROVIDER", "voyage")
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    warnings = check_config()
    assert any("Embeddings não configurados" in w and "VOYAGE_API_KEY" in w for w in warnings)


def test_check_config_ok_sem_chave_quando_provider_fake(monkeypatch, settings_env):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    warnings = check_config()
    assert not any("Embeddings não configurados" in w for w in warnings)


def test_check_config_avisa_public_url_padrao_e_auth_desligada(monkeypatch, settings_env):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    monkeypatch.setenv("KB_AUTH_DISABLED", "true")
    monkeypatch.setenv("KB_BIND_HOST", "127.0.0.1")  # auth desligada só sobe em loopback (plan-server-11)
    warnings = check_config()
    assert any("PUBLIC_URL" in w for w in warnings)
    assert any("KB_AUTH_DISABLED" in w for w in warnings)


def test_default_database_url_has_no_credentials():
    assert Settings.model_fields["database_url"].default == "postgresql://localhost:5432/kb"


@pytest.mark.parametrize("public_url", ["https://kb.exemplo.com", "http://10.0.0.5:8000"])
def test_check_config_refuses_auth_disabled_with_public_url(monkeypatch, settings_env, public_url):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    monkeypatch.setenv("KB_AUTH_DISABLED", "true")
    monkeypatch.setenv("KB_BIND_HOST", "127.0.0.1")  # auth desligada só sobe em loopback (plan-server-11)
    monkeypatch.setenv("PUBLIC_URL", public_url)
    with pytest.raises(RuntimeError, match="KB_AUTH_DISABLED"):
        check_config()


@pytest.mark.parametrize("public_url", ["http://localhost:8000", "http://127.0.0.1:9000"])
def test_check_config_allows_auth_disabled_locally(monkeypatch, settings_env, public_url):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    monkeypatch.setenv("KB_AUTH_DISABLED", "true")
    monkeypatch.setenv("KB_BIND_HOST", "127.0.0.1")  # auth desligada só sobe em loopback (plan-server-11)
    monkeypatch.setenv("PUBLIC_URL", public_url)
    assert any("KB_AUTH_DISABLED" in w for w in check_config())


def test_check_config_warns_example_db_password_in_production(monkeypatch, settings_env):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    monkeypatch.setenv("PUBLIC_URL", "https://kb.exemplo.com")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:password@db-postgres:5432/kb")
    assert any("senha de exemplo" in w for w in check_config())
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:Xk9-forte-e-unica@db-postgres:5432/kb")
    get_settings.cache_clear()
    assert not any("senha de exemplo" in w for w in check_config())
