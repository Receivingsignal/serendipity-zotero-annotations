#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zotero_annotation_tool.py
=========================
Read Zotero PDF annotations (highlights, underlines, notes, ink, image boxes)
straight from the local Zotero SQLite database and return them as JSON.

Zotero stores its PDF annotations in zotero.sqlite (table itemAnnotations),
NOT inside the PDF file itself. This tool reads that database read-only and
therefore also works while Zotero is running.

Typical usage
-------------
    python zotero_annotation_tool.py "D:\\Users\\admin\\Zotero\\storage\\WYB3YBZP"
    python zotero_annotation_tool.py WYB3YBZP --zotero-dir "D:\\Users\\admin\\Zotero"
    python zotero_annotation_tool.py "D:\\...\\7MWCZKQL" --only-tagged
    python zotero_annotation_tool.py "D:\\...\\7MWCZKQL" --tags "quest,问题" --tag-mode any
    python zotero_annotation_tool.py "D:\\...\\7MWCZKQL" --tag-colors "yellow,#2ea8e5"
    python zotero_annotation_tool.py "D:\\...\\7MWCZKQL" --colors "yellow,red"    (annotation colour)
    python zotero_annotation_tool.py "D:\\...\\WYB3YBZP" --chapters "2.1-2.3"
    python zotero_annotation_tool.py "D:\\...\\WYB3YBZP" --pages "30-80"
    python zotero_annotation_tool.py "D:\\...\\WYB3YBZP" --page-labels "30-52"
    python zotero_annotation_tool.py "D:\\...\\WYB3YBZP" --list-chapters
    python zotero_annotation_tool.py "D:\\...\\WYB3YBZP" --output out.json

The positional argument may be a Zotero storage folder, a PDF file inside such
a folder, a bare Zotero item / attachment key, or a Zotero URL / select link.
A slightly misspelled key is auto-corrected when an unambiguous close match
exists (disable with --no-fuzzy).
"""

# Lucky release word used to identify this implementation / release.
LUCKY_WORD = "serendipity"

import argparse
import json
import os
import re
import shutil
import sqlite3
import string
import sys
import tempfile
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ANNOTATION_TYPE_NAMES = {
    0: "unknown",
    1: "highlight",
    2: "note",
    3: "image",
    4: "ink",
    5: "underline",
}

# Zotero PDF-reader palette (also accept English names / common Chinese names).
COLOR_NAMES = {
    "yellow": "#ffd400",
    "yellow2": "#ffff84",
    "lightyellow": "#ffff84",
    "red": "#ff6666",
    "red2": "#ff0000",
    "darkred": "#ff0000",
    "gray": "#aaaaaa",
    "grey": "#aaaaaa",
    "magenta": "#e56eee",
    "pink": "#e56eee",
    "green": "#5fb236",
    "lightgreen": "#8ad1aa",
    "purple": "#a28ae5",
    "violet": "#a28ae5",
    "blue": "#2ea8e5",
    "orange": "#f19837",
    "浅黄": "#ffff84",
    "黄色": "#ffd400",
    "红色": "#ff6666",
    "灰色": "#aaaaaa",
    "绿色": "#5fb236",
    "紫色": "#a28ae5",
    "蓝色": "#2ea8e5",
    "橙色": "#f19837",
    "粉色": "#e56eee",
}

COLOR_HEX_TO_NAME = {
    "#ffd400": "yellow",
    "#ffff84": "light yellow",
    "#ff6666": "red",
    "#ff0000": "dark red",
    "#aaaaaa": "gray",
    "#e56eee": "magenta",
    "#5fb236": "green",
    "#8ad1aa": "light green",
    "#a28ae5": "purple",
    "#2ea8e5": "blue",
    "#f19837": "orange",
}

DEFAULT_ZOTERO_FIELDS = [
    "title",
    "shortTitle",
    "date",
    "DOI",
    "url",
    "abstractNote",
    "publicationTitle",
    "bookTitle",
    "publisher",
    "place",
    "pages",
    "volume",
    "issue",
    "ISBN",
    "numPages",
    "language",
    "libraryCatalog",
    "edition",
]

ATTACHMENT_SELECT = """
SELECT ia.itemID AS attachment_id,
       ia.parentItemID AS parent_item_id,
       ia.linkMode AS link_mode,
       ia.contentType AS content_type,
       ia.path AS path,
       i.key AS item_key,
       i.libraryID AS library_id,
       i.dateAdded AS item_date_added,
       i.dateModified AS item_date_modified
FROM itemAttachments ia
JOIN items i ON i.itemID = ia.itemID
"""

ANNOTATION_SELECT = """
SELECT ia.itemID AS annotation_id,
       ia.parentItemID AS parent_attachment_id,
       ia.type AS type_id,
       ia.authorName AS author_name,
       ia.text AS text,
       ia.comment AS comment,
       ia.color AS color,
       ia.pageLabel AS page_label,
       ia.sortIndex AS sort_index,
       ia.position AS position,
       ia.isExternal AS is_external,
       i.key AS item_key,
       i.libraryID AS library_id,
       i.dateAdded AS item_date_added,
       i.dateModified AS item_date_modified
FROM itemAnnotations ia
JOIN items i ON i.itemID = ia.itemID
"""


# sqlite3.Connection objects do not allow arbitrary attributes or weak
# references, so temporary copy locations are tracked in a plain dict.
_CON_TEMP_DIRS = {}



# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def eprint(*args):
    print(*args, file=sys.stderr)


def die(msg):
    eprint("ERROR: " + msg)
    sys.exit(1)


def normalize_text(s):
    """NFKC-normalize and trim text for robust matching."""
    if s is None:
        return ""
    try:
        return unicodedata.normalize("NFKC", str(s)).strip()
    except Exception:
        return str(s).strip()


def norm_color(c):
    """Normalise a colour to lowercase #rrggbb (alpha, if any, is dropped)."""
    s = normalize_text(c).lower()
    if not s:
        return ""
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 3 and re.fullmatch(r"[0-9a-f]{3}", s):
        s = "".join(ch * 2 for ch in s)
    if re.fullmatch(r"[0-9a-f]{6}([0-9a-f]{2})?", s):
        return "#" + s[:6]
    return "#" + s


def color_to_name(hex_color):
    if not hex_color:
        return None
    return COLOR_HEX_TO_NAME.get(norm_color(hex_color))


