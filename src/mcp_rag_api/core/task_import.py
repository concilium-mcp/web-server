"""Times do Linear, projetos do Jira e do Asana e listas do ClickUp viram quadros; as tarefas viram
cartões. Só leitura do lado de lá.

Importar de novo atualiza campo a campo: guardamos (em external_refs.synced_hash) o resumo do que foi gravado por
último; campo mudado aqui fica como está, e os outros seguem o que veio de lá. Apagar uma tarefa lá não apaga o
cartão; cancelar arquiva.
"""

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ..db import audit, pool
from ..security import KBError, Principal
from . import boards, documents, integrations, page_convert
from .documents import parse_uuid
from .remote_api import NAMES, Api, bulk_writer, check_token, site_host

PROVIDERS = ("linear", "jira", "asana", "clickup")
MAX_TASKS = 2000
DONE_DAYS = 30  # concluídas há mais tempo não vêm: encheriam o quadro
CANCELED = "canceled"  # synced_hash de cartão arquivado por nós (o que a pessoa arquivou fica arquivado)

_LINEAR_ME = "query { viewer { name } organization { id name } }"
_LINEAR_TEAMS = """
query($after: String) {
  teams(first: 100, after: $after) { nodes { id name key } pageInfo { hasNextPage endCursor } }
}"""
_LINEAR_STATES = """
query($id: String!) {
  organization { urlKey }
  team(id: $id) { id name key states(first: 100) { nodes { id name type position } } }
}"""
_LINEAR_ISSUES = """
query($team: ID!, $since: DateTimeOrDuration!, $after: String) {
  issues(first: 100, after: $after, includeArchived: true, filter: {
    team: { id: { eq: $team } }
    or: [
      { state: { type: { nin: ["completed", "canceled", "duplicate"] } }, archivedAt: { null: true } }
      { updatedAt: { gte: $since } }
    ]
  }) {
    nodes {
      id identifier title description url dueDate priorityLabel trashed sortOrder
      state { id type }
      assignee { displayName }
      parent { identifier }
      labels(first: 20) { nodes { name } }
    }
    pageInfo { hasNextPage endCursor }
  }
}"""
_LINEAR_ORDER = ("triage", "backlog", "unstarted", "started", "completed")
_LINEAR_ROLE = {"backlog": "backlog", "unstarted": "ready", "started": "doing"}
_JIRA_ROLE = {"new": "ready", "indeterminate": "doing"}
_ASANA_FIELDS = (
    "name,notes,completed,due_on,permalink_url,assignee.name,parent.name,tags.name,"
    "memberships.project.gid,memberships.section.gid"
)
_JIRA_FIELDS = ["summary", "description", "status", "duedate", "labels", "assignee", "priority", "parent"]


@dataclass
class Column:
    key: str  # id do status lá ("done" junta todos os de concluído)
    name: str
    role: str | None


@dataclass
class Task:
    id: str
    key: str
    title: str
    description: str
    due: str
    labels: list[str]
    status: str  # Column.key; CANCELED arquiva
    board: str = ""  # id do quadro daqui
    column: str | None = None


@dataclass
class Project:
    id: str
    name: str
    url: str
    columns: list[Column] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)


@dataclass
class Plan:
    provider: str
    integration_id: uuid.UUID
    collection: str
    tasks: list[Task] = field(default_factory=list)


# ---------------------------------------------------------------- conexão


async def _graphql(api: Api, query: str, **variables: Any) -> dict:
    data = await api.req("POST", "/graphql", json={"query": query, "variables": variables})
    if data.get("errors") or not isinstance(data.get("data"), dict):
        code = str(((data.get("errors") or [{}])[0].get("extensions") or {}).get("code") or "")[:60]
        raise KBError(f"O Linear recusou a consulta{f' ({code})' if code else ''}.")
    return data["data"]


