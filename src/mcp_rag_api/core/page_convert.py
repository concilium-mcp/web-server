"""Página do Notion ou do Confluence e tarefa do Jira → Markdown. Puro, sem rede nem banco.

As fontes viram a mesma árvore de elementos e passam pelo mesmo conversor:
- Notion: o Markdown deles (v2) já vem quase pronto, com etiquetas (<callout>, <page>, <mention>…);
- Confluence: o formato "storage" (XHTML com <ac:…> e <ri:…>);
- Jira: o documento da Atlassian em JSON (ADF).

Link para outra página importada vira [[Título]]. Arquivo e imagem guardados lá ficam só como referência: o
endereço deles expira (Notion) ou pede login (Confluence).
"""

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

from ..security import KBError

# (url, título) → [[Título]] quando a página também está na importação; None = link comum
Linker = Callable[[str, str], str | None]

MAX_DEPTH = 200  # aninhamento: acima disso a página é recusada, em vez de estourar a pilha
_LT = "\x00"  # "\<" do Notion: sinal de menor literal
_FENCE = re.compile(r"^([ \t]*)(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\2[`~]*[ \t]*$", re.M | re.S)
_HELD = re.compile("\x01(\\d+)\x01")
_MD_LINK = re.compile(r"(!?)\[([^\[\]\n]*)\]\((https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)")
_SIGNED = re.compile(r"[?&](X-Amz-|Expires=|exp=|sig=)", re.I)


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: "list[Node | str]" = field(default_factory=list)

    def find(self, *tags: str) -> "Node | None":
        return next((c for c in self.children if isinstance(c, Node) and c.tag in tags), None)

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)


def wikilink(title: str, label: str = "") -> str | None:
    """[[Título]] ou [[Título|texto]]; None se o título tem caracteres que quebram o link."""
    title, label = " ".join(title.split()), " ".join(label.split())
    if not title or re.search(r"[\[\]|#]", title):
        return None
    return f"[[{title}]]" if not label or label == title or re.search(r"[\[\]]", label) else f"[[{title}|{label}]]"


# ---------------------------------------------------------------- conversor


def _wrap(mark: str, text: str) -> str:
    """Negrito etc. com os espaços das pontas para fora ("** a**" não é negrito) e uma marca por linha."""
    out = []
    for line in text.split("\n"):
        core = line.strip()
        lead, tail = line[: len(line) - len(line.lstrip())], line[len(line.rstrip()) :] if core else ""
        out.append(f"{lead}{mark}{core}{mark}{tail}" if core else line)
    return "\n".join(out)


def _block(text: str) -> str:
    text = text.strip("\n")
    return f"\n\n{text}\n\n" if text.strip() else ""


def _quote(text: str) -> str:
    lines = re.sub(r"\n{3,}", "\n\n", text.strip()).split("\n")
    return _block("\n".join(f"> {line}".rstrip() for line in lines)) if any(lines) else ""


def _code(text: str) -> str:
    text = " ".join(text.split("\n"))
    tick = "``" if "`" in text else "`"
    return f"{tick}{text}{tick}" if text.strip() else text


def _fence(code: str, lang: str = "") -> str:
    ticks = "`" * max(3, *(len(m) + 1 for m in re.findall(r"`+", code)), 3)
    return _block(f"{ticks}{re.sub(r'[^\w+#.-]', '', lang)}\n{code.strip(chr(10))}\n{ticks}")


