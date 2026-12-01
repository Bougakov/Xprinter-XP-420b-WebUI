"""To-do lists.

Things 3 copies GitHub-flavoured Markdown: "# Area", "## Project or heading", "- [ ] to-do",
"- [x] done", with notes as indented lines. Plain lines become open to-dos.
"""
import datetime
import re

from . import blocks, markdown

ITEM = re.compile(r"^(\s*)[-*+]\s+\[( |x|X)\]\s?(.*)$")
BULLET = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
HEADING = re.compile(r"^(#{1,6})(?:\s+(.*))?$")  # "##" alone too: a Shortcut item without a project

RU_DAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
RU_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
             "октября", "ноября", "декабря"]


def date_line(text, today=None):
    """Date header in the list's language (Russian if it has Cyrillic, else English)."""
    d = today or datetime.date.today()
    if re.search("[А-Яа-яЁё]", text):
        return f"{RU_DAYS[d.weekday()].capitalize()}, {d.day} {RU_MONTHS[d.month - 1]} {d.year}"
    return d.strftime("%A, %-d %B %Y")


def normalize(text, hide_done=False, skip_empty=True):
    """Things / plain text -> Markdown task list, with filtering."""
    lines, out = text.replace("\r\n", "\n").split("\n"), []
    skip_indent, in_item = None, False
    for line in lines:
        in_item = in_item and bool(line.strip())  # a blank line ends an item's notes
        if skip_indent is not None:  # notes under a hidden done item
            if line.strip() and len(line) - len(line.lstrip()) > skip_indent:
                continue
            skip_indent = None
        m = ITEM.match(line)
        if m:
            if hide_done and m.group(2) in "xX":
                skip_indent = len(m.group(1))
                continue
            out.append(line)
            in_item = True
            continue
        elif HEADING.match(line) or not line.strip():
            out.append(line)
            in_item = False
        elif BULLET.match(line):
            ind, _, rest = BULLET.match(line).groups()
            out.append(f"{ind}- [ ] {rest}")
            in_item = True
        elif line.startswith((" ", "\t")) and in_item:
            out[-1] += "\\"  # CommonMark hard break: the note prints on its own line
            out.append(line)
            continue
        else:
            out.append(f"- [ ] {line.strip()}")
            in_item = True
    out = _merge_headings(out)
    if skip_empty:
        out = _drop_empty_headings(out)
    return "\n".join(out)


def _merge_headings(lines):
    """Shortcuts emit "## Project" before every item: keep a heading only when it changes.
    Headings with no text (an item without a project) are dropped."""
    out, last = [], None
    for line in lines:
        m = HEADING.match(line)
        if m:
            text = (m.group(2) or "").strip()
            if not text:
                continue
            key = (len(m.group(1)), text)
            if key == last:
                continue
            last = key
        out.append(line)
    return out


def _drop_empty_headings(lines):
    """Drop headings with no items below them before the next heading of the same or higher level."""
    keep = [True] * len(lines)
    for i, line in enumerate(lines):
        m = HEADING.match(line)
        if not m:
            continue
        level, has = len(m.group(1)), False
        for nxt in lines[i + 1:]:
            h = HEADING.match(nxt)
            if h and len(h.group(1)) <= level:
                break
            if ITEM.match(nxt):
                has = True
                break
        keep[i] = has
    return [l for l, k in zip(lines, keep) if k]


def render(text, title=None, hide_done=False, skip_empty=True, date=True, mode="auto", today=None):
    md = normalize(text, hide_done, skip_empty)
    head = []
    if title:
        head.append(f"# {title}")
    if date:
        head.append(f"**{date_line(text + (title or ''), today)}**")
    if head:
        md = "\n\n".join(head) + "\n\n" + md
    return blocks.layout(markdown.parse(md), mode)
