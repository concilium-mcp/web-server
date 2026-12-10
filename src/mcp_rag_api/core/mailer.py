"""Envio de e-mail por SMTP, sempre com TLS (porta 465, ou STARTTLS nas outras). Usado pelos avisos de saída."""

import asyncio
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from typing import Any

from ..security import KBError

TLS_PORT = 465  # TLS desde o começo; nas outras, STARTTLS
PORTS = (TLS_PORT, 587, 2525, 25)
MAX_RECIPIENTS = 10
TIMEOUT = 20
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_HOST = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def _address(value: str) -> str:
    value = value.strip()
    if len(value) > 254 or not _ADDRESS.fullmatch(value):
        raise KBError(f"E-mail inválido: '{value[:80]}'.")
    return value


def check(host: str, port: int, user: str, password: str, sender: str, to: str) -> dict[str, Any]:
    """Confere o formato e devolve as credenciais como são guardadas."""
    host = host.strip().lower()
    if not _HOST.fullmatch(host):
        raise KBError("Informe o servidor SMTP, como smtp.gmail.com.")
    if port not in PORTS:
        raise KBError(f"Porta inválida. Use {', '.join(str(p) for p in PORTS[:-1])} ou {PORTS[-1]}.")
    if not user.strip() or not password:
        raise KBError("Informe o usuário e a senha do SMTP.")
    recipients = list(dict.fromkeys(_address(x) for x in re.split(r"[,;\s]+", to) if x))
    if not recipients:
        raise KBError("Informe pelo menos um destinatário.")
    if len(recipients) > MAX_RECIPIENTS:
        raise KBError(f"São no máximo {MAX_RECIPIENTS} destinatários.")
    return {
        "host": host,
        "port": port,
        "user": user.strip(),
        "password": password,
        "sender": _address(sender or user),
        "to": recipients,
    }


class _Smtp(smtplib.SMTP):
    """Conecta no IP já conferido. O certificado continua conferido contra o nome do servidor."""

    def __init__(self, host: str, ip: str | None, context: ssl.SSLContext, tls: bool) -> None:
        super().__init__(timeout=TIMEOUT, local_hostname="concilium")
        self._ip, self._context, self._tls = ip, context, tls
        self._host = host  # o nome que o starttls confere

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._ip or host, port), timeout)
        return self._context.wrap_socket(sock, server_hostname=host) if self._tls else sock


def _deliver(creds: dict[str, Any], ip: str | None, message: EmailMessage) -> None:
    host, port = creds["host"], creds["port"]
    context = ssl.create_default_context()
    smtp = _Smtp(host, ip, context, tls=port == TLS_PORT)
    try:
        smtp.connect(host, port)
        if port != TLS_PORT:
            smtp.starttls(context=context)
        smtp.login(creds["user"], creds["password"])
        refused = smtp.send_message(message)
    finally:
        smtp.close()
    if refused:
        raise KBError(f"O servidor de e-mail recusou {len(refused)} destinatário(s).")


async def send(creds: dict[str, Any], ip: str | None, subject: str, text: str) -> None:
    message = EmailMessage()
    message["From"], message["To"] = creds["sender"], ", ".join(creds["to"])
    message["Subject"] = " ".join(subject.split())[:150]
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text)
    # o erro não repete a resposta do servidor: pode trazer o usuário
    try:
        await asyncio.to_thread(_deliver, creds, ip, message)
    except smtplib.SMTPAuthenticationError:
        raise KBError("O servidor de e-mail recusou o usuário ou a senha.") from None
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused):
        raise KBError("O servidor de e-mail recusou o remetente ou o destinatário.") from None
    except smtplib.SMTPNotSupportedError:
        raise KBError("O servidor de e-mail não oferece conexão segura (STARTTLS) ou login nesta porta.") from None
    except ssl.SSLError:
        raise KBError("O certificado ou a porta do servidor de e-mail não confere.") from None
    except TimeoutError:
        raise KBError("O servidor de e-mail não respondeu a tempo.") from None
    except (smtplib.SMTPException, OSError):
        raise KBError("Não consegui enviar pelo servidor de e-mail. Confira o servidor e a porta.") from None
