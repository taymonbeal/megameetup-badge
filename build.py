# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "fonttools>=4.40",
#     "numpy>=1.22",
#     "pikepdf>=8",
#     "pillow>=10",
#     "pymupdf>=1.24.3,<2",  # 2.x pulls in onnxruntime and other heavy extras
#     "reportlab>=4",
# ]
# ///
"""East Coast Rationalist Megameetup 2026 name badges for the Canon CX-G6400
plastic-card printer, following its designer guide (Rev. Dec 2026).

    uv run build.py

reads NameBadgesBGr1.pdf, fonts/ and icons/ from this folder and writes into out/:

    Megameetup2026-badges-01.pdf          the badges, 25 per file, one 3.5 x 5.5 in card
    Megameetup2026-badges-02.pdf ...      per page, sRGB, no bleed or marks; backs repeat
                                          the front, so each file serves both sides
    Megameetup2026-badges-01-preview.png  each file's cards side by side, for checking layout
    Megameetup2026-color-proof.pdf        one card of colour swatches to print before the run

How it is made: the original Illustrator artwork (CMYK) is redrawn into the card's
art area and rendered once as a 300 ppi sRGB background shared by every card; the
title, names and icons go on top as live vector art.
"""
import io, os, re, zlib
import xml.etree.ElementTree as ET

import numpy as np
import pikepdf
import pymupdf
from pikepdf import Array, Dictionary, Name
from fontTools.pens.recordingPen import RecordingPen
from fontTools.svgLib.path import parse_path
from PIL import Image, ImageCms
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.pdfgen.canvas import FILL_NON_ZERO

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'NameBadgesBGr1.pdf')   # the original badge artwork
FONTS = os.path.join(HERE, 'fonts')
ICONS = os.path.join(HERE, 'icons')
OUTDIR = os.path.join(HERE, 'out')
MM = 72 / 25.4

# ---- the card and the printer's rules (CX-G6400 designer guide) -----------------
CARD_W, CARD_H = 3.5 * 72, 5.5 * 72            # one card per page, exactly this size
ART_INSET = 2.5 * MM                            # art ends 2.5 mm in ...
ART_RADIUS = 2.5 * MM                           # ... on 2.5 mm rounded corners
NOTCH_W, NOTCH_DEPTH = 22.2 * MM, 9.6 * MM      # notch around the lanyard slot
NOTCH_RADIUS = 3.9 * MM                         # its inner corners
SAFE_SIDE, SAFE_TOP = 4 * MM, 12 * MM           # text 4 mm in, and below the top 12 mm
MIN_TEXT = 6.0                                  # readable text 6 pt or more
NUDGE_X = -0.25 * MM                            # printer lands art 0.25 mm right of centre
BG_PPI = 300                                    # the shared background image

# ---- print colour: "go darker than the screen" ----------------------------------
# The driver rations ink, so dark areas print lighter, and deep navy printed royal
# blue with a purple cast at Takeoff. Each level darkens dark colours a little more and
# turns blues away from purple (the RGB equivalent of pulling magenta from the blues).
# Print Megameetup2026-color-proof.pdf on the badge stock, pick the row that looks
# most like the screen, and set PRINT_LEVEL to it.
PRINT_LEVEL = 2
LEVELS = {  # level: (how much darker the darkest colours get, degrees blues turn from purple)
    0: (0.00, 0), 1: (0.06, 3), 2: (0.12, 6), 3: (0.18, 9), 4: (0.24, 12),
}

# ---- layout ----------------------------------------------------------------------
# The original badge is 3 x 4.5 in; it is scaled up to fill the art area's width, with
# its top block pinned to the top of the art and its bottom band pinned to the bottom.
DT = 44.0              # original units: skyline + its fade move down (more sky over the title)
DB = 26.0              # original units: navy band + its fade rise (room for the icons)
TITLE_BASE1 = 320.0    # original units: baseline of the first title line
ICON_Y = 50.0          # card points from the bottom: centre of both icons
MEGA_X, MEGA_W = 63.0, 70.0      # Megameetup crowd: bottom-left
SOL_X, SOL_W = 189.0, 60.0       # Solstice disc: bottom-right
ICON_HALO = 3.2        # white keyline around each icon
NAME_MAXSIZE = 33.0
NAME_TITLE_SIZE = 14.0
NAME_LIFT = 4.0        # names sit this far above the middle of the white area

