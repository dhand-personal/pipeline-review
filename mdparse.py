"""Parse the markdown that render.py prints into blocks, so the Word and PowerPoint exports carry exactly the
same words and figures as the chat review. Nothing is recomputed here."""
import re


def parse(text):
    """Return a list of blocks: h1, h2, section (a bold-only line), para, bullets, table."""
    blocks, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            i += 1
        elif ln.startswith("# "):
            blocks.append({"t": "h1", "text": ln[2:].strip()}); i += 1
        elif ln.startswith("## "):
            blocks.append({"t": "h2", "text": ln[3:].strip()}); i += 1
        elif re.fullmatch(r"\*\*[^*]+\*\*", ln.strip()):
            blocks.append({"t": "section", "text": ln.strip()[2:-2]}); i += 1
        elif ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")]); i += 1
            align = rows[1] if len(rows) > 1 else []
            right = [bool(re.fullmatch(r":?-+:", a)) for a in align]
            blocks.append({"t": "table", "head": rows[0], "rows": rows[2:], "right": right})
        elif re.match(r"\s*[-*] ", ln):
            items, levels = [], []
            while i < len(lines) and re.match(r"\s*[-*] ", lines[i]):
                levels.append(1 if re.match(r"\s{2,}[-*] ", lines[i]) else 0)
                items.append(re.sub(r"^\s*[-*] ", "", lines[i]).strip()); i += 1
            blocks.append({"t": "bullets", "items": items, "levels": levels})
        else:
            para = [ln.strip()]; i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"\s*(#|\||[-*] |\*\*[^*]+\*\*$)", lines[i]):
                para.append(lines[i].strip()); i += 1
            blocks.append({"t": "para", "text": " ".join(para)})
    return blocks


def runs(text):
    """Split inline **bold** and *italic* into (text, bold, italic) runs."""
    out = []
    for part in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append((part[2:-2], True, False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], False, True))
        else:
            out.append((part, False, False))
    return out


def plain(text):
    return "".join(r[0] for r in runs(text))


def quota_sections(blocks):
    """Group blocks under their h1 title and each h2. Returns (title, [(h2 text, [blocks])]). Blocks before the
    first h2 belong to a section named None."""
    title, secs, cur = None, [], (None, [])
    for b in blocks:
        if b["t"] == "h1":
            title = b["text"]
        elif b["t"] == "h2":
            secs.append(cur); cur = (b["text"], [])
        else:
            cur[1].append(b)
    secs.append(cur)
    return title, [s for s in secs if s[0] is not None or s[1]]
