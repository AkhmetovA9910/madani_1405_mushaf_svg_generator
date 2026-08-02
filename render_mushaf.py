#!/usr/bin/env python3
"""
Mushaf (QPC V1, 1405 print, 15 lines) page -> SVG renderer.

Renders Quran pages as SVG matching the structure/visuals of pages_examples/.

DATA SOURCES (provided):
  - QPC_V1_Font/p{N}.ttf : per-page font. Each Quran *word* (incl. ayah-end
    markers) is ONE glyph addressed by a PUA codepoint.
  - qpc-v1-glyph-codes-wbw.json : maps word location (surah:ayah:word) and a
    global integer id -> the PUA glyph code(s) ('text') used for that word.
  - pages.csv / qpc-v1-15-lines.db : per-line layout (type, centering,
    first/last word id, surah number).
  - surah-name-v4.ttf (+ligatures.json) : ornamental surah-name glyphs.
  - bismillah.ttf : single basmala ligature glyph (U+FDFD).

IMPORTANT LIMITATION ("geometry without text"):
  The provided data contains NO Arabic letter text per word -- only PUA glyph
  codes. Therefore data-hafs / data-imlaey and the *linguistically correct*
  per-letter ligature splits CANNOT be reproduced.  We instead decompose each
  word glyph GEOMETRICALLY: separate floating marks (diacritics / i'jam dots)
  from the base body, group base contours into ligatures by stroke overlap,
  and name diacritics heuristically (optionally aided by a shape library
  harvested from the 3 example pages). This is best-effort and will not always
  equal the true joining-cluster structure.
"""
import json, csv, os, sys, math, re, statistics
from collections import defaultdict
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.boundsPen import ControlBoundsPen, BoundsPen
from fontTools.pens.transformPen import TransformPen
from fontTools.misc.transform import Identity

ROOT = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- data load
def load_data():
    gc = json.load(open(f"{ROOT}/qpc-v1-glyph-codes-wbw.json"))
    byid = {int(v['id']): v for v in gc.values()}
    rows = [r for r in csv.DictReader(open(f"{ROOT}/pages.csv"))]
    pages = defaultdict(list)
    for r in rows:
        pages[int(r['page_number'])].append(r)
    # ayah -> max word index (to detect end-of-ayah markers)
    ayah_max = defaultdict(int)
    for v in gc.values():
        k = (v['surah'], v['ayah'])
        ayah_max[k] = max(ayah_max[k], int(v['word']))
    return byid, pages, ayah_max

BYID, PAGES, AYAH_MAX = load_data()

# ---------------------------------------------------------------- geometry
LH = 27.0          # line height (global grid)
B1 = 89.4          # baseline of line 1
PAD = 2.0
BASMALA_BOX_H = 28.0   # basmala line-box height; glyph is vertically centred in it
# Size of the ornamental surah header relative to its original 21u height. The
# header is centred on (cx, ycen) both before and after, and its internal gap
# scales too, so this is a uniform scale about the figure's own centre -- the
# header keeps its position on the line.
SURAH_NAME_SCALE = 0.8

def parity_params(page):
    odd = (page % 2 == 1)
    M  = 244.7 if odd else 240.9     # text measure
    Xr = 290.3 if odd else 335.2     # right margin (RTL start)
    Xl = Xr - M
    return M, Xr, Xl

def baseline_for(page, line):
    return B1 + (line - 1) * LH

# ---------------------------------------------------------------- font cache
_FONTS = {}
def page_font(page):
    if page not in _FONTS:
        f = TTFont(f"{ROOT}/QPC_V1_Font/p{page}.ttf")
        _FONTS[page] = (f, f.getGlyphSet(), f.getBestCmap(), f['head'].unitsPerEm)
    return _FONTS[page]