NAME = 'Taymon A. Beal'
BADGES_PER_FILE = 25   # the badges are split into PDFs of this many cards each
VARIANTS = [   # (Megameetup icon, Solstice icon?, name, title) -- one card each, in order
    ('full', True, None, None), ('saturday', True, None, None), ('sunday', True, None, None),
    ('full', False, None, None), ('saturday', False, None, None), ('sunday', False, None, None),
    (None, True, None, None),
    ('full', True, NAME, None), ('full', True, NAME, 'Lead Organizer'),
]

pdfmetrics.registerFont(TTFont('Gothic-Demi', f'{FONTS}/URWGothic-Demi.ttf'))
pdfmetrics.registerFont(TTFont('Gothic-Book', f'{FONTS}/URWGothic-Book.ttf'))

# where the original 3 x 4.5 in badge (trim 33..249 x 33..357) lands on the card
S = (CARD_W - 2 * ART_INSET) / 216.0
TX = ART_INSET - 33 * S
TY = (CARD_H - ART_INSET) - 357 * S
E = 33 - (357 - (CARD_H - 2 * ART_INSET) / S)   # bottom band moves down this much (original units)
CX = CARD_W / 2

# ==== colour ==========================================================================
_M = np.array([[0.4124564, 0.3575761, 0.1804375],
               [0.2126729, 0.7151522, 0.0721750],
               [0.0193339, 0.1191920, 0.9503041]])
_WHITE = np.array([0.95047, 1.0, 1.08883])

def _to_lab(rgb):
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = (lin @ _M.T) / _WHITE
    d = 6 / 29
    f = np.where(xyz > d ** 3, np.cbrt(xyz), xyz / (3 * d * d) + 4 / 29)
    return 116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])

def _from_lab(L, a, b):
    d = 6 / 29
    fy = (L + 16) / 116
    finv = lambda t: np.where(t > d, t ** 3, 3 * d * d * (t - 4 / 29))
    xyz = np.stack([finv(fy + a / 500), finv(fy), finv(fy - b / 200)], -1) * _WHITE
    lin = np.clip(xyz @ np.linalg.inv(_M).T, 0, 1)
    return np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)

def print_correct(rgb8, level=None):
    """Apply a print-correction level to an (..., 3) uint8 sRGB array."""
    darken, turn = LEVELS[PRINT_LEVEL if level is None else level]
    if not darken and not turn:
        return rgb8
    L, a, b = _to_lab(rgb8.astype(np.float64) / 255)
    C = np.hypot(a, b)
    h = np.degrees(np.arctan2(b, a)) % 360
    w_dark = np.clip((75 - L) / 45, 0, 1)                    # full below L*30, none above L*75
    off = (h - 285 + 180) % 360 - 180                          # how far from navy blue
    w_blue = np.where(np.abs(off) < 60, np.cos(np.radians(off) * 1.5) ** 2, 0) * np.clip(C / 12, 0, 1)
    h2 = np.radians(h - turn * w_blue)
    out = _from_lab(L * (1 - darken * w_dark), C * np.cos(h2), C * np.sin(h2))
    out = np.round(out * 255).astype(np.uint8)
    keep = (w_dark * darken == 0) & (w_blue * turn == 0)       # untouched colours stay exact
    return np.where(keep[..., None], rgb8, out)

def hex_rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], np.uint8)

def rl(rgb8):
    return tuple(float(v) / 255 for v in rgb8)

