"""GitHub e GitLab nos quadros: avisos assinados atualizam o cartão da branch."""

import hashlib
import hmac
import json
from urllib.parse import urlencode

import httpx
import pytest

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import boards, dash_auth, documents, git_events, integrations
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN

COLLECTION = "git-eventos"
REPO = "acme/site"
COLUMNS = ["A fazer", "Fazendo", "Revisão", "Feito"]


@pytest.fixture
async def board(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    await documents.create_collection(ADMIN, COLLECTION)
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute("DELETE FROM boards WHERE name = 'Git'")
    yield await boards.create_board(ADMIN, COLLECTION, "Git", columns=COLUMNS)
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute("DELETE FROM boards WHERE name = 'Git'")


async def _card(board, branch="feat/login", repo: str | None = "site", title="Fazer login") -> str:
    card = await boards.create_card(ADMIN, board["id"], title)
    await boards.update_card(ADMIN, card["id"], branch=branch, repo=repo)
    return card["id"]


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"X-Requested-With": "fetch"}
    )


async def _github(secret: str, event: str, data: dict, *, form: bool = False) -> httpx.Response:
    data = {"repository": {"full_name": REPO, "default_branch": "main"}} | data
    body = (urlencode({"payload": json.dumps(data)}) if form else json.dumps(data)).encode()
    headers = {
        "x-github-event": event,
        "x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
        "content-type": "application/x-www-form-urlencoded" if form else "application/json",
    }
    async with _client() as c:
        return await c.post("/integrations/github/webhook", content=body, headers=headers)


async def _gitlab(secret: str, data: dict) -> httpx.Response:
    data = {"project": {"path_with_namespace": REPO, "default_branch": "main", "web_url": "https://gl.test/a"}} | data
    async with _client() as c:
        return await c.post("/integrations/gitlab/webhook", json=data, headers={"x-gitlab-token": secret})


def _pr(action: str, head_repo: str = REPO, **extra) -> dict:
    pr = {
        "number": 7,
        "title": "Login novo",
        "body": "",
        "html_url": "https://github.com/acme/site/pull/7",
        "draft": False,
        "merged": False,
        "head": {"ref": "feat/login", "repo": {"full_name": head_repo}},
    }
    return {"action": action, "pull_request": pr | extra}


def _run(name: str, conclusion: str | None, run_id: int, sha: str = "a" * 40, attempt: int = 1) -> dict:
    run = {
        "name": name,
        "event": "push",
        "id": run_id,
        "run_attempt": attempt,
        "head_branch": "feat/login",
        "head_sha": sha,
        "head_repository": {"full_name": REPO},
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "html_url": f"https://github.com/acme/site/actions/runs/{run_id}",
    }
    return {"workflow_run": run}


async def _notes(card_id: str, kind: str) -> list[str]:
    rows = await db.pool().fetch(
        "SELECT note FROM board_events WHERE card_id = $1 AND kind = $2 ORDER BY id",
        documents.parse_uuid(card_id),
        kind,
    )
    return [r["note"] for r in rows]


async def test_rejects_wrong_secret_and_disconnected(board):
    assert (await _github("x", "ping", {})).status_code == 404
    out = await git_events.connect(ADMIN, "github")
    assert (await _github("errado", "ping", {})).status_code == 401
    assert (await _github(out["secret"], "ping", {})).status_code == 200
    gl = await git_events.connect(ADMIN, "gitlab")
    assert (await _gitlab("", {})).status_code == 401
    assert (await _gitlab(gl["secret"], {})).status_code == 200
    # o segredo novo derruba o antigo, e a lista de repositórios continua
    again = await git_events.connect(ADMIN, "github")
    assert (await _github(out["secret"], "ping", {})).status_code == 401
    assert list(again["account"]["repos"]) == [REPO]
    listed = json.dumps(await integrations.list_integrations(ADMIN), default=str)
    assert again["secret"] not in listed and "credentials" not in listed
    await integrations.disconnect(ADMIN, again["id"])
    assert (await _github(again["secret"], "ping", {})).status_code == 404


async def test_body_limit_and_garbage(board):
    out = await git_events.connect(ADMIN, "gitlab")
    async with _client() as c:
        h = {"x-gitlab-token": out["secret"]}
        assert (
            await c.post("/integrations/gitlab/webhook", content=b"x" * (5 << 20) + b"x", headers=h)
        ).status_code == 413
        assert (await c.post("/integrations/gitlab/webhook", content=b"nao-json", headers=h)).status_code == 400
        assert (await c.post("/integrations/gitlab/webhook", content=b"[1]", headers=h)).status_code == 400