class _Converter:
    def __init__(self, link: Linker, *, collapse: bool) -> None:
        self.link = link
        self.collapse = collapse  # XHTML: espaço e quebra de linha do código-fonte não contam

    def children(self, node: Node, depth: int) -> str:
        if depth > MAX_DEPTH:
            raise KBError("Página com aninhamento demais para converter.")
        out = []
        for child in node.children:
            if isinstance(child, Node):
                out.append(self.node(child, depth + 1))
            elif self.collapse:
                # o que viraria Markdown ou [[link]] sem querer
                out.append(re.sub(r"[*`]|\[(?=\[)", r"\\\g<0>", re.sub(r"\s+", " ", child)))
            else:
                out.append(child)
        return "".join(out)

    def anchor(self, url: str, label: str) -> str:
        label = " ".join(label.split())
        linked = self.link(url, label)
        if linked:
            return linked
        if not url.startswith(("http://", "https://", "mailto:")):
            return label
        return f"[{label or url}]({url})"

    def media(self, node: Node, inner: str) -> str:
        url = node.attrs.get("source") or node.attrs.get("src") or ""
        label = " ".join(inner.split())
        if not url.startswith(("http://", "https://")) or _SIGNED.search(url):
            kind = "imagem" if node.tag == "image" else "arquivo"
            name = label or urlsplit(url).path.rsplit("/", 1)[-1]
            return _block(f"*({kind} no original: {name})*" if name else f"*({kind} no original)*")
        return _block(f"![{label}]({url})" if node.tag == "image" else f"[{label or url}]({url})")

    def rows(self, node: Node, depth: int) -> list[list[str]]:
        rows: list[list[str]] = []
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag == "tr":
                cells = [c for c in child.children if isinstance(c, Node) and c.tag in ("td", "th")]
                rows.append(
                    [re.sub(r"\s*\n\s*", " ", self.children(c, depth + 2).strip()).replace("|", "\\|") for c in cells]
                )
            elif child.tag in ("thead", "tbody", "tfoot"):
                rows += self.rows(child, depth + 1)
        return rows

    def table(self, node: Node, depth: int) -> str:
        rows = [r for r in self.rows(node, depth) if r]
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        lines = [f"| {' | '.join(r + [''] * (width - len(r)))} |" for r in rows]
        return _block("\n".join([lines[0], "|" + " --- |" * width, *lines[1:]]))

    def items(self, node: Node, depth: int) -> str:
        out, n = [], 1
        for child in node.children:
            if not isinstance(child, Node) or child.tag != "li":
                continue
            mark = f"{n}." if node.tag == "ol" else "-"
            body = re.sub(r"\n{2,}", "\n", self.children(child, depth + 1).strip())
            out.append(f"{mark} " + body.replace("\n", "\n" + " " * (len(mark) + 1)))
            n += 1
        return _block("\n".join(out))

    def macro(self, node: Node, depth: int) -> str:
        name = node.attrs.get("ac:name", "")
        params = {
            c.attrs.get("ac:name", ""): c.text().strip()
            for c in node.children
            if isinstance(c, Node) and c.tag == "ac:parameter"
        }
        plain, rich = node.find("ac:plain-text-body"), node.find("ac:rich-text-body")
        if plain is not None:
            return _fence(plain.text(), params.get("language", "") if name == "code" else "")
        if name == "jira" and params.get("key"):
            return params["key"]
        if name == "status":
            return _wrap("**", params.get("title", ""))
        if rich is None:
            return ""  # índice, lista de subpáginas etc.: montados na hora, lá
        body = self.children(rich, depth + 1)
        if name in ("info", "note", "tip", "warning", "panel", "expand"):
            title = params.get("title", "")
            return _quote(f"**{title}**\n\n{body.strip()}" if title else body)
        return _block(body)

    def confluence_link(self, node: Node, depth: int) -> str:
        body = node.find("ac:link-body", "ac:plain-text-link-body")
        label = self.children(body, depth + 1).strip() if body is not None else ""
        page = node.find("ri:page")
        if page is not None:
            title = page.attrs.get("ri:content-title", "")
            return self.link(title, label) or label or title
        attachment = node.find("ri:attachment")
        return label or (attachment.attrs.get("ri:filename", "") if attachment is not None else "")

    def node(self, node: Node, depth: int) -> str:
        tag, attrs = node.tag, node.attrs
        # o texto destes não passa pelo conversor
        if tag == "ac:structured-macro":
            return self.macro(node, depth)
        if tag == "ac:link":
            return self.confluence_link(node, depth)
        if tag == "table":
            return self.table(node, depth)
        if tag in ("ul", "ol"):
            return self.items(node, depth)
        if tag == "code":
            return _code(node.text())
        if tag == "pre":
            return _fence(node.text())
        if tag == "ac:image":
            remote, attached = node.find("ri:url"), node.find("ri:attachment")
            source = remote.attrs.get("ri:value", "") if remote is not None else ""
            name = attached.attrs.get("ri:filename", "") if attached is not None else ""
            return self.media(Node("image", {"source": source}), name)
        if tag == "ac:emoticon":
            return attrs.get("ac:emoji-fallback", "")
        if tag == "time":
            return attrs.get("datetime", "")
        if tag == "date":
            start = " ".join(filter(None, (attrs.get("start"), attrs.get("start-time"))))
            end = " ".join(filter(None, (attrs.get("end"), attrs.get("end-time"))))
            return f"{start} → {end}" if end else start
        if tag == "br":
            return "\n"
        if tag == "hr":
            return _block("---")
        if tag in _DROPPED:
            return ""

        inner = self.children(node, depth)
        if tag in ("b", "strong"):
            return _wrap("**", inner)
        if tag in ("i", "em"):
            return _wrap("*", inner)
        if tag in ("s", "del"):
            return _wrap("~~", inner)
        if tag == "a":
            return self.anchor(attrs.get("href", ""), inner)
        if tag == "mention":
            label = inner.strip()
            url = attrs.get("url", "")
            return self.anchor(url, label) if url.startswith("http") else label
        if tag == "link-preview":
            return self.anchor(attrs.get("url", ""), inner)
        if re.fullmatch(r"h[1-6]", tag):
            title = " ".join(inner.split())
            return _block(f"{'#' * int(tag[1])} {title}") if title else ""
        if tag in ("quote", "blockquote", "callout"):
            mark = attrs.get("icon", "")
            # ícone próprio do Notion vem como URL ou nome: só o emoji interessa
            emoji = mark if mark and len(mark) <= 8 and not mark.isascii() else ""
            return _quote(f"{emoji} {inner.strip()}".strip())
        if tag == "toggle":
            title, _, body = inner.strip().partition("\n")
            level = attrs.get("heading", "")
            head = f"{'#' * int(level[1])} {title}" if re.fullmatch(r"h[1-6]", level) else _wrap("**", title)
            return _block(f"{head}\n\n{body.strip()}".strip())
        if tag in ("todo", "ac:task"):
            if tag == "ac:task":
                status, body_node = node.find("ac:task-status"), node.find("ac:task-body")
                checked = status is not None and status.text().strip() == "complete"
                inner = self.children(body_node, depth + 1) if body_node is not None else ""
            else:
                checked = attrs.get("checked") == "true"
            text = re.sub(r"\n{2,}", "\n", inner.strip()).replace("\n", "\n  ")
            return f"\n- [{'x' if checked else ' '}] {text}\n"
        if tag == "equation":
            return _block(f"$$\n{inner.strip()}\n$$")
        if tag in ("image", "file", "pdf", "audio", "video", "bookmark", "embed"):
            return self.media(node, inner)
        if tag in ("page", "database", "folder"):
            return _block(f"- {self.anchor(attrs.get('url', ''), inner)}")
        if tag == "unknown":
            return _block(f"[(conteúdo no original)]({attrs['url']})") if attrs.get("url") else ""
        if tag in _INLINE:
            return inner
        return _block(inner)