_cmyk2rgb = ImageCms.buildTransform(ImageCms.getOpenProfile(f'{ICONS}/FOGRA39L_coated.icc'),
                                    ImageCms.createProfile('sRGB'), 'CMYK', 'RGB',
                                    renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                                    flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
def cmyk_to_rgb8(c, m, y, k):
    px = Image.new('CMYK', (1, 1), tuple(round(v * 255) for v in (c, m, y, k)))
    return np.array(ImageCms.applyTransform(px, _cmyk2rgb).getpixel((0, 0)), np.uint8)

NAVY_SCREEN = cmyk_to_rgb8(0.979, 0.811, 0.363, 0.257)   # the band colour in the original file
SRGB_ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

# ==== icons ===========================================================================
PROPS = ('fill', 'stroke', 'stroke-width', 'stroke-linejoin')

def norm_colour(v):
    v = v.strip().lower()
    if v == 'none': return None
    if re.fullmatch(r'#[0-9a-f]{3}', v): v = '#' + ''.join(ch * 2 for ch in v[1:])
    assert re.fullmatch(r'#[0-9a-f]{6}', v), v
    return v

def svg_shapes(path):
    """(tag, attributes, style) for every drawn element, in paint order, with fill and
    stroke inherited from enclosing groups the way SVG does it. The icons are flat
    colours on a square viewBox with no transforms or gradients."""
    out = []
    def walk(el, inherited):
        tag = el.tag.split('}')[-1]
        assert not el.get('transform')
        st = dict(inherited)
        for k in PROPS:
            if el.get(k) is not None: st[k] = el.get(k)
        for decl in el.get('style', '').split(';'):
            if ':' in decl:
                k, v = decl.split(':', 1)
                if k.strip() in PROPS: st[k.strip()] = v.strip()
        if tag in ('path', 'ellipse', 'circle', 'rect'):
            assert tag != 'rect' or not (el.get('rx') or el.get('ry'))
            out.append((tag, dict(el.attrib), {
                'fill': norm_colour(st['fill']), 'stroke': norm_colour(st['stroke']),
                'width': float(st['stroke-width']),
                'join': {'miter': 0, 'round': 1, 'bevel': 2}[st['stroke-linejoin']]}))
        else:
            assert tag in ('svg', 'g', 'defs', 'namedview'), tag
            for ch in el: walk(ch, st)
    root = ET.parse(path).getroot()
    walk(root, {'fill': '#000000', 'stroke': 'none', 'stroke-width': '1', 'stroke-linejoin': 'miter'})
    vb = tuple(float(v) for v in re.split(r'[\s,]+', root.get('viewBox', '0 0 512 512').strip()))
    return vb, out

def rl_path(c, tag, a):
    p = c.beginPath()
    if tag == 'path':
        pen = RecordingPen(); parse_path(a['d'], pen)
        for op, pts in pen.value:
            if op == 'moveTo': p.moveTo(*pts[0])
            elif op == 'lineTo': p.lineTo(*pts[0])
            elif op == 'curveTo':
                assert len(pts) == 3
                p.curveTo(*pts[0], *pts[1], *pts[2])
            elif op == 'closePath': p.close()
            elif op == 'endPath': pass
            else: raise ValueError(op)
    elif tag == 'ellipse':
        cx, cy, rx, ry = (float(a[k]) for k in ('cx', 'cy', 'rx', 'ry'))
        p.ellipse(cx - rx, cy - ry, 2 * rx, 2 * ry); p.close()
    elif tag == 'rect':
        p.rect(float(a.get('x', 0)), float(a.get('y', 0)), float(a['width']), float(a['height']))
    else:
        p.circle(float(a['cx']), float(a['cy']), float(a['r'])); p.close()
    return p

def draw_svg(c, shapes, cx, cy, width, level=None, halo=ICON_HALO):
    """Draw an icon centred on (cx, cy), `width` points across, with a white keyline
    around its silhouette so the black outlines hold up against the navy band."""
    (vx, vy, vw, vh), shapes = shapes             # the icon's viewBox maps onto `width`
    s = width / vw
    c.saveState()
    c.translate(cx - (vx + vw / 2) * s, cy + (vy + vh / 2) * s); c.scale(s, -s)
    c.setFillColorRGB(1, 1, 1); c.setStrokeColorRGB(1, 1, 1)
    for tag, a, st in shapes:                     # keyline: every shape, fattened, in white
        c.setLineJoin(1 if not st['stroke'] else st['join'])
        c.setLineWidth((st['width'] if st['stroke'] else 0) + 2 * halo / s)
        c.drawPath(rl_path(c, tag, a), fill=1 if st['fill'] else 0, stroke=1, fillMode=FILL_NON_ZERO)
    col = lambda h: rl(print_correct(hex_rgb(h), level))
    for tag, a, st in shapes:                     # the artwork: fill, then stroke, as SVG paints
        if st['fill']: c.setFillColorRGB(*col(st['fill']))
        if st['stroke']:
            c.setStrokeColorRGB(*col(st['stroke'])); c.setLineWidth(st['width']); c.setLineJoin(st['join'])
        c.drawPath(rl_path(c, tag, a), fill=1 if st['fill'] else 0, stroke=1 if st['stroke'] else 0,
                   fillMode=FILL_NON_ZERO)
    c.restoreState()

SVG = {k: svg_shapes(f'{ICONS}/{k}.svg') for k in
       ('megameetup_full', 'megameetup_saturday', 'megameetup_sunday', 'solstice')}

# ==== the art area: rounded rectangle 2.5 mm in, notched around the slot ===============
def art_outline():
    """PDF path operators for the art edge, in card points."""
    k = 0.5523
    x0, y0, x1, y1, r = ART_INSET, ART_INSET, CARD_W - ART_INSET, CARD_H - ART_INSET, ART_RADIUS
    nx0, nx1, ny, rn = CX - NOTCH_W / 2, CX + NOTCH_W / 2, CARD_H - NOTCH_DEPTH, NOTCH_RADIUS
    ops = []
    def arc(p0, p1, c):            # quarter circle from p0 to p1 about c
        c1 = (p0[0] + k * (p1[0] - c[0]), p0[1] + k * (p1[1] - c[1]))
        c2 = (p1[0] + k * (p0[0] - c[0]), p1[1] + k * (p0[1] - c[1]))
        ops.append('%.3f %.3f %.3f %.3f %.3f %.3f c' % (*c1, *c2, *p1))
    L = lambda x, y: ops.append('%.3f %.3f l' % (x, y))
    ops.append('%.3f %.3f m' % (x0 + r, y0))
    L(x1 - r, y0);  arc((x1 - r, y0), (x1, y0 + r), (x1 - r, y0 + r))
    L(x1, y1 - r);  arc((x1, y1 - r), (x1 - r, y1), (x1 - r, y1 - r))
    L(nx1 + r, y1); arc((nx1 + r, y1), (nx1, y1 - r), (nx1 + r, y1 - r))
    L(nx1, ny + rn); arc((nx1, ny + rn), (nx1 - rn, ny), (nx1 - rn, ny + rn))
    L(nx0 + rn, ny); arc((nx0 + rn, ny), (nx0, ny + rn), (nx0 + rn, ny + rn))
    L(nx0, y1 - r); arc((nx0, y1 - r), (nx0 - r, y1), (nx0 - r, y1 - r))
    L(x0 + r, y1);  arc((x0 + r, y1), (x0, y1 - r), (x0 + r, y1 - r))
    L(x0, y0 + r);  arc((x0, y0 + r), (x0 + r, y0), (x0 + r, y0 + r))
    ops.append('h')
    return '\n'.join(ops)

SAFE = (SAFE_SIDE, SAFE_SIDE, CARD_W - SAFE_SIDE, CARD_H - SAFE_TOP)   # x0, y0, x1, y1

def assert_safe(what, x0, y0, x1, y1):
    sx0, sy0, sx1, sy1 = SAFE
    assert x0 >= sx0 - 0.01 and x1 <= sx1 + 0.01 and y0 >= sy0 - 0.01 and y1 <= sy1 + 0.01, \
        f'{what} is outside the text-safe area: {(x0, y0, x1, y1)} vs {SAFE}'

# ==== reportlab overlays =================================================================
def overlay_pdf(draw, size=(CARD_W, CARD_H)):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size, pageCompression=1)
    draw(c); c.showPage(); c.save(); buf.seek(0)
    ov = pikepdf.open(buf)
    pg = ov.pages[0]                              # drop reportlab's unused, unembedded default font
    data = re.sub(rb'BT /F1 12 Tf 14\.4 TL ET\s*', b'', pg.Contents.read_bytes())
    assert b'/F1 ' not in data
    pg.obj.Contents = ov.make_stream(data)
    fonts = pg.Resources.get('/Font')
    if fonts is not None and '/F1' in fonts:
        del fonts['/F1']
        if not len(fonts.keys()): del pg.Resources['/Font']
    return ov

