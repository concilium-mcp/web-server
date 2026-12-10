"""Importação de tarefas contra um Linear e um Jira falsos (httpx.MockTransport)."""

import asyncio
import json

import httpx
import pytest

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import boards, dash_auth, documents, integrations, outgoing, remote_api, task_import
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN
from mcp_rag_api.security import KBError

COLLECTION = "tarefas-importadas"
TEAM = "time-1"


def _issue(n: int, title: str, state: str, **extra) -> dict:
    return {
        "id": f"i{n}",
        "identifier": f"ENG-{n}",
        "title": title,
        "description": f"texto {n}",
        "url": f"https://linear.app/acme/issue/ENG-{n}",
        "dueDate": None,
        "priorityLabel": "No priority",
        "trashed": None,
        "sortOrder": n,
        "state": {"id": state, "type": state},
        "assignee": None,
        "parent": None,
        "labels": {"nodes": []},
    } | extra


class Linear:
    def __init__(self) -> None:
        kinds = [
            ("feito", "Done", "completed", 1),
            ("lancado", "Released", "completed", 2),
            ("backlog", "Backlog", "backlog", 0),
            ("todo", "Todo", "unstarted", 0),
            ("fazendo", "In Progress", "started", 1),
            ("revisao", "In Review", "started", 2),
            ("cancelada", "Canceled", "canceled", 0),
        ]
        self.states = [{"id": i, "name": n, "type": t, "position": p} for i, n, t, p in kinds]
        person = {"assignee": {"displayName": "Ana"}, "priorityLabel": "High", "parent": {"identifier": "ENG-9"}}
        self.issues = [
            _issue(1, "Login", "fazendo", dueDate="2026-12-20", labels={"nodes": [{"name": "web"}]}, **person),
            _issue(2, "Pagamento", "todo", description=None),
            _issue(3, "Deploy", "lancado"),
            _issue(4, "Descartada", "cancelada"),
        ]
        self.since: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.linear.app/graphql"
        if request.headers["authorization"] != "lin_certo":
            return httpx.Response(401, json={"errors": [{"message": "x"}]})
        body = json.loads(request.content)
        query, v = body["query"], body["variables"]
        if "viewer" in query:
            data = {"viewer": {"name": "Ana"}, "organization": {"id": "org", "name": "Acme"}}
        elif "teams(" in query:
            data = {"teams": {"nodes": [{"id": TEAM, "name": "Engenharia", "key": "ENG"}], "pageInfo": _page(None)}}
        elif "states(" in query:
            team = {"id": TEAM, "name": "Engenharia", "key": "ENG", "states": {"nodes": self.states}}
            data = {"organization": {"urlKey": "acme"}, "team": team}
        else:
            self.since.append(v["since"])
            start = int(v["after"] or 0)
            end = start + 3 if start + 3 < len(self.issues) else None
            data = {"issues": {"nodes": self.issues[start : start + 3], "pageInfo": _page(end)}}
        return httpx.Response(200, json={"data": data})


def _page(end: int | None) -> dict:
    return {"hasNextPage": end is not None, "endCursor": str(end) if end else None}


