"""Página do Notion e do Confluence → Markdown."""

import pytest

from mcp_rag_api.core.page_convert import adf_to_markdown, confluence_to_markdown, notion_to_markdown, wikilink
from mcp_rag_api.security import KBError

ID = "a" * 32


def _notion(text: str) -> str:
    return notion_to_markdown(text, lambda url, label: wikilink("Plano", label) if ID in url else None)


def _conf(text: str) -> str:
    return confluence_to_markdown(text, lambda title, label: wikilink(title, label) if title == "Plano" else None)


def test_wikilink():
    assert wikilink("Plano") == "[[Plano]]"
    assert wikilink("Plano", "o plano") == "[[Plano|o plano]]"
    assert wikilink("Plano [2026]") is None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Um <b>forte </b>e <i>leve</i> e <code>x_y</code>", "Um **forte** e *leve* e `x_y`"),
        ('<p color="red">\nOi\n</p>\n\n<p />\n\nTchau', "Oi\n\nTchau"),
        ('<h2 color="blue">\nTítulo\n</h2>\n\ntexto', "## Título\n\ntexto"),
        ('<callout icon="💡" color="gray_bg">\nDica\n\n- um\n</callout>', "> 💡 Dica\n>\n> - um"),
        ('<toggle heading="h3">\nMais\n\nDentro\n</toggle>', "### Mais\n\nDentro"),
        ("<toggle>\nMais\n\nDentro\n</toggle>", "**Mais**\n\nDentro"),
        ('<todo checked="true" color="green">\nFeito\n</todo>', "- [x] Feito"),
        ("- [ ] aberto\n- [x] pronto", "- [ ] aberto\n- [x] pronto"),
        (f'Ver <mention url="https://www.notion.so/Plano-{ID}">Plano</mention>.', "Ver [[Plano]]."),
        (f'<page url="https://app.notion.com/p/{ID}">\nPlano\n</page>', "- [[Plano]]"),
        (f"[aqui](https://www.notion.so/{ID}?pvs=4)", "[[Plano|aqui]]"),
        ("[site](https://exemplo.com/a_(b))", "[site](https://exemplo.com/a_(b))"),
        ('Com <mention url="user://1">Ana</mention> em <date start="2026-11-02" />', "Com Ana em 2026-11-02"),
        (
            '<file source="https://s3.aws.com/x/contrato.pdf?X-Amz-Signature=1" />',
            "*(arquivo no original: contrato.pdf)*",
        ),
        ("![foto](https://s3.aws.com/a.png?X-Amz-Expires=3600)", "*(imagem no original: foto)*"),
        ("![foto](https://exemplo.com/a.png)", "![foto](https://exemplo.com/a.png)"),
        (
            "<table>\n<tr>\n<td>\nA|B\n</td>\n<td>\n<b>C</b>\n</td>\n</tr>\n<tr><td>1</td></tr>\n</table>",
            "| A\\|B | **C** |\n| --- | --- |\n| 1 |  |",
        ),
        ("a \\<b> c", "a \\<b> c"),
        ("<columns><column>\num\n</column><column>\ndois\n</column></columns>", "um\n\ndois"),
    ],
)
def test_notion(source, expected):
    assert _notion(source) == expected


def test_notion_code_is_untouched():
    code = f'````html\n<b>oi</b>\n```\n<page url="{ID}">x</page>\n````'
    assert _notion(f"antes\n\n{code}\n\n<b>depois</b>") == f"antes\n\n{code}\n\n**depois**"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "<h1>T&iacute;tulo</h1><p>Um&nbsp;<strong>dois</strong>\n  tr&ecirc;s &amp; 4</p>",
            "# Título\n\nUm **dois** três & 4",
        ),
        ("<ul><li>a<ul><li>b</li></ul></li><li><p>c</p></li></ul>", "- a\n  - b\n- c"),
        ("<ol><li>a</li><li>b</li></ol>", "1. a\n2. b"),
        ('<ac:link><ri:page ri:content-title="Plano" /></ac:link>', "[[Plano]]"),
        (
            '<p>Ver <ac:link><ri:page ri:content-title="Plano" /><ac:link-body>este</ac:link-body></ac:link></p>',
            "Ver [[Plano|este]]",
        ),
        ('<ac:link><ri:page ri:content-title="De fora" /></ac:link>', "De fora"),
        (
            '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">py</ac:parameter>'
            "<ac:plain-text-body><![CDATA[if a < b && c > d:\n    x[0] = '&nbsp;']]></ac:plain-text-body>"
            "</ac:structured-macro>",
            "```py\nif a < b && c > d:\n    x[0] = '&nbsp;'\n```",
        ),
        (
            '<ac:structured-macro ac:name="info"><ac:parameter ac:name="title">Aviso</ac:parameter>'
            "<ac:rich-text-body><p>corpo</p></ac:rich-text-body></ac:structured-macro>",
            "> **Aviso**\n>\n> corpo",
        ),
        ('<p>a</p><ac:structured-macro ac:name="toc" /><p>b</p>', "a\n\nb"),
        (
            "<ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>complete</ac:task-status>"
            "<ac:task-body>pagar</ac:task-body></ac:task></ac:task-list>",
            "- [x] pagar",
        ),
        ('<ac:image><ri:attachment ri:filename="foto.png" /></ac:image>', "*(imagem no original: foto.png)*"),
        (
            "<table><tbody><tr><th><p>A</p></th><th>B</th></tr><tr><td>1</td><td><p>x</p><p>y</p></td></tr></tbody></table>",
            "| A | B |\n| --- | --- |\n| 1 | x y |",
        ),
        ("<p>2 * 3 [[nada]] a_b</p>", "2 \\* 3 \\[[nada]] a_b"),
    ],
)
def test_confluence(source, expected):
    assert _conf(source) == expected


def test_confluence_rejects_broken_and_hostile():
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><p>&a;</p>'
    for bad in ("<p>aberto", bomb, "<p>" * 5000 + "</p>" * 5000):
        with pytest.raises(KBError):
            _conf(bad)
    with pytest.raises(KBError):
        _notion("<quote>" * 5000)


def test_jira_document():
    def text(value, *marks):
        return {"type": "text", "text": value, "marks": [{"type": m} if isinstance(m, str) else m for m in marks]}

    def block(kind, *content, **attrs):
        return {"type": kind, "content": list(content), "attrs": attrs}

    link = {"type": "link", "attrs": {"href": "https://exemplo.com"}}
    item = block("listItem", block("paragraph", text("um")), block("bulletList", block("listItem", text("dois"))))
    document = block(
        "doc",
        block("heading", text("Título"), level=2),
        block("paragraph", text("a "), text("b", link, "strong"), block("mention", text="@Ana"), {"type": "hardBreak"}),
        block("orderedList", item),
        block("taskList", block("taskItem", text("x"), state="DONE")),
        block("codeBlock", text("if a < b:\n    pass")),
        block("panel", block("paragraph", text("nota")), panelType="info"),
        block("table", block("tableRow", block("tableHeader", text("H")), block("tableCell", text("1|2")))),
        block("date", timestamp="1767225600000"),
    )
    assert adf_to_markdown(document) == (
        "## Título\n\na [**b**](https://exemplo.com)@Ana\n\n1. um\n   - dois\n\n- [x] x\n\n"
        "```\nif a < b:\n    pass\n```\n\n> nota\n\n| H | 1\\|2 |\n| --- | --- |\n\n2026-01-01"
    )
    assert adf_to_markdown(None) == ""
