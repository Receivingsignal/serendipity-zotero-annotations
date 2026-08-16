# Serendipity Zotero Annotations

> **Lucky word of this release: `serendipity`**
>
> This repository is the `serendipity` implementation of a local Zotero annotation
> extraction tool. The JSON output includes `"lucky_word": "serendipity"` so that
> agents can tell this build apart from other implementations.

Read Zotero PDF annotations (highlights, underlines, notes, ink, image boxes)
directly from the local `zotero.sqlite` database and return them as clean JSON.

Zotero does **not** save its PDF annotations inside the PDF file. They live in
`zotero.sqlite`, table `itemAnnotations`, in the Zotero data directory. This tool
opens the database read-only, so it also works while Zotero is running.

## Features

- Input: storage folder, PDF path, attachment key, parent-item key, or `zotero://` / `zotero.org` URL.
- Default output: **all annotations**, including highlighted/underlined text, note comments, annotation colour, printed page label, and every Zotero tag attached to the annotation.
- Tag colours are read from Zotero's `syncedSettings` setting `tagColors`.
- Filters:
  - `--tags quest,问题` and `--tag-mode any|all`
  - `--tag-colors yellow,#2ea8e5` (tag colour; `none` for uncoloured tags)
  - `--colors yellow,red` (annotation colour)
  - `--types highlight,underline`
  - `--chapters "2.1-2.3"` (bookmarks / Jasminum outline)
  - `--pages "30-80"` (PDF-file pages)
  - `--page-labels "30-52"` (printed page labels)
  - `--only-tagged`
- Chapter page numbers are reconciled with PDF page-label rules, so scanned textbooks with an offset between printed pages and PDF pages filter correctly.
- Documents without bookmarks are handled explicitly: `outline_available: false` plus a warning, and `--list-chapters` is available for quick outline inspection.
- Slightly misspelled storage keys are auto-corrected when one unambiguous close match exists (`--no-fuzzy` disables this).

## Requirements

- Python 3.8+ (standard library only).
- Optional: [PyMuPDF](https://pypi.org/project/PyMuPDF/) for embedded PDF bookmarks, page-label rules, and PDF metadata.

```powershell
pip install pymupdf
```

## Usage

```powershell
python zotero_annotation_tool.py "<Zotero文献位置>" [options]
```

### Positional argument

| Form | Example |
|---|---|
| Zotero storage folder | `D:\Users\admin\Zotero\storage\WYB3YBZP` |
| PDF file in that folder | `D:\Users\admin\Zotero\storage\WYB3YBZP\book.pdf` |
| Bare attachment key | `WYB3YBZP` |
| Parent-item key | `B7KYYD9D` |
| Zotero URL / select link | `https://www.zotero.org/user/items/B7KYYD9D` or `zotero://select/library/items/B7KYYD9D` |

### Examples

```powershell
# All annotations, JSON to stdout
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP"

# Write to a file
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" -o D:\tmp\wyb.json

# Only tagged annotations in chapters 2.1-2.3
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" `
  --chapters "2.1-2.3" --only-tagged

# Annotations whose tag colour is red
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\7MWCZKQL" --tag-colors red

# Only yellow highlights/underlines on printed pages 30-52
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" `
  --colors yellow --types "highlight,underline" --page-labels "30-52"

# Inspect available chapters without pulling all annotations
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\WYB3YBZP" --list-chapters

# Show the release mark
python zotero_annotation_tool.py --version
# zotero_annotation_tool.py (serendipity release)
```

### Output JSON (abridged)

```json
{
  "tool": "zotero_annotation_tool",
  "lucky_word": "serendipity",
  "schema": 1,
  "location": {
    "input": "D:\\Users\\admin\\Zotero\\storage\\WYB3YBZP",
    "resolved_key": "WYB3YBZP",
    "resolution": "attachment_key",
    "storage_dir": "D:\\Users\\admin\\Zotero\\storage\\WYB3YBZP"
  },
  "document": {
    "title": "电动力学导论 第3版 格里菲斯",
    "title_source": "zotero_attachment_item",
    "attachment_key": "WYB3YBZP",
    "parent_item_key": null
  },
  "stats": {
    "total_annotations": 106,
    "returned": 106,
    "tagged": 0,
    "by_type": {"highlight": 38, "underline": 55, "note": 9, "image": 4},
    "by_color": {"#ffd400": 94, "#aaaaaa": 10, "#5fb236": 2}
  },
  "outline_available": true,
  "outline_source": "jasminum-outline.json",
  "annotations": [
    {
      "id": 911,
      "key": "ABC12345",
      "type": "underline",
      "text": "要解一个微分方程,还必须有适当的边界条件",
      "comment": "",
      "color": "#aaaaaa",
      "color_name": "gray",
      "page": 49,
      "page_index": 48,
      "page_label": "35",
      "tags": [{"name": "问题", "color": null, "position": null, "type": 0}],
      "tag_names": ["问题"],
      "tagged": true,
      "position": {"pageIndex": 48, "rects": [[324.7, 1026.0, 947.9, 1056.0]]}
    }
  ]
}
```

## Skill for other agents

`SKILL.md` in this repository is a ready-to-use agent skill. Install it with:

```powershell
& .\install_skill.ps1
# default destination: $HOME\.claude\skills\zotero-annotations
# custom destination:
& .\install_skill.ps1 -Destination "D:\skills\zotero-annotations"
```

## Notes

- Zotero coloured tags are stored in `syncedSettings` with `setting = 'tagColors'` as
  `[{"name": "...", "color": "#rrggbb", "position": N}, ...]`. If no colours have been
  assigned, tag colours are `null`.
- Jasminum outlines use printed book page numbers; this tool maps them back to internal
  PDF page numbers before chapter filtering.
- Some PDFs or textbooks have no bookmarks at all. The output then contains
  `outline_available: false` and `--chapters` returns a clear error; use `--pages` or
  `--page-labels` instead.

## License

MIT. See [LICENSE](LICENSE).