# ---------------------------------------------------------------- contours
def glyph_contours(gs, gname):
    """Return list of contours; each = dict(points(on-curve approx via record),
    bbox, area, centroid, recording)."""
    rp = RecordingPen()
    gs[gname].draw(rp)
    contours = []
    cur = []
    for cmd, args in rp.value:
        if cmd == 'moveTo' and cur:
            contours.append(cur); cur = []
        cur.append((cmd, args))
    if cur:
        contours.append(cur)
    out = []
    for c in contours:
        xs = []; ys = []
        for cmd, args in c:
            for p in args:
                if isinstance(p, tuple):
                    xs.append(p[0]); ys.append(p[1])
        if not xs:
            continue
        out.append(dict(
            rec=c, xmin=min(xs), xmax=max(xs), ymin=min(ys), ymax=max(ys),
            w=max(xs)-min(xs), h=max(ys)-min(ys),
            area=(max(xs)-min(xs))*(max(ys)-min(ys)),
            xc=(min(xs)+max(xs))/2.0, yc=(min(ys)+max(ys))/2.0,
            pts=list(zip(xs, ys)),
        ))
    return out

def _ntos(v):
    """Compact number->string for SVG path data: 2 decimals, no trailing
    zeros, no leading zero (.25 / -.25 like the reference mushaf files)."""
    s = f"{v:.2f}".rstrip('0').rstrip('.')
    if s.startswith('0.'):
        s = s[1:]
    elif s.startswith('-0.'):
        s = '-' + s[2:]
    return s or '0'

def draw_rec_to_svg(rec, transform, gs):
    pen = SVGPathPen(gs, ntos=_ntos)
    tp = TransformPen(pen, transform)
    for cmd, args in rec:
        getattr(tp, cmd)(*args)
    return pen.getCommands()

# ---------------------------------------------------------------- classification
def _winding(c):
    """Signed area of a contour (sign = orientation). Uses the recorded point
    list (incl. control points); good enough to tell CW from CCW."""
    pts = c['pts']; n = len(pts); a = 0.0
    for i in range(n):
        x1, y1 = pts[i]; x2, y2 = pts[(i+1) % n]
        a += x1*y2 - x2*y1
    return a

def classify(contours, upm=2048):
    """Split contours into base vs marks (diacritics/dots).
    Marks: small contours floating clearly above or below the baseline band.
    Counters (inner holes, e.g. the eye of waw / loop of fa) have the OPPOSITE
    winding to the outer ink and MUST stay in base -- otherwise they'd be emitted
    as separate solid diacritic paths and fill the hole. Keeping them in base
    lands them in the same path as their letter, so the nonzero fill knocks them
    out into a proper donut."""
    if not contours:
        return [], []
    maxarea = max(c['area'] for c in contours)
    # dominant orientation = that of the largest (outer ink) contour
    dom = _winding(max(contours, key=lambda c: c['area']))
    base, marks = [], []
    for c in contours:
        hole    = _winding(c) * dom < 0                               # counter/knockout
        crosses = (c['ymin'] < 0.10*upm) and (c['ymax'] > -0.04*upm)  # touches baseline band
        big     = c['area'] >= 0.10*maxarea
        tall    = c['h'] >= 0.30*upm
        if hole or crosses or big or tall:
            base.append(c)
        else:
            marks.append(c)
    return base, marks

def group_ligatures(base):
    """Connected components of base contours by x-interval overlap/proximity.
    Returns list of groups (each a list of contours), ordered RTL (right first)."""
    n = len(base)
    if n == 0:
        return []
    parent = list(range(n))
    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb: parent[ra] = rb
    GAP = 0  # require actual x-interval overlap to treat strokes as connected
    for i in range(n):
        for j in range(i+1, n):
            a, b = base[i], base[j]
            # x overlap (or near) -> connected stroke
            ox = min(a['xmax'], b['xmax']) - max(a['xmin'], b['xmin'])
            if ox > -GAP:
                union(i, j)
    comps = defaultdict(list)
    for i in range(n):
        comps[find(i)].append(base[i])
    groups = list(comps.values())
    groups.sort(key=lambda g: -max(c['xmax'] for c in g))  # RTL
    return groups

# ---------------------------------------------------------------- diacritic naming
DIAC_LIB = None  # signature -> name, built lazily from example pages