async def connect(p: Principal, provider: str, token: str = "", site: str = "", email: str = "") -> dict:
    p.require("admin")
    if provider not in PROVIDERS:
        raise KBError(f"Provedor desconhecido: {provider}.")
    integrations.require_key()
    creds: dict[str, Any] = {"token": check_token(token)}
    if provider == "linear":
        async with Api(provider, creds) as api:
            me = await _graphql(api, _LINEAR_ME)
        account = {"id": me["organization"]["id"], "name": str(me["organization"]["name"])[:120]}
    elif provider == "asana":
        async with Api(provider, creds) as api:
            user = (await api.req("GET", "/users/me", params={"opt_fields": "name"})).get("data") or {}
        account = {"id": str(user.get("gid") or ""), "name": str(user.get("name") or "Asana")[:120]}
    elif provider == "clickup":
        async with Api(provider, creds) as api:
            user = (await api.req("GET", "/v2/user")).get("user") or {}
        account = {"id": str(user.get("id") or ""), "name": str(user.get("username") or "ClickUp")[:120]}
    else:
        creds |= {"site": site_host(site), "email": email.strip()}
        if "@" not in creds["email"]:
            raise KBError("Informe o e-mail da conta Atlassian.")
        async with Api(provider, creds) as api:
            await api.req("GET", "/rest/api/3/myself")
        account = {"id": creds["site"], "name": creds["site"]}
    out = await integrations.save_integration(p, provider, account["name"], creds, account)
    await _adopt(uuid.UUID(out["id"]), provider, account["id"])
    return out


async def _adopt(iid: uuid.UUID, provider: str, account_id: str) -> None:
    """Desconectou e conectou a mesma conta: os quadros já trazidos voltam a ser atualizados, sem duplicar."""
    old = "(SELECT id FROM integrations WHERE provider = $2 AND account->>'id' = $3 AND disabled_at IS NOT NULL)"
    async with pool().acquire() as conn, conn.transaction():
        for table, same in (("board_links", ""), ("external_refs", "AND n.kind = t.kind ")):
            await conn.execute(
                f"UPDATE {table} t SET integration_id = $1 WHERE integration_id IN {old} AND NOT EXISTS ("
                f"SELECT 1 FROM {table} n WHERE n.integration_id = $1 {same}AND n.external_id = t.external_id)",
                iid,
                provider,
                account_id,
            )


async def _open(integration_id: str) -> tuple[uuid.UUID, str, Api]:
    iid = parse_uuid(integration_id, "integration_id")
    creds, row = await integrations.credentials_of(iid)
    if row["provider"] not in PROVIDERS:
        raise KBError("Esta integração não importa tarefas.")
    return iid, row["provider"], Api(row["provider"], creds)


_OPEN = {"archived": "false"}


async def _asana_all(api: Api, path: str, params: dict[str, Any]) -> list[dict]:
    rows: list[dict] = []
    query = {"limit": 100} | params
    while True:
        page = await api.req("GET", path, params=query)
        rows += page.get("data") or []
        _too_many(len(rows))
        offset = (page.get("next_page") or {}).get("offset")
        if not offset:
            return rows
        query["offset"] = offset


async def _projects(api: Api) -> list[dict]:
    rows: list[dict] = []
    if api.provider == "linear":
        cursor = None
        while True:
            page = (await _graphql(api, _LINEAR_TEAMS, after=cursor))["teams"]
            rows += page["nodes"]
            cursor = page["pageInfo"]["endCursor"]
            if not page["pageInfo"]["hasNextPage"] or not cursor:
                return rows
    if api.provider == "asana":
        for w in await _asana_all(api, "/workspaces", {"opt_fields": "name"}):
            query = {"archived": "false", "opt_fields": "name,permalink_url"}
            rows += await _asana_all(api, f"/workspaces/{w['gid']}/projects", query)
        return [r | {"id": r["gid"]} for r in rows]
    if api.provider == "clickup":
        for team in (await api.req("GET", "/v2/team")).get("teams") or []:
            for space in (await api.req("GET", f"/v2/team/{team['id']}/space", params=_OPEN)).get("spaces") or []:
                path = f"/v2/space/{space['id']}"
                loose = (await api.req("GET", f"{path}/list", params=_OPEN)).get("lists") or []
                rows += [{"id": x["id"], "name": f"{space['name']} / {x['name']}"} for x in loose]
                for folder in (await api.req("GET", f"{path}/folder", params=_OPEN)).get("folders") or []:
                    prefix = f"{space['name']} / {folder['name']}"
                    rows += [{"id": x["id"], "name": f"{prefix} / {x['name']}"} for x in folder.get("lists") or []]
        return rows
    while True:
        params = {"startAt": len(rows), "maxResults": 100, "orderBy": "name"}
        page = await api.req("GET", "/rest/api/3/project/search", params=params)
        found = page.get("values") or []
        rows += found
        if page.get("isLast", True) or not found:
            return rows