def parse_color_list(spec, allow_none=False):
    """Return (normalised_colors, unknown_tokens).

    ``allow_none`` accepts "none" / "无" as an explicit "no colour" entry.
    """
    res = []
    unknown = []
    if not spec:
        return res, unknown
    for part in re.split(r"[,，;；\s]+", spec or ""):
        part = part.strip()
        if not part:
            continue
        key = normalize_text(part).lower()
        if allow_none and key in ("none", "无", "无色", "未着色", "uncolored"):
            res.append(None)
        elif key in COLOR_NAMES:
            res.append(norm_color(COLOR_NAMES[key]))
        elif re.fullmatch(r"#?[0-9a-fA-F]{3}([0-9a-fA-F]{3})?([0-9a-fA-F]{2})?", part):
            res.append(norm_color(part))
        else:
            unknown.append(part)
    return res, unknown


def parse_pages(spec):
    """Parse '30', '30-80', '30-' or '-80' into (start, end), 1-based inclusive."""
    if not spec:
        return None
    s = normalize_text(spec)
    m = re.match(r"^(\d+)?\s*[-~]\s*(\d+)?$", s)
    if m:
        start = int(m.group(1)) if m.group(1) else None
        end = int(m.group(2)) if m.group(2) else None
        if start is None and end is None:
            die(f"Cannot parse --pages value: {spec!r}")
        return (start, end)
    m = re.match(r"^(\d+)$", s)
    if m:
        p = int(m.group(1))
        return (p, p)
    die(f"Cannot parse --pages value: {spec!r} (expected e.g. 30 or 30-80)")


def parse_types(spec):
    if not spec:
        return None
    names = {v: k for k, v in ANNOTATION_TYPE_NAMES.items()}
    res = set()
    for part in re.split(r"[,，;；\s]+", spec):
        part = part.strip().lower()
        if not part:
            continue
        if part.isdigit():
            res.add(int(part))
        elif part in names:
            res.add(names[part])
        else:
            die(f"Unknown annotation type: {part!r}. Valid: {sorted(names)}")
    return res or None


def levenshtein(a, b):
    a = a.upper()
    b = b.upper()
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _to_roman(n, upper=False):
    if n <= 0:
        return str(n)
    vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
            (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
            (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
    out = []
    for v, letters in vals:
        while n >= v:
            out.append(letters)
            n -= v
    s = "".join(out)
    return s.upper() if upper else s


def _to_alpha(n, upper=False):
    if n <= 0:
        return str(n)
    out = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr((ord("A") if upper else ord("a")) + rem))
    return "".join(reversed(out))


def format_page_labels(rules, page_count):
    """Turn PyMuPDF page-label rules into a list of per-page label strings."""
    if not rules or not page_count:
        return None
    labels = []
    for idx in range(page_count):
        rule = None
        for r in rules:
            start = int(r.get("startpage") or 0)
            if idx >= start:
                rule = r
            else:
                break
        if not rule:
            labels.append(str(idx + 1))
            continue
        start = int(rule.get("startpage") or 0)
        num = int(rule.get("firstpagenum") or 1) + (idx - start)
        style = str(rule.get("style") or "D")
        prefix = str(rule.get("prefix") or "")
        if style == "D":
            text = str(num)
        elif style == "R":
            text = _to_roman(num, True)
        elif style == "r":
            text = _to_roman(num, False)
        elif style == "A":
            text = _to_alpha(num, True)
        elif style == "a":
            text = _to_alpha(num, False)
        else:
            text = str(num)
        labels.append(prefix + text)
    return labels


# ---------------------------------------------------------------------------
# Zotero database access
# ---------------------------------------------------------------------------

def open_zotero_db(data_dir):
    if not data_dir:
        die("Zotero data directory not determined; pass --zotero-dir or set ZOTERO_DATA_DIR.")
    db_path = Path(data_dir) / "zotero.sqlite"
    if not db_path.is_file():
        die(f"zotero.sqlite not found under {data_dir}. Pass --zotero-dir to the Zotero data directory.")

    # Preferred path: immutable read-only snapshot. This ignores Zotero's live
    # locks and is safe because we never write.
    uri = db_path.resolve().as_uri() + "?mode=ro&immutable=1"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        con.execute("SELECT COUNT(*) FROM items").fetchone()
        _CON_TEMP_DIRS[con] = None
        return con
    except sqlite3.Error as exc:
        eprint(f"Immutable read failed ({exc}); falling back to a temporary copy of the database.")
        try:
            con.close()
        except Exception:
            pass

    # Last-resort fallback: copy the db and sidecar files to a temp directory.
    tmpdir = tempfile.mkdtemp(prefix="zotero_sqlite_copy_")
    for suffix in ("", "-wal", "-shm", "-journal"):
        src = str(db_path) + suffix
        if os.path.exists(src):
            try:
                shutil.copy2(src, os.path.join(tmpdir, "zotero.sqlite" + suffix))
            except Exception as exc:
                eprint(f"Could not copy {src}: {exc}")
    con = sqlite3.connect(os.path.join(tmpdir, "zotero.sqlite"), timeout=5)
    con.row_factory = sqlite3.Row
    _CON_TEMP_DIRS[con] = tmpdir
    return con


def cleanup_con(con):
    if con is None:
        return
    tmp = _CON_TEMP_DIRS.pop(con, None)
    try:
        con.close()
    except Exception:
        pass
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)


def fetch_attachment(con, key):
    return con.execute(ATTACHMENT_SELECT + " WHERE i.key = ?", (key,)).fetchone()


def fetch_attachment_by_id(con, item_id):
    return con.execute(ATTACHMENT_SELECT + " WHERE ia.itemID = ?", (item_id,)).fetchone()


def query_item(con, key):
    return con.execute(
        """
        SELECT i.itemID AS item_id, i.key AS item_key, i.itemTypeID AS item_type_id,
               i.libraryID AS library_id, i.dateAdded AS date_added,
               i.dateModified AS date_modified, it.typeName AS item_type_name
        FROM items i
        JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
        WHERE i.key = ?
        """,
        (key,),
    ).fetchone()


def child_pdf_attachments(con, parent_item_id):
    return con.execute(
        ATTACHMENT_SELECT
        + """
        WHERE ia.parentItemID = ? AND ia.contentType = 'application/pdf'
        ORDER BY (SELECT COUNT(*) FROM itemAnnotations a WHERE a.parentItemID = ia.itemID) DESC,
                 i.dateAdded ASC
        """,
        (parent_item_id,),
    ).fetchall()


def all_pdf_attachment_keys(con):
    rows = con.execute(
        """
        SELECT i.key FROM itemAttachments ia
        JOIN items i ON i.itemID = ia.itemID
        WHERE ia.contentType = 'application/pdf'
        """
    ).fetchall()
    return [r["key"] for r in rows]