def draw_icons(c, mega, solstice, level=None):
    """Megameetup always bottom-left, Solstice always bottom-right."""
    if mega:
        draw_svg(c, SVG[f'megameetup_{mega}'], MEGA_X, ICON_Y, MEGA_W, level)
    if solstice:
        draw_svg(c, SVG['solstice'], SOL_X, ICON_Y, SOL_W, level)

def draw_name(c, name, title, zone_c):
    navy = rl(print_correct(NAVY_SCREEN))
    maxw = SAFE[2] - SAFE[0] - 12
    size = NAME_MAXSIZE
    while pdfmetrics.stringWidth(name, 'Gothic-Demi', size) > maxw:
        size -= 0.25
    assert size >= MIN_TEXT
    cap = 0.739 * size
    c.setFillColorRGB(*navy)
    lines = [(name, 'Gothic-Demi', size)]
    if title:
        lines.append((title, 'Gothic-Book', NAME_TITLE_SIZE))
    gap = 0.70 * NAME_TITLE_SIZE
    block = cap + sum(gap + 0.739 * s for _, _, s in lines[1:])
    base = zone_c + NAME_LIFT + block / 2 - cap
    for text, font, sz in lines:
        w = pdfmetrics.stringWidth(text, font, sz)
        assert_safe(repr(text), CX - w / 2, base - 0.2 * sz, CX + w / 2, base + 0.739 * sz)
        c.setFont(font, sz); c.drawCentredString(CX, base, text)
        base -= gap + 0.739 * NAME_TITLE_SIZE

