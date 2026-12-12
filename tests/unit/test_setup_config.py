"""Instalação fácil (plan-web-43): valores salvos pela tela sobre o .env, segredos gerados no
CONCILIUM_DATA_DIR e servidor de pé sem provedor de embeddings."""

import stat

import pytest

from mcp_rag_api import config
from mcp_rag_api.config import embeddings_issue, get_settings, overrides, set_overrides
from mcp_rag_api.core.embeddings import EmbeddingsNotConfigured, build_provider, get_embedder


@pytest.fixture
def clean(monkeypatch):
    for var in ("EMBEDDING_PROVIDER", "VOYAGE_API_KEY", "HF_API_KEY", "OPENAI_API_KEY", "EMBEDDING_MODEL"):
        monkeypatch.delenv(var, raising=False)
    for var in ("CONCILIUM_DATA_DIR", "INTEGRATIONS_ENCRYPTION_KEY", "DASH_TOTP_ENCRYPTION_KEY"):
        monkeypatch.delenv(var, raising=False)
    set_overrides({})
    get_embedder.cache_clear()
    yield monkeypatch
    set_overrides({})
    get_embedder.cache_clear()


def test_sem_chave_os_embeddings_ficam_pendentes(clean):
    clean.setenv("EMBEDDING_PROVIDER", "huggingface")
    assert embeddings_issue() == "EMBEDDING_PROVIDER=huggingface sem HF_API_KEY"
    with pytest.raises(EmbeddingsNotConfigured, match="Configurações"):
        get_embedder()


def test_provedor_sem_chave_ou_com_chave_esta_configurado(clean):
    clean.setenv("EMBEDDING_PROVIDER", "fake")
    assert embeddings_issue() is None
    clean.setenv("EMBEDDING_PROVIDER", "voyage")
    clean.setenv("VOYAGE_API_KEY", "vk-test")
    get_settings.cache_clear()
    assert embeddings_issue() is None


def test_valor_salvo_pela_tela_vale_sobre_o_env(clean):
    clean.setenv("EMBEDDING_PROVIDER", "voyage")
    clean.setenv("EMBEDDING_MODEL", "voyage-3.5")
    get_settings.cache_clear()
    set_overrides({"embedding_provider": "huggingface", "hf_api_key": "hf-test", "embedding_model": ""})
    s = get_settings()
    assert (s.embedding_provider, s.hf_api_key, s.embedding_model) == ("huggingface", "hf-test", "")
    assert overrides()["embedding_provider"] == "huggingface"
    set_overrides({})
    assert get_settings().embedding_provider == "voyage"


def test_so_campos_editaveis_entram_pela_tela(clean):
    with pytest.raises(ValueError, match="não editável"):
        set_overrides({"database_url": "postgresql://outro"})


def test_build_provider_nao_troca_o_embedder_em_uso(clean):
    clean.setenv("EMBEDDING_PROVIDER", "fake")
    in_use = get_embedder()
    other = build_provider(get_settings().model_copy(update={"embedding_provider": "fake"}))
    assert other is not in_use and get_embedder() is in_use


def test_data_dir_gera_as_chaves_de_cifra_uma_vez(clean, tmp_path):
    clean.setenv("CONCILIUM_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    first = get_settings()
    assert len(first.integrations_encryption_key) >= 32
    assert len(first.dash_totp_encryption_key) >= 32
    assert first.integrations_encryption_key != first.dash_totp_encryption_key
    for name in config.GENERATED_SECRETS.values():
        mode = (tmp_path / "data" / name).stat().st_mode
        assert stat.S_IMODE(mode) == 0o600
    get_settings.cache_clear()
    again = get_settings()
    # o próximo boot lê o mesmo arquivo: credenciais e 2FA continuam legíveis
    assert again.integrations_encryption_key == first.integrations_encryption_key
    assert again.dash_totp_encryption_key == first.dash_totp_encryption_key
    get_settings.cache_clear()


def test_chave_do_env_nao_e_trocada_pela_gerada(clean, tmp_path):
    clean.setenv("CONCILIUM_DATA_DIR", str(tmp_path))
    clean.setenv("DASH_TOTP_ENCRYPTION_KEY", "x" * 40)
    get_settings.cache_clear()
    s = get_settings()
    assert s.dash_totp_encryption_key == "x" * 40
    assert not (tmp_path / "totp.key").exists()
    assert (tmp_path / "integrations.key").exists()
    get_settings.cache_clear()


def test_sem_data_dir_nada_e_gerado(clean):
    get_settings.cache_clear()
    s = get_settings()
    assert s.integrations_encryption_key == "" and s.dash_totp_encryption_key == ""


# ---------------------------------------------------------------- servidor próprio (tei)


def test_tei_sem_endereco_fica_pendente_e_com_endereco_nao_exige_chave(clean):
    clean.delenv("EMBEDDING_API_URL", raising=False)
    clean.setenv("EMBEDDING_PROVIDER", "tei")
    get_settings.cache_clear()
    assert embeddings_issue() == "EMBEDDING_PROVIDER=tei sem EMBEDDING_API_URL"
    set_overrides({"embedding_api_url": "http://embeddings"})
    assert embeddings_issue() is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://embeddings", "http://embeddings/embed"),
        ("http://embeddings/", "http://embeddings/embed"),
        ("https://tei.ex.com/embed", "https://tei.ex.com/embed"),
        ("http://10.0.0.5:8080", "http://10.0.0.5:8080/embed"),
    ],
)
def test_tei_aceita_o_endereco_do_servidor_ou_a_rota(url, expected):
    from mcp_rag_api.core.embeddings import tei_embed_url

    assert tei_embed_url(url) == expected


async def test_tei_manda_a_chave_so_quando_ha_chave():
    import httpx

    from mcp_rag_api.core.embeddings import TEIProvider

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[[0.1] * 1024])

    for key in ("", "tei-secret"):
        provider = TEIProvider("http://embeddings", key, transport=httpx.MockTransport(handler))
        vectors = await provider.embed(["oi"], "query")
        assert len(vectors) == 1 and len(vectors[0]) == 1024
        await provider.aclose()
    assert str(seen[0].url) == "http://embeddings/embed"
    assert "authorization" not in seen[0].headers
    assert seen[1].headers["authorization"] == "Bearer tei-secret"


def test_mesmo_modelo_aberto_em_outro_provedor_nao_pede_reindexacao(clean):
    from mcp_rag_api.core.app_settings import vector_space

    base = get_settings()
    hf = base.model_copy(update={"embedding_provider": "huggingface", "embedding_model": ""})
    tei = base.model_copy(update={"embedding_provider": "tei", "embedding_model": "BAAI/bge-m3"})
    voyage = base.model_copy(update={"embedding_provider": "voyage", "embedding_model": ""})
    assert vector_space(hf) == vector_space(tei)
    assert vector_space(hf) != vector_space(voyage)


@pytest.mark.parametrize("url", ["", "embeddings", "ftp://x", "http://user:pw@host"])
def test_tei_recusa_endereco_invalido(clean, url):
    from mcp_rag_api.core.app_settings import candidate
    from mcp_rag_api.security import KBError

    with pytest.raises(KBError):
        candidate("tei", None, "", url)