async def projects(p: Principal, integration_id: str) -> list[dict]:
    """Times, projetos ou listas, conforme a ferramenta, para a pessoa escolher."""
    p.require("write")
    _, _, api = await _open(integration_id)
    async with api:
        rows = await _projects(api)
    return [{"id": str(r["id"]), "key": r.get("key"), "name": r.get("name") or r.get("key")} for r in rows]


# ---------------------------------------------------------------- listagem


def _columns(raw: list[tuple[str, str, str | None, bool]]) -> tuple[list[Column], dict[str, str]]:
    """(id, nome, papel sugerido, concluído) → colunas e o mapa status → coluna.

    Nome repetido vira uma coluna só, e os status de concluído também: num quadro, só uma coluna é a de feito."""
    out: list[Column] = []
    where: dict[str, str] = {}
    for sid, name, role, finished in raw:
        name = " ".join(name.split())[: boards.COLUMN_NAME_MAX] or "Sem nome"
        same = next((c for c in out if (finished and c.key == "done") or c.name.lower() == name.lower()), None)
        if same is None:
            guessed = boards.guess_role(name)
            wanted = "done" if finished else guessed if guessed not in (None, "done") else role
            taken = {c.role for c in out}
            same = Column("done" if finished else sid, name, None if wanted in taken else wanted)
            out.append(same)
        where[sid] = same.key
    return out, where


def _footer(key: str, url: str, provider: str, who: Any, priority: Any, parent: Any) -> str:
    """Texto simples: a descrição do cartão não é renderizada como Markdown."""
    parts = [f"{NAMES[provider]} {key}".strip()]
    parts += [f"{label}: {value}" for label, value in (("Responsável", who), ("Parte de", parent)) if value]
    if priority and priority != "No priority":
        parts.append(f"Prioridade: {priority}")
    return f"{' · '.join(parts)}\n{url}"


def _describe(body: str, footer: str) -> str:
    return f"{body.strip()}\n\n{footer}".strip() if body.strip() else footer


def _too_many(total: int) -> None:
    if total > MAX_TASKS:
        raise KBError(f"São mais de {MAX_TASKS} tarefas. Escolha menos e importe em partes.")


async def _linear_project(api: Api, team_id: str, since: datetime) -> Project:
    data = await _graphql(api, _LINEAR_STATES, id=team_id)
    team = data["team"]
    states = [s for s in team["states"]["nodes"] if s["type"] in _LINEAR_ORDER]
    states.sort(key=lambda s: (_LINEAR_ORDER.index(s["type"]), s["position"]))
    columns, where = _columns(
        [(s["id"], s["name"], _LINEAR_ROLE.get(s["type"]), s["type"] == "completed") for s in states]
    )
    url = f"https://linear.app/{data['organization']['urlKey']}/team/{team['key']}"
    out = Project(team["id"], team["name"], url, columns)
    rows: list[dict] = []
    cursor = None
    while True:
        found = await _graphql(api, _LINEAR_ISSUES, team=team_id, since=since.isoformat(), after=cursor)
        rows += found["issues"]["nodes"]
        _too_many(len(rows))
        cursor = found["issues"]["pageInfo"]["endCursor"]
        if not found["issues"]["pageInfo"]["hasNextPage"] or not cursor:
            break
    for r in sorted(rows, key=lambda r: r.get("sortOrder") or 0):
        who, parent = (r.get("assignee") or {}).get("displayName"), (r.get("parent") or {}).get("identifier")
        out.tasks.append(
            Task(
                id=r["id"],
                key=r["identifier"],
                title=r["title"],
                description=_describe(
                    r.get("description") or "",
                    _footer(r["identifier"], r["url"], "linear", who, r.get("priorityLabel"), parent),
                ),
                due=str(r.get("dueDate") or "")[:10],
                labels=[x["name"] for x in r["labels"]["nodes"]],
                status=CANCELED if r.get("trashed") else where.get(r["state"]["id"], CANCELED),
            )
        )
    return out


