# Build v2 — narrower page frame, smaller surah names

All 604 pages rebuilt. Ready to upload: `mushaf_1405.zip` + `mushaf_1405.json` (names match the
current ones, upload to the same URLs). The SVGs themselves are in `pages/`.

Two changes:

1. **Page frame** (`viewBox`) — follows the median line instead of the page's ink box, plus
   `overflow="visible"` so overhanging swashes are not clipped.
2. **Surah names** — 0.8 of their previous size, same position.

The geometry of the regular text is byte-identical to the release — verified on all 604 pages by
comparing every `d=` attribute (surah header blocks excluded from the comparison, since those are
what changed). On pages 001 and 002 the frame stayed as released (their own horizontal pin, no
`overflow` attribute); only the surah header size changed there, and with it the top edge of the
vertical frame.

## The problem

The `viewBox` was built from the extreme ink point of the whole page, and that point was often
one glyph's overhanging swash: on page 556 the ra' tail in «كَافِرٌ» (line 03) reaches 12.3 units
past the text column. The page got cropped to it, which pushed the other 14 lines ~13 units away
from the left edge — the margin you see when opening the SVG.

## How it is done

Page frame = the **median full line**, not the ink box:

```python
vx = statistics.median(full_l)          # full_l / full_r are exact ink edges
vw = statistics.median(full_r) - vx     # of the full (non-centered) lines
```

The frame is deliberately narrower than the content. Ink edges are computed exactly
(`BoundsPen`, curve extrema), not from control points.

So that what sticks out is not cut off, the root `<svg>` carries `overflow`:

```
<svg ... preserveAspectRatio="xMidYMid meet" overflow="visible" style="overflow:visible" ...>
```

By default the root SVG viewport clips its content; this attribute disables the clip, and the
tails paint outward into the host app's own margin. It is given both as a presentation attribute
and as CSS — some renderers read the first, some the second. A renderer that honours neither
simply clips at the frame, i.e. degrades to the behaviour without this attribute, breaking
nothing.

Verified in Chrome via `getComputedStyle`: without the attribute `overflow` = `hidden` and 15 px
out of 300 are cut; with it `overflow` = `visible` and those same 15 px paint outside the frame.

In Figma the same thing is the frame's **Clip content** checkbox — it can be unticked by hand.

Pages 001 and 002 are left without the attribute: their content already sits inside the frame,
so there is no clip to disable.

Centered lines (surah endings), the basmala row and the surah-name row are excluded from the
frame computation — they are short by design.

### Why the median line and not the shortest one

Aligning on the shortest line was tried and does not work. Line edges naturally scatter by 3–6
units, so aligning on the minimum clips real letters:

| rule | width | clip: median / max | lines clipped >2u | pages with damaged letters |
|---|---|---|---|---|
| shortest line | 239.6 | 4.2 / 23.8 | 8 of 15 | 566 |
| shortest, outliers rejected | 239.8 | 4.2 / 13.7 | 7 of 15 | 565 |
| **median line** | 241.8 | 2.3 / 12.1 | **1 of 15** | **63** |

Concretely: on page 454 line 12 is itself 13.4 units shorter than the rest. Aligning on the
minimum drags the frame onto its edge and clips letters on nearly every line. The median is
robust at both ends — it ignores both a genuinely short line and an overhanging tail.

## Surah names — 0.8 of the previous size

`SURAH_NAME_SCALE = 0.8` in `render_mushaf.py`. The factor applies both to the header height
(21.0 → 16.8) and to the gap between the «سورة» icon and the surah name (2.0 → 1.6), so the
figure shrinks uniformly. The header was already centred on `cx` and `ycen`, so its centre stays
put — verified: the factor is exactly 0.800 on both axes, centre shift 0.000.

All 98 pages carrying a surah header are affected, including 001 and 002. The geometry of the
regular text did not change on any of the 604 pages.

Side effect: on 54 pages, where the header was the extreme ink vertically, the frame height
shrank — by at most 4.20 units (1.05%). Frame width did not change anywhere. That is how the
vertical frame works: it follows the ink. On 001/002 this is the only difference from the release
besides the header itself: `viewBox` 103.50 → 105.60 vertically, horizontal unchanged.

## Result (all 604 pages)

| | before | after |
|---|---|---|
| frame width | median 245.97 (241.08 … 255.15) | median 241.85 (237.23 … 245.71) |
| clipped horizontally | — | median 3.10 units (1.3% of width), max 13.87 |
| glyph geometry | — | identical on all 604 pages |

Most is clipped exactly where the overhanging tail was: 556 (12.0 left + 1.8 right), 454
(10.7+1.3), 158 (9.8+1.5), 254 (8.5+1.8). No page's frame got wider than before.

## Checks before uploading

- `unzip -t` — no errors; 604 files at the archive root, order 001…604.
- `001.svg` differs from the released one only by the surah header block and the vertical
  `viewBox`; the text geometry is byte-identical.
- The release version of the script reproduced the published SVGs byte-for-byte (6 pages,
  including 556) — so the only new differences come from the framing change.
- The sha256 of the currently published archive, `70ac33e2…600e5b`, matches its manifest.

New manifest: `052b5c052ab7830d69710bc42bd50a8559694d606a293d7602290062167fa906`,
`122728711` bytes. The hash changes — every user will be offered the scan update.

The archive is packed with pinned file mtimes (`touch -t 202001010000 *.svg` before `zip`), so a
rebuild without changes yields a byte-identical zip and the same hash. That was not the case
before, and rebuilding the same code changed the hash — i.e. broadcast a bogus update. The build
procedure is in the [root README](../README.md).

## Test files

`test_release/` — the same build under the test slot: `mushaf_test.zip` + `mushaf_test.json`
(content byte-identical to `mushaf_1405.zip`; a sha does not depend on the file name). Upload it
to a test release so production is untouched — production is defined by URL, not by content.

`test_overflow/` — seven pages (001, 002, 003, 050, 254, 454, 556) from this same build, to check
in the app whether the renderer honours `overflow`. If the tails paint outside, it works.

`test_overflow/variant_column/` — the same pages with an alternative frame: not the median line
but exactly the text column `[Xl, Xl+M]`, identical for every page of the same parity (244.70 for
odd, 240.90 for even). It gives a strictly uniform text scale across pages, but on some pages it
leaves a gap of up to ~3 units where the lines are shorter than the column. If that variant works
better in the app, rebuilding with it is quick.

## Note on the script

`render_mushaf.py` on disk had `PAD = 2.0` in the general branch, so the script generated
something other than what sits in the published archive (the older variant — the `output/`
folder). `PAD` is now applied only to the pin for pages 1–2, as in the release build, and the
script reproduces the release byte-for-byte.