# ==== the original artwork, redrawn onto the card ==========================================
orig = pikepdf.open(SRC)
page = orig.pages[0]
res = page.Resources
src = page.Contents.read_bytes().decode('latin1')

def sub(old, new):
    global src
    assert src.count(old) == 1, (old, src.count(old))
    src = src.replace(old, new)

f = lambda v: ('%.4f' % v).rstrip('0').rstrip('.')
# skyline image: lower it, widen its clip
assert 403 - DT >= 357, 'the skyline must still reach the top of the art'
sub('24 247 234 119.001 re', f'24 {f(247 - DT)} 234 {f(119.001 + DT)} re')
sub('234 0 0 156 24 247 cm', f'234 0 0 156 24 {f(247 - DT)} cm')
fm2 = res.XObject.Fm2
fm2.BBox = Array([24, 403, 258, 247 - DT])
fm2.write(f'q\n/GS0 gs\n234 0 0 156 24 {f(247 - DT)} cm\n/Im0 Do\nQ\n'.encode())
# fade to white under the skyline: lower it by the same amount
fm3 = res.XObject.Fm3
fm3.BBox = Array([24, 366, 258, 236 - DT])
mtx = f'-0.0000057 130 130 0.0000057 141.0004883 {f(236 - DT)} cm'
fm3.write(f'q\n258 {f(236 - DT)} -234 {f(130 + DT)} re\nW n\nq\n0 g\n/GS0 gs\n{mtx}\nBX /Sh0 sh EX Q\nQ\n'.encode())
fm3.Resources.ExtGState.GS0.SMask.G.write(f'q\n0 g\n/GS0 gs\n{mtx}\nBX /Sh0 sh EX Q\n'.encode())
# navy band and its fade: taller (DB), and moved down to the bottom of the art (E)
sub('24 24 234 91.358 re', f'24 {f(24 - E)} 234 {f(91.358 + DB)} re')
sub('24 24 234 94.86 re', f'24 {f(24 - E)} 234 {f(94.86 + DB)} re')
bm_old = '0.0000041 -94.8603516 -94.8603516 -0.0000041 141 118.8613281 cm'
bm_new = f'0.0000041 -94.8603516 -94.8603516 -0.0000041 141 {f(118.8613281 + DB - E)} cm'
sub(bm_old, bm_new)
res.ExtGState.GS4.SMask.G.write(f'q\n0 g\n/GS0 gs\n{bm_new}\nBX /Sh0 sh EX Q\n'.encode())
# title: its soft shadow stays in the background art; the lettering itself is lifted out
dy = TITLE_BASE1 - 60.2354
sub('/GS5 gs\n/Fm4 Do', f'/GS5 gs\n1 0 0 1 0 {f(dy)} cm\n/Fm4 Do')
title_ops = ('BT\n0 0 0 0 k\n/TT0 1 Tf\n14 0 0 14 69.6089 60.2354 Tm\n[(East Coast )0.7(Rationalist )]TJ\n'
             '0.519 -1.2 Td\n[(Megamee)-0.6(tup 2025)]TJ\nET\n')
sub(title_ops, '')
# crop marks are not wanted on a card
marks = src[src.index('/OC /MC3 BDC'):]
assert marks.rstrip().endswith('EMC') and marks.count('BDC') == 1
src = src[:src.index('/OC /MC3 BDC')]
for key in ('/PieceInfo', '/Thumb'):              # Illustrator's private copy / stale thumbnail
    if key in page: del page[key]

# the background master: the edited artwork placed on a card-sized page
page.obj.Contents = orig.make_stream(f'q\n{f(S)} 0 0 {f(S)} {f(TX)} {f(TY)} cm\n{src}\nQ\n'.encode('latin1'))
page.MediaBox = Array([0, 0, CARD_W, CARD_H])
for key in ('/CropBox', '/TrimBox', '/BleedBox', '/ArtBox'):
    if key in page.obj: del page.obj[key]
buf = io.BytesIO(); orig.save(buf); buf.seek(0)

# render it once in CMYK, then convert to sRGB with the press profile
with pymupdf.open(stream=buf.getvalue(), filetype='pdf') as d:
    pix = d[0].get_pixmap(dpi=BG_PPI, colorspace=pymupdf.csCMYK, alpha=False)
    bg_cmyk = Image.frombytes('CMYK', (pix.width, pix.height), pix.samples)
