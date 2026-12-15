"""Escopos efetivos ao agir como agente = agente ∩ conexão, com os implicados (plan-web-44)."""

import pytest

from mcp_rag_api.security import VALID_SCOPES, expand_scopes


@pytest.mark.parametrize(
    ("agent", "connection", "effective"),
    [
        ({"read", "write", "agents:manage"}, {"read", "write"}, {"read", "write"}),
        ({"admin"}, {"read", "write", "agents:manage"}, {"read", "write", "agents:manage"}),
        ({"read"}, {"read", "write", "agents:manage"}, {"read"}),
        ({"write"}, {"read"}, {"read"}),  # write implica read
        ({"agents:manage"}, {"read", "write"}, {"read"}),  # agents:manage implica read
        ({"admin"}, {"admin"}, VALID_SCOPES),
    ],
)
def test_intersection(agent, connection, effective):
    assert expand_scopes(agent) & expand_scopes(connection) == effective