class Jira:
    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.url.host == "acme.atlassian.net"
        if path == "/rest/api/3/myself":
            return httpx.Response(200, json={"accountId": "1"})
        if path == "/rest/api/3/project/search":
            start = int(request.url.params["startAt"])
            rows = [{"id": "100", "key": "SITE", "name": "Site"}, {"id": "101", "key": "APP", "name": "App"}]
            return httpx.Response(200, json={"values": rows[start : start + 1], "isLast": start == 1})

        def status(sid: str, name: str, category: str) -> dict:
            return {"id": sid, "name": name, "statusCategory": {"key": category}}

        todo, doing = status("1", "A fazer", "new"), status("2", "Em curso", "indeterminate")
        done, wont = status("3", "Concluído", "done"), status("4", "Não será feito", "done")
        if path == "/rest/api/3/project/100/statuses":
            return httpx.Response(200, json=[{"statuses": [done, todo]}, {"statuses": [doing, todo, wont]}])
        body = json.loads(request.content)
        assert body["jql"].startswith('project = 100 AND (statusCategory != Done OR updated >= "20')
        adf = {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Ver", "marks": [{"type": "strong"}]}]}
            ],
        }
        first = {"summary": "Página inicial", "status": doing, "description": adf, "duedate": "2026-12-31"}
        first |= {"labels": ["seo"], "assignee": {"displayName": "Bia"}, "priority": {"name": "Medium"}}
        second = {"summary": "Rodapé", "status": wont, "description": None, "parent": {"key": "SITE-1"}}
        if not body.get("nextPageToken"):
            page = {"issues": [{"id": "900", "key": "SITE-1", "fields": first}], "nextPageToken": "p2"}
            return httpx.Response(200, json=page)
        return httpx.Response(200, json={"issues": [{"id": "901", "key": "SITE-2", "fields": second}], "isLast": True})


async def _clean() -> None:
    await db.pool().execute(
        "DELETE FROM boards WHERE collection_id = (SELECT id FROM collections WHERE name = $1)", COLLECTION
    )
    await db.pool().execute("DELETE FROM integrations")


