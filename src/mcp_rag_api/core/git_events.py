"""GitHub e GitLab nos quadros: commits, MR/PR e CI chegam por webhook e atualizam o cartão.

Só recebe: não guardamos token deles nem lemos código. A conexão gera um segredo que a pessoa cola no
webhook do repositório (GitHub assina o corpo com HMAC-SHA256; GitLab manda o segredo no cabeçalho).

O cartão é achado pelo link da MR, pela branch (no mesmo repositório) ou pelo id escrito na MR ou no commit
("cartão 8e4d156b", ou o id inteiro). MR vinda de fork é ignorada: num repositório público, qualquer pessoa
abre uma. Título de MR e mensagem de commit entram no log como dados.
"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

from ..config import get_settings
from ..db import audit, pool
from ..security import KBError, NotFound, PermissionDenied, Principal
from . import boards, integrations
from .documents import parse_uuid

logger = logging.getLogger(__name__)

PROVIDERS = {"github": "GitHub", "gitlab": "GitLab"}
MAX_COMMITS = 20
MAX_CARDS = 10
MAX_REPOS = 50
# textos do campo CI do cartão (livre: agentes e pessoas também escrevem nele)
CI_TEXT = {"failed": "vermelho", "running": "rodando", "ok": "verde", "canceled": "cancelado"}

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_SHORT = re.compile(r"\b(?:card|cart[aã]o)[ :#/-]{1,3}([0-9a-f]{8})\b", re.I)

_GITHUB_CI = {
    "success": "ok",
    "failure": "failed",
    "timed_out": "failed",
    "startup_failure": "failed",
    "cancelled": "canceled",
    "stale": "canceled",
    "neutral": "skipped",
    "skipped": "skipped",
}
_GITLAB_CI = {"success": "ok", "failed": "failed", "canceled": "canceled", "skipped": "skipped"}


@dataclass
class Event:
    """O que interessa de um aviso, igual para os dois serviços."""

    repo: str = ""
    kind: str = "other"  # push | mr | ci | other
    branch: str | None = None  # None: branch padrão, tag ou fork (não serve para achar cartão)
    commits: list[tuple[str, str, str]] = field(default_factory=list)  # (sha, mensagem, autor)
    action: str = ""  # opened | reopened | edited | merged | closed
    ref: str = ""  # "MR !12" / "PR #12"
    title: str = ""
    text: str = ""
    url: str = ""
    draft: bool = False
    sha: str = ""
    run: str = ""
    run_id: int = 0
    attempt: int | None = None
    state: str = ""


# ---------------------------------------------------------------- conexão


def webhook_url(provider: str) -> str:
    return get_settings().public_url.rstrip("/") + f"/integrations/{provider}/webhook"


def _provider(provider: str) -> str:
    if provider not in PROVIDERS:
        raise KBError(f"Provedor desconhecido: {provider}.")
    return provider


async def _active(provider: str) -> uuid.UUID | None:
    return await pool().fetchval(
        "SELECT id FROM integrations WHERE provider = $1 AND disabled_at IS NULL ORDER BY created_at LIMIT 1", provider
    )


async def connect(p: Principal, provider: str, review: bool = False, done: bool = False) -> dict:
    """Conecta (ou troca o segredo). O segredo volta só aqui."""
    p.require("admin")
    _provider(provider)
    integrations.require_key()
    current = await _active(provider)
    account = (await integrations.get_integration(p, str(current)))["account"] if current else {}
    secret = secrets.token_urlsafe(32)
    out = await integrations.save_integration(
        p,
        provider,
        PROVIDERS[provider],
        {"secret": secret},
        {"repos": (account or {}).get("repos", {})},
        {"review": review, "done": done},
    )
    return out | {"secret": secret, "webhook_url": webhook_url(provider)}


async def update_settings(p: Principal, integration_id: str, review: bool, done: bool) -> dict:
    p.require("admin")
    row = await integrations.get_integration(p, integration_id)
    if row["provider"] not in PROVIDERS:
        raise KBError("Esta integração não recebe eventos de código.")
    iid = parse_uuid(integration_id, "integration_id")
    async with pool().acquire() as conn, conn.transaction():
        settings = {"review": review, "done": done}
        await conn.execute("UPDATE integrations SET settings = $2 WHERE id = $1", iid, settings)
        await audit(conn, p.actor, "integration.settings", str(iid), provider=row["provider"], **settings)
    return await integrations.get_integration(p, integration_id)


# ---------------------------------------------------------------- leitura dos avisos


def authentic(provider: str, secret: str, body: bytes, headers: Any) -> bool:
    if not secret:
        return False
    if provider == "github":
        sent = headers.get("x-hub-signature-256") or ""
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    else:
        sent, expected = headers.get("x-gitlab-token") or "", secret
    return hmac.compare_digest(sent.encode(), expected.encode())


def _payload(body: bytes, content_type: str) -> dict:
    """JSON, ou o formulário com `payload=` (o padrão do GitHub ao criar o webhook)."""
    try:
        if "x-www-form-urlencoded" in content_type:
            body = parse_qs(body.decode()).get("payload", ["{}"])[0].encode()
        data = json.loads(body or b"{}")
    except ValueError:
        raise KBError("Corpo do webhook inválido.") from None
    if not isinstance(data, dict):
        raise KBError("Corpo do webhook inválido.")
    return data


def _line(text: Any, limit: int = 200) -> str:
    lines = str(text or "").strip().splitlines()
    return " ".join(lines[0].split())[:limit] if lines else ""


def _url(value: Any) -> str:
    url = str(value or "")
    return url if url.startswith(("https://", "http://")) and len(url) <= 500 else ""


def _push_branch(ref: str, default: str | None) -> str | None:
    name = ref.removeprefix("refs/heads/")
    return name if ref.startswith("refs/heads/") and name != default else None


def _commits(items: Any) -> list[tuple[str, str, str]]:
    return [
        (str(c.get("id") or ""), str(c.get("message") or ""), _line((c.get("author") or {}).get("name"), 80))
        for c in (items or [])
    ]


def parse_github(name: str, data: dict) -> Event:
    repo = data.get("repository") or {}
    ev = Event(repo=str(repo.get("full_name") or ""))
    default = repo.get("default_branch")
    if name == "push":
        ev.kind = "push"
        ev.branch = _push_branch(str(data.get("ref") or ""), default)
        ev.commits = _commits(data.get("commits"))
    elif name == "pull_request":
        pr = data.get("pull_request") or {}
        head = pr.get("head") or {}
        action = str(data.get("action") or "")
        if (head.get("repo") or {}).get("full_name") != ev.repo:
            return ev  # fork
        known = {"opened": "opened", "reopened": "reopened", "ready_for_review": "opened", "edited": "edited"}
        ev.action = ("merged" if pr.get("merged") else "closed") if action == "closed" else known.get(action, "")
        ev.kind = "mr" if ev.action else "other"
        ev.branch = head.get("ref") if head.get("ref") != default else None
        ev.ref, ev.title, ev.text = f"PR #{pr.get('number')}", _line(pr.get("title")), str(pr.get("body") or "")
        ev.url, ev.draft = _url(pr.get("html_url")), bool(pr.get("draft"))
    elif name == "workflow_run":
        run = data.get("workflow_run") or {}
        if (run.get("head_repository") or {}).get("full_name") != ev.repo:
            return ev  # fork
        ev.kind = "ci"
        ev.branch = run.get("head_branch") if run.get("head_branch") != default else None
        ev.sha, ev.url = str(run.get("head_sha") or ""), _url(run.get("html_url"))
        # o mesmo workflow roda no push e na PR: são duas execuções, e as duas contam
        ev.run = f"{_line(run.get('name'), 100)} ({run.get('event')})"
        ev.run_id, ev.attempt = int(run.get("id") or 0), int(run.get("run_attempt") or 1)
        finished = run.get("status") == "completed"
        ev.state = _GITHUB_CI.get(str(run.get("conclusion")), "running") if finished else "running"
    return ev


def parse_gitlab(data: dict) -> Event:
    project = data.get("project") or {}
    ev = Event(repo=str(project.get("path_with_namespace") or ""))
    default = project.get("default_branch")
    attrs = data.get("object_attributes") or {}
    kind = data.get("object_kind")
    if kind == "push":
        ev.kind = "push"
        ev.branch = _push_branch(str(data.get("ref") or ""), default)
        ev.commits = _commits(data.get("commits"))
    elif kind == "merge_request":
        if attrs.get("source_project_id") != attrs.get("target_project_id"):
            return ev  # fork
        ev.draft = bool(attrs.get("draft", attrs.get("work_in_progress")))
        known = {"open": "opened", "reopen": "reopened", "update": "edited", "merge": "merged", "close": "closed"}
        ev.action = known.get(str(attrs.get("action") or ""), "")
        if ev.action == "edited" and "draft" in (data.get("changes") or {}) and not ev.draft:
            ev.action = "opened"  # saiu de rascunho
        ev.kind = "mr" if ev.action else "other"
        ev.branch = attrs.get("source_branch") if attrs.get("source_branch") != default else None
        ev.ref, ev.title = f"MR !{attrs.get('iid')}", _line(attrs.get("title"))
        ev.text, ev.url = str(attrs.get("description") or ""), _url(attrs.get("url"))
    elif kind == "pipeline":
        mr = data.get("merge_request") or {}
        fork = mr and mr.get("source_project_id") != mr.get("target_project_id")
        if fork or attrs.get("tag") or attrs.get("source") == "parent_pipeline":
            return ev
        ev.kind = "ci"
        branch = mr.get("source_branch") or attrs.get("ref")
        ev.branch = branch if branch != default else None
        ev.sha, ev.run_id = str(attrs.get("sha") or ""), int(attrs.get("id") or 0)
        ev.run = f"pipeline ({attrs.get('source')})"
        ev.url = _url(attrs.get("url")) or _url(f"{project.get('web_url')}/-/pipelines/{ev.run_id}")
        ev.state = _GITLAB_CI.get(str(attrs.get("status")), "running")
    return ev


# ---------------------------------------------------------------- achar o cartão


def _same_repo(card_repo: str | None, repo: str) -> bool:
    """O campo é livre: "concilium-web-server", "grupo/projeto" ou a URL. Só o nome também vale."""
    mine = re.sub(r"^(https?://|git@)[^/:]+[/:]", "", (card_repo or "").strip().lower()).strip("/").removesuffix(".git")
    full = repo.lower()
    return mine == full or ("/" not in mine and mine == full.rsplit("/", 1)[-1])


async def _by_branch(ev: Event) -> list[str]:
    if not ev.branch:
        return []
    rows = await pool().fetch(
        "SELECT k.id, k.repo FROM cards k JOIN boards b ON b.id = k.board_id "
        "WHERE k.branch = $1 AND k.archived_at IS NULL AND b.archived_at IS NULL ORDER BY k.updated_at DESC",
        ev.branch,
    )
    same = [str(r["id"]) for r in rows if r["repo"] and _same_repo(r["repo"], ev.repo)]
    if same:
        return same
    # sem repositório no cartão: só se não houver dúvida (a branch existe num cartão só)
    return [str(rows[0]["id"])] if len(rows) == 1 and not rows[0]["repo"] else []


async def _by_url(url: str) -> list[str]:
    if not url:
        return []
    rows = await pool().fetch(
        "SELECT k.id FROM cards k JOIN boards b ON b.id = k.board_id "
        "WHERE k.mr_url = $1 AND k.archived_at IS NULL AND b.archived_at IS NULL",
        url,
    )
    return [str(r["id"]) for r in rows]


async def _by_id(text: str) -> list[str]:
    full = list(dict.fromkeys(m.lower() for m in _UUID.findall(text)))[:MAX_CARDS]
    short = list(dict.fromkeys(m.lower() for m in _SHORT.findall(text)))[:MAX_CARDS]
    if not full and not short:
        return []
    rows = await pool().fetch(
        "SELECT k.id FROM cards k JOIN boards b ON b.id = k.board_id "
        "WHERE (k.id = ANY($1::uuid[]) OR left(k.id::text, 8) = ANY($2::text[])) "
        "AND k.archived_at IS NULL AND b.archived_at IS NULL",
        full,
        short,
    )
    return [str(r["id"]) for r in rows]


# ---------------------------------------------------------------- aplicar no cartão


async def _log_once(p: Principal, card_id: str, text: str, kind: str, origin: boards.Origin, key: str = "") -> None:
    """O serviço reenvia avisos e o mesmo commit passa por várias branches: cada fato entra uma vez."""
    seen = await pool().fetchval(
        "SELECT 1 FROM board_events WHERE card_id = $1 AND starts_with(note, $2) LIMIT 1",
        uuid.UUID(card_id),
        key or text,
    )
    if not seen:
        await boards.log_card(p, card_id, text, kind, origin=origin)


async def _apply_push(p: Principal, ev: Event, origin: boards.Origin) -> set[str]:
    by_branch = await _by_branch(ev)
    touched: set[str] = set()
    for sha, message, author in ev.commits[-MAX_COMMITS:]:
        short = sha[:8]
        for card_id in dict.fromkeys([*by_branch, *await _by_id(message)]):
            text = f"{short} {_line(message)}" + (f" ({author})" if author else "")
            await _log_once(p, card_id, text, "commit", origin, key=short)
            touched.add(card_id)
    return touched


async def _apply_mr(p: Principal, ev: Event, options: dict, origin: boards.Origin) -> set[str]:
    found = [*await _by_url(ev.url), *await _by_branch(ev), *await _by_id(f"{ev.title}\n{ev.text}\n{ev.branch or ''}")]
    cards = list(dict.fromkeys(found))[:MAX_CARDS]
    for card_id in cards:
        card = await pool().fetchrow(
            "SELECT k.repo, k.branch, k.mr_url, c.role FROM cards k JOIN board_columns c ON c.id = k.column_id "
            "WHERE k.id = $1",
            uuid.UUID(card_id),
        )
        fill: dict[str, Any] = {}
        if ev.url and (not card["mr_url"] or ev.action in ("opened", "reopened")):
            fill["mr_url"] = ev.url
        if not card["repo"]:
            fill["repo"] = ev.repo
        if not card["branch"] and ev.branch:
            fill["branch"] = ev.branch
        if fill:
            await boards.update_card(p, card_id, origin=origin, **fill)
        verb = {"opened": "aberta", "reopened": "reaberta", "merged": "mergeada", "closed": "fechada sem merge"}
        if ev.action not in verb:
            continue
        text = f"{ev.ref} {verb[ev.action]}: {ev.title}"
        # o cartão guarda uma MR: outra MR que só cita o cartão não pode movê-lo
        current = ev.action in ("opened", "reopened") or card["mr_url"] in (None, ev.url)
        try:
            if options.get("done") and ev.action == "merged" and current and card["role"] != "done":
                await boards.finish_card(p, card_id, text, origin=origin)
                continue
            to_review = ev.action in ("opened", "reopened") and not ev.draft
            if options.get("review") and to_review and card["role"] not in ("review", "done"):
                await boards.submit_card(p, card_id, text, ev.url or None, origin=origin)
                continue
        except KBError as e:  # ex.: quadro sem coluna com esse papel
            logger.info("%s: cartão %s não movido: %s", p.actor, card_id, e)
        await _log_once(p, card_id, text, "mr", origin)
    return set(cards)


async def _ci_summary(card_id: str, ev: Event) -> str | None:
    """Guarda a execução e devolve o resumo do commit ("" se tudo foi pulado). None: aviso velho."""
    cid = uuid.UUID(card_id)
    async with pool().acquire() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM cards WHERE id = $1 FOR UPDATE", cid)
        if await conn.fetchval(
            "SELECT 1 FROM card_ci WHERE card_id = $1 AND repo = $2 AND sha <> $3 AND run_id > $4",
            cid,
            ev.repo,
            ev.sha,
            ev.run_id,
        ):
            return None  # já há execução de um commit mais novo
        await conn.execute("DELETE FROM card_ci WHERE card_id = $1 AND repo = $2 AND sha <> $3", cid, ev.repo, ev.sha)
        # fora de ordem: "rodando" que chega depois do resultado da mesma tentativa não apaga o resultado
        await conn.execute(
            "INSERT INTO card_ci (card_id, repo, name, sha, run_id, attempt, state) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) "
            "ON CONFLICT (card_id, repo, name) DO UPDATE SET run_id = excluded.run_id, attempt = excluded.attempt, "
            "state = excluded.state WHERE card_ci.run_id < excluded.run_id OR (card_ci.run_id = excluded.run_id "
            "AND NOT (excluded.state = 'running' AND card_ci.state <> 'running' "
            "AND COALESCE(card_ci.attempt >= excluded.attempt, false)))",
            cid,
            ev.repo,
            ev.run,
            ev.sha,
            ev.run_id,
            ev.attempt,
            ev.state,
        )
        rows = await conn.fetch("SELECT state FROM card_ci WHERE card_id = $1 AND repo = $2", cid, ev.repo)
    states = {r["state"] for r in rows}
    return next((CI_TEXT[s] for s in ("failed", "running", "canceled", "ok") if s in states), "")


async def _apply_ci(p: Principal, ev: Event, origin: boards.Origin) -> set[str]:
    cards = (await _by_branch(ev))[:MAX_CARDS]
    for card_id in cards:
        status = await _ci_summary(card_id, ev)
        before = await pool().fetchval("SELECT ci_status FROM cards WHERE id = $1", uuid.UUID(card_id))
        if status is None or status == (before or ""):
            continue
        await boards.update_card(p, card_id, ci_status=status, origin=origin)
        if ev.state == "failed":
            await _log_once(p, card_id, f"CI falhou em {ev.sha[:8]}: {ev.run} {ev.url}".strip(), "ci", origin)
    return set(cards)


async def _seen(iid: uuid.UUID, repo: str) -> None:
    await pool().execute(
        "UPDATE integrations SET last_ok_at = now(), last_error = NULL, account = CASE "
        "WHEN $2 = '' OR (NOT COALESCE(account->'repos' ? $2, false) AND (SELECT count(*) FROM "
        "jsonb_object_keys(COALESCE(account->'repos', '{}'))) >= $3) THEN account "
        "ELSE account || jsonb_build_object('repos', COALESCE(account->'repos', '{}') || "
        "jsonb_build_object($2::text, now())) END WHERE id = $1",
        iid,
        repo[:200],
        MAX_REPOS,
    )


async def handle(provider: str, body: bytes, headers: Any) -> dict:
    """Confere a autenticidade e aplica. PermissionDenied: segredo errado; NotFound: não conectado."""
    iid = await _active(_provider(provider))
    if iid is None:
        raise NotFound(f"{PROVIDERS[provider]} não está conectado.")
    creds, info = await integrations.credentials_of(iid)
    if not authentic(provider, creds.get("secret", ""), body, headers):
        raise PermissionDenied("Segredo do webhook inválido.")
    data = _payload(body, headers.get("content-type") or "")
    ev = parse_github(headers.get("x-github-event") or "", data) if provider == "github" else parse_gitlab(data)
    await _seen(iid, ev.repo)
    p = Principal(actor=f"integration:{provider}", scopes=frozenset({"write"}))
    origin = boards.Origin.of(p.actor, None)
    touched: set[str] = set()
    if ev.kind == "push":
        touched = await _apply_push(p, ev, origin)
    elif ev.kind == "mr":
        touched = await _apply_mr(p, ev, info.get("settings") or {}, origin)
    elif ev.kind == "ci":
        touched = await _apply_ci(p, ev, origin)
    return {"event": ev.kind, "cards": len(touched)}