def _sig(c, upm):
    """translation/scale-normalised coarse signature of a contour."""
    cx, cy = c['xc'], c['yc']
    sc = upm / 1000.0
    pts = c['pts']
    # downsample to <=16 points
    step = max(1, len(pts)//16)
    ds = pts[::step][:16]
    return tuple(sorted((round((x-cx)/sc/8.0), round((y-cy)/sc/8.0)) for x, y in ds))

def name_mark_heuristic(c, base_top, base_bot, upm):
    """Best-effort name from position + coarse shape."""
    above = c['yc'] > (base_top + base_bot)/2.0
    aspect = c['w'] / max(1.0, c['h'])
    nsub = 1
    small = c['area'] < (0.02*upm*upm)
    roundish = 0.6 < aspect < 1.7 and c['w'] < 0.18*upm
    if above:
        if c['w'] > 0.28*upm:           # wide mark on top
            return 'diacritic', 'maddah'
        if roundish and c['h'] < 0.10*upm:
            return 'dots', 'dot'
        if c['h'] > 0.16*upm and aspect < 0.8:
            return 'diacritic', 'superscript alef'
        if aspect > 1.6:
            return 'diacritic', 'fatha'
        return 'diacritic', 'damma'
    else:
        if roundish and c['h'] < 0.10*upm:
            return 'dots', 'dot'
        return 'diacritic', 'kasra'

def build_diac_lib():
    """Harvest signature->name from the 3 example pages (best-effort)."""
    global DIAC_LIB
    DIAC_LIB = {}
    for page in (1, 3, 604):
        exf = f"{ROOT}/pages_examples/{page:03d}.svg"
        if not os.path.exists(exf):
            continue
        s = open(exf).read()
        # named marks in example (output coords) -> (name,type,centroid)
        named = []
        for m in re.finditer(r'<path id="[^"]*" data-type="(diacritic|dots)"\s+data-(?:diacritic|dots)="([^"]*)"\s+d="([^"]*)"', s):
            typ, name, d = m.groups()
            bb = _path_bbox(d)
            if bb:
                named.append((typ, name, ((bb[0]+bb[2])/2, (bb[1]+bb[3])/2)))
        if not named:
            continue
        # our marks in output coords
        for loc_word in _page_word_iter(page):
            page_no, gname, wt, transform, upm = loc_word
            f, gs, cmap, _ = page_font(page)
            try:
                cs = glyph_contours(gs, gname)
            except Exception:
                continue
            base, marks = classify(cs, upm)
            for c in marks:
                # centroid in output coords
                ox, oy = transform.transformPoint((c['xc'], c['yc']))
                # nearest named example mark
                best = None; bd = 1e9
                for typ, name, (nx, ny) in named:
                    dd = (ox-nx)**2 + (oy-ny)**2
                    if dd < bd: bd = dd; best = (typ, name)
                if best and bd < 9.0:  # within 3 units
                    DIAC_LIB[_sig(c, upm)] = best
    return DIAC_LIB

def name_mark(c, base_top, base_bot, upm):
    if DIAC_LIB is None:
        build_diac_lib()
    sig = _sig(c, upm)
    if sig in DIAC_LIB:
        return DIAC_LIB[sig]
    return name_mark_heuristic(c, base_top, base_bot, upm)

# small helpers for example parsing
def _path_bbox(d):
    toks = re.findall(r'[MmCcZzLlHhVv]|-?\d*\.?\d+', d)
    x=y=0; xs=[]; ys=[]; i=0; cmd=None; sx=sy=0
    while i < len(toks):
        t = toks[i]
        if t.isalpha(): cmd=t; i+=1; continue
        if cmd in 'Mm':
            x=float(toks[i]); y=float(toks[i+1]); sx,sy=x,y; i+=2; xs.append(x); ys.append(y)
        elif cmd=='c':
            for k in (0,2,4): xs.append(x+float(toks[i+k])); ys.append(y+float(toks[i+k+1]))
            x+=float(toks[i+4]); y+=float(toks[i+5]); i+=6
        elif cmd in 'lL':
            if cmd=='l': x+=float(toks[i]); y+=float(toks[i+1])
            else: x=float(toks[i]); y=float(toks[i+1])
            i+=2; xs.append(x); ys.append(y)
        elif cmd in 'zZ': x,y=sx,sy
        else: i+=1
    return (min(xs),min(ys),max(xs),max(ys)) if xs else None

def _page_word_iter(page):
    """Yield (page, gname, word_dict, transform, upm) for each glyph placed
    on the page (used only for library harvesting)."""
    f, gs, cmap, upm = page_font(page)
    layout = compute_layout(page)
    for ln in layout:
        if ln['type'] != 'text':
            continue
        for w in ln['words']:
            for (gname, transform) in w['glyphs']:
                yield (page, gname, w['word'], transform, upm)

# ---------------------------------------------------------------- layout
def full_line_natwidth(gs, cmap, wids):
    return sum(gs[cmap[ord(ch)]].width for wid in wids for ch in BYID[wid]['text'])

def is_ayah_marker(wid):
    v = BYID[wid]
    return int(v['word']) == AYAH_MAX[(v['surah'], v['ayah'])] and AYAH_MAX[(v['surah'], v['ayah'])] > 1 \
           or _square_glyph(wid)

def _square_glyph(wid):
    # ayah markers are ~square; words are wider than tall. Cheap check w/o font here.
    return False

def compute_layout(page):
    """Return list of line dicts with absolute placement of every glyph.
    Special-cases pages 1 and 2."""
    f, gs, cmap, upm = page_font(page)
    M, Xr, Xl = parity_params(page)
    cx = (Xl + Xr) / 2.0

    lines = PAGES[page]
    # per-page text scale from median full ayah-line natural advance width
    natw = []
    for r in lines:
        if r['line_type'] == 'ayah' and r['first_word_id'] and r['is_centered'] == '0':
            wids = list(range(int(r['first_word_id']), int(r['last_word_id'])+1))
            natw.append(full_line_natwidth(gs, cmap, wids))
    natw.sort()
    med = natw[len(natw)//2] if natw else 27600.0
    s = M / med

    # vertical model -----------------------------------------------------
    # Pages 1 & 2 are vertically centred/compressed (NOT the 15-line grid):
    # surah header row at SURAH_Y, then body rows (basmala + ayahs) stepping
    # down by sp_LH from TEXT_Y0 -- calibrated to example 001.
    special = page in (1, 2)
    sp_LH, SURAH_Y, TEXT_Y0 = 25.4, 114.0, 160.5
    # The basmala ligature is a tall, full-height glyph; on the compressed
    # special-page grid (step 25.4) it would collide with the line beneath it,
    # so the row after a basmala gets extra clearance (its 28px box + a gap).
    BASMALA_AFTER = (BASMALA_BOX_H - sp_LH) + 6.0
    special_y = {}
    if special:
        cursor = TEXT_Y0
        for r in lines:
            lnn = int(r['line_number'])
            if r['line_type'] in ('surah_name', 'surah-name'):
                special_y[lnn] = SURAH_Y          # header row is fixed, off the body grid
            else:
                special_y[lnn] = cursor
                step = sp_LH
                if r['line_type'] in ('basmallah', 'bismillah'):
                    step += BASMALA_AFTER
                cursor += step

    out = []
    for r in lines:
        ln = int(r['line_number']); lt = r['line_type']
        rec = dict(line=ln, type='empty', words=[], raw=[])

        if not special:
            baseline = baseline_for(page, ln)
            surah_yc = baseline - 4.0      # header sits a touch above baseline
            basm_yc  = baseline - 2.6
        else:
            baseline = special_y[ln]
            surah_yc = baseline
            basm_yc  = baseline

        if lt == 'ayah' and r['first_word_id']:
            wids = list(range(int(r['first_word_id']), int(r['last_word_id'])+1))
            natwidth = full_line_natwidth(gs, cmap, wids)
            centered = (r['is_centered'] == '1')
            cursor = (cx + s*natwidth/2.0) if centered else Xr
            words = []
            for wid in wids:
                w = BYID[wid]
                glyphs = []
                for ch in w['text']:
                    gname = cmap[ord(ch)]; g = gs[gname]
                    cursor -= s * g.width
                    t = Identity.translate(cursor, baseline).scale(s, -s)
                    glyphs.append((gname, t))
                words.append(dict(wid=wid, word=w, glyphs=glyphs,
                                  marker=_is_marker(wid, gs, cmap)))
            rec.update(type='text', words=words, centered=centered)

        elif lt in ('surah_name', 'surah-name'):
            rec.update(type='surah-name',
                       raw=_surah_name_glyphs(page, ln, r, surah_yc))
        elif lt in ('basmallah', 'bismillah'):
            rec.update(type='bismillah', box_yc=basm_yc,
                       raw=_basmala_glyphs(page, ln, basm_yc))
        out.append(rec)
    return out

def _first_text_pos(lines):
    for i, r in enumerate(lines):
        if r['line_type'] in ('ayah',):
            return i
    return 0

def line_ink_x(gs, glyphs):
    """Exact horizontal ink extent [x0, x1] of a placed line (Bezier extrema,
    not control points)."""
    XS = []
    for gname, t in glyphs:
        bp = BoundsPen(gs); gs[gname].draw(TransformPen(bp, t))
        if bp.bounds:
            XS += [bp.bounds[0], bp.bounds[2]]
    return (min(XS), max(XS)) if XS else None

def _is_marker(wid, gs, cmap):
    v = BYID[wid]
    if int(v['word']) != AYAH_MAX[(v['surah'], v['ayah'])]:
        return False
    # confirm near-square glyph
    xs=[];ys=[]
    for ch in v['text']:
        bp = ControlBoundsPen(gs); gs[cmap[ord(ch)]].draw(bp)
        if bp.bounds: xs+=[bp.bounds[0],bp.bounds[2]]; ys+=[bp.bounds[1],bp.bounds[3]]
    if not xs: return False
    w=max(xs)-min(xs); h=max(ys)-min(ys)
    return h > 0.62*w and h>0  # roughly square/tall-ish circle

# ---------------------------------------------------------------- surah-name / basmala
_SURNAME = None
def surah_name_font():
    global _SURNAME
    if _SURNAME is None:
        f = TTFont(f"{ROOT}/surah-name-v4.ttf")
        _SURNAME = (f, f.getGlyphSet(), f['head'].unitsPerEm)
    return _SURNAME

_BISM = None
def bism_font():
    global _BISM
    if _BISM is None:
        f = TTFont(f"{ROOT}/bismillah.ttf")
        _BISM = (f, f.getGlyphSet(), f['head'].unitsPerEm)
    return _BISM

def _gbounds(gs, gname):
    bp = ControlBoundsPen(gs); gs[gname].draw(bp); return bp.bounds

def _surah_name_glyphs(page, ln, r, ycen):
    """Surah header = icon 'سورة' (uniE000) + surah-name glyph, side-by-side
    RTL, scaled to height ~21, centered on the line.
    Returns list of (glyphset, gname, transform)."""
    f, gs, upm = surah_name_font()
    M, Xr, Xl = parity_params(page)
    cx = (Xl + Xr)/2.0
    num = int(r['surah_number']) if r['surah_number'] else 1
    name = 'uni%04X' % (0xE000 + num)
    if name not in gs:
        name = 'uniE001'
    icon = 'uniE000'
    parts = [icon, name] if icon in gs else [name]   # RTL: icon (right) then name (left)
    bs = [_gbounds(gs, p) for p in parts]
    # common scale to make icon/name height ~21
    hmax = max((b[3]-b[1]) for b in bs if b)
    k = SURAH_NAME_SCALE
    target_h = 21.0 * k
    sc = target_h / hmax
    # Lay out by INK bounds (not advance widths) + a small gap. Some name
    # glyphs (e.g. surah 113 al-Falaq) have ink wider than their advance, so
    # advance-based placement let the name overrun into the icon. Ink-based
    # placement guarantees a consistent visible gap and no collision.
    # The gap scales with the header so the whole figure shrinks uniformly.
    GAP = 2.0 * k
    inkw = [sc*(b[2]-b[0]) for b in bs]
    total_w = sum(inkw) + GAP*(len(parts)-1)
    # place RTL starting at the right edge so the whole header is centered at cx
    x = cx + total_w/2.0
    out = []
    for p, b, iw in zip(parts, bs, inkw):
        tx = x - sc*b[2]          # put this glyph's ink right edge at x
        t = Identity.translate(tx, ycen).scale(sc, -sc).translate(0, -(b[1]+b[3])/2.0)
        out.append((gs, p, t))
        x -= (iw + GAP)
    return out

def _basmala_glyphs(page, ln, ycen):
    f, gs, upm = bism_font()
    M, Xr, Xl = parity_params(page)
    cx = (Xl + Xr)/2.0
    gname = 'uniFDFD'
    b = _gbounds(gs, gname)
    if not b:
        return []
    gw = b[2]-b[0]
    target_w = 140.0
    sc = target_w / gw
    yc = ycen if ycen else 113.8
    gcx = (b[0]+b[2])/2.0; gcy = (b[1]+b[3])/2.0
    t = Identity.translate(cx, yc).scale(sc, -sc).translate(-gcx, -gcy)
    return [(gs, gname, t)]

# ---------------------------------------------------------------- SVG assembly
def render_page(page):
    f, gs, cmap, upm = page_font(page)
    layout = compute_layout(page)
    allx=[]; ally=[]
    full_l=[]; full_r=[]   # ink extents of the full (non-centered) text lines
    body=[]
    elem = 0  # global element counter (md-...-NNN)

    def track(d_or_bounds):
        pass

    for ln in layout:
        n = ln['line']
        if ln['type'] == 'empty':
            body.append(f'\t<g id="md-line-{n:02d}" data-line-number="{n:02d}" data-type="empty">\n\t</g>')
            continue

        if ln['type'] == 'text':
            if not ln.get('centered'):
                ink = line_ink_x(gs, [g for w in ln['words'] for g in w['glyphs']])
                if ink:
                    full_l.append(ink[0]); full_r.append(ink[1])
            line_svg = [f'\t<g id="md-line-{n:02d}" data-line-number="{n:02d}" data-type="text">']
            for w in ln['words']:
                elem += 1
                eid = elem
                v = w['word']
                attrs = (f'data-surah="{int(v["surah"]):03d}" data-aya="{int(v["ayah"]):03d}" '
                         f'data-word-index-in-ayah="{int(v["word"])}"')
                if w['marker']:
                    # ayah-end marker
                    g_svg, bbox = _emit_marker(w, gs, eid)
                    line_svg.append(f'\t\t<g id="md-aya-mark-{eid:03d}" {attrs} data-line-number="{n:02d}" data-type="aya-mark">\n{g_svg}\n\t\t</g>')
                else:
                    g_svg, bbox = _emit_word(w, gs, upm, eid)
                    line_svg.append(f'\t\t<g id="md-word-{eid:03d}" {attrs} data-line-number="{n:02d}" data-type="text">\n{g_svg}\n\t\t</g>')
                if bbox:
                    allx += [bbox[0], bbox[2]]; ally += [bbox[1], bbox[3]]
            line_svg.append('\t</g>')
            body.append('\n'.join(line_svg))

        elif ln['type'] in ('surah-name', 'bismillah'):
            elem += 1; eid = elem
            paths = []
            pi = 0
            for (gset, gname, t) in ln['raw']:
                pi += 1
                pen = SVGPathPen(gset, ntos=_ntos); gset[gname].draw(TransformPen(pen, t))
                d = pen.getCommands()
                if d:
                    paths.append(f'\t\t\t\t<path id="md-path-{eid:03d}-{pi:02d}" d="{d}" />')
                    bp = ControlBoundsPen(gset); gset[gname].draw(TransformPen(bp, t))
                    if bp.bounds:
                        allx += [bp.bounds[0], bp.bounds[2]]; ally += [bp.bounds[1], bp.bounds[3]]
            dtype = 'surah-name' if ln['type']=='surah-name' else 'bismillah'
            inner = '\n'.join(paths)
            if dtype == 'bismillah' and paths:
                # wrap the (vertically-centred) basmala glyph in a fixed 28px
                # line-box so the surah-name -> first-ayah spacing is consistent.
                yc = ln.get('box_yc')
                # horizontal extent of the rendered glyph
                gxs = []
                for (gset, gname, t) in ln['raw']:
                    bp = ControlBoundsPen(gset); gset[gname].draw(TransformPen(bp, t))
                    if bp.bounds: gxs += [bp.bounds[0], bp.bounds[2]]
                bx = min(gxs); bw = max(gxs) - min(gxs)
                by = yc - BASMALA_BOX_H/2.0
                box_open = (f'\t\t<g id="md-basmala-container-{eid:03d}" '
                            f'data-box-height="{BASMALA_BOX_H:g}">\n'
                            f'\t\t\t<rect id="md-basmala-box-{eid:03d}" '
                            f'x="{bx:.2f}" y="{by:.2f}" width="{bw:.2f}" '
                            f'height="{BASMALA_BOX_H:g}" fill="none" stroke="none" />')
                body.append(f'\t<g id="md-line-{n:02d}" data-line-number="{n:02d}" data-type="{dtype}">\n'
                            f'{box_open}\n'
                            f'\t\t\t<g id="md-non-quranic-{eid:03d}">\n{inner}\n\t\t\t</g>\n'
                            f'\t\t</g>\n\t</g>')
            else:
                body.append(f'\t<g id="md-line-{n:02d}" data-line-number="{n:02d}" data-type="{dtype}">\n'
                            f'\t\t<g id="md-non-quranic-{eid:03d}">\n{inner}\n\t\t</g>\n\t</g>')

    if not allx:
        allx=[0,1]; ally=[0,1]
    vx=min(allx); vy=min(ally)
    vw=max(allx)-min(allx); vh=max(ally)-min(ally)
    # Special pages (1 & 2) hold only a short, vertically-centred surah block
    # (al-Fatiha / start of al-Baqarah). Their content is much narrower than a
    # full text line, so a tight content-box viewBox makes the page render
    # ~1.4x larger than the adjacent full pages when displayed fit-to-width.
    # Pin the horizontal frame to the standard text column [Xl, Xl+M] (same
    # width as every other page) so the rendered scale stays consistent.
    if page in (1, 2):
        M, Xr, Xl = parity_params(page)
        vx = Xl + PAD
        vw = M - 2*PAD
    elif full_l:
        # Pages 3-604: the frame is the SHORTEST full line, not the ink box of
        # the whole page. A single glyph's swash can reach far past the text
        # column -- the ra' closing line 3 of page 556 overhangs 12u -- and
        # cropping to raw ink let that one tail push every other line ~13u away
        # from the edge. The frame is therefore deliberately NARROWER than the
        # content: whatever pokes out is clipped by the viewport. Glyph
        # rendering itself is untouched. Centered lines (surah endings) and the
        # surah-name / basmala rows are excluded -- they are short by design.
        #
        # The edge is the MEDIAN line, not the shortest one. Line ink edges
        # naturally scatter by 3-6u, so aligning on the shortest line would
        # clip real letters off 8 of the 15 lines (page 454, whose line 12 is
        # 13u short, loses letters on nearly every line). The median is robust
        # at both ends: it ignores a genuinely short line and still cuts the
        # overhanging swashes -- 1 line per page is clipped by >2u, and that
        # line is a tail, not a letter.
        vx = statistics.median(full_l)
        vw = statistics.median(full_r) - vx
    # The frame is narrower than the ink, so ask the viewport not to clip: the
    # swashes that reach past the text column paint into the host's own page
    # margin instead of being cut. Given both as a presentation attribute and
    # as CSS -- renderers read one or the other. A renderer that honours
    # neither simply clips, i.e. falls back to the framing above, so this is
    # safe either way. Pages 1-2 are left byte-identical to the release.
    over = '' if page in (1, 2) else 'overflow="visible" style="overflow:visible" '
    header=('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg version="1.1" id="Mushaf_Page_{page:03d}" xmlns="http://www.w3.org/2000/svg" '
            f'x="0px" y="0px" preserveAspectRatio="xMidYMid meet" {over}'
            f'width="{vw:.2f}" height="{vh:.2f}" viewBox="{vx:.2f} {vy:.2f} {vw:.2f} {vh:.2f}" data-md-version="1.0">')
    out = (header + f'\n<g id="md-page" data-page-number="{page:03d}">\n'
           + '\n'.join(body) + '\n</g>\n</svg>\n')
    return out, (vx, vy, vw, vh)

def _emit_word(w, gs, upm, eid):
    """Decompose a word's glyph(s) into ligature groups + diacritics."""
    # gather contours across all glyphs of the word (usually one)
    allc = []
    for (gname, t) in w['glyphs']:
        for c in glyph_contours(gs, gname):
            c = dict(c); c['_t'] = t
            allc.append(c)
    if not allc:
        return '', None
    base, marks = classify(allc, upm)
    if not base:               # fallback: treat all as one base path
        base, marks = allc, []
    groups = group_ligatures(base)
    # baseline band of base for naming
    base_top = max(c['ymax'] for c in base)
    base_bot = min(c['ymin'] for c in base)

    # assign each mark to nearest ligature group by x-centroid
    gcx = [sum(c['xc'] for c in g)/len(g) for g in groups]
    grp_marks = defaultdict(list)
    for m in marks:
        gi = min(range(len(groups)), key=lambda i: abs(m['xc']-gcx[i])) if groups else 0
        grp_marks[gi].append(m)

    XS=[]; YS=[]
    out=[]
    for li, g in enumerate(groups):
        lig_id = f'{eid:03d}-{li+1:02d}'
        # base path = union of this group's contours (in their transforms)
        dparts=[]
        for c in g:
            d = draw_rec_to_svg(c['rec'], c['_t'], gs)
            if d: dparts.append(d)
            bp=ControlBoundsPen(gs)
            for cmd,args in c['rec']: getattr(TransformPen(bp,c['_t']),cmd)(*args)
            if bp.bounds: XS+=[bp.bounds[0],bp.bounds[2]]; YS+=[bp.bounds[1],bp.bounds[3]]
        base_d = ' '.join(dparts)
        inner = [f'\t\t\t<g id="md-ligature-{lig_id}">',
                 f'\t\t\t\t<path id="md-path-{lig_id}" data-type="text" d="{base_d}" />']
        ms = grp_marks.get(li, [])
        if ms:
            inner.append(f'\t\t\t\t<g id="md-diacritic-{lig_id}">')
            di=0
            for m in sorted(ms, key=lambda c:-c['xc']):
                di+=1
                typ, name = name_mark(m, base_top, base_bot, upm)
                d = draw_rec_to_svg(m['rec'], m['_t'], gs)
                attr = f'data-type="{typ}" ' + (f'data-diacritic="{name}"' if typ=='diacritic' else f'data-dots="{name}"')
                inner.append(f'\t\t\t\t\t<path id="md-path-{lig_id}-{di:02d}" {attr} d="{d}" />')
                bp=ControlBoundsPen(gs)
                for cmd,args in m['rec']: getattr(TransformPen(bp,m['_t']),cmd)(*args)
                if bp.bounds: XS+=[bp.bounds[0],bp.bounds[2]]; YS+=[bp.bounds[1],bp.bounds[3]]
            inner.append('\t\t\t\t</g>')
        inner.append('\t\t\t</g>')
        out.append('\n'.join(inner))
    bbox = (min(XS),min(YS),max(XS),max(YS)) if XS else None
    return '\n'.join(out), bbox

def _emit_marker(w, gs, eid):
    """Ayah-end marker: emit the whole glyph as ONE path so the font's contour
    windings produce the ring + number knock-outs (nonzero fill-rule)."""
    XS=[]; YS=[]; dparts=[]
    for (gname, t) in w['glyphs']:
        pen = SVGPathPen(gs, ntos=_ntos); gs[gname].draw(TransformPen(pen, t))
        d = pen.getCommands()
        if d: dparts.append(d)
        bp = ControlBoundsPen(gs); gs[gname].draw(TransformPen(bp, t))
        if bp.bounds: XS+=[bp.bounds[0],bp.bounds[2]]; YS+=[bp.bounds[1],bp.bounds[3]]
    if not dparts:
        return '', None
    d = ' '.join(dparts)
    body = (f'\t\t\t<g id="md-ornament-{eid:03d}-01">\n'
            f'\t\t\t\t<path id="md-path-{eid:03d}-01" d="{d}" />\n'
            f'\t\t\t</g>')
    bbox = (min(XS),min(YS),max(XS),max(YS)) if XS else None
    return body, bbox

# ---------------------------------------------------------------- main
def main():
    pages = [int(a) for a in sys.argv[1:]] or [1, 3, 604]
    outdir = os.environ.get('MUSHAF_OUTDIR') or f"{ROOT}/regenerated"
    if not os.path.isabs(outdir):
        outdir = f"{ROOT}/{outdir}"
    os.makedirs(outdir, exist_ok=True)
    for p in pages:
        svg, vb = render_page(p)
        path = f"{outdir}/{p:03d}.svg"
        open(path, 'w').write(svg)
        print(f"page {p}: {path}  viewBox={[round(x,2) for x in vb]}")

if __name__ == '__main__':
    main()