async def test_push_logs_commits_once(board):
    card = await _card(board)
    other = await _card(board, branch=None, repo=None, title="Outro")
    s = (await git_events.connect(ADMIN, "github"))["secret"]
    commits = [
        {"id": "1234567890ab", "message": "Cria a tela\n\ndetalhe longo", "author": {"name": "Ana"}},
        {"id": "abcdef012345", "message": f"Ajusta o texto (cartão {other[:8]})", "author": {"name": "Bia"}},
    ]
    push = {"ref": "refs/heads/feat/login", "commits": commits}
    assert (await _github(s, "push", push, form=True)).json() == {"event": "push", "cards": 2}
    await _github(s, "push", push)  # reenvio
    await _github(s, "push", push | {"ref": "refs/heads/main"})  # os mesmos commits chegam na main
    notes = await _notes(card, "log.commit")
    assert notes[0] == "12345678 Cria a tela (Ana)" and len(notes) == 2
    assert len(await _notes(other, "log.commit")) == 1


async def test_pr_fills_card_without_moving_by_default(board):
    card = await _card(board, repo=None)
    s = (await git_events.connect(ADMIN, "github"))["secret"]
    await _github(s, "pull_request", _pr("opened"))
    got = await boards.get_card(ADMIN, card)
    assert (got["mr_url"], got["repo"], got["column"]) == ("https://github.com/acme/site/pull/7", REPO, "A fazer")
    await _github(s, "pull_request", _pr("closed", merged=True))
    assert (await boards.get_card(ADMIN, card))["column"] == "A fazer"
    assert await _notes(card, "log.mr") == ["PR #7 aberta: Login novo", "PR #7 mergeada: Login novo"]


async def test_pr_moves_when_enabled(board):
    card = await _card(board)
    out = await git_events.connect(ADMIN, "github", review=True, done=True)
    s = out["secret"]
    await _github(s, "pull_request", _pr("opened", draft=True))
    assert (await boards.get_card(ADMIN, card))["column"] == "A fazer"
    await _github(s, "pull_request", _pr("ready_for_review"))
    got = await boards.get_card(ADMIN, card)
    assert got["column"] == "Revisão" and not got.get("worked_by")  # o GitHub avisou, não fez o trabalho
    await _github(s, "pull_request", _pr("closed"))  # fechada sem merge: fica onde está
    assert (await boards.get_card(ADMIN, card))["column"] == "Revisão"
    for _ in range(2):
        await _github(s, "pull_request", _pr("closed", merged=True))
    assert (await boards.get_card(ADMIN, card))["column"] == "Feito"
    assert await _notes(card, "card.finish") == ["PR #7 mergeada: Login novo"]
    assert "PR #7 mergeada: Login novo" not in await _notes(card, "log.mr")


async def test_pr_that_only_mentions_the_card_does_not_finish_it(board):
    card = await _card(board)
    s = (await git_events.connect(ADMIN, "github", done=True))["secret"]
    await _github(s, "pull_request", _pr("opened"))
    other = _pr("closed", merged=True, html_url="https://github.com/acme/site/pull/9", body=f"Prepara o {card}")
    other["pull_request"]["head"]["ref"] = "chore/base"
    assert (await _github(s, "pull_request", other)).json()["cards"] == 1
    got = await boards.get_card(ADMIN, card)
    assert (got["column"], got["mr_url"]) == ("A fazer", "https://github.com/acme/site/pull/7")


async def test_fork_and_other_repo_are_ignored(board):
    card = await _card(board)
    await _card(board, branch="feat/x", repo="outro/projeto", title="Outro repositório")
    s = (await git_events.connect(ADMIN, "github", review=True, done=True))["secret"]
    assert (await _github(s, "pull_request", _pr("opened", head_repo="estranho/site", body=card))).json()["cards"] == 0
    assert (await _github(s, "push", {"ref": "refs/heads/feat/x", "commits": [{"id": "9" * 40}]})).json()["cards"] == 0
    gl = (await git_events.connect(ADMIN, "gitlab", done=True))["secret"]
    mr = {"action": "merge", "source_branch": "feat/login", "source_project_id": 2, "target_project_id": 1}
    assert (await _gitlab(gl, {"object_kind": "merge_request", "object_attributes": mr})).json()["cards"] == 0
    assert (await boards.get_card(ADMIN, card))["mr_url"] is None


async def test_ambiguous_branch_without_repo_is_skipped(board):
    for title in ("Um", "Dois"):
        await _card(board, repo=None, title=title)
    s = (await git_events.connect(ADMIN, "github"))["secret"]
    assert (await _github(s, "pull_request", _pr("opened"))).json()["cards"] == 0