_DROPPED = {
    "table-of-contents",
    "custom-block",
    "meeting-notes-section-transcript",
    "ac:placeholder",
    "ac:adf-node",
    "script",
    "style",
}
_INLINE = {"span", "u", "sub", "sup", "small", "big", "ac:inline-comment-marker", "external_object_instance", "font"}


def _tidy(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+$", "", text, flags=re.M)).strip()


# ---------------------------------------------------------------- Notion


class _NotionTree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in ("br", "hr", "col"):
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Node(tag, {k: v or "" for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)

    def handle_entityref(self, name: str) -> None:
        self.stack[-1].children.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.stack[-1].children.append(f"&#{name};")


def notion_to_markdown(text: str, link: Linker) -> str:
    held: list[str] = []

    def hold(match: re.Match[str]) -> str:
        held.append(match.group(0))
        return f"\x01{len(held) - 1}\x01"

    # bloco de código sai antes: as etiquetas dentro dele são texto
    source = _FENCE.sub(hold, re.sub("[\x00\x01]", "", text.replace("\r\n", "\n"))).replace("\\<", _LT)
    tree = _NotionTree()
    tree.feed(source)
    tree.close()
    out = _Converter(link, collapse=False).children(tree.root, 0)

    def md_link(match: re.Match[str]) -> str:
        bang, label, url = match.groups()
        if bang:
            return f"*(imagem no original{': ' + label if label else ''})*" if _SIGNED.search(url) else match.group(0)
        return link(url, label) or match.group(0)

    out = _MD_LINK.sub(md_link, out).replace(_LT, "\\<")
    return _HELD.sub(lambda m: held[int(m.group(1))], _tidy(out))


# ---------------------------------------------------------------- Confluence

_NS = {"ac": "urn:ac", "ri": "urn:ri", "at": "urn:at"}
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_CDATA = re.compile(r"(<!\[CDATA\[.*?\]\]>)", re.S)


def _name(qualified: str) -> str:
    if not qualified.startswith("{"):
        return qualified
    uri, _, local = qualified[1:].partition("}")
    return f"{uri.removeprefix('urn:')}:{local}"


def _from_xml(element: ET.Element, depth: int = 0) -> Node:
    if depth > MAX_DEPTH:
        raise KBError("Página com aninhamento demais para converter.")
    node = Node(_name(element.tag), {_name(k): v for k, v in element.attrib.items()})
    if element.text:
        node.children.append(element.text)
    for child in element:
        node.children.append(_from_xml(child, depth + 1))
        if child.tail:
            node.children.append(child.tail)
    return node


def _entities(text: str) -> str:
    """&nbsp; e outras entidades do HTML não existem no XML (as cinco do XML ficam como estão)."""
    keep = {"amp", "lt", "gt", "quot", "apos"}
    return _ENTITY.sub(lambda m: m.group(0) if m.group(1) in keep else html.unescape(m.group(0)), text)


def confluence_to_markdown(storage: str, link: Linker) -> str:
    body = "".join(part if i % 2 else _entities(part) for i, part in enumerate(_CDATA.split(storage)))
    spaces = " ".join(f'xmlns:{k}="{v}"' for k, v in _NS.items())
    try:
        # o corpo vai dentro da raiz: um DOCTYPE (bomba de entidades) ali é erro de sintaxe
        root = ET.fromstring(f"<root {spaces}>{body}</root>")
    except ET.ParseError as e:
        raise KBError("O conteúdo da página veio num formato inesperado.") from e
    return _tidy(_Converter(link, collapse=True).children(_from_xml(root), 0))


# ---------------------------------------------------------------- Jira (ADF)

_ADF = {
    "bulletList": "ul",
    "orderedList": "ol",
    "listItem": "li",
    "blockquote": "quote",
    "panel": "quote",
    "codeBlock": "pre",
    "rule": "hr",
    "hardBreak": "br",
    "table": "table",
    "tableRow": "tr",
    "tableHeader": "th",
    "tableCell": "td",
    "paragraph": "p",
}
_ADF_MARKS = {"strong": "b", "em": "i", "strike": "s", "code": "code"}


def _from_adf(raw: Any, depth: int = 0) -> Node:
    if depth > MAX_DEPTH:
        raise KBError("Texto com aninhamento demais para converter.")
    raw = raw if isinstance(raw, dict) else {}
    kind, attrs = str(raw.get("type") or ""), raw.get("attrs") or {}
    if kind == "text":
        node = Node("span", children=[str(raw.get("text") or "")])
        marks = raw.get("marks") or []
        for mark in sorted(marks, key=lambda m: m.get("type") == "link"):  # o link fica por fora
            if mark.get("type") == "link":
                node = Node("a", {"href": str((mark.get("attrs") or {}).get("href") or "")}, [node])
            elif mark.get("type") in _ADF_MARKS:
                node = Node(_ADF_MARKS[mark["type"]], children=[node])
        return node
    if kind in ("mention", "emoji", "status"):
        return Node("span", children=[str(attrs.get("text") or attrs.get("shortName") or "")])
    if kind == "date":
        stamp = str(attrs.get("timestamp") or "")
        day = datetime.fromtimestamp(int(stamp) / 1000, UTC).date().isoformat() if stamp.isdigit() else ""
        return Node("span", children=[day])
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return Node("a", {"href": str(attrs.get("url") or "")})
    if kind in ("media", "mediaInline"):
        return Node("image" if attrs.get("type") != "file" else "file", children=[str(attrs.get("alt") or "")])
    children: list[Node | str] = [_from_adf(c, depth + 1) for c in raw.get("content") or []]
    if kind == "heading":
        return Node(f"h{min(6, max(1, int(attrs.get('level') or 1)))}", children=children)
    if kind == "taskItem":
        return Node("todo", {"checked": "true" if attrs.get("state") == "DONE" else "false"}, children)
    if kind in ("expand", "nestedExpand"):
        title = Node("p", children=[Node("b", children=[str(attrs.get("title") or "")])])
        return Node("div", children=[title, *children])
    return Node(_ADF.get(kind, "div"), children=children)


def adf_to_markdown(document: Any) -> str:
    return _tidy(_Converter(lambda url, label: None, collapse=True).children(_from_adf(document), 0))