async def _jira_project(api: Api, project: dict, since: datetime) -> Project:
    pid = str(project["id"])
    kinds = await api.req("GET", f"/rest/api/3/project/{pid}/statuses")
    statuses: dict[str, dict] = {}
    for kind in kinds.get("items") or []:
        for s in kind.get("statuses") or []:
            statuses.setdefault(str(s["id"]), s)
    order = {"new": 0, "indeterminate": 1, "done": 2}

    def category(s: dict) -> str:
        return str((s.get("statusCategory") or {}).get("key") or "new")

    def raw(s: dict) -> tuple[str, str, str | None, bool]:
        return str(s["id"]), str(s["name"]), _JIRA_ROLE.get(category(s)), category(s) == "done"

    rows: list[dict] = []
    token = None
    jql = f'project = {int(pid)} AND (statusCategory != Done OR updated >= "{since:%Y-%m-%d}") ORDER BY created ASC'
    while True:
        body: dict[str, Any] = {"jql": jql, "maxResults": 100, "fields": _JIRA_FIELDS}
        if token:
            body["nextPageToken"] = token
        page = await api.req("POST", "/rest/api/3/search/jql", json=body)
        rows += page.get("issues") or []
        _too_many(len(rows))
        token = page.get("nextPageToken")
        if not token:
            break
    for r in rows:  # status em uso que a lista do projeto não trouxe
        s = r["fields"]["status"]
        statuses.setdefault(str(s["id"]), s)
    ordered = sorted(statuses.values(), key=lambda s: order.get(category(s), 0))
    columns, where = _columns([raw(s) for s in ordered])
    out = Project(pid, str(project["name"]), f"{api.base_url}/browse/{project['key']}", columns)
    for r in rows:
        f = r["fields"]
        who, priority = (f.get("assignee") or {}).get("displayName"), (f.get("priority") or {}).get("name")
        url = f"{api.base_url}/browse/{r['key']}"
        out.tasks.append(
            Task(
                id=str(r["id"]),
                key=r["key"],
                title=str(f.get("summary") or ""),
                description=_describe(
                    page_convert.adf_to_markdown(f.get("description")),
                    _footer(r["key"], url, "jira", who, priority, (f.get("parent") or {}).get("key")),
                ),
                due=str(f.get("duedate") or "")[:10],
                labels=[str(x) for x in f.get("labels") or []],
                status=where[str(f["status"]["id"])],
            )
        )
    return out


async def _asana_project(api: Api, gid: str, since: datetime) -> Project:
    """Seções viram colunas. Concluída é um campo da tarefa: vai para a seção de feito, ou para uma coluna nova."""
    info = (await api.req("GET", f"/projects/{gid}", params={"opt_fields": "name,permalink_url"})).get("data") or {}
    sections = await _asana_all(api, f"/projects/{gid}/sections", {"opt_fields": "name"})
    raw: list[tuple[str, str, str | None, bool]] = [
        (str(s["gid"]), str(s["name"]), None, boards.guess_role(str(s["name"])) == "done") for s in sections
    ]
    if not any(finished for *_, finished in raw):
        raw.append(("done", "Concluídas", None, True))
    columns, where = _columns(raw)
    out = Project(gid, str(info.get("name") or "Asana"), str(info.get("permalink_url") or ""), columns)
    query = {"completed_since": since.isoformat(), "opt_fields": _ASANA_FIELDS}
    for r in await _asana_all(api, f"/projects/{gid}/tasks", query):
        place: dict[str, Any] = next(
            (m for m in r.get("memberships") or [] if (m.get("project") or {}).get("gid") == gid), {}
        )
        section = str((place.get("section") or {}).get("gid") or "")
        who, parent = (r.get("assignee") or {}).get("name"), (r.get("parent") or {}).get("name")
        out.tasks.append(
            Task(
                id=str(r["gid"]),
                key="",
                title=str(r.get("name") or ""),
                description=_describe(
                    r.get("notes") or "", _footer("", str(r.get("permalink_url") or ""), "asana", who, None, parent)
                ),
                due=str(r.get("due_on") or "")[:10],
                labels=[str(x["name"]) for x in r.get("tags") or [] if x.get("name")],
                status="done" if r.get("completed") else where.get(section, ""),
            )
        )
    return out


