---
name: zotero-annotations
description: Read a user's Zotero PDF annotations (highlights, underlines, notes, ink, image boxes) with tags, tag colours, annotation colours and printed page labels from the local Zotero database, and return them as JSON. Use when the user provides a Zotero storage folder (e.g. ...\storage\WYB3YBZP), a PDF file inside such a folder, a Zotero attachment/parent-item key, or a zotero:// URL, and wants the annotations / highlighted text / tagged notes of that document. Supports filtering by tag name, tag colour, annotation colour, chapter/bookmark range, PDF page number, printed page label, and annotation type.
---

# Zotero Annotations Extraction

Use the bundled Python script `zotero_annotation_tool.py` to extract PDF annotations from a local Zotero library. Zotero does **not** save its PDF annotations inside the PDF file; it saves them in the local SQLite database `zotero.sqlite` (table `itemAnnotations`), in the Zotero data directory (e.g. `D:\Users\admin\Zotero`). The script reads the database with a read-only SQLite connection, so it works while Zotero is running.

## Run

```powershell
python <path-to>\zotero_annotation_tool.py <Zotero文献位置> [options]
```

The positional argument may be:

1. Storage folder path: `D:\Users\admin\Zotero\storage\WYB3YBZP`
2. PDF file path inside that folder: `D:\Users\admin\Zotero\storage\WYB3YBZP\xxx.pdf`
3. Bare attachment key: `WYB3YBZP` (auto-discovers the Zotero data dir, or pass `--zotero-dir`)
4. Parent-item key: `B7KYYD9D` (the tool resolves its first PDF attachment)
5. Zotero URL / select link: `https://www.zotero.org/user/items/B7KYYD9D`

A slightly misspelled key (e.g. `WYB3YBZPVP` → `WYB3YBZP`) is auto-corrected when there is one unambiguous close match; disable with `--no-fuzzy`.

## Default behaviour

Without filters, outputs **all annotations** of the document as JSON to stdout. Each annotation includes:

- `type`: `highlight`, `underline`, `note`, `ink`, `image`
- `text`: highlighted/underlined text
- `comment`: note/comment text
- `color` / `color_name`: annotation colour
- `tags`: list of objects `{"name", "color", "position", "type"}` (colour is `null` when the tag has no colour in Zotero)
- `tag_names`: plain list of tag names for convenience
- `tagged`: true/false
- `page`: 1-based PDF-file page; `page_index`: 0-based; `page_label`: printed page label
- `position`: raw Zotero position JSON (`pageIndex`, `rects`)

Top-level fields: `document` (title, creators, fields, tags, pdf_metadata), `attachment`, `parent_item`, `stats`, `warnings`, `filters`, `outline_available`, `outline_source`, `outline_count`, `outline`, `annotations`.

## Common options

| Option | Meaning | Example |
|---|---|---|
| `--output FILE` / `-o FILE` | Write JSON to a file | `-o D:\tmp\ann.json` |
| `--tags T1,T2` | Only annotations carrying these tag names | `--tags "quest,问题"` |
| `--tag-mode any\|all` | With `--tags`: any tag or all tags | `--tag-mode all` |
| `--tag-colors C1,C2` | Only annotations whose **tag** has one of these colours (hex/name/`none`) | `--tag-colors "yellow,#2ea8e5"` |
| `--colors C1,C2` | Only annotations whose **annotation colour** matches | `--colors "yellow,red"` |
| `--only-tagged` | Only annotations that have at least one tag | |
| `--types T1,T2` | Only these annotation types | `--types "highlight,underline"` |
| `--chapters RANGE` | Only annotations inside a PDF bookmark/outline range | `--chapters "1.1"` or `--chapters "2.1-2.3"` |
| `--pages RANGE` | Only annotations on 1-based PDF file pages | `--pages "30-80"` |
| `--page-labels RANGE` | Only annotations whose printed page label matches | `--page-labels "30-52"` |
| `--list-chapters` | Output only document identity + outline, then exit | |
| `--no-outline` | Omit outline from output | |
| `--compact` | Compact JSON | |
| `--zotero-dir DIR` | Zotero data dir containing `zotero.sqlite` | `--zotero-dir "D:\Users\admin\Zotero"` |
| `--no-fuzzy` | Disable key auto-correction | |

Colour names accepted: `yellow`, `lightyellow`, `red`, `gray`/`grey`, `magenta`/`pink`, `green`, `lightgreen`, `purple`/`violet`, `blue`, `orange`, and Chinese names `黄色/红色/灰色/绿色/紫色/蓝色/橙色/粉色`.

## Chapter filtering and documents without bookmarks

- Chapter filters come from `jasminum-outline.json` (Jasminum plugin) first, then from the PDF's embedded bookmarks/outline.
- For textbooks with an offset between PDF pages and printed pages, the script maps chapter page numbers through PDF page-label rules before filtering.
- **Some PDFs/textbooks have no bookmarks at all.** The output then has `outline_available: false`, and `--chapters` prints a clear error. Use `--pages` or `--page-labels` as a fallback.
- Run `--list-chapters` first when you are unsure which chapters exist.

## Examples

```powershell
# All annotations for a document
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP"

# Write JSON to a file
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" -o D:\tmp\wyb.json

# Only tagged annotations in chapter 2.1-2.3
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" --chapters "2.1-2.3" --only-tagged

# Annotations with a red tag, regardless of annotation colour
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\7MWCZKQL" --tag-colors red

# Only yellow highlights/underlines on printed pages 30-52
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" --colors yellow --types "highlight,underline" --page-labels "30-52"

# Inspect available chapters without pulling all annotations
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" --list-chapters
```

## Installation as an agent skill

Copy this folder to the agent's skill directory, e.g.:

```powershell
Copy-Item -Recurse "D:\DSH_workspace\zotero-annotation-tool" "$HOME\.claude\skills\zotero-annotations"
```

or run the bundled installer:

```powershell
powershell -ExecutionPolicy Bypass -File D:\DSH_workspace\zotero-annotation-tool\install_skill.ps1
```

Optional: `pip install pymupdf` gives better PDF bookmarks/page-label extraction. The annotation extraction itself only needs Python's standard library.

## Troubleshooting

- `zotero.sqlite not found`: pass `--zotero-dir <Zotero data directory>`.
- `No Zotero PDF attachment with key ...`: the key does not exist; the error lists the closest keys. Check the key or use the full storage path.
- `This PDF has no bookmarks / outline ...`: use `--pages` or `--page-labels` instead.
- Zotero is running / database is locked: the script already handles this read-only case.
- Tag colour is `null` in output: that tag has no colour assigned in Zotero, or colours were configured but not synced yet. Tag colours are stored in `syncedSettings` setting `tagColors`.