def all_parent_keys_with_pdf(con):
    rows = con.execute(
        """
        SELECT pi.key
        FROM itemAttachments ia
        JOIN items pi ON pi.itemID = ia.parentItemID
        WHERE ia.contentType = 'application/pdf' AND ia.parentItemID IS NOT NULL
        """
    ).fetchall()
    return [r["key"] for r in rows]


def suggest_keys(con, key, limit=5):
    keys = set(all_pdf_attachment_keys(con)) | set(all_parent_keys_with_pdf(con))
    keys.discard(key)
    scored = sorted(keys, key=lambda k: (levenshtein(key, k), k))
    return scored[:limit]


def find_attachment(con, key, storage_dir=None, data_dir=None, warnings=None, allow_fuzzy=True):
    """Return (attachment_row, resolution_note) or (None, None)."""
    if warnings is None:
        warnings = []

    row = fetch_attachment(con, key)
    if row is not None:
        return row, "attachment_key"

    # A regular-item key: resolve its (first) PDF child attachment.
    item = query_item(con, key)
    if item is not None:
        if item["item_type_name"] == "attachment":
            die(f"Zotero item {key} is an attachment but has no itemAttachments row (corrupt DB entry?).")
        children = child_pdf_attachments(con, item["item_id"])
        if not children:
            title = get_item_title(con, item["item_id"])
            die(
                f"Zotero item {key} ({title or 'no title'}) is not a PDF attachment and has no PDF child attachment."
            )
        if len(children) > 1:
            names = [child_key_title(con, c) for c in children]
            warnings.append(
                f"Item {key} has {len(children)} PDF attachments; using the one with the most annotations: "
                + "; ".join(names)
            )
        return children[0], "parent_item_key"

    # Fallback for an existing storage folder whose folder name does not match
    # the attachment key (e.g. manually renamed folder): match by PDF filename.
    if storage_dir and os.path.isdir(storage_dir):
        pdfs = sorted(f for f in os.listdir(storage_dir) if f.lower().endswith(".pdf"))
        if pdfs:
            clauses = []
            params = []
            for pdf in pdfs:
                clauses.append("(ia.path IN (?, ?, ?))")
                params.extend((f"storage:{key}/{pdf}", f"storage:{pdf}", pdf))
            sql = (
                ATTACHMENT_SELECT
                + " WHERE ia.contentType = 'application/pdf' AND ("
                + " OR ".join(clauses)
                + ")"
            )
            rows = con.execute(sql, params).fetchall()
            unique = {}
            for r in rows:
                unique.setdefault(r["item_key"], r)
            if len(unique) == 1:
                return next(iter(unique.values())), "pdf_filename"
            if len(unique) > 1:
                warnings.append(
                    f"Storage folder {storage_dir} contains PDF names matching several Zotero attachments; "
                    "using the first match. Pass the exact storage-key folder instead."
                )
                return next(iter(unique.values())), "pdf_filename"

    if not allow_fuzzy:
        return None, None

    # Fuzzy self-correction for a mistyped key (e.g. WYB3YBZPVP -> WYB3YBZP).
    attachment_keys = sorted(set(all_pdf_attachment_keys(con)))
    best = []
    best_dist = None
    for k in attachment_keys:
        d = levenshtein(key, k)
        if best_dist is None or d < best_dist:
            best = [k]
            best_dist = d
        elif d == best_dist:
            best.append(k)
    if best_dist is not None and best_dist <= 2 and len(best) == 1:
        warnings.append(f"Key {key!r} not found; using closest attachment key {best[0]!r} (distance {best_dist}).")
        return fetch_attachment(con, best[0]), "fuzzy_attachment_key"

    parent_keys = sorted(set(all_parent_keys_with_pdf(con)))
    best = []
    best_dist = None
    for k in parent_keys:
        d = levenshtein(key, k)
        if best_dist is None or d < best_dist:
            best = [k]
            best_dist = d
        elif d == best_dist:
            best.append(k)
    if best_dist is not None and best_dist <= 2 and len(best) == 1:
        warnings.append(f"Key {key!r} not found; using closest parent-item key {best[0]!r} (distance {best_dist}).")
        parent = query_item(con, best[0])
        children = child_pdf_attachments(con, parent["item_id"])
        if children:
            return children[0], "fuzzy_parent_item_key"

    return None, None


def child_key_title(con, row):
    title = get_item_title(con, row["attachment_id"]) or get_item_title(con, row["parent_item_id"])
    return f"{row['item_key']} ({title or 'no title'})"


def get_item_title(con, item_id):
    if item_id is None:
        return None
    row = con.execute(
        """
        SELECT idv.value AS value
        FROM itemData id
        JOIN fields f ON f.fieldID = id.fieldID
        JOIN itemDataValues idv ON idv.valueID = id.valueID
        WHERE id.itemID = ? AND f.fieldName = 'title'
        LIMIT 1
        """,
        (item_id,),
    ).fetchone()
    return (row["value"] or "").strip() if row else None


# ---------------------------------------------------------------------------
# Tags and tag colours
# ---------------------------------------------------------------------------

# Zotero stores coloured-tag definitions in syncedSettings.setting='tagColors'
# as JSON: [{"name": "...", "color": "#rrggbb", "position": N}, ...].
# Newer/future schemas may also have a tags.color column; both are supported.


def get_tag_colors(con):
    by_library = {}
    global_colors = {}

    try:
        rows = con.execute(
            "SELECT libraryID, value FROM syncedSettings WHERE setting = 'tagColors'"
        ).fetchall()
        for r in rows:
            try:
                data = json.loads(r["value"])
            except Exception:
                continue
            lib = r["libraryID"]
            mapping = by_library.setdefault(lib, {})
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                name = normalize_text(entry.get("name"))
                if not name:
                    continue
                color = norm_color(entry.get("color") or "") or None
                mapping[name] = {
                    "name": str(entry.get("name") or "").strip(),
                    "color": color,
                    "position": entry.get("position"),
                }
    except sqlite3.Error:
        pass

    # Future-proofing: if the tags table itself has a color column, use it too.
    try:
        cols = {r["name"] for r in con.execute("PRAGMA table_info(tags)").fetchall()}
        if "color" in cols:
            if "libraryID" in cols:
                rows = con.execute(
                    "SELECT libraryID, name, color FROM tags WHERE color IS NOT NULL AND color != ''"
                ).fetchall()
                for r in rows:
                    mapping = by_library.setdefault(r["libraryID"], {})
                    mapping[normalize_text(r["name"])] = {
                        "name": (r["name"] or "").strip(),
                        "color": norm_color(r["color"]),
                        "position": None,
                    }
            else:
                rows = con.execute(
                    "SELECT name, color FROM tags WHERE color IS NOT NULL AND color != ''"
                ).fetchall()
                for r in rows:
                    global_colors[normalize_text(r["name"])] = {
                        "name": (r["name"] or "").strip(),
                        "color": norm_color(r["color"]),
                        "position": None,
                    }
    except sqlite3.Error:
        pass

    return {"by_library": by_library, "global": global_colors}


