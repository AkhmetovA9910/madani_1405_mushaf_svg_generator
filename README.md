# Mushaf 1405H (QPC V1, 15 lines) — page renderer to SVG

`render_mushaf.py` renders all 604 mushaf pages to SVG from the fonts and layout data kept in
this repository. The result is packed into `mushaf_1405.zip` and published in a GitHub release
next to a `mushaf_1405.json` manifest — the app pulls the scan from there and updates it
without rebuilding the APK.

## Requirements

- Python 3 (tested on 3.14) and `fontTools`:

  ```bash
  python3 -m pip install fonttools
  ```

Nothing else. `cairosvg` + `Pillow` are only needed if you want to preview pages as images —
rendering the SVG itself does not use them.

## Building a release

Three steps, from an empty directory to the pair of files you upload.

```bash
cd /path/to/mushaf1405H

# 1. Render all 604 pages (~1.5-2 minutes)
rm -rf release/pages && mkdir -p release/pages
MUSHAF_OUTDIR=release/pages python3 render_mushaf.py $(seq 1 604)

# 2. Pack. Pages must sit at the ROOT of the archive, so zip runs from inside
#    the pages directory.
#    The touch is mandatory: zip stores file mtimes, and without it TWO BUILDS
#    OF THE VERY SAME PAGES produce different sha256 -> a false update for
#    every user
cd release/pages
touch -t 202001010000 *.svg
ls *.svg | sort | zip -q -X ../mushaf_1405.zip -@
cd ..

# 3. Compute the manifest from the exact file you are going to upload
ZIP=mushaf_1405.zip
SHA=$(shasum -a 256 "$ZIP" | awk '{print $1}')
SIZE=$(stat -f%z "$ZIP")                     # Linux: stat -c%s
printf '{\n  "sha256": "%s",\n  "sizeBytes": %s\n}\n' "$SHA" "$SIZE" > "${ZIP%.zip}.json"
cat "${ZIP%.zip}.json"
```

This produces `release/mushaf_1405.zip` and `release/mushaf_1405.json` — exactly what goes into
the release. The manifest format and naming rules are covered in
[`mushaf-manifest.md`](mushaf-manifest.md) (in Russian).

With no arguments the script renders only pages 1, 3 and 604; with no `MUSHAF_OUTDIR` it writes
to `regenerated/`. To render single pages for a quick check:

```bash
MUSHAF_OUTDIR=/tmp/check python3 render_mushaf.py 556 454 050
```

## Checks before uploading

```bash
# archive is intact and holds exactly 604 files
unzip -tq release/mushaf_1405.zip && unzip -l release/mushaf_1405.zip | tail -2

# the manifest hash matches the archive
shasum -a 256 release/mushaf_1405.zip | awk '{print $1}'
python3 -c "import json;print(json.load(open('release/mushaf_1405.json'))['sha256'])"
```

If a change was supposed to touch only the frame or the headers, confirm the text geometry did
not move — compare every `d=` attribute against the previous build:

```bash
for f in release/pages/*.svg; do p=$(basename $f)
  diff -q <(grep -o ' d="[^"]*"' $f) <(grep -o ' d="[^"]*"' regenerated/$p) >/dev/null \
    || echo "geometry differs: $p"
done
```

Measure page margins from the real ink (`BoundsPen`, curve extrema) or from a raster. Measuring
from Bezier control points is useless: the `viewBox` is built the same way, so such a measurement
always reports zero whether margins exist or not.

## Publishing and how users get the update

- The `<name>.zip` + `<name>.json` pair goes into one release and must differ **only by
  extension**: the app derives the manifest URL from the archive URL by replacing `.zip` → `.json`.
- Production is defined **by URL, not by content**. Uploading to the same address *is* a
  production release. To try a build out, use a separate release and your own pair name (e.g.
  `mushaf_test.zip` / `mushaf_test.json`) — the walkthrough is in
  [`mushaf_test_update/README.md`](mushaf_test_update/README.md) (in Russian).
- An update is detected by a changed `sha256`. Change the archive and the hash only when the data
  genuinely changed, otherwise every user gets a bogus update prompt.
- That is exactly why step 2 has `touch -t 202001010000 *.svg`: zip records file mtimes, so
  without pinning them two builds of the same code yield different `sha256`. With the touch, a
  rebuild without changes produces a **byte-identical archive** — verified, two consecutive runs
  matched. If the hash changed, the pages really did change.
- After an update is applied the app may still show a cached page — verify after restarting it.

## Knobs in the script

| what | where | current |
|---|---|---|
| surah name size | `SURAH_NAME_SCALE` | `0.8` of the original 21.0 height; the factor also applies to the gap between the «سورة» icon and the name, so the figure shrinks about its own centre and does not move |
| page frame | `render_page()` | `viewBox` follows the median full line; the frame is deliberately narrower than the content |
| clipping of what sticks out | `<svg>` header | `overflow="visible"` + `style="overflow:visible"` on pages 3–604 |
| pages 1–2 | `render_page()`, `_surah_name_glyphs()` | frame pinned to the text column (`Xl + PAD`, `M - 2*PAD`), no `overflow` attribute |
| text column | `parity_params()` | odd pages: `M=244.7`, `Xr=290.3`; even pages: `M=240.9`, `Xr=335.2` |
| vertical grid | `LH`, `B1` | line step 27.0, first baseline 89.4 |

Why the frame follows the median line rather than the shortest one: line edges naturally scatter
by 3–6 units, so aligning on the minimum clips letters on 566 pages out of 602. The numbers are
in [`build_v2/README.md`](build_v2/README.md).

## What lives in the repository

| path | what it is |
|---|---|
| `render_mushaf.py` | the whole renderer |
| `QPC_V1_Font/p{N}.ttf` | per-page font data: every word is a single glyph at a PUA codepoint |
| `qpc-v1-glyph-codes-wbw.json` | maps a word (surah:ayah:word) to its glyph codes |
| `pages.csv`, `qpc-v1-15-lines.db` | per-line layout: line type, centering, word range, surah number |
| `surah-name-v4.ttf`, `ligatures.json`, `bismillah.ttf` | ornamental surah names and the basmala |
| `pages_examples/` | three reference pages, used to name diacritics |
| `build_v2/` | write-up of the latest build plus the released manifests |
| `mushaf-manifest.md` | manifest format and publishing rules |

Generated pages (`regenerated/`, `output/`, `release/`) and every `*.zip` stay out of git — the
script rebuilds them. The `*.json` manifests are versioned: they record which `sha256` was
released.