async def _clickup_list(api: Api, list_id: str, since: datetime) -> Project:
    info = await api.req("GET", f"/v2/list/{list_id}")
    stamp = int(since.timestamp() * 1000)
    rows: dict[str, dict] = {}
    # abertas; depois, as fechadas que mudaram há pouco
    for extra in ({"include_closed": "false"}, {"include_closed": "true", "date_updated_gt": str(stamp)}):
        page = 0
        while True:
            query = {"page": page, "subtasks": "true", "include_markdown_description": "true"} | extra
            data = await api.req("GET", f"/v2/list/{list_id}/task", params=query)
            found = data.get("tasks") or []
            rows |= {str(r["id"]): r for r in found}
            _too_many(len(rows))
            page += 1
            if data.get("last_page") or len(found) < 100:
                break
    statuses = {str(s["status"]).lower(): s for s in info.get("statuses") or []}
    for r in rows.values():  # status em uso que a lista não trouxe
        statuses.setdefault(str(r["status"]["status"]).lower(), r["status"])
    order = {"open": 0, "custom": 1, "done": 2, "closed": 3}
    ordered = sorted(statuses.items(), key=lambda x: (order.get(x[1].get("type"), 1), x[1].get("orderindex") or 0))
    roles = {"open": "ready", "custom": "doing"}
    columns, where = _columns(
        [(k, str(s["status"]), roles.get(s.get("type", "")), s.get("type") in ("done", "closed")) for k, s in ordered]
    )
    out = Project(list_id, str(info.get("name") or "ClickUp"), f"https://app.clickup.com/v/li/{list_id}", columns)
    for r in rows.values():
        status = where[str(r["status"]["status"]).lower()]
        if status == "done" and int(r.get("date_updated") or 0) < stamp:
            continue
        who = ", ".join(str(a.get("username") or "") for a in r.get("assignees") or [] if a.get("username"))
        parent = rows.get(str(r.get("parent") or ""), {}).get("name")
        due = str(r.get("due_date") or "")
        body = r.get("markdown_description") or r.get("description") or ""
        priority = (r.get("priority") or {}).get("priority")
        out.tasks.append(
            Task(
                id=str(r["id"]),
                key=str(r.get("custom_id") or ""),
                title=str(r.get("name") or ""),
                description=_describe(
                    body,
                    _footer(str(r.get("custom_id") or ""), str(r.get("url") or ""), "clickup", who, priority, parent),
                ),
                due=datetime.fromtimestamp(int(due) / 1000, UTC).date().isoformat() if due.isdigit() else "",
                labels=[str(x["name"]) for x in r.get("tags") or [] if x.get("name")],
                status=status,
            )
        )
    return out


async def _fetch(api: Api, project_id: str, since: datetime, known: dict[str, dict]) -> Project:
    if api.provider in ("asana", "clickup"):  # o id vai no endereço: só números
        if not re.fullmatch(r"[0-9]{1,40}", project_id):
            raise KBError(f"Item não encontrado no {NAMES[api.provider]}. Abra o painel de novo.")
        return await (_asana_project if api.provider == "asana" else _clickup_list)(api, project_id, since)
    if not known:
        known |= {str(r["id"]): r for r in await _projects(api)}
    if project_id not in known:
        raise KBError(f"Item não encontrado no {NAMES[api.provider]}. Abra o painel de novo.")
    if api.provider == "linear":
        return await _linear_project(api, project_id, since)
    return await _jira_project(api, known[project_id], since)


