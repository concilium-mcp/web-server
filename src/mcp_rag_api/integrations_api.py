"""Rotas públicas das integrações: Trello, GitHub, GitLab e Sentry chamam o webhook sem a nossa chave.

Agenda: o segredo é o próprio endereço (core/calendar_feed.py). Sentry: assinatura (core/sentry_events.py).
GitHub e GitLab: segredo gerado ao conectar (core/git_events.py).
Trello (plan-web-37d): a autenticidade vem da assinatura (X-Trello-Webhook = HMAC-SHA1 do corpo + URL com o
segredo da conta conectada). HEAD responde 200: é como o Trello confere a URL ao registrar o webhook.
"""

import logging

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from .core import calendar_feed, git_events, sentry_events, trello
from .security import KBError, NotFound, PermissionDenied

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/integrations", tags=["integrações"])
MAX_BODY = 512 * 1024
MAX_GIT_BODY = 5 * 1024 * 1024  # push com muitos commits passa fácil de 512 KB


@router.head("/trello/webhook/{board_id}")
async def trello_webhook_check(board_id: str) -> Response:
    return Response(status_code=200)


@router.post("/trello/webhook/{board_id}")
async def trello_webhook(board_id: str, request: Request) -> Response:
    body = await request.body()
    if len(body) > MAX_BODY:
        return Response(status_code=413)
    try:
        await trello.handle_webhook(board_id, body, request.headers.get("x-trello-webhook"))
    except NotFound:
        return Response(status_code=410)  # o Trello apaga o webhook ao receber 410
    except KBError as e:
        logger.warning("trello webhook recusado (%s): %s", board_id, e)
        return Response(status_code=401)
    return Response(status_code=200)


@router.get("/calendar/{token}.ics")
async def calendar_ics(token: str) -> Response:
    try:
        text = await calendar_feed.feed(token)
    except (NotFound, KBError):
        return Response(status_code=404)
    headers = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"}
    return Response(text, media_type="text/calendar; charset=utf-8", headers=headers)


async def _webhook(provider: str, request: Request) -> Response:
    body = bytearray()
    async for chunk in request.stream():  # sem chave: não lê além do limite
        body += chunk
        if len(body) > MAX_GIT_BODY:
            return Response(status_code=413)
    try:
        if provider == "sentry":
            return JSONResponse(await sentry_events.handle(bytes(body), request.headers))
        return JSONResponse(await git_events.handle(provider, bytes(body), request.headers))
    except NotFound:
        return Response(status_code=404)
    except PermissionDenied:
        logger.warning("webhook do %s recusado: segredo inválido", provider)
        return Response(status_code=401)
    except KBError as e:
        logger.warning("webhook do %s não aplicado: %s", provider, e)
        return Response(status_code=400)


@router.post("/github/webhook")
async def github_webhook(request: Request) -> Response:
    return await _webhook("github", request)


@router.post("/gitlab/webhook")
async def gitlab_webhook(request: Request) -> Response:
    return await _webhook("gitlab", request)


@router.post("/sentry/webhook")
async def sentry_webhook(request: Request) -> Response:
    return await _webhook("sentry", request)