def get_tags_map(con, item_ids, tag_colors):
    """Return {itemID: [tag-detail dict]} for the given item IDs."""
    if not item_ids:
        return {}
    tag_map = {int(i): [] for i in item_ids}
    ids = sorted({int(i) for i in item_ids})
    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start : chunk_start + 500]
        placeholders = ",".join("?" * len(chunk))
        rows = con.execute(
            f"""
            SELECT it.itemID AS item_id, t.tagID AS tag_id, t.name AS name,
                   i.libraryID AS library_id, it.type AS item_tag_type
            FROM itemTags it
            JOIN tags t ON t.tagID = it.tagID
            JOIN items i ON i.itemID = it.itemID
            WHERE it.itemID IN ({placeholders})
            ORDER BY t.name
            """,
            chunk,
        ).fetchall()
        for r in rows:
            norm_name = normalize_text(r["name"])
            lib_colors = tag_colors["by_library"].get(r["library_id"], {})
            color_info = lib_colors.get(norm_name) or tag_colors["global"].get(norm_name) or {}
            tag_map.setdefault(int(r["item_id"]), []).append(
                {
                    "name": (r["name"] or "").strip(),
                    "color": color_info.get("color"),
                    "position": color_info.get("position"),
                    "type": r["item_tag_type"],
                }
            )
    for item_id in tag_map:
        tag_map[item_id].sort(
            key=lambda t: (
                t["position"] is None,
                t["position"] if t["position"] is not None else 0,
                normalize_text(t["name"]).lower(),
            )
        )
    return tag_map


# ---------------------------------------------------------------------------
# Item metadata
# ---------------------------------------------------------------------------


def get_item_metadata(con, item_id, tag_colors=None):
    """Title, creators and common fields for a Zotero item."""
    if item_id is None:
        return None

    row = con.execute(
        """
        SELECT i.itemID AS item_id, i.key AS item_key, i.libraryID AS library_id,
               i.dateAdded AS date_added, i.dateModified AS date_modified,
               it.typeName AS item_type_name
        FROM items i
        JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
        WHERE i.itemID = ?
        """,
        (item_id,),
    ).fetchone()
    if row is None:
        return None

    meta = {
        "itemID": row["item_id"],
        "key": row["item_key"],
        "itemType": row["item_type_name"],
        "libraryID": row["library_id"],
        "dateAdded": row["date_added"],
        "dateModified": row["date_modified"],
        "title": None,
        "fields": {},
        "creators": [],
        "tags": [],
        "tag_names": [],
    }

    field_rows = con.execute(
        """
        SELECT f.fieldName, idv.value
        FROM itemData id
        JOIN fields f ON f.fieldID = id.fieldID
        JOIN itemDataValues idv ON idv.valueID = id.valueID
        WHERE id.itemID = ?
        """,
        (item_id,),
    ).fetchall()
    wanted = set(DEFAULT_ZOTERO_FIELDS)
    for r in field_rows:
        if r["fieldName"] in wanted:
            meta["fields"][r["fieldName"]] = r["value"]
    meta["title"] = meta["fields"].get("title")
    for key in ("date", "DOI", "url", "abstractNote", "publicationTitle",
                "bookTitle", "publisher", "numPages", "language"):
        meta[key] = meta["fields"].get(key)

    creator_rows = con.execute(
        """
        SELECT c.firstName, c.lastName, c.fieldMode, ct.creatorType
        FROM itemCreators ic
        JOIN creators c ON c.creatorID = ic.creatorID
        JOIN creatorTypes ct ON ct.creatorTypeID = ic.creatorTypeID
        WHERE ic.itemID = ?
        ORDER BY ic.orderIndex
        """,
        (item_id,),
    ).fetchall()
    creators = []
    for r in creator_rows:
        first = (r["firstName"] or "").strip()
        last = (r["lastName"] or "").strip()
        if r["fieldMode"] == 1:
            name = last or first
        elif first and last:
            name = f"{first} {last}"
        else:
            name = last or first
        if name:
            creators.append({"name": name, "type": r["creatorType"]})
    meta["creators"] = creators

    if tag_colors is not None:
        tags = get_tags_map(con, [item_id], tag_colors).get(int(item_id), [])
        meta["tags"] = tags
        meta["tag_names"] = [t["name"] for t in tags]
    return meta


# ---------------------------------------------------------------------------
# Annotations
# ---------------------------------------------------------------------------


def get_annotations_with_tags(con, attachment_item_id, tag_colors):
    ann_rows = con.execute(
        ANNOTATION_SELECT + " WHERE ia.parentItemID = ? ORDER BY ia.sortIndex, ia.itemID",
        (attachment_item_id,),
    ).fetchall()
    tag_map = get_tags_map(con, [r["annotation_id"] for r in ann_rows], tag_colors)
    return ann_rows, tag_map


def build_annotation_objects(ann_rows, tag_map):
    annotations = []
    for r in ann_rows:
        pos = {}
        if r["position"]:
            try:
                pos = json.loads(r["position"])
            except Exception:
                pos = {}

        page_index = pos.get("pageIndex")
        if page_index is None:
            # sortIndex looks like '00043|000544|01405'; first segment is the
            # 1-based PDF page number, used only as a fallback.
            si = (r["sort_index"] or "").split("|")[0].lstrip("0")
            page_index = int(si) - 1 if si.isdigit() and int(si) > 0 else None
        try:
            page_index = int(page_index)
        except Exception:
            page_index = None
        page_number = page_index + 1 if page_index is not None else None

        page_label = (r["page_label"] or "").strip()
        try:
            page_label_numeric = int(page_label)
        except Exception:
            page_label_numeric = None

        type_id = int(r["type_id"])
        tags = tag_map.get(int(r["annotation_id"]), [])
        color = (r["color"] or "").strip() or None

        annotations.append(
            {
                "id": int(r["annotation_id"]),
                "key": r["item_key"],
                "type_id": type_id,
                "type": ANNOTATION_TYPE_NAMES.get(type_id, f"type_{type_id}"),
                "author_name": (r["author_name"] or "").strip(),
                "text": (r["text"] or "").strip(),
                "comment": (r["comment"] or "").strip(),
                "color": color,
                "color_name": color_to_name(color),
                "page": page_number,
                "page_index": page_index,
                "page_label": page_label,
                "page_label_numeric": page_label_numeric,
                "sort_index": r["sort_index"],
                "tags": tags,
                "tag_names": [t["name"] for t in tags],
                "tagged": bool(tags),
                "is_external": bool(r["is_external"]) if r["is_external"] is not None else None,
                "date_added": r["item_date_added"],
                "date_modified": r["item_date_modified"],
                "position": pos,
            }
        )
    return annotations