async def plan_import(p: Principal, integration_id: str, collection: str, project_ids: list[str]) -> Plan:
    """Lista as tarefas e deixa os quadros e as colunas prontos. Os cartões são gravados depois, um a um."""
    p.require("write")
    p.require_collection(collection)
    if collection not in {c["name"] for c in await documents.list_collections(p)}:
        raise KBError("Escolha a pasta principal de destino.")
    if not project_ids:
        raise KBError("Escolha pelo menos um item para importar.")
    iid, provider, api = await _open(integration_id)
    plan = Plan(provider, iid, collection)
    found: list[Project] = []
    try:
        async with api:
            known: dict[str, dict] = {}
            for pid in dict.fromkeys(project_ids):
                found.append(await _fetch(api, pid, await _since(iid, pid), known))
                _too_many(sum(len(x.tasks) for x in found))
    except KBError as e:
        await integrations.mark(iid, str(e))
        raise
    for project in found:
        board_id, columns = await _ensure_board(p, plan, project)
        for task in project.tasks:
            task.board, task.column = board_id, columns.get(task.status)
        plan.tasks += project.tasks
    await integrations.mark(iid, None)
    async with pool().acquire() as conn, conn.transaction():
        # a escolha volta marcada da próxima vez
        settings = {"collection": collection, "projects": project_ids}
        await conn.execute("UPDATE integrations SET settings = $2 WHERE id = $1", iid, settings)
        await audit(conn, p.actor, "integration.import", str(iid), provider=provider, tasks=len(plan.tasks))
    return plan


async def _since(iid: uuid.UUID, project_id: str) -> datetime:
    """Concluídas: as dos últimos 30 dias e as que mudaram depois da última importação (para o cartão fechar)."""
    last = await pool().fetchval(
        "SELECT last_sync_at FROM board_links WHERE integration_id = $1 AND external_id = $2", iid, project_id
    )
    recent = datetime.now(UTC) - timedelta(days=DONE_DAYS)
    return min(recent, last - timedelta(days=1)) if last else recent


# ---------------------------------------------------------------- gravação


async def _set_ref(iid: uuid.UUID, kind: str, local_id: str, external_id: str, synced: str | None = None) -> None:
    async with pool().acquire() as conn, conn.transaction():
        # o cartão ou a coluna de antes pode ter sido apagado aqui
        await conn.execute(
            "DELETE FROM external_refs WHERE integration_id = $1 AND kind = $2 AND external_id = $3",
            iid,
            kind,
            external_id,
        )
        await conn.execute(
            "INSERT INTO external_refs (integration_id, kind, local_id, external_id, synced_hash) "
            "VALUES ($1, $2, $3, $4, $5)",
            iid,
            kind,
            local_id,
            external_id,
            synced,
        )


async def _ensure_board(p: Principal, plan: Plan, project: Project) -> tuple[str, dict[str, str]]:
    """Quadro do projeto (criado na primeira vez) e o mapa coluna de lá → coluna daqui."""
    iid, writer = plan.integration_id, bulk_writer(p, plan.provider)
    origin = boards.Origin.of(writer.actor, None)
    link = await pool().fetchrow(
        "SELECT l.board_id, b.archived_at, b.name FROM board_links l JOIN boards b ON b.id = l.board_id "
        "WHERE l.integration_id = $1 AND l.external_id = $2",
        iid,
        project.id,
    )
    if link and link["archived_at"]:
        raise KBError(f"O quadro '{link['name']}' está arquivado. Restaure para atualizar.")
    if link is None:
        base = project.name[:100]
        spec = [{"name": c.name, "role": c.role} for c in project.columns]
        for n in range(20):  # nome repetido na pasta ganha " (Linear)", " (Linear 2)"…
            suffix = "" if n == 0 else f" ({NAMES[plan.provider]}{'' if n == 1 else f' {n}'})"
            try:
                created = await boards.create_board(p, plan.collection, base + suffix, None, None, spec, origin=origin)
                break
            except KBError as e:
                if "Já existe" not in str(e) or n == 19:
                    raise
        board_id = created["id"]
        await pool().execute(
            "INSERT INTO board_links (board_id, integration_id, external_id, external_url, mode) "
            "VALUES ($1, $2, $3, $4, 'import')",
            uuid.UUID(board_id),
            iid,
            project.id,
            project.url,
        )
        out = {c.key: made["id"] for c, made in zip(project.columns, created["columns"], strict=True)}
        for key, local in out.items():
            await _set_ref(iid, "list", local, f"{project.id}:{key}")
        return board_id, out
    board_id = str(link["board_id"])
    here = await pool().fetch("SELECT id, role FROM board_columns WHERE board_id = $1", link["board_id"])
    ids, roles = {str(c["id"]) for c in here}, {c["role"] for c in here}
    refs = {
        r["external_id"]: r["local_id"]
        for r in await pool().fetch(
            "SELECT external_id, local_id FROM external_refs WHERE integration_id = $1 AND kind = 'list'", iid
        )
    }
    out = {}
    for c in project.columns:
        local = refs.get(f"{project.id}:{c.key}")
        if local is None:  # status novo lá
            role = None if c.role in roles else c.role
            made = await boards.create_column(writer, board_id, c.name, role, origin=origin)
            local = made["id"]
            ids.add(local)
            roles.add(role)
            await _set_ref(iid, "list", local, f"{project.id}:{c.key}")
        if local in ids:  # coluna apagada aqui não volta
            out[c.key] = local
    return board_id, out


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:16]


