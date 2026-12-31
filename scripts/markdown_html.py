"""Render the Markdown used in TOD's documentation to HTML with the standard library.

Covers headings, paragraphs, lists, tables, fenced code, quotes, rules, links,
emphasis and code spans. Raw HTML is shown as text, apart from comments and
empty <a id="..."></a> anchors on their own line. Heading anchors follow GitHub,
so one link works in the repository and on the website.
"""

from html import escape
import re

FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})\s*([\w+-]*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
ANCHOR = re.compile(r'^ {0,3}<a id="([\w-]+)"></a>\s*$')
RULE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
ITEM = re.compile(r"^( {0,3})([-*+]|(\d{1,9})[.)])( {1,4})(?=\S)")
DIVIDER = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def slugify(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "")
    text = re.sub(r"(?<!\w)[*_]+|[*_]+(?!\w)", "", text)
    return re.sub(r"[^\w\- ]", "", text.lower()).strip().replace(" ", "-")


def preformatted(text):
    """Return a code block. Each line is its own element, so a wrapped line can be indented."""
    lines = "".join(f"<span>{escape(line, quote=False)}\n</span>" for line in text.split("\n"))
    return f"<pre><code>{lines}</code></pre>"


class Page:
    """One rendered document. `link` maps each href before it is written."""

    def __init__(self, text, link=lambda href: href):
        self.link = link
        self.headings = []  # (level, anchor, HTML)
        self.seen = {}
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        self.html = self.blocks(text.expandtabs(4).splitlines())

    def inline(self, text):
        kept = []

        def keep(html):
            kept.append(html)
            return f"\0{len(kept) - 1}\0"

        def code(match):
            body = match[2]
            if body.strip() and body[0] == body[-1] == " ":
                body = body[1:-1]
            # Long paths and names may wrap after a separator. Addresses and ports stay whole.
            parts = re.split(r"(?<=[^\s/_.,:=@][/_.,:=@])(?=[^\s\d/_.,:=@])", body) if len(body) > 12 else [body]
            return keep(f"<code>{'<wbr>'.join(escape(p, quote=False) for p in parts)}</code>")

        def anchor(match):
            href = escape(self.link(match[2]))
            return keep(f'<a href="{href}">') + match[1] + keep("</a>")

        text = re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", code, text, flags=re.S)
        text = re.sub(r"\\([\\`*_{}\[\]()#+.!|<>~-])", lambda m: keep(escape(m[1])), text)
        text = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)", anchor, text)
        text = re.sub(
            r"<(https?://[^>\s]+)>|(?<![\w\"(])(https?://[^\s<>\0]*[^\s<>\0.,;:!?)\"'])",
            lambda m: keep(f'<a href="{escape(self.link(m[1] or m[2]))}">{escape(m[1] or m[2])}</a>'),
            text,
        )
        text = escape(text, quote=False)
        text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", text, flags=re.S)
        text = re.sub(r"\*(?=[^\s*])(.+?)(?<=[^\s*])\*", r"<em>\1</em>", text, flags=re.S)
        text = re.sub(r"(?<![\w])_(?=\S)(.+?)(?<=\S)_(?!\w)", r"<em>\1</em>", text, flags=re.S)
        text = re.sub(r"(?<=\s)--(?=\s)", "—", text)
        text = re.sub(r" {2,}\n", "<br>\n", text)
        while "\0" in text:
            text = re.sub(r"\0(\d+)\0", lambda m: kept[int(m[1])], text)
        return text

    def heading(self, level, text):
        anchor = slugify(text)
        count = self.seen.get(anchor, 0)
        self.seen[anchor] = count + 1
        if count:
            anchor = f"{anchor}-{count}"
        html = self.inline(text)
        self.headings.append((level, anchor, html))
        return f'<h{level} id="{anchor}">{html}</h{level}>'

    def table(self, rows):
        def cells(row):
            row = re.sub(r"(?<!\\)\|\s*$", "", row.strip().removeprefix("|"))
            return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)]

        head = cells(rows[0])
        right = [c.endswith(":") and not c.startswith(":") for c in cells(rows[1])]
        number = [' class="number"' if r else "" for r in right]
        out = ['<div class="table" tabindex="0"><table><thead><tr>']
        out += [f'<th scope="col"{n}>{self.inline(c)}</th>' for c, n in zip(head, number)]
        out.append("</tr></thead><tbody>")
        for row in rows[2:]:
            data = (cells(row) + [""] * len(head))[: len(head)]
            out.append("<tr>" + "".join(f"<td{n}>{self.inline(c)}</td>" for c, n in zip(data, number)) + "</tr>")
        return "".join(out) + "</tbody></table></div>"

    def starts_block(self, lines, i):
        line = lines[i]
        item = ITEM.match(line)
        return bool(
            FENCE.match(line)
            or HEADING.match(line)
            or RULE.match(line)
            or ANCHOR.match(line)
            or line.startswith(">")
            or (item and item[3] in (None, "1"))
            or ("|" in line and i + 1 < len(lines) and "|" in lines[i + 1] and DIVIDER.match(lines[i + 1]))
        )

    def items(self, lines, i):
        """Return the list that starts at line i and the first line after it."""
        first = ITEM.match(lines[i])
        ordered, bullets, loose = first[3] is not None, [], False
        while i < len(lines) and (item := ITEM.match(lines[i])) and (item[3] is not None) == ordered:
            if RULE.match(lines[i]):
                break
            indent = item.end()
            body = [lines[i][indent:]]
            i += 1
            while i < len(lines):
                line = lines[i]
                if not line.strip():
                    following = next((n for n in lines[i:] if n.strip()), "")
                    if len(following) - len(following.lstrip()) < indent:
                        break
                    body.append("")
                elif len(line) - len(line.lstrip()) >= indent:
                    body.append(line[indent:])
                elif body[-1].strip() and not self.starts_block(lines, i) and not ITEM.match(line):
                    body.append(line.lstrip())
                else:
                    break
                i += 1
            bullets.append(body)
            after = i
            while after < len(lines) and not lines[after].strip():
                after += 1
            if after > i and after < len(lines) and (n := ITEM.match(lines[after])) and (n[3] is not None) == ordered:
                loose, i = True, after
        tag = "ol" if ordered else "ul"
        start = f' start="{first[3]}"' if ordered and first[3] != "1" else ""
        html = "".join(f"<li>{self.blocks(body, tight=not loose)}</li>\n" for body in bullets)
        return f"<{tag}{start}>\n{html}</{tag}>", i

    def blocks(self, lines, tight=False):
        out, i = [], 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
            elif fence := FENCE.match(line):
                pad, mark, body = len(fence[1]), fence[2], []
                i += 1
                while i < len(lines) and not re.match(rf"^ {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}\s*$", lines[i]):
                    body.append(lines[i][pad:] if not lines[i][:pad].strip() else lines[i])
                    i += 1
                i += 1
                out.append(preformatted("\n".join(body)))
            elif heading := HEADING.match(line):
                out.append(self.heading(len(heading[1]), heading[2]))
                i += 1
            elif target := ANCHOR.match(line):
                self.headings.append((0, target[1], ""))
                out.append(f'<span id="{target[1]}"></span>')
                i += 1
            elif RULE.match(line):
                out.append("<hr>")
                i += 1
            elif line.startswith(">"):
                body = []
                while i < len(lines) and lines[i].startswith(">"):
                    body.append(re.sub(r"^> ?", "", lines[i]))
                    i += 1
                out.append(f"<blockquote>{self.blocks(body)}</blockquote>")
            elif ITEM.match(line):
                html, i = self.items(lines, i)
                out.append(html)
            elif self.starts_block(lines, i):
                rows = []
                while i < len(lines) and "|" in lines[i]:
                    rows.append(lines[i])
                    i += 1
                out.append(self.table(rows))
            else:
                body = [line.lstrip()]
                i += 1
                while i < len(lines) and lines[i].strip() and not self.starts_block(lines, i):
                    body.append(lines[i].lstrip())
                    i += 1
                html = self.inline("\n".join(body))
                out.append(html if tight else f"<p>{html}</p>")
        return "\n".join(out)