@pytest.fixture
async def base(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    await documents.create_collection(ADMIN, COLLECTION)
    await _clean()
    yield lambda service: monkeypatch.setattr(remote_api, "_transport", httpx.MockTransport(service))
    await _clean()


async def _import(iid: str, *projects: str) -> dict[str, bool]:
    plan = await task_import.plan_import(ADMIN, iid, COLLECTION, list(projects))
    return {t.key: await task_import.import_task(ADMIN, plan, t) for t in plan.tasks}


async def _board(name: str) -> dict:
    return await boards.get_board(ADMIN, collection=COLLECTION, name=name, include_done=True)


def _cards(board: dict) -> dict[str, list[str]]:
    return {c["name"]: [k["title"] for k in c["cards"]] for c in board["columns"]}


async def _card(title: str) -> dict:
    cid = await db.pool().fetchval("SELECT id FROM cards WHERE title = $1 ORDER BY created_at DESC LIMIT 1", title)
    return await boards.get_card(ADMIN, str(cid))


async def test_linear_board_columns_and_cards(base):
    service = Linear()
    base(service)
    out = await task_import.connect(ADMIN, "linear", token="lin_certo")
    assert out["label"] == "Acme" and "lin_certo" not in json.dumps(out, default=str)
    assert await task_import.projects(ADMIN, out["id"]) == [{"id": TEAM, "key": "ENG", "name": "Engenharia"}]
    assert await _import(out["id"], TEAM) == {"ENG-1": True, "ENG-2": True, "ENG-3": True, "ENG-4": False}
    board = await _board("Engenharia")
    assert [(c["name"], c["role"]) for c in board["columns"]] == [
        ("Backlog", "backlog"),
        ("Todo", "ready"),
        ("In Progress", "doing"),
        ("In Review", "review"),
        ("Done", "done"),
    ]
    # os dois status de concluído são uma coluna só
    assert _cards(board) == {
        "Backlog": [],
        "Todo": ["Pagamento"],
        "In Progress": ["Login"],
        "In Review": [],
        "Done": ["Deploy"],
    }
    card = await _card("Login")
    assert card["labels"] == ["web"] and card["due"] == "2026-12-20"
    assert card["description"] == (
        "texto 1\n\nLinear ENG-1 · Responsável: Ana · Parte de: ENG-9 · Prioridade: High"
        "\nhttps://linear.app/acme/issue/ENG-1"
    )


async def test_reimport_keeps_local_changes_field_by_field(base):
    service = Linear()
    base(service)
    iid = (await task_import.connect(ADMIN, "linear", token="lin_certo"))["id"]
    await _import(iid, TEAM)
    assert not any((await _import(iid, TEAM)).values())

    login = await _card("Login")
    await boards.update_card(ADMIN, login["id"], column="review")
    service.issues[0] |= {"title": "Login com Google", "state": {"id": "todo", "type": "unstarted"}}
    assert (await _import(iid, TEAM))["ENG-1"] is True
    # o título veio de lá; a coluna, mudada aqui, ficou
    assert _cards(await _board("Engenharia"))["In Review"] == ["Login com Google"]
    assert (await _import(iid, TEAM))["ENG-1"] is False

    # cancelada lá: arquiva; reaberta lá: volta
    service.issues[1]["state"] = {"id": "cancelada", "type": "canceled"}
    assert (await _import(iid, TEAM))["ENG-2"] is True
    assert _cards(await _board("Engenharia"))["Todo"] == []
    assert (await _import(iid, TEAM))["ENG-2"] is False
    service.issues[1]["state"] = {"id": "fazendo", "type": "started"}
    assert (await _import(iid, TEAM))["ENG-2"] is True
    assert _cards(await _board("Engenharia"))["In Progress"] == ["Pagamento"]

    # arquivado aqui pela pessoa: continua arquivado
    await boards.update_card(ADMIN, (await _card("Pagamento"))["id"], archived=True)
    service.issues[1]["title"] = "Pagamento novo"
    assert (await _import(iid, TEAM))["ENG-2"] is False


async def test_new_status_deleted_column_and_reconnect(base):
    service = Linear()
    base(service)
    iid = (await task_import.connect(ADMIN, "linear", token="lin_certo"))["id"]
    await _import(iid, TEAM)
    board = await _board("Engenharia")
    await boards.delete_column(ADMIN, board["columns"][0]["id"])  # Backlog, vazia
    service.states.append({"id": "qa", "name": "QA", "type": "started", "position": 3})
    service.issues[0]["state"] = {"id": "qa", "type": "started"}
    service.issues.append(_issue(5, "Ideia", "backlog"))
    await integrations.disconnect(ADMIN, iid)
    again = (await task_import.connect(ADMIN, "linear", token="lin_certo"))["id"]
    assert again != iid
    assert (await _import(again, TEAM))["ENG-5"] is True
    after = await _board("Engenharia")
    assert after["id"] == board["id"]
    got = _cards(after)
    assert got["QA"] == ["Login"] and "Backlog" not in got and got["Todo"] == ["Pagamento", "Ideia"]
    await boards.update_board(ADMIN, board["id"], archived=True)
    with pytest.raises(KBError, match="arquivado"):
        await _import(again, TEAM)


async def test_jira_board(base):
    base(Jira())
    with pytest.raises(KBError, match="Atlassian"):
        await task_import.connect(ADMIN, "jira", token="tk", site="evil.com", email="a@acme.com")
    iid = (await task_import.connect(ADMIN, "jira", token="tk", site="acme", email="a@acme.com"))["id"]
    assert [x["key"] for x in await task_import.projects(ADMIN, iid)] == ["SITE", "APP"]
    assert await _import(iid, "100") == {"SITE-1": True, "SITE-2": True}
    board = await _board("Site")
    assert [(c["name"], c["role"]) for c in board["columns"]] == [
        ("A fazer", "ready"),
        ("Em curso", "doing"),
        ("Concluído", "done"),
    ]
    assert _cards(board) == {"A fazer": [], "Em curso": ["Página inicial"], "Concluído": ["Rodapé"]}
    link = "https://acme.atlassian.net/browse/SITE-1"
    expected = f"**Ver**\n\nJira SITE-1 · Responsável: Bia · Prioridade: Medium\n{link}"
    assert (await _card("Página inicial"))["description"] == expected
    with pytest.raises(KBError, match="não encontrado"):
        await _import(iid, "100) OR (1")


async def test_imports_do_not_flood_notices(base):
    base(Linear())
    events = {"events": list(outgoing.EVENTS), "collection_id": None}
    await integrations.save_integration(ADMIN, "webhook", "x", {"url": "https://exemplo.com"}, {"name": "x"}, events)
    iid = (await task_import.connect(ADMIN, "linear", token="lin_certo"))["id"]
    await _import(iid, TEAM)
    notion = remote_api.bulk_writer(ADMIN, "notion")
    await documents.upsert_document(notion, collection=COLLECTION, external_id="aviso", title="Aviso", content="a")
    assert await db.pool().fetchval("SELECT count(*) FROM outgoing_queue") == 0
    # mexer aqui, depois, avisa normalmente
    await boards.update_card(ADMIN, (await _card("Login"))["id"], column="review")
    await documents.upsert_document(ADMIN, collection=COLLECTION, external_id="aviso", title="Aviso", content="b")
    assert await db.pool().fetchval("SELECT count(*) FROM outgoing_queue") == 2


async def test_dash_job_and_permissions(base):
    service = Linear()
    base(service)
    await db.pool().execute("DELETE FROM dash_users WHERE username IN ('tar-admin', 'tar-editor')")
    for role in ("admin", "editor"):
        await dash_auth.create_user(f"tar-{role}", "senha-forte-123", role)
    transport = httpx.ASGITransport(app=app)
    headers = {"X-Requested-With": "fetch"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as c:
        await c.post("/dash/api/auth/login", json={"username": "tar-editor", "password": "senha-forte-123"})
        assert (await c.post("/dash/api/integrations/tasks/linear", json={"token": "lin_certo"})).status_code == 403
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as c:
        await c.post("/dash/api/auth/login", json={"username": "tar-admin", "password": "senha-forte-123"})
        iid = (await c.post("/dash/api/integrations/tasks/linear", json={"token": "lin_certo"})).json()["id"]
        none = await c.post(f"/dash/api/integrations/{iid}/import-tasks", json={"collection": COLLECTION})
        assert none.status_code == 400
        body = {"collection": COLLECTION, "projects": [TEAM]}
        job = (await c.post(f"/dash/api/integrations/{iid}/import-tasks", json=body)).json()
        for _ in range(200):
            snap = (await c.get(f"/dash/api/import/{job['job_id']}")).json()
            if snap["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert (snap["status"], snap["notes"], snap["skipped"], snap["errors"]) == ("done", 3, 1, [])
        assert snap["collections"] == 1
    assert await db.pool().fetchval("SELECT last_sync_at FROM board_links") is not None


def _asana(request: httpx.Request) -> httpx.Response:
    path, query = request.url.path.removeprefix("/api/1.0"), request.url.params
    assert request.url.host == "app.asana.com" and request.headers["authorization"] == "Bearer tk"
    if path == "/users/me":
        return httpx.Response(200, json={"data": {"gid": "7", "name": "Ana"}})
    if path == "/workspaces":
        return httpx.Response(200, json={"data": [{"gid": "1", "name": "Acme"}], "next_page": None})
    if path == "/workspaces/1/projects":
        return httpx.Response(200, json={"data": [{"gid": "20", "name": "Campanha"}], "next_page": None})
    if path == "/projects/20":
        return httpx.Response(200, json={"data": {"name": "Campanha", "permalink_url": "https://app.asana.com/0/20"}})
    if path == "/projects/20/sections":
        return httpx.Response(200, json={"data": [{"gid": "s1", "name": "A fazer"}, {"gid": "s2", "name": "Em curso"}]})
    assert path == "/projects/20/tasks" and query["completed_since"].startswith("20")
    other = {"project": {"gid": "99"}, "section": {"gid": "x"}}

    def task(gid: str, name: str, section: str, **extra) -> dict:
        here = {"project": {"gid": "20"}, "section": {"gid": section}}
        return {"gid": gid, "name": name, "permalink_url": f"https://a/{gid}", "memberships": [other, here]} | extra

    if not query.get("offset"):
        first = task("30", "Banner", "s2", notes="em azul", due_on="2026-12-24", assignee={"name": "Bia"})
        return httpx.Response(200, json={"data": [first], "next_page": {"offset": "o2"}})
    return httpx.Response(200, json={"data": [task("31", "Roteiro", "s1", completed=True)], "next_page": None})


def _clickup(request: httpx.Request) -> httpx.Response:
    path, query = request.url.path.removeprefix("/api/v2"), request.url.params
    assert request.url.host == "api.clickup.com" and request.headers["authorization"] == "pk_1"
    if path == "/user":
        return httpx.Response(200, json={"user": {"id": 5, "username": "Ana"}})
    if path == "/team":
        return httpx.Response(200, json={"teams": [{"id": "1", "name": "Acme"}]})
    if path == "/team/1/space":
        return httpx.Response(200, json={"spaces": [{"id": "2", "name": "Produto"}]})
    if path == "/space/2/list":
        return httpx.Response(200, json={"lists": [{"id": "40", "name": "Bugs"}]})
    if path == "/space/2/folder":
        return httpx.Response(200, json={"folders": [{"name": "App", "lists": [{"id": "41", "name": "Sprint"}]}]})
    if path == "/list/40":
        kinds = [("complete", "closed", 3), ("to do", "open", 0), ("in progress", "custom", 1), ("ok", "done", 2)]
        statuses = [{"status": s, "type": t, "orderindex": o} for s, t, o in kinds]
        return httpx.Response(200, json={"name": "Bugs", "statuses": statuses})
    assert path == "/list/40/task"

    def task(tid: str, name: str, status: str, kind: str, updated: str, **extra) -> dict:
        row = {"id": tid, "name": name, "status": {"status": status, "type": kind}, "date_updated": updated}
        return row | {"url": f"https://app.clickup.com/t/{tid}"} | extra

    old, now = "1000000000000", "4000000000000"
    due = {"due_date": "1798772400000", "tags": [{"name": "ios"}], "priority": {"priority": "high"}}
    rows = [
        task("a", "Trava ao abrir", "in progress", "custom", old, markdown_description="passos", **due),
        task("b", "Antiga", "ok", "done", old),
    ]
    if query["include_closed"] == "true":
        assert query["date_updated_gt"].isdigit()
        rows = [task("c", "Resolvida", "complete", "closed", now, parent="a")]
    return httpx.Response(200, json={"tasks": rows, "last_page": True})


async def test_asana_board(base):
    base(_asana)
    iid = (await task_import.connect(ADMIN, "asana", token="tk"))["id"]
    assert await task_import.projects(ADMIN, iid) == [{"id": "20", "key": None, "name": "Campanha"}]
    assert list((await _import(iid, "20")).values()) == [True]  # sem chave: as duas têm key ""
    board = await _board("Campanha")
    assert _cards(board) == {"A fazer": [], "Em curso": ["Banner"], "Concluídas": ["Roteiro"]}
    assert board["columns"][-1]["role"] == "done"
    card = await _card("Banner")
    assert (card["due"], card["description"]) == ("2026-12-24", "em azul\n\nAsana · Responsável: Bia\nhttps://a/30")
    assert (await _import(iid, "20")) == {"": False}
    with pytest.raises(KBError, match="não encontrado"):
        await _import(iid, "20/../../users/me")


async def test_clickup_board(base):
    base(_clickup)
    iid = (await task_import.connect(ADMIN, "clickup", token="pk_1"))["id"]
    names = [x["name"] for x in await task_import.projects(ADMIN, iid)]
    assert names == ["Produto / Bugs", "Produto / App / Sprint"]
    await _import(iid, "40")
    board = await _board("Bugs")
    # a concluída antiga não vem; os dois status de fim são uma coluna só
    assert _cards(board) == {"to do": [], "in progress": ["Trava ao abrir"], "ok": ["Resolvida"]}
    assert [c["role"] for c in board["columns"]] == ["ready", "doing", "done"]
    card = await _card("Trava ao abrir")
    assert (card["due"], card["labels"]) == ("2027-01-01", ["ios"])
    assert card["description"] == "passos\n\nClickUp · Prioridade: high\nhttps://app.clickup.com/t/a"
    assert "Parte de: Trava ao abrir" in (await _card("Resolvida"))["description"]