async def test_ci_summarizes_workflows_of_newest_commit(board):
    card = await _card(board)
    s = (await git_events.connect(ADMIN, "github"))["secret"]

    async def ci(*args, **kw) -> str | None:
        await _github(s, "workflow_run", _run(*args, **kw))
        return (await boards.get_card(ADMIN, card))["ci"]

    assert await ci("testes", None, 10) == "rodando"
    assert await ci("lint", "failure", 11) == "vermelho"
    assert await ci("testes", "success", 10) == "vermelho"  # o lint segue quebrado
    assert await ci("testes", None, 10) == "vermelho"  # fora de ordem
    assert await ci("lint", None, 11, attempt=2) == "rodando"  # rodou de novo
    assert await ci("lint", "success", 11, attempt=2) == "verde"
    assert await ci("testes", None, 20, sha="b" * 40) == "rodando"
    assert await ci("lint", "failure", 11, sha="a" * 40, attempt=3) == "rodando"  # commit velho
    assert await ci("testes", "skipped", 20, sha="b" * 40) is None  # só pulados: nem preso em rodando, nem verde
    assert len(await _notes(card, "log.ci")) == 1


async def test_gitlab_mr_and_pipeline(board):
    card = await _card(board, repo="https://gitlab.com/acme/site.git")
    s = (await git_events.connect(ADMIN, "gitlab", review=True, done=True))["secret"]
    mr = {
        "iid": 3,
        "title": "Login",
        "action": "open",
        "url": "https://gitlab.com/acme/site/-/merge_requests/3",
        "source_branch": "feat/login",
        "source_project_id": 1,
        "target_project_id": 1,
        "draft": True,
    }

    async def send(**kw) -> dict:
        changes = kw.pop("changes", {})
        await _gitlab(s, {"object_kind": "merge_request", "object_attributes": mr | kw, "changes": changes})
        return await boards.get_card(ADMIN, card)

    assert (await send())["column"] == "A fazer"
    draft = {"draft": {"previous": True, "current": False}}
    got = await send(action="update", draft=False, changes=draft)
    assert (got["column"], got["mr_url"]) == ("Revisão", mr["url"])
    pipe = {"id": 5, "ref": "feat/login", "sha": "c" * 40, "source": "push", "status": "failed"}
    await _gitlab(s, {"object_kind": "pipeline", "object_attributes": pipe})
    assert (await boards.get_card(ADMIN, card))["ci"] == "vermelho"
    assert "https://gl.test/a/-/pipelines/5" in (await _notes(card, "log.ci"))[0]
    await _gitlab(s, {"object_kind": "pipeline", "object_attributes": pipe | {"status": "success"}})
    assert (await boards.get_card(ADMIN, card))["ci"] == "verde"
    assert (await send(action="merge"))["column"] == "Feito"


async def test_move_reaches_mirrored_board(board):
    """Quadro espelhado no Trello: a mudança vinda do GitHub segue para lá."""
    card = await _card(board)
    iid = await db.pool().fetchval(
        "INSERT INTO integrations (provider, label, credentials) VALUES ('trello', 't', 'x') RETURNING id"
    )
    await db.pool().execute(
        "INSERT INTO board_links (board_id, integration_id, external_id, mode) VALUES ($1, $2, 'ext', 'mirror')",
        documents.parse_uuid(board["id"]),
        iid,
    )
    s = (await git_events.connect(ADMIN, "github", done=True))["secret"]
    await _github(s, "pull_request", _pr("closed", merged=True))
    assert await db.pool().fetchval("SELECT count(*) FROM sync_queue WHERE local_id = $1 AND target = 'card'", card)


async def test_dash_api_is_admin_only(board):
    await db.pool().execute("DELETE FROM dash_users WHERE username IN ('git-admin', 'git-editor')")
    await dash_auth.create_user("git-admin", "senha-forte-123", role="admin")
    await dash_auth.create_user("git-editor", "senha-forte-123", role="editor")
    async with _client() as c:
        await c.post("/dash/api/auth/login", json={"username": "git-editor", "password": "senha-forte-123"})
        assert (await c.post("/dash/api/integrations/git/github", json={})).status_code == 403
    async with _client() as c:
        await c.post("/dash/api/auth/login", json={"username": "git-admin", "password": "senha-forte-123"})
        out = (await c.post("/dash/api/integrations/git/github", json={"done": True})).json()
        assert out["secret"] and out["webhook_url"].endswith("/integrations/github/webhook")
        r = await c.put(f"/dash/api/integrations/{out['id']}/git", json={"review": True})
        assert r.json()["settings"] == {"review": True, "done": False}
        assert (await c.post("/dash/api/integrations/git/trello", json={})).status_code == 400