BG_SCREEN = np.array(ImageCms.applyTransform(bg_cmyk, _cmyk2rgb))     # as it looks on screen
assert BG_SCREEN.shape[:2] == (round(CARD_H / 72 * BG_PPI), round(CARD_W / 72 * BG_PPI))

def card_to_px(x, y):
    return int(round(x / 72 * BG_PPI)), int(round((CARD_H - y) / 72 * BG_PPI))

# the white name area: the tallest run of pure-white rows across the art's width
xa, _ = card_to_px(ART_INSET + 6, 0); xb, _ = card_to_px(CARD_W - ART_INSET - 6, 0)
white = (BG_SCREEN[:, xa:xb] >= 254).all(axis=(1, 2))
runs, start = [], None
for i, w in enumerate(list(white) + [False]):
    if w and start is None: start = i
    if not w and start is not None: runs.append((start, i)); start = None
r0, r1 = max(runs, key=lambda r: r[1] - r[0])
ZONE_TOP = CARD_H - r0 / BG_PPI * 72
ZONE_BOTTOM = CARD_H - r1 / BG_PPI * 72
NAME_ZONE_C = (ZONE_TOP + ZONE_BOTTOM) / 2

# the title lettering, as live text in the original Century Gothic
tt0 = res.Font.TT0
widths = lambda s: sum(float(tt0.Widths[ord(ch) - int(tt0.FirstChar)]) for ch in s) / 1000.0
x6 = 69.6089 + 0.519 * 14 + 14 * (widths('Megameetup 202') + 0.0006)
SIX_SIZE = 14 * 718.0 / 739.0                    # match Century Gothic's digit height
cap_h = float(tt0.FontDescriptor.CapHeight) / 1000
line1_w = 14 * (widths('East Coast Rationalist') - 0.0007)
line2_w = 14 * (widths('Megameetup 202') + 0.56 - 0.0006)
for (x, base, w) in ((69.6089, TITLE_BASE1, line1_w), (69.6089 + 0.519 * 14, TITLE_BASE1 - 16.8, line2_w)):
    assert_safe('title', TX + S * x, TY + S * (base - 0.2 * 14), TX + S * (x + w), TY + S * (base + cap_h * 14))
assert 14 * S >= MIN_TEXT

def six(c):
    c.setFillColorRGB(1, 1, 1); c.setFont('Gothic-Demi', SIX_SIZE)
    c.drawString(x6 + (0.560 * 14 - pdfmetrics.stringWidth('6', 'Gothic-Demi', SIX_SIZE)) / 2,
                 TITLE_BASE1 - 1.2 * 14, '6')

# ==== assembling the card PDFs ===============================================================
def tag_srgb(pdf, resources, icc):
    """Declare that this content's RGB colours are sRGB."""
    cs = resources.get('/ColorSpace')
    if cs is None:
        resources.ColorSpace = cs = Dictionary()
    cs.DefaultRGB = Array([Name.ICCBased, icc])

def new_card_pdf():
    out = pikepdf.new()
    icc = out.make_stream(SRGB_ICC); icc.N = 3; icc.Alternate = Name.DeviceRGB
    return out, icc

def image_xobject(out, icc, rgb8):
    h, w = rgb8.shape[:2]
    st = out.make_stream(zlib.compress(np.ascontiguousarray(rgb8).tobytes(), 9))
    st.Type, st.Subtype = Name.XObject, Name.Image
    st.Width, st.Height, st.BitsPerComponent = w, h, 8
    st.ColorSpace = Array([Name.ICCBased, icc])
    st.Filter = Name.FlateDecode
    return st

def form_from(out, icc, ov):
    fx = out.copy_foreign(ov.pages[0].as_form_xobject())
    if '/Resources' not in fx: fx.Resources = Dictionary()
    tag_srgb(out, fx.Resources, icc)
    return fx

def title_form(out, icc):
    six_pdf = overlay_pdf(six, (282, 390))
    fx = out.make_stream(
        ('q\n1 1 1 rg\nBT\n/TT0 1 Tf\n14 0 0 14 69.6089 %s Tm\n[(East Coast )0.7(Rationalist )]TJ\n'
         '0.519 -1.2 Td\n[(Megamee)-0.6(tup 202)]TJ\nET\nQ\nq\n/FmSix Do\nQ\n' % f(TITLE_BASE1)).encode())
    fx.Type, fx.Subtype = Name.XObject, Name.Form
    fx.BBox = Array([0, 0, 282, 390])
    fx.Matrix = Array([S, 0, 0, S, TX, TY])
    fx.Resources = Dictionary(Font=Dictionary(TT0=out.copy_foreign(tt0)),
                              XObject=Dictionary(FmSix=form_from(out, icc, six_pdf)))
    tag_srgb(out, fx.Resources, icc)
    return fx

def add_page(out, icc, xobjects, content):
    pg = Dictionary(Type=Name.Page, MediaBox=Array([0, 0, CARD_W, CARD_H]),
                    Resources=Dictionary(XObject=Dictionary(xobjects)))
    tag_srgb(out, pg.Resources, icc)
    pg.Contents = out.make_stream(
        (f'q\n1 0 0 1 {f(NUDGE_X)} 0 cm\n' + content + 'Q\n').encode())
    out.pages.append(pikepdf.Page(pg))

def badge_pdf(cards, label):
    out, icc = new_card_pdf()
    bg = image_xobject(out, icc, print_correct(BG_SCREEN))
    title = title_form(out, icc)
    clip = art_outline()
    for mega, solstice, name, ttl in cards:
        xo = {'/Bg': bg, '/Title': title}
        ov = overlay_pdf(lambda c: (draw_icons(c, mega, solstice), name and draw_name(c, name, ttl, NAME_ZONE_C)))
        xo['/Art'] = form_from(out, icc, ov)
        add_page(out, icc, xo,
                 f'q\n{clip}\nW n\n{f(CARD_W)} 0 0 {f(CARD_H)} 0 0 cm\n/Bg Do\nQ\n'
                 'q\n/Title Do\nQ\nq\n/Art Do\nQ\n')
    with out.open_metadata() as meta:
        meta['dc:title'] = f'East Coast Rationalist Megameetup 2026 name badges ({label})'
    return out

# ==== colour proof card ==========================================================================
def proof_pdf():
    out, icc = new_card_pdf()
    # a strip of the real artwork: the skyline under the title
    sx0, sy0 = card_to_px(170, 300)
    sx1, sy1 = card_to_px(170 + 66, 300 - 52)
    sky = BG_SCREEN[sy0:sy1, sx0:sx1]
    def d(c):
        x0, x1 = SAFE[0], SAFE[2]
        top = SAFE[3]
        c.setFillColorRGB(0, 0, 0)
        c.setFont('Gothic-Demi', 9); c.drawString(x0, top - 9, 'Colour proof · Megameetup 2026 badges')
        c.setFont('Gothic-Book', 6.5)
        c.drawString(x0, top - 19, 'Print this on the badge stock. Pick the row that looks most')
        c.drawString(x0, top - 27, 'like the screen and set PRINT_LEVEL in build.py to it.')
        row_h, gap = 52.0, 8.0
        y = top - 38
        for level in LEVELS:
            y -= row_h
            navy = rl(print_correct(NAVY_SCREEN, level))
            c.setFillColorRGB(0, 0, 0)
            c.setFont('Gothic-Demi', 18); c.drawCentredString(x0 + 9, y + row_h / 2 - 6, str(level))
            # the band colour with both icons, the skyline, and name lettering
            c.setFillColorRGB(*navy); c.rect(x0 + 22, y, 70, row_h, stroke=0, fill=1)
            draw_svg(c, SVG['megameetup_full'], x0 + 22 + 18, y + row_h / 2, 30, level, halo=1.2)
            draw_svg(c, SVG['solstice'], x0 + 22 + 52, y + row_h / 2, 26, level, halo=1.2)
            c.drawImage(ImageReader(Image.fromarray(print_correct(sky, level))), x0 + 96, y, 66, row_h)
            c.setFillColorRGB(*navy)
            c.setFont('Gothic-Demi', 15); c.drawString(x0 + 168, y + row_h / 2 + 2, 'Beal')
            c.setFont('Gothic-Book', 7); c.drawString(x0 + 168, y + row_h / 2 - 10, 'Organizer')
            y -= gap
        c.setFillColorRGB(0, 0, 0); c.setFont('Gothic-Book', 6.5)
        c.drawString(x0, y + gap - 14, f'0 = colours as on screen. The badges are set to level {PRINT_LEVEL}.')
    ov = overlay_pdf(d)
    add_page(out, icc, {'/Art': form_from(out, icc, ov)}, 'q\n/Art Do\nQ\n')
    with out.open_metadata() as meta:
        meta['dc:title'] = 'Megameetup 2026 badges: colour proof card'
    return out

# ==== write and check ===============================================================================
os.makedirs(OUTDIR, exist_ok=True)
# clear out files from earlier runs, so a smaller run can't leave a stale batch behind
for old in os.listdir(OUTDIR):
    if re.fullmatch(r'Megameetup2026-(badges-\d+(-preview)?\.(pdf|png)|fronts\.pdf|backs\.pdf|preview\.png)', old):
        os.remove(os.path.join(OUTDIR, old))

batches = [VARIANTS[i:i + BADGES_PER_FILE] for i in range(0, len(VARIANTS), BADGES_PER_FILE)]
digits = max(2, len(str(len(batches))))
files = {}
for n, cards in enumerate(batches, 1):
    first = (n - 1) * BADGES_PER_FILE + 1
    path = os.path.join(OUTDIR, f'Megameetup2026-badges-{n:0{digits}d}.pdf')
    badge_pdf(cards, f'cards {first}-{first + len(cards) - 1} of {len(VARIANTS)}').save(
        path, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    files[path] = first
PROOF = os.path.join(OUTDIR, 'Megameetup2026-color-proof.pdf')
proof_pdf().save(PROOF, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)

def content_ops(obj):
    return {str(op) for _, op in pikepdf.parse_content_stream(obj)}

def check(path):
    """The guide's 'before you send' list, as far as a script can check it."""
    with pikepdf.open(path) as p:
        for pg in p.pages:
            assert [float(v) for v in pg.MediaBox] == [0, 0, CARD_W, CARD_H]
            assert '/TrimBox' not in pg.obj and '/BleedBox' not in pg.obj
            assert not {'k', 'K'} & content_ops(pg), 'CMYK colour on a page'
            bg = pg.Resources.XObject.get('/Bg')
            if bg is not None:                # the shared background fills the card
                assert bg.Width / (CARD_W / 72) >= 299, 'background under 300 ppi'
        for obj in p.objects:
            if not isinstance(obj, pikepdf.Stream):
                continue
            if obj.get('/Subtype') == Name.Image:
                cs = obj.ColorSpace          # sRGB profile, or RGB under a DefaultRGB of sRGB
                assert cs == Name.DeviceRGB or (cs[0] == Name.ICCBased and int(cs[1].N) == 3), cs
            if obj.get('/Subtype') == Name.Form:
                assert not {'k', 'K'} & content_ops(obj), 'CMYK colour in a form'
    with pymupdf.open(path) as d:
        for pg in d:
            for font in pg.get_fonts(full=True):
                assert font[1] != 'n/a', f'font not embedded: {font[3]}'
            for b in pg.get_text('dict')['blocks']:
                for line in b.get('lines', []):
                    for span in line['spans']:
                        assert span['size'] >= MIN_TEXT - 0.01, span
        return len(d)

for path, first in files.items():
    n = check(path)
    print(f'{os.path.basename(path)}: cards {first}-{first + n - 1}, 3.5 x 5.5 in, sRGB, fonts embedded')
assert check(PROOF) == 1
print(f'{os.path.basename(PROOF)}: 1 card, 3.5 x 5.5 in, sRGB, fonts embedded')

# ==== preview ===================================================================================
def write_preview(pdf_path, png_path, dpi=150, cols=5):
    """Every card in the PDF side by side on a grey sheet. The colours are only
    approximate (the screen can't show how the printer will lay down ink)."""
    with pymupdf.open(pdf_path) as d:
        cards = []
        for pg in d:
            pix = pg.get_pixmap(dpi=dpi, alpha=False, colorspace=pymupdf.csRGB)
            cards.append(Image.frombytes('RGB', (pix.width, pix.height), pix.samples))
    w, h = cards[0].size
    gap = round(34 * dpi / 150)
    cols = min(cols, len(cards))
    rows = -(-len(cards) // cols)
    sheet = Image.new('RGB', (cols * w + (cols + 1) * gap, rows * h + (rows + 1) * gap), (226, 228, 233))
    for i, im in enumerate(cards):
        r, c = divmod(i, cols)
        sheet.paste(im, (gap + c * (w + gap), gap + r * (h + gap)))
    sheet.save(png_path)

for path in files:
    preview = path[:-len('.pdf')] + '-preview.png'
    write_preview(path, preview)
    print(f'{os.path.basename(preview)}: preview')
print(f'print correction: level {PRINT_LEVEL} {LEVELS[PRINT_LEVEL]}; name area {ZONE_BOTTOM:.0f}-{ZONE_TOP:.0f} pt')