# ---------------------------------------------------------------------------
# PDF outline / bookmarks and page information
# ---------------------------------------------------------------------------


def _flatten_outline(entries, level_offset=0):
    flat = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        level = e.get("level", level_offset + 1)
        title = e.get("title", "")
        page = e.get("page")
        try:
            page = int(page)
        except Exception:
            page = None
        if title and page is not None and page >= 1:
            flat.append({"level": int(level), "title": str(title), "page": page})
        children = e.get("children") or []
        if isinstance(children, list):
            flat.extend(_flatten_outline(children, level))
    return flat


def normalize_outline_pages(outline, page_labels):
    """Map outline page numbers that are actually printed page labels to
    internal 1-based PDF page numbers.

    Jasminum outlines commonly use the printed label (e.g. page 15 of the
    book) while annotation positions use the internal PDF page index.  When
    PyMuPDF page-label rules are available, use them to reconcile both.
    """
    if not outline or not page_labels:
        return outline
    label_to_page = {}
    for i, label in enumerate(page_labels, 1):
        key = normalize_text(str(label))
        if key and key not in label_to_page:
            label_to_page[key] = i
    for entry in outline:
        raw_key = normalize_text(str(entry.get("page")))
        if raw_key in label_to_page:
            entry["page_label"] = entry.get("page")
            entry["page"] = label_to_page[raw_key]
    return outline