async def import_task(p: Principal, plan: Plan, task: Task) -> bool:
    """Grava uma tarefa. False: nada a mudar."""
    iid, writer = plan.integration_id, bulk_writer(p, plan.provider)
    origin = boards.Origin.of(writer.actor, None)
    remote: dict[str, Any] = {
        "title": " ".join(task.title.split())[: boards.CARD_TITLE_MAX] or "Sem título",
        "description": task.description.strip(),
        "due": task.due,
        "labels": boards._labels([x[:40] for x in task.labels]),
    }
    if task.column:
        remote["column"] = task.column
    ref = await pool().fetchrow(
        "SELECT r.synced_hash, c.* FROM external_refs r JOIN cards c ON c.id::text = r.local_id "
        "WHERE r.integration_id = $1 AND r.kind = 'card' AND r.external_id = $2",
        iid,
        task.id,
    )
    if ref is None:
        if task.status == CANCELED:
            return False
        card = await boards.create_card(
            writer,
            task.board,
            remote["title"],
            remote["description"],
            labels=remote["labels"],
            due=task.due,
            column=task.column,
            origin=origin,
        )
        await _set_ref(iid, "card", card["id"], task.id, json.dumps({k: _digest(v) for k, v in remote.items()}))
        return True
    card_id, ours = str(ref["id"]), ref["synced_hash"] == CANCELED
    if str(ref["board_id"]) != task.board or (ref["archived_at"] and not ours):
        return False  # foi para outro projeto, ou a pessoa arquivou aqui
    if task.status == CANCELED:
        if ref["archived_at"] is None:
            await boards.update_card(writer, card_id, archived=True, origin=origin)
            await _set_ref(iid, "card", card_id, task.id, CANCELED)
            return True
        return False
    local = {
        "title": ref["title"],
        "description": ref["description"] or "",
        "due": ref["due_date"].isoformat() if ref["due_date"] else "",
        "labels": list(ref["labels"] or []),
        "column": str(ref["column_id"]),
    }
    reopened = ref["archived_at"] is not None
    if reopened:
        # voltou de cancelada: tudo segue o que está lá
        base = {k: _digest(v) for k, v in local.items()}
    else:
        base = json.loads(ref["synced_hash"] or "{}")
    changes = {}
    for key, value in remote.items():
        if local[key] == value:
            base[key] = _digest(value)
        elif base.get(key) == _digest(local[key]):  # ninguém mexeu aqui desde a última vez
            changes[key] = value
            base[key] = _digest(value)
    if changes or reopened:
        await boards.update_card(writer, card_id, **changes, archived=False if reopened else None, origin=origin)
    await _set_ref(iid, "card", card_id, task.id, json.dumps(base))
    return bool(changes or reopened)


async def finished(plan: Plan, started: datetime) -> None:
    """Terminou sem cancelar: a próxima importação parte daqui."""
    ids = list({uuid.UUID(t.board) for t in plan.tasks})
    await pool().execute("UPDATE board_links SET last_sync_at = $2 WHERE board_id = ANY($1)", ids, started)
