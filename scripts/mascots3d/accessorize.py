"""accessorize.py <cutdir> <outdir>: give each cut-out a 'smart' persona by painting glossy accessories on it (2D), before TripoSR turns them into geometry.
Anchors are hand-picked on the 600px-tall cut-outs (see GRID in README); re-pick them if the cut-outs change."""
import sys, math
from PIL import Image, ImageDraw, ImageFilter, ImageChops
K = 3  # supersampling

def rot(pts, ang, c):
    a = math.radians(ang); ca, sa = math.cos(a), math.sin(a)
    return [(c[0] + (x - c[0]) * ca - (y - c[1]) * sa, c[1] + (x - c[0]) * sa + (y - c[1]) * ca) for x, y in pts]

class Art:
    def __init__(self, im):
        self.s = im.size; self.im = im.resize((im.width * K, im.height * K), Image.LANCZOS)
    def mask(self, fn):
        m = Image.new('L', self.im.size, 0); d = ImageDraw.Draw(m); fn(d); return m
    def put(self, fn, col, ol=None, shadow=True, gloss=True, ow=2):
        """fn(d) draws the shape in *3x* coords via helpers below; col = base RGB; ol = outline RGB (default darker col)."""
        m = self.mask(fn); bb = m.getbbox()
        if not bb: return
        if shadow:
            sh = m.filter(ImageFilter.GaussianBlur(2 * K)).point(lambda v: v * 0.35); sh = ImageChops.offset(sh, 2 * K, 3 * K)
            self.im.paste((0, 0, 0), mask=sh)
        ol = ol or tuple(int(c * 0.5) for c in col)
        big = m.filter(ImageFilter.MaxFilter(2 * ow * K + 1))
        self.im.paste(ol, mask=big)
        h = bb[3] - bb[1] or 1
        grad = Image.linear_gradient('L').resize((m.width, m.height)); lay = Image.new('RGB', m.size, col)
        top = Image.new('RGB', m.size, tuple(min(255, int(c * 1.3 + 25)) for c in col)); bot = Image.new('RGB', m.size, tuple(int(c * 0.72) for c in col))
        y0 = bb[1]; g = Image.new('L', m.size, 0)
        g.paste(Image.linear_gradient('L').resize((m.width, h)), (0, y0))
        g = g.point(lambda v: v)  # 0 at top .. 255 at bottom of bbox
        lay = Image.composite(bot, top, g)
        lay = Image.blend(Image.new('RGB', m.size, col), lay, 0.8)
        self.im.paste(lay, mask=m)
        if gloss:
            gm = Image.new('L', m.size, 0); ImageDraw.Draw(gm).ellipse([bb[0] + (bb[2] - bb[0]) * .15, bb[1] + h * .1, bb[0] + (bb[2] - bb[0]) * .5, bb[1] + h * .35], fill=110)
            gm = ImageChops.multiply(gm.filter(ImageFilter.GaussianBlur(3 * K)), m); self.im.paste((255, 255, 255), mask=gm)
    def done(self):
        return self.im.resize(self.s, Image.LANCZOS)

def E(c, rx, ry=None):  # ellipse fn
    ry = ry or rx
    return lambda d: d.ellipse([(c[0] - rx) * K, (c[1] - ry) * K, (c[0] + rx) * K, (c[1] + ry) * K], fill=255)
def P(pts): return lambda d: d.polygon([(x * K, y * K) for x, y in pts], fill=255)
def L(pts, w): return lambda d: (d.line([(x * K, y * K) for x, y in pts], fill=255, width=int(w * K), joint='curve'), [d.ellipse([(x - w / 2) * K, (y - w / 2) * K, (x + w / 2) * K, (y + w / 2) * K], fill=255) for x, y in (pts[0], pts[-1])])
def RR(b, r): return lambda d: d.rounded_rectangle([v * K for v in b], r * K, fill=255)
def both(*fns): return lambda d: [f(d) for f in fns]
def ring(c, r, w): return lambda d: d.ellipse([(c[0] - r) * K, (c[1] - r) * K, (c[0] + r) * K, (c[1] + r) * K], outline=255, width=int(w * K))
def star(c, r):
    return P([(c[0] + (r if i % 2 == 0 else r * .45) * math.sin(math.pi * i / 5), c[1] - (r if i % 2 == 0 else r * .45) * math.cos(math.pi * i / 5)) for i in range(10)])
def quad(a, b, c, d_, n=14):  # bezier-ish arc through 4 pts for tubes
    return [tuple((1 - t) ** 3 * a[i] + 3 * (1 - t) ** 2 * t * b[i] + 3 * (1 - t) * t * t * c[i] + t ** 3 * d_[i] for i in range(2)) for t in [j / n for j in range(n + 1)]]

BRASS, NAVY, WHITE, GLASS, BROWN = (222, 170, 70), (45, 60, 120), (245, 245, 250), (150, 215, 240), (110, 70, 45)

def goggles(a, cx, cy, r, gap, lens, strap, rim):
    xs = (cx - gap, cx + gap)
    a.put(L([(cx - gap - r - 40, cy + 6), (cx + gap + r + 40, cy + 6)], 12), strap)
    for x in xs: a.put(E((x, cy), r + 5), rim)
    for x in xs: a.put(E((x, cy), r - 2), lens, ol=(40, 40, 50))
    a.put(L([(xs[0] + r, cy), (xs[1] - r, cy)], 8), rim, shadow=False)

def glasses(a, c1, c2, r, col=(40, 40, 55)):
    for c in (c1, c2): a.put(ring(c, r, 5), col, shadow=False, gloss=False)
    a.put(L([c1, c2], 4) if False else L([(c1[0] + r, c1[1] - 2), (c2[0] - r, c2[1] - 2)], 4), col, shadow=False, gloss=False)

def headphones(a, cl, cr, top, col, cup):
    a.put(L(quad((cl[0], cl[1] - 10), (cl[0] - 12, top - 70), (cr[0] + 12, top - 70), (cr[0], cr[1] - 10)), 9), col)
    for c in (cl, cr): a.put(RR([c[0] - 17, c[1] - 26, c[0] + 17, c[1] + 26], 14), cup)

def flask(a, x, y, h, liquid=(80, 200, 120)):  # base centre (x,y) bottom
    w = h * .62
    body = [(x - w * .13, y - h), (x + w * .13, y - h), (x + w * .13, y - h * .6), (x + w / 2, y - h * .08), (x + w * .4, y), (x - w * .4, y), (x - w / 2, y - h * .08), (x - w * .13, y - h * .6)]
    a.put(P(body), (215, 240, 250), ol=(70, 110, 140))
    a.put(P([(x - w * .43, y - h * .3), (x + w * .43, y - h * .3), (x + w * .5, y - h * .08), (x + w * .4, y), (x - w * .4, y), (x - w / 2, y - h * .08)]), liquid, shadow=False, ow=1)
    a.put(RR([x - w * .17, y - h * 1.07, x + w * .17, y - h * .97], 3), (150, 100, 60), shadow=False)

def bulb(a, c, r):
    a.put(L([(c[0], c[1] + r * .6), (c[0], c[1] - r * .2)], 4) , (255, 150, 30), shadow=False, gloss=False) if False else None
    a.put(both(E(c, r), P([(c[0] - r * .55, c[1] + r * .6), (c[0] + r * .55, c[1] + r * .6), (c[0] + r * .4, c[1] + r * 1.15), (c[0] - r * .4, c[1] + r * 1.15)])), (255, 225, 80), ol=(190, 130, 30))
    a.put(RR([c[0] - r * .45, c[1] + r * 1.05, c[0] + r * .45, c[1] + r * 1.35], 6), (150, 155, 170))
    a.put(RR([c[0] - r * .3, c[1] + r * 1.3, c[0] + r * .3, c[1] + r * 1.5], 6), (110, 115, 130), shadow=False)

def mortarboard(a, cx, cy, w):  # cy = where cap meets head
    a.put(P([(cx - w * .3, cy - 30), (cx + w * .3, cy - 30), (cx + w * .33, cy + 8), (cx - w * .33, cy + 8)]), NAVY)
    a.put(P([(cx - w * .62, cy - 28), (cx + w * .02, cy - 58), (cx + w * .66, cy - 28), (cx + w * .02, cy)]), (35, 45, 95))
    a.put(L([(cx + w * .02, cy - 28), (cx + w * .5, cy - 22), (cx + w * .52, cy + 28)], 4), (240, 190, 50), shadow=False, gloss=False)
    a.put(E((cx + w * .52, cy + 32), 8, 12), (240, 190, 50))
    a.put(E((cx + w * .02, cy - 29), 6), (240, 190, 50), shadow=False)

def scroll(a, c, ln, wd, ang):
    pts = lambda p: rot(p, ang, c)
    a.put(P(pts([(c[0] - ln / 2, c[1] - wd / 2), (c[0] + ln / 2, c[1] - wd / 2), (c[0] + ln / 2, c[1] + wd / 2), (c[0] - ln / 2, c[1] + wd / 2)])), (250, 238, 205), ol=(150, 120, 70))
    for s in (-1, 1): a.put(P(pts([(c[0] + s * ln / 2 - 7, c[1] - wd / 2 - 4), (c[0] + s * ln / 2 + 7, c[1] - wd / 2 - 4), (c[0] + s * ln / 2 + 7, c[1] + wd / 2 + 4), (c[0] + s * ln / 2 - 7, c[1] + wd / 2 + 4)])), (230, 200, 140), shadow=False)
    a.put(P(pts([(c[0] - 7, c[1] - wd / 2 - 1), (c[0] + 7, c[1] - wd / 2 - 1), (c[0] + 7, c[1] + wd / 2 + 1), (c[0] - 7, c[1] + wd / 2 + 1)])), (210, 50, 60), shadow=False)

def palette(a, c, s):
    a.put(both(E(c, s), E((c[0] + s * .55, c[1] + s * .55), s * .45)), (215, 170, 110), ol=(110, 70, 40))
    a.put(E((c[0] + s * .45, c[1] + s * .35), s * .13), (250, 245, 235), shadow=False, gloss=False)
    for dx, dy, col in ((-.55, -.2, (230, 60, 60)), (-.2, -.55, (60, 130, 230)), (.25, -.5, (250, 210, 50)), (-.6, .25, (70, 190, 90))):
        a.put(E((c[0] + dx * s, c[1] + dy * s), s * .18), col, shadow=False)

def canvas(a, c, w, h):  # framed painting that also hides the lifebuoy
    x0, y0, x1, y1 = c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2
    a.put(RR([x0, y0, x1, y1], 6), (150, 100, 55))
    a.put(RR([x0 + 9, y0 + 9, x1 - 9, y1 - 9], 3), (130, 200, 245), shadow=False, gloss=False, ow=1)
    a.put(E((x0 + w * .62, y0 + h * .3), w * .14), (255, 215, 60), shadow=False, gloss=False, ow=1)
    a.put(P([(x0 + 9, y1 - 9), (x0 + 9, y1 - h * .35), (x0 + w * .4, y1 - h * .45), (x1 - 9, y1 - h * .3), (x1 - 9, y1 - 9)]), (80, 175, 95), shadow=False, gloss=False, ow=1)
    a.put(P([(x0 + w * .55, y1 - h * .33), (x0 + w * .8, y1 - h * .55), (x1 - 9, y1 - h * .3)]), (200, 85, 100), shadow=False, gloss=False, ow=1)

def beret(a, cx, cy, w, col):
    a.put(E((cx, cy), w / 2, w * .22), col)
    a.put(RR([cx - 4, cy - w * .3, cx + 4, cy - w * .15], 3), tuple(int(v * .7) for v in col), shadow=False)

def books(a, x, y, w):  # stack, bottom centre (x,y)
    h = w * .22
    for i, (col, dx) in enumerate((((50, 110, 200), 0), ((220, 70, 70), 6), ((70, 170, 100), -4))):
        top = y - h * (i + 1)
        a.put(RR([x - w / 2 + dx, top, x + w / 2 + dx, top + h], 4), col)
        a.put(RR([x - w / 2 + dx + 6, top + h * .3, x + w / 2 + dx - 3, top + h * .7], 2), (250, 245, 230), shadow=False, gloss=False, ow=1)

def stethoscope(a, top_l, top_r, bottom):
    a.put(L(quad(top_l, (top_l[0] + 5, bottom[1] - 10), (bottom[0] - 40, bottom[1]), bottom), 11), (70, 75, 90), gloss=False)
    a.put(L(quad(top_r, (top_r[0] - 5, bottom[1] - 10), (bottom[0] + 40, bottom[1]), bottom), 11), (70, 75, 90), gloss=False, shadow=False)
    a.put(E(bottom, 21), (200, 205, 215), ol=(70, 75, 90)); a.put(E(bottom, 8), (130, 140, 160), shadow=False)

def head_mirror(a, c, r, band_y, x0, x1):
    a.put(E(c, r), (200, 210, 225), ol=(110, 115, 130), ow=3)
    a.put(E(c, r * .65), (140, 200, 235), shadow=False, ow=1)

def patch(a, c, r):
    a.put(E(c, r), (40, 55, 120), ol=(240, 240, 250), ow=3); a.put(star(c, r * .7), (255, 215, 70), shadow=False)

def code_badge(a, c, w):
    a.put(RR([c[0] - w, c[1] - w * .7, c[0] + w, c[1] + w * .7], 8), (30, 45, 70), ol=(15, 20, 35), gloss=False)
    g = (90, 235, 140); s = w * .3
    a.put(L([(c[0] - w * .35 + s * .4, c[1] - s), (c[0] - w * .35 - s * .4, c[1]), (c[0] - w * .35 + s * .4, c[1] + s)], 5), g, shadow=False, gloss=False, ow=0)
    a.put(L([(c[0] + w * .35 - s * .4, c[1] - s), (c[0] + w * .35 + s * .4, c[1]), (c[0] + w * .35 - s * .4, c[1] + s)], 5), g, shadow=False, gloss=False, ow=0)
    a.put(L([(c[0] + s * .3, c[1] - s * 1.1), (c[0] - s * .3, c[1] + s * 1.1)], 5), g, shadow=False, gloss=False, ow=0)

def erase(a, fn):
    m = a.mask(fn); al = a.im.getchannel('A'); a.im.putalpha(ImageChops.subtract(al, m))

def erase_blue(a, box):  # remove leftover hat ribbon: blue pixels inside box (1x coords)
    import numpy as np
    x0, y0, x1, y1 = [v * K for v in box]; v = np.array(a.im); r = v[y0:y1, x0:x1].astype(int)
    r[..., 3] = np.where(((r[..., 2] > r[..., 0] + 40) & (r[..., 2] > r[..., 1] + 10)) | (r[..., 3] < 235), 0, r[..., 3]); v[y0:y1, x0:x1] = r; a.im = Image.fromarray(v.astype('uint8'))

def fill_body(a, pts, at):  # feathered patch in the body colour sampled at `at` (1x coords)
    col = a.im.getpixel((at[0] * K, at[1] * K))[:3]; m = a.mask(P(pts)).filter(ImageFilter.GaussianBlur(5 * K))
    al = a.im.getchannel('A'); a.im.paste(col, mask=m); a.im.putalpha(ImageChops.lighter(al, m))

# ---- personas (anchors read off work/*.png, 600 px tall) ----
def redpanda(a):  # Scientist
    goggles(a, 232, 86, 24, 36, (170, 230, 250), (235, 235, 240), (200, 205, 215)); flask(a, 62, 118, 78)
def wolf(a):  # Coder
    a.put(L(quad((205, 222), (215, 300), (320, 300), (330, 222)), 9), (60, 65, 85))  # headphones worn round the neck (a band over the head made TripoSR bury the glasses)
    for x in (203, 332): a.put(RR([x - 17, 212, x + 17, 262], 14), (230, 70, 90))
    code_badge(a, (330, 330), 28)
def bunny(a):  # Doctor
    head_mirror(a, (205, 160), 28, 190, 95, 320); stethoscope(a, (118, 402), (278, 402), (198, 478))
def fox(a):  # Inventor
    goggles(a, 235, 106, 26, 36, (255, 170, 60), (110, 70, 45), BRASS)
    erase(a, E((80, 392), 74, 80)); a.put(E((80, 388), 70, 74), (255, 255, 255), shadow=False, gloss=False, ol=(255, 255, 255)) if False else None
    bulb(a, (78, 370), 56)
def panda(a):  # Graduate
    erase(a, P([(55, 0), (290, 0), (290, 95), (260, 98), (150, 108), (80, 98), (55, 90)])); erase(a, RR([345, 160, 450, 330], 20))
    mortarboard(a, 165, 112, 250); scroll(a, (392, 330), 120, 34, -78)
def cat(a):  # Astronaut
    headphones(a, (24, 128), (268, 118), 38, (235, 235, 245), (225, 80, 70)); a.put(L(quad((24, 150), (20, 200), (50, 215), (95, 205)), 6), (60, 65, 80), gloss=False); a.put(E((98, 204), 9), (60, 65, 80), shadow=False)
    patch(a, (250, 330), 30)
def duck(a):  # Artist
    erase(a, P([(105, 0), (350, 0), (350, 100), (330, 95), (200, 97), (110, 90)])); erase_blue(a, (300, 90, 400, 190))
    beret(a, 222, 92, 170, (200, 55, 70)); canvas(a, (74, 482), 132, 222)
def schoolbunny(a):  # Scholar
    glasses(a, (128, 188), (218, 188), 30, (150, 90, 40)); books(a, 345, 470, 86)

PERSONAS = dict(redpanda=redpanda, wolf=wolf, bunny=bunny, fox=fox, panda=panda, cat=cat, duck=duck, schoolbunny=schoolbunny)
if __name__ == '__main__':
    only = sys.argv[3:] or PERSONAS
    for n in only:
        a = Art(Image.open(f'{sys.argv[1]}/{n}.png').convert('RGBA')); PERSONAS[n](a); a.done().save(f'{sys.argv[2]}/{n}.png')