def get_outline_from_jasminum(storage_dir):
    """Jasminum (Chinese Zotero plugin) often saves a rich outline JSON even
    when the PDF itself has no embedded bookmarks."""
    if not storage_dir:
        return None
    p = os.path.join(storage_dir, "jasminum-outline.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        outline = data.get("outline") if isinstance(data, dict) else data
        flat = _flatten_outline(outline)
        return flat or None
    except Exception:
        return None


def read_pdf_info(pdf_path):
    info = {
        "available": False,
        "page_count": None,
        "page_labels": None,
        "metadata": {},
        "toc": [],
    }
    if not pdf_path:
        return info
    try:
        import fitz  # PyMuPDF
    except Exception:
        return info
    try:
        doc = fitz.open(pdf_path)
        info["available"] = True
        info["page_count"] = int(doc.page_count)
        try:
            rules = doc.get_page_labels()
            labels = format_page_labels(rules, info["page_count"])
            if labels:
                info["page_labels"] = labels
        except Exception:
            pass
        try:
            info["metadata"] = {
                str(k): (str(v) if v is not None else "")
                for k, v in (doc.metadata or {}).items()
            }
        except Exception:
            pass
        flat = []
        for lvl, title, page in doc.get_toc():
            try:
                page = int(page)
            except Exception:
                continue
            if not title or page < 1:
                continue
            label = info["page_labels"][page - 1] if info["page_labels"] and page - 1 < len(info["page_labels"]) else None
            flat.append({"level": int(lvl), "title": str(title), "page": page, "page_label": label})
        info["toc"] = flat
        doc.close()
    except Exception:
        info["available"] = False
    return info


def get_pdf_path(storage_dir, attachment_path, data_dir=None):
    candidates = []
    if attachment_path:
        p = attachment_path
        if p.startswith("storage:"):
            rel = p[len("storage:") :].lstrip("\\/")
            if rel:
                if storage_dir:
                    candidates.append(os.path.join(storage_dir, rel))
                if data_dir:
                    candidates.append(os.path.join(data_dir, "storage", rel))
        elif os.path.isabs(p):
            candidates.append(p)
        elif storage_dir:
            candidates.append(os.path.join(storage_dir, p))
    if storage_dir and os.path.isdir(storage_dir):
        candidates.extend(
            os.path.join(storage_dir, f)
            for f in sorted(os.listdir(storage_dir))
            if f.lower().endswith(".pdf")
        )
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def resolve_chapter_ranges(outline, spec, page_count=None):
    """Return (ranges, matched_entries) for a chapter spec.

    Ranges are inclusive 1-based PDF pages.
    """
    if not outline:
        die(
            "This PDF has no bookmarks / outline (and no jasminum-outline.json), so "
            "--chapters cannot be used. Use --pages <start-end> or --page-labels "
            "<start-end> instead, or use --list-chapters to inspect what is available."
        )
    flat = outline

    def match_index(text):
        t = normalize_text(text)
        if not t:
            return None
        # 1) exact title
        for i, ch in enumerate(flat):
            if normalize_text(ch["title"]) == t:
                return i
        # 2) section-number prefix, e.g. 1.2 / 1.2.3
        m = re.match(r"^(\d+(?:[.．]\d+)*)$", t)
        if m:
            num = m.group(1).replace("．", ".")
            rx = re.compile(
                r"^\s*" + re.escape(num) + r"(?=$|[\s、,，;；:：_\-–—/（(【\[【])",
                re.IGNORECASE,
            )
            for i, ch in enumerate(flat):
                if rx.search(normalize_text(ch["title"])):
                    return i
        # 3) regex, then plain containment
        try:
            rx = re.compile(text, re.IGNORECASE)
        except re.error:
            rx = None
        for i, ch in enumerate(flat):
            ct = normalize_text(ch["title"])
            if rx is not None and rx.search(ct):
                return i
        for i, ch in enumerate(flat):
            ct = normalize_text(ch["title"])
            if t.lower() in ct.lower():
                return i
        return None

    ranges = []
    matched = []
    for part in re.split(r"[,，;；]", spec or ""):
        part = normalize_text(part)
        if not part:
            continue

        range_match = re.match(
            r"^(\d+(?:[.．]\d+)*)?\s*[-~]\s*(\d+(?:[.．]\d+)*)?$", part
        )
        if range_match:
            start_spec = range_match.group(1)
            end_spec = range_match.group(2)
            if not start_spec and not end_spec:
                continue
            start_idx = match_index(start_spec) if start_spec else 0
            end_idx = match_index(end_spec) if end_spec else len(flat) - 1
        else:
            start_idx = match_index(part)
            if start_idx is None:
                available = " | ".join(f"{c['title']} (p.{c['page']})" for c in flat[:40])
                die(
                    f"Chapter {part!r} not found in the PDF outline. "
                    f"Available entries (first 40): {available}"
                )
            end_idx = start_idx

        if start_idx is None or end_idx is None:
            die(f"Chapter spec {part!r} could not be matched against the PDF outline.")
        if start_idx > end_idx:
            start_idx, end_idx = end_idx, start_idx

        start_page = int(flat[start_idx]["page"])
        boundary_level = int(flat[end_idx].get("level", 1))
        last_page = page_count or (int(flat[-1]["page"]) if flat else 100000)
        end_page = last_page
        for j in range(end_idx + 1, len(flat)):
            if int(flat[j].get("level", 1)) <= boundary_level:
                end_page = int(flat[j]["page"]) - 1
                break
        if end_page < start_page:
            end_page = start_page

        ranges.append((start_page, end_page))
        matched.append(
            {
                "spec": part,
                "start": {"title": flat[start_idx]["title"], "page": start_page},
                "end": {"title": flat[end_idx]["title"], "page": int(flat[end_idx]["page"])},
                "page_range": [start_page, end_page],
            }
        )
    return ranges, matched


# ---------------------------------------------------------------------------
# Location / data-directory resolution
# ---------------------------------------------------------------------------


def find_default_data_dir():
    candidates = []

    def add(path):
        if path and os.path.isfile(os.path.join(path, "zotero.sqlite")) and path not in candidates:
            candidates.append(path)

    add(os.environ.get("ZOTERO_DATA_DIR"))
    add(os.path.expanduser("~/Zotero"))

    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            profile_root = os.path.join(appdata, "Zotero", "Zotero", "Profiles")
            if os.path.isdir(profile_root):
                for profile in sorted(os.listdir(profile_root)):
                    add(os.path.join(profile_root, profile, "zotero"))
        username = os.environ.get("USERNAME") or Path.home().name
        for drive in string.ascii_uppercase:
            root = drive + ":\\"
            if os.path.isdir(root):
                add(os.path.join(root, "Users", username, "Zotero"))

    if not candidates:
        return None
    return max(candidates, key=lambda p: os.path.getmtime(os.path.join(p, "zotero.sqlite")))


def _looks_like_path(location):
    s = location.strip()
    return bool(s) and (
        s.startswith("\\\\")
        or s.startswith("/")
        or s.startswith("\\")
        or re.match(r"^[A-Za-z]:[\\/]", s)
        or (("\\" in s or "/" in s) and not re.match(r"^(https?|zotero)://", s, re.IGNORECASE))
    )


def resolve_location(location, zotero_dir):
    """Return (key, data_dir, storage_dir)."""
    loc = os.path.abspath(os.path.expanduser(location))
    data_dir = os.path.abspath(os.path.expanduser(zotero_dir)) if zotero_dir else None
    storage_dir = None
    key = None

    if os.path.isdir(loc):
        if os.path.basename(loc).lower() == "storage":
            die(
                "Pass a document storage subfolder (e.g. ...\\storage\\WYB3YBZP), "
                "not the storage folder itself."
            )
        storage_dir = loc
        key = os.path.basename(loc).upper()
        if not data_dir:
            data_dir = os.path.dirname(os.path.dirname(loc))

    elif os.path.isfile(loc):
        storage_dir = os.path.dirname(loc)
        key = os.path.basename(storage_dir).upper()
        if not data_dir:
            data_dir = os.path.dirname(os.path.dirname(storage_dir))

    else:
        # Path-like but not existing: try to infer the data directory from an
        # existing ...\Zotero\storage ancestor, then fuzzy-match the key later.
        if _looks_like_path(location):
            storage_ancestor = None
            p = os.path.dirname(loc)
            while True:
                if os.path.basename(p).lower() == "storage" and os.path.isdir(p):
                    storage_ancestor = p
                    break
                parent = os.path.dirname(p)
                if parent == p:
                    break
                p = parent
            key = os.path.basename(loc).upper()
            if key.lower().endswith((".PDF", ".EPUB")):
                key = os.path.basename(os.path.dirname(loc)).upper()
            if storage_ancestor:
                if not data_dir:
                    data_dir = os.path.dirname(storage_ancestor)
                storage_dir = loc  # may not exist; fuzzy resolution will fix it
            else:
                storage_dir = None
            if not key:
                key = None
        elif re.search(r"https?://|zotero://", location, re.IGNORECASE):
            matches = re.findall(r"\b[A-Z0-9]{8}\b", location)
            key = matches[-1] if matches else None
        else:
            key = normalize_text(location).upper()

        if not key:
            die(f"Cannot derive a Zotero key from location {location!r}.")
        if not data_dir:
            data_dir = find_default_data_dir()
            if not data_dir:
                die(
                    f"Location {location!r} is not an existing path, so it is treated as a "
                    "Zotero key. I cannot locate zotero.sqlite; pass --zotero-dir "
                    "<Zotero data directory> or set ZOTERO_DATA_DIR."
                )

    return key, data_dir, storage_dir


def clean_pdf_stem(stem):
    """Remove trailing bracketed noise like '(z-library.sk, ...)' from PDF filenames."""
    s = stem.strip()
    for _ in range(5):
        m = re.search(r"[（(][^（）()]*[）)]$", s) or re.search(r"\([^()]*\)$", s)
        if not m:
            break
        candidate = s[: m.start()].strip()
        if not candidate:
            break
        s = candidate
    return s


def build_document(attachment, attach_meta, parent_meta, pdf_path, pdf_metadata, warnings):
    title = None
    source = None
    if parent_meta and parent_meta.get("title"):
        title = parent_meta["title"]
        source = "zotero_parent_item"
    elif attach_meta and attach_meta.get("title"):
        title = attach_meta["title"]
        source = "zotero_attachment_item"
    elif pdf_metadata and pdf_metadata.get("title", "").strip():
        title = pdf_metadata["title"].strip()
        source = "pdf_metadata"
    elif pdf_path:
        title = clean_pdf_stem(Path(pdf_path).stem)
        source = "pdf_filename"

    document = {
        "title": title,
        "title_source": source,
        "attachment_key": attachment["item_key"],
        "parent_item_key": parent_meta.get("key") if parent_meta else None,
        "filename": Path(pdf_path).name if pdf_path else None,
        "pdf_path": pdf_path,
    }
    chosen_meta = parent_meta if (parent_meta and parent_meta.get("title")) else attach_meta
    if chosen_meta:
        document["item_type"] = chosen_meta.get("itemType")
        document["creators"] = chosen_meta.get("creators", [])
        document["fields"] = chosen_meta.get("fields", {})
        document["tags"] = chosen_meta.get("tags", [])
        document["tag_names"] = chosen_meta.get("tag_names", [])
    else:
        document["item_type"] = "attachment"
        document["creators"] = []
        document["fields"] = {}
        document["tags"] = []
        document["tag_names"] = []
    if pdf_metadata:
        document["pdf_metadata"] = {
            "title": pdf_metadata.get("title", ""),
            "author": pdf_metadata.get("author", ""),
            "subject": pdf_metadata.get("subject", ""),
        }
    return document


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


def parse_label_spec(spec):
    """Parse --page-labels into a list of ('eq', text) / ('range', lo, hi)."""
    if not spec:
        return []
    filters = []
    for part in re.split(r"[,，;；]", spec):
        part = normalize_text(part)
        if not part:
            continue
        m = re.match(r"^(\d+)\s*[-~]\s*(\d+)$", part)
        if m:
            filters.append(("range", int(m.group(1)), int(m.group(2))))
        else:
            filters.append(("eq", part))
    return filters


def label_matches(annotation, label_filters):
    if not label_filters:
        return True
    num = annotation.get("page_label_numeric")
    raw = normalize_text(annotation.get("page_label") or "")
    for filt in label_filters:
        kind = filt[0]
        if kind == "range":
            if num is not None and filt[1] <= num <= filt[2]:
                return True
        elif kind == "eq":
            text = filt[1]
            if text.isdigit():
                if num is not None and num == int(text):
                    return True
                if raw == text:
                    return True
            elif raw == text:
                return True
    return False

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Extract Zotero PDF annotations (with tags, colours and highlighted text) as JSON.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s ({LUCKY_WORD} release)",
    )
    parser.add_argument(
        "location",
        help=(
            "Zotero storage folder (e.g. D:\\...\\storage\\WYB3YBZP), a PDF file inside such "
            "a folder, a bare Zotero attachment/item key, or a zotero:// URL."
        ),
    )
    parser.add_argument(
        "--zotero-dir",
        "--data-dir",
        dest="zotero_dir",
        default=None,
        help="Zotero data directory containing zotero.sqlite (auto-detected for storage paths).",
    )
    parser.add_argument("--output", "-o", default=None, help="Write JSON to this file instead of stdout.")
    parser.add_argument("--compact", action="store_true", help="Compact JSON (no indentation).")

    parser.add_argument(
        "--tags",
        default=None,
        help="Only return annotations carrying these tag names (comma / semicolon separated).",
    )
    parser.add_argument(
        "--tag-mode",
        choices=["any", "all"],
        default="any",
        help="With --tags: 'any' = annotation has at least one of the given tags; 'all' = has all of them.",
    )
    parser.add_argument(
        "--tag-colors",
        "--tag-colours",
        default=None,
        help="Only return annotations that have a tag with one of these tag colours (hex/name, or 'none').",
    )
    parser.add_argument(
        "--only-tagged",
        action="store_true",
        help="Only return annotations that have at least one tag.",
    )
    parser.add_argument(
        "--colors",
        "--colours",
        "--annotation-colors",
        dest="colors",
        default=None,
        help="Only return annotations whose annotation colour is one of these (hex/name).",
    )
    parser.add_argument(
        "--types",
        default=None,
        help="Only return these annotation types (e.g. '1,5' or 'highlight,underline').",
    )
    parser.add_argument(
        "--pages",
        default=None,
        help="Only return annotations on these PDF file pages, 1-based (e.g. '30' or '30-80').",
    )
    parser.add_argument(
        "--page-labels",
        default=None,
        help="Only return annotations whose printed page label matches (e.g. '30-52' or 'xii').",
    )
    parser.add_argument(
        "--chapters",
        default=None,
        help="Only return annotations in the given outline range (e.g. '1.1' or '1.1-1.3' or a title regex).",
    )
    parser.add_argument(
        "--no-outline",
        action="store_true",
        help="Do not include the PDF outline/bookmarks in the output.",
    )
    parser.add_argument(
        "--list-chapters",
        "--outline-only",
        dest="list_chapters",
        action="store_true",
        help="Print only the document identity and outline/bookmark list, then exit.",
    )
    parser.add_argument(
        "--no-fuzzy",
        "--strict-key",
        dest="no_fuzzy",
        action="store_true",
        help="Do not auto-correct slightly misspelled Zotero keys.",
    )
    args = parser.parse_args()

    key, data_dir, storage_dir = resolve_location(args.location, args.zotero_dir)
    warnings = []

    eprint(f"Reading Zotero DB: {data_dir}")
    con = None
    try:
        con = open_zotero_db(data_dir)
        attachment, resolution_note = find_attachment(
            con,
            key,
            storage_dir=storage_dir if storage_dir and os.path.isdir(storage_dir) else None,
            data_dir=data_dir,
            warnings=warnings,
            allow_fuzzy=not args.no_fuzzy,
        )
        if attachment is None:
            suggestions = suggest_keys(con, key)
            hint = ""
            if suggestions:
                hint = " Closest keys in this Zotero library: " + ", ".join(suggestions)
            die(
                f"No Zotero PDF attachment with key {key!r} found in {data_dir}\\zotero.sqlite.{hint}"
            )

        actual_key = attachment["item_key"]
        if resolution_note in ("fuzzy_attachment_key", "fuzzy_parent_item_key"):
            key = actual_key
        if not storage_dir or not os.path.isdir(storage_dir):
            candidate = os.path.join(data_dir, "storage", actual_key)
            storage_dir = candidate if os.path.isdir(candidate) else None

        tag_colors = get_tag_colors(con)
        attach_meta = get_item_metadata(con, attachment["attachment_id"], tag_colors)
        parent_meta = get_item_metadata(con, attachment["parent_item_id"], tag_colors)

        pdf_path = get_pdf_path(storage_dir, attachment["path"], data_dir=data_dir)
        pdf_info = read_pdf_info(pdf_path)

        document = build_document(
            attachment, attach_meta, parent_meta, pdf_path, pdf_info["metadata"], warnings
        )

        outline = get_outline_from_jasminum(storage_dir) if storage_dir else None
        outline_source = "jasminum-outline.json" if outline else None
        if outline:
            outline = normalize_outline_pages(outline, pdf_info.get("page_labels"))
        if not outline and pdf_info["toc"]:
            outline = pdf_info["toc"]
            outline_source = "pdf-bookmarks"
        if not outline:
            outline_source = None
            warnings.append(
                "This document has no PDF bookmarks / outline and no jasminum-outline.json; "
                "chapter filters are unavailable. Use --pages or --page-labels instead."
            )

        page_count = pdf_info.get("page_count")

        if args.list_chapters:
            result = {
                "tool": "zotero_annotation_tool",
                "lucky_word": LUCKY_WORD,
                "mode": "list-chapters",
                "document": document,
                "zotero_dir": data_dir,
                "page_count": page_count,
                "outline_available": bool(outline),
                "outline_source": outline_source,
                "outline_count": len(outline or []),
                "outline": outline or [],
                "warnings": warnings,
            }
            json_text = json.dumps(
                result, ensure_ascii=False, indent=None if args.compact else 2, default=str
            )
            if args.output:
                out_path = os.path.abspath(os.path.expanduser(args.output))
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(json_text)
                eprint(f"Wrote outline ({len(outline or [])} entries) to {out_path}")
            else:
                print(json_text)
            return

        ann_rows, tag_map = get_annotations_with_tags(con, attachment["attachment_id"], tag_colors)
        all_annotations = build_annotation_objects(ann_rows, tag_map)

        # ---- filters ------------------------------------------------------
        filtered = all_annotations
        applied = []

        if args.types:
            type_ids = parse_types(args.types)
            filtered = [a for a in filtered if a["type_id"] in type_ids]
            applied.append({"types": sorted(type_ids)})

        if args.tags:
            wanted_tags = [normalize_text(t) for t in re.split(r"[,，;；]", args.tags) if normalize_text(t)]
            available_names = {normalize_text(t["name"]) for a in all_annotations for t in a["tags"]}
            missing = [t for t in wanted_tags if t not in available_names]
            if missing:
                warnings.append(f"These requested tags are not present on any annotation: {', '.join(missing)}")
            if args.tag_mode == "all":
                filtered = [
                    a
                    for a in filtered
                    if set(wanted_tags) <= {normalize_text(t["name"]) for t in a["tags"]}
                ]
            else:
                filtered = [
                    a
                    for a in filtered
                    if set(wanted_tags) & {normalize_text(t["name"]) for t in a["tags"]}
                ]
            applied.append({"tags": wanted_tags, "mode": args.tag_mode})

        if args.only_tagged:
            filtered = [a for a in filtered if a["tagged"]]
            applied.append({"only_tagged": True})

        if args.tag_colors:
            wanted_tag_colors, unknown = parse_color_list(args.tag_colors, allow_none=True)
            if unknown:
                warnings.append(f"Unknown tag colour names ignored: {', '.join(unknown)}")

            def has_wanted_tag_color(a):
                for tag in a["tags"]:
                    tag_hex = norm_color(tag["color"]) if tag["color"] else None
                    if tag_hex in wanted_tag_colors:
                        return True
                return False

            filtered = [a for a in filtered if has_wanted_tag_color(a)]
            applied.append(
                {
                    "tag_colors": [c if c else "none" for c in wanted_tag_colors],
                }
            )

        if args.colors:
            wanted_colors, unknown = parse_color_list(args.colors)
            if unknown:
                warnings.append(f"Unknown annotation colour names ignored: {', '.join(unknown)}")
            filtered = [
                a for a in filtered if a["color"] and norm_color(a["color"]) in wanted_colors
            ]
            applied.append({"colors": wanted_colors})

        if args.pages:
            page_range = parse_pages(args.pages)
            lo, hi = page_range
            if lo is None:
                lo = 1
            if hi is None:
                hi = page_count or max((a["page"] for a in all_annotations if a["page"]), default=100000)
            filtered = [
                a for a in filtered if a["page"] is not None and lo <= a["page"] <= hi
            ]
            applied.append({"pages": [lo, hi]})

        if args.page_labels:
            label_filters = parse_label_spec(args.page_labels)
            filtered = [a for a in filtered if label_matches(a, label_filters)]
            applied.append({"page_labels": args.page_labels})

        if args.chapters:
            chapter_ranges, chapter_matches = resolve_chapter_ranges(
                outline, args.chapters, page_count
            )
            filtered = [
                a
                for a in filtered
                if a["page"] is not None and any(lo <= a["page"] <= hi for lo, hi in chapter_ranges)
            ]
            applied.append({"chapters": args.chapters, "matched": chapter_matches})

        # ---- stats --------------------------------------------------------
        stats = {
            "total_annotations": len(all_annotations),
            "returned": len(filtered),
            "tagged": sum(1 for a in filtered if a["tagged"]),
            "with_text": sum(1 for a in filtered if a["text"]),
            "with_comment": sum(1 for a in filtered if a["comment"]),
            "by_type": {},
            "by_color": {},
            "tags": {},
            "tag_colors": {},
        }
        for a in filtered:
            stats["by_type"][a["type"]] = stats["by_type"].get(a["type"], 0) + 1
            c = a["color"] or "none"
            stats["by_color"][c] = stats["by_color"].get(c, 0) + 1
            for t in a["tags"]:
                stats["tags"][t["name"]] = stats["tags"].get(t["name"], 0) + 1
                tc = norm_color(t["color"]) if t["color"] else "none"
                stats["tag_colors"][tc] = stats["tag_colors"].get(tc, 0) + 1

        result = {
            "tool": "zotero_annotation_tool",
            "lucky_word": LUCKY_WORD,
            "schema": 1,
            "location": {
                "input": args.location,
                "resolved_key": actual_key,
                "resolution": resolution_note,
                "storage_dir": storage_dir,
            },
            "zotero_dir": data_dir,
            "document": document,
            "attachment": {
                "itemID": attachment["attachment_id"],
                "key": attachment["item_key"],
                "parentItemID": attachment["parent_item_id"],
                "contentType": attachment["content_type"],
                "linkMode": attachment["link_mode"],
                "path": attachment["path"],
                "pdf_file": pdf_path,
                "page_count": page_count,
                "date_added": attachment["item_date_added"],
                "date_modified": attachment["item_date_modified"],
            },
            "parent_item": parent_meta,
            "warnings": warnings,
            "filters": applied,
            "stats": stats,
        }
        if not args.no_outline:
            result["outline_available"] = bool(outline)
            result["outline_source"] = outline_source
            result["outline_count"] = len(outline or [])
            result["outline"] = outline or []

        result["annotations"] = filtered

        json_text = json.dumps(
            result,
            ensure_ascii=False,
            indent=None if args.compact else 2,
            default=str,
        )

        if args.output:
            out_path = os.path.abspath(os.path.expanduser(args.output))
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(json_text)
            eprint(f"Wrote {len(filtered)} annotations to {out_path}")
        else:
            print(json_text)
    finally:
        cleanup_con(con)


if __name__ == "__main__":
    main()