"""릴스·쇼츠 전용 영상.

카드뉴스 이미지를 이어 붙이지 않고, 9:16 화면에 맞춰 따로 그립니다.
여섯 가지 디자인이 회차 내용에 맞춰 바뀌므로 프로필에서 서로 다르게 보입니다.

  receipt 명세서 · sticky 메모지 · phone 밤의 휴대폰
  note 형광펜 노트 · chat 대화창 · poster 큰 글씨 포스터

회차별 디자인은 아래 PLAN 에서 바꿉니다.
posts.json 의 회차에 "reel_style": "chat" 처럼 적으면 그 값이 먼저 쓰입니다.
"""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFilter

import fonts
import video
from render import wrap

log = logging.getLogger(__name__)

W, H = 1080, 1920
FPS = 30
COVER_SEC, BODY_SEC, CTA_SEC = 3.2, 3.6, 3.8
ANIM = 0.38                 # 글이 나타나는 시간
TRANS = 0.30                # 장면이 넘어가는 시간
BRAND = "IT기업에서 하루하루 어휴"

# 디자인마다 짝지은 배경음악 6곡이 한 파일에 30초 간격으로 들어 있습니다.
# 이 영상을 위해 직접 만든 곡이라 유튜브·인스타 어디서나 쓸 수 있습니다.
MUSIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reels_music.m4a")
MUSIC_ORDER = ["receipt", "sticky", "phone", "note", "chat", "poster"]
MUSIC_SLOT = 30

# 회차: (디자인, 색 번호). 이웃한 회차끼리 디자인이 겹치지 않습니다.
PLAN = {
    1: ("poster", 0), 2: ("sticky", 0), 3: ("note", 0), 4: ("poster", 1),
    5: ("receipt", 0), 6: ("chat", 0), 7: ("poster", 2), 8: ("phone", 0),
    9: ("note", 1), 10: ("poster", 3), 11: ("sticky", 1), 12: ("note", 2),
    13: ("receipt", 1), 14: ("chat", 1), 15: ("poster", 0), 16: ("note", 0),
    17: ("chat", 2), 18: ("phone", 1), 19: ("receipt", 0), 20: ("sticky", 0),
    21: ("phone", 0), 22: ("note", 1), 23: ("chat", 0), 24: ("poster", 0),
}


# ── 그리기 도구 ─────────────────────────────────────────
def sans(size, bold=True):
    return fonts.sans(size, "bold" if bold else "regular")


def tw(text, font):
    return int(font.getlength(text))


_probe = ImageDraw.Draw(Image.new("L", (8, 8)))


def fit(lines, font_fn, size, max_w, max_h, lh, min_size=30):
    """가로·세로 안에 들어갈 때까지 글자를 줄인다. (폰트, 줄 목록, 줄 간격)"""
    while True:
        f = font_fn(size)
        out = [x for ln in lines for x in wrap(_probe, ln, f, max_w)]
        # 한두 글자만 남는 줄이 생기면 조금 더 줄여 본다
        orphan = len(out) > len(lines) and size > min_size + 16
        if (len(out) * size * lh <= max_h and not orphan) or size <= min_size:
            return f, out, int(size * lh)
        size -= 2


def text_im(text, font, fill, pad=8):
    a, d = font.getmetrics()
    im = Image.new("RGBA", (tw(text, font) + pad * 2, a + d + pad), fill + (0,))
    ImageDraw.Draw(im).text((pad, 0), text, font=font, fill=fill + (255,))
    return im


def shape(w, h, fn):
    """2배로 그린 뒤 줄여 가장자리를 매끈하게 한다."""
    im = Image.new("RGBA", (w * 2, h * 2), (0, 0, 0, 0))
    fn(ImageDraw.Draw(im))
    return im.resize((w, h), Image.LANCZOS)


def box(w, h, fill, r=0, outline=None, line=0):
    return shape(w, h, lambda d: d.rounded_rectangle(
        [line, line, w * 2 - 1 - line, h * 2 - 1 - line], radius=r * 2,
        fill=fill + (255,), outline=(outline + (255,)) if outline else None,
        width=line * 2))


def shadowed(im, blur=22, dy=16, alpha=70):
    """그림자를 붙인 이미지와, 원본이 시작되는 여백(px)."""
    p = blur * 2
    out = Image.new("RGBA", (im.width + p * 2, im.height + p * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.putalpha(im.getchannel("A").point(lambda v: v * alpha // 255))
    out.paste(sh, (p, p + dy))
    out = out.filter(ImageFilter.GaussianBlur(blur))
    out.alpha_composite(im, (p, p))
    return out, p


def gradient(top, bottom):
    g = Image.new("RGB", (1, H))
    for y in range(H):
        k = y / (H - 1)
        g.putpixel((0, y), tuple(int(a + (b - a) * k) for a, b in zip(top, bottom)))
    return g.resize((W, H))


CIRCLED = "①②③④⑤"


def number_of(post, i):
    """화면에 크게 쓸 번호와 제목. 제목에 ①②③ 이 있으면 그 번호만 쓴다."""
    title = post["slides"][i]["title"]
    if title[0] in CIRCLED:
        return str(CIRCLED.index(title[0]) + 1), title[1:].strip()
    marked = any(x["title"][0] in CIRCLED for x in post["slides"])
    return ("" if marked else str(i + 1)), title


class Scene:
    def __init__(self, bg, sec):
        self.bg, self.sec, self.layers = bg.convert("RGB"), sec, []

    def paste(self, im, x, y):
        """처음부터 보이는 요소"""
        self.bg.paste(im, (int(x), int(y)), im)

    def add(self, im, x, y, t, fx="up"):
        """t초에 나타나는 요소. fx: up 아래에서 · left 왼쪽에서 · wipe 쓸어서 · pop 커지며"""
        self.layers.append((t, im, int(x), int(y), fx))

    def lines(self, lines, font, fill, x, y, step, t=None, gap=0.16, fx="up",
              center=None):
        for i, ln in enumerate(lines):
            im = text_im(ln, font, fill)
            px = (center - im.width // 2) if center else x - 8
            if t is None:
                self.paste(im, px, y + i * step)
            else:
                self.add(im, px, y + i * step, t + i * gap, fx)
        return y + len(lines) * step

    def frames(self):
        """(RGB 이미지, 반복 횟수)를 차례로 내놓는다. 멈춘 화면은 한 번만 그린다."""
        total = int(round(self.sec * FPS))
        base = self.bg.copy()
        todo = sorted(self.layers, key=lambda a: a[0])
        n = 0
        while n < total:
            t = n / FPS
            while todo and t >= todo[0][0] + ANIM:
                _, im, x, y, _fx = todo.pop(0)
                base.paste(im, (x, y), im)
            live = [a for a in todo if a[0] <= t]
            if live:
                f = base.copy()
                for a in live:
                    _draw_live(f, a, (t - a[0]) / ANIM)
                yield f, 1
                n += 1
            else:
                nxt = int(todo[0][0] * FPS) + 1 if todo else total
                hold = max(1, min(nxt, total) - n)
                yield base.copy(), hold
                n += hold

    def last(self):
        im = self.bg.copy()
        for _t, i, x, y, _fx in sorted(self.layers, key=lambda a: a[0]):
            im.paste(i, (x, y), i)
        return im


def _draw_live(frame, layer, p):
    _t, im, x, y, fx = layer
    e = 1 - (1 - min(1, max(0, p))) ** 3
    if fx == "wipe":
        w = max(1, int(im.width * e))
        part = im.crop((0, 0, w, im.height))
        frame.paste(part, (x, y), part)
        return
    if fx == "pop":
        k = 0.72 + 0.28 * e
        s = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))),
                      Image.BILINEAR)
        x, y, im = x + (im.width - s.width) // 2, y + (im.height - s.height) // 2, s
    elif fx == "left":
        x -= int(70 * (1 - e))
    else:
        y += int(46 * (1 - e))
    frame.paste(im, (x, y), im.getchannel("A").point(lambda v: int(v * e)))


# ── 디자인 공통 ─────────────────────────────────────────
class Style:
    PAL = [{}]
    move = "left"               # 장면이 넘어가는 방향

    def __init__(self, variant=0):
        self.c = self.PAL[variant % len(self.PAL)]

    def plain(self):
        """마지막 장면의 배경 (장식이 버튼과 겹치는 디자인만 따로 정한다)"""
        return self.background()

    def brand(self, s, color, y=250, x=96):
        s.paste(text_im(BRAND, sans(30), color), x - 8, y)

    def cta(self, post, book):
        """마지막 장면. 문구는 book.json 의 cta 를 그대로 쓴다."""
        c, cta = self.c, book["cta"]
        s = Scene(self.plain(), CTA_SEC)
        fg, btn, btn_fg = c["fg"], c["btn"], c["btn_fg"]
        f, ls, step = fit(cta["headline"], sans, 92, 880, 420, 1.32)
        y = s.lines(ls, f, fg, 96, 420, step) + 50
        # 작은 책 모양
        bk = shape(300, 420, lambda d: (
            d.rounded_rectangle([0, 0, 599, 839], radius=16, fill=(250, 248, 243, 255)),
            d.rectangle([0, 0, 34, 839], fill=btn + (255,))))
        d = ImageDraw.Draw(bk)
        for i, t in enumerate(["IT기업에서", "하루하루", "어휴"]):
            d.text((46, 70 + i * 62), t, font=fonts.serif(44), fill=(24, 28, 34, 255))
        d.text((46, 350), "김광섭 지음", font=sans(24, False), fill=(110, 112, 118, 255))
        bk, p = shadowed(bk.rotate(-4, Image.BICUBIC, expand=True))
        s.add(bk, 96 - p, y - p, 0.25, "pop")
        bf, bl, bs = fit(cta["body"], lambda z: sans(z, False), 40, 505, 360, 1.6, 20)
        s.lines(bl, bf, fg, 480, y + 90, bs, 0.55)
        by = y + 500
        b = box(888, 124, btn, 62)
        af = sans(46)
        ImageDraw.Draw(b).text(((888 - tw(cta["action"], af)) // 2, 26),
                               cta["action"], font=af, fill=btn_fg + (255,))
        s.add(b, 96, by, 1.0, "pop")
        s.lines([cta["footer"]], sans(32, False), fg, 0, by + 156, 50, 1.3, center=W // 2)
        return s


# ── 1. 명세서 ───────────────────────────────────────────
class Receipt(Style):
    PAL = [
        dict(bg=(22, 84, 68), fg=(240, 247, 240), btn=(255, 209, 92), btn_fg=(28, 40, 34), pt=(208, 62, 48)),
        dict(bg=(45, 62, 120), fg=(238, 241, 252), btn=(255, 176, 92), btn_fg=(30, 30, 50), pt=(214, 70, 56)),
        dict(bg=(134, 52, 60), fg=(252, 240, 236), btn=(255, 214, 128), btn_fg=(60, 26, 28), pt=(190, 48, 48)),
    ]
    PAPER, INK, GRAY = (253, 251, 244), (30, 32, 34), (128, 126, 118)
    move = "up"

    def background(self):
        return Image.new("RGB", (W, H), self.c["bg"])

    def paper(self, s, h, y, title, right):
        w, z = 904, 20

        def draw(d):
            d.rectangle([0, z * 2, w * 2, (h - z) * 2], fill=self.PAPER + (255,))
            n = 26
            step = w * 2 / n
            for i in range(n):
                a, b = i * step, (i + 1) * step
                d.polygon([(a, z * 2 + 1), ((a + b) / 2, 0), (b, z * 2 + 1)], fill=self.PAPER + (255,))
                d.polygon([(a, (h - z) * 2 - 1), ((a + b) / 2, h * 2), (b, (h - z) * 2 - 1)], fill=self.PAPER + (255,))
        im = shape(w, h, draw)
        d = ImageDraw.Draw(im)
        d.text((56, 70), title, font=sans(34), fill=self.INK)
        f = sans(30, False)
        d.text((w - 56 - tw(right, f), 74), right, font=f, fill=self.GRAY)
        self.dash(d, 142, w)
        im, p = shadowed(im)
        s.paste(im, 88 - p, y - p)
        return 88 + 56

    def dash(self, d, y, w):
        for x in range(56, w - 56, 22):
            d.rectangle([x, y, x + 12, y + 3], fill=(190, 186, 174))

    def cover(self, post):
        s = Scene(self.background(), COVER_SEC)
        self.brand(s, self.c["fg"], 262)
        x = self.paper(s, 1130, 350, "이번 주 정산", f"No. {post['week']:02d}")
        f, ls, step = fit(post["cover"], sans, 108, 792, 560, 1.3, 56)
        y = s.lines(ls, f, self.INK, x, 560, step)
        sf, sl, ss = fit([post.get("cover_sub", "")], lambda z: sans(z, False), 40, 780, 120, 1.5)
        s.lines(sl, sf, self.GRAY, x, y + 34, ss)
        # 바코드
        bar = Image.new("RGBA", (792, 92), (0, 0, 0, 0))
        d, px, k = ImageDraw.Draw(bar), 0, post["week"] * 7919
        while px < 792:
            k = (k * 1103515245 + 12345) & 0x7FFFFFFF
            wd = 3 + k % 9
            d.rectangle([px, 0, min(791, px + wd), 91], fill=self.INK + (255,))
            px += wd + 4 + (k >> 8) % 9
        s.paste(bar, x, 1330)
        # 도장
        st = shape(250, 250, lambda d: d.ellipse([8, 8, 491, 491], outline=self.c["pt"] + (235,), width=18))
        d = ImageDraw.Draw(st)
        f = sans(74)
        d.text(((250 - tw("어휴", f)) // 2, 66), "어휴", font=f, fill=self.c["pt"] + (235,))
        s.add(st.rotate(14, Image.BICUBIC, expand=True), 690, 1040, 0.5, "pop")
        return s

    def body(self, post, i):
        sl, n = post["slides"][i], len(post["slides"])
        s = Scene(self.background(), BODY_SEC)
        self.brand(s, self.c["fg"], 262)
        x = self.paper(s, 1060, 380, "상세 내역", f"{i + 1} / {n}")
        f, ls, step = fit([sl["title"]], sans, 80, 792, 230, 1.3, 50)
        y = s.lines(ls, f, self.INK, x, 590, step) + 44
        ln = Image.new("RGBA", (792, 6), self.c["pt"] + (255,))
        s.add(ln, x, y, 0.15, "wipe")
        bf, bl, bs = fit(sl["body"], lambda z: sans(z, False), 52, 792, 1330 - y - 60, 1.62)
        s.lines(bl, bf, self.INK, x, y + 60, bs, 0.35)
        return s


# ── 2. 메모지 ───────────────────────────────────────────
class Sticky(Style):
    PAL = [
        dict(bg=(255, 122, 89), fg=(52, 20, 12), btn=(52, 20, 12), btn_fg=(255, 236, 200),
             notes=[(255, 224, 102), (255, 247, 214), (179, 229, 208), (255, 196, 214), (190, 222, 255)]),
        dict(bg=(88, 170, 160), fg=(12, 44, 42), btn=(12, 44, 42), btn_fg=(236, 250, 244),
             notes=[(255, 214, 224), (255, 236, 150), (255, 250, 235), (206, 226, 255), (214, 240, 190)]),
    ]
    INK = (40, 34, 30)

    def background(self):
        im = Image.new("RGB", (W, H), self.c["bg"])
        d = ImageDraw.Draw(im)
        dot = tuple(int(v * 0.93) for v in self.c["bg"])
        for y in range(30, H, 60):
            for x in range(30, W, 60):
                d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=dot)
        return im

    def note(self, w, h, color, angle, fn):
        im = Image.new("RGBA", (w * 2, h * 2), color + (255,))
        d = ImageDraw.Draw(im)
        fold = tuple(int(v * 0.88) for v in color)
        d.polygon([(w * 2 - 130, h * 2), (w * 2, h * 2 - 130), (w * 2, h * 2)], fill=(0, 0, 0, 0))
        d.polygon([(w * 2 - 130, h * 2), (w * 2, h * 2 - 130), (w * 2 - 120, h * 2 - 120)], fill=fold + (255,))
        im = im.resize((w, h), Image.LANCZOS)
        fn(ImageDraw.Draw(im))
        big = im.rotate(angle, Image.BICUBIC, expand=True)
        return shadowed(big, 18, 18, 80)

    def cover(self, post):
        s = Scene(self.background(), COVER_SEC)
        self.brand(s, self.c["fg"], 262)
        for col, xy, a in ((2, (560, 300), 9), (3, (60, 1180), -8)):
            im, p = self.note(430, 400, self.c["notes"][col], a, lambda d: None)
            s.paste(im, xy[0] - p, xy[1] - p)
        f, ls, step = fit(post["cover"], sans, 104, 740, 560, 1.32, 54)
        sub = post.get("cover_sub", "")
        sf, sl, ss = fit([sub], lambda z: sans(z, False), 40, 740, 120, 1.5)
        th = len(ls) * step + 40 + len(sl) * ss

        def draw(d):
            y = (880 - th) // 2 - 10
            for t in ls:
                d.text((66, y), t, font=f, fill=self.INK)
                y += step
            y += 40
            for t in sl:
                d.text((66, y), t, font=sf, fill=(110, 92, 70))
                y += ss
        im, p = self.note(860, 880, self.c["notes"][0], -2.5, draw)
        s.paste(im, (W - im.width) // 2, 500 - p)
        tape = Image.new("RGBA", (270, 74), (255, 255, 255, 150)).rotate(3, Image.BICUBIC, expand=True)
        s.add(tape, 400, 470, 0.35, "pop")
        return s

    def body(self, post, i):
        sl = post["slides"][i]
        s = Scene(self.background(), BODY_SEC)
        self.brand(s, self.c["fg"], 262)
        f, ls, step = fit([sl["title"]], sans, 74, 760, 210, 1.3, 46)

        def head(d):
            y = (250 - len(ls) * step) // 2 - 8
            for t in ls:
                d.text((50, y), t, font=f, fill=(255, 250, 240))
                y += step
        w1 = max(tw(t, f) for t in ls) + 100
        lab = box(w1, 250, self.c["btn"], 18)
        head(ImageDraw.Draw(lab))
        lab, p = shadowed(lab.rotate(1.5 if i % 2 else -1.5, Image.BICUBIC, expand=True), 14, 10, 60)
        s.paste(lab, 96 - p, 370 - p)
        bf, bl, bs = fit(sl["body"], lambda z: sans(z, False), 54, 730, 560, 1.62)
        im, p = self.note(870, max(560, len(bl) * bs + 170), self.c["notes"][(i + 1) % 5],
                          -1.6 if i % 2 else 1.6, lambda d: [
                              d.text((66, 78 + k * bs), t, font=bf, fill=self.INK) for k, t in enumerate(bl)])
        s.add(im, (W - im.width) // 2, 700 - p, 0.2, "pop")
        return s


# ── 3. 밤의 휴대폰 ──────────────────────────────────────
class Phone(Style):
    PAL = [
        dict(top=(18, 20, 52), bot=(92, 46, 120), fg=(246, 244, 255), btn=(255, 198, 110),
             btn_fg=(40, 24, 60), clock="23:00", card=(255, 255, 255)),
        dict(top=(10, 40, 66), bot=(20, 120, 130), fg=(238, 252, 252), btn=(255, 224, 130),
             btn_fg=(14, 48, 60), clock="19:30", card=(255, 255, 255)),
    ]
    move = "up"

    def background(self):
        g = gradient(self.c["top"], self.c["bot"]).convert("RGBA")
        moon = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(moon).ellipse([700, 1420, 1300, 2020], fill=self.c["btn"] + (46,))
        g.alpha_composite(moon.filter(ImageFilter.GaussianBlur(60)))
        return g.convert("RGB")

    def card(self, h, label, right):
        im = box(904, h, self.c["card"], 44)
        d = ImageDraw.Draw(im)
        ic = box(52, 52, self.c["bot"], 14)
        im.paste(ic, (48, 44), ic)
        f = sans(30)
        d.text((118, 47), label, font=f, fill=(96, 96, 110))
        d.text((856 - tw(right, sans(28, False)), 49), right, font=sans(28, False), fill=(150, 150, 162))
        return im

    def cover(self, post):
        s = Scene(self.background(), COVER_SEC)
        c = self.c
        s.lines([c["clock"]], sans(210), c["fg"], 0, 270, 200, center=W // 2)
        f, ls, step = fit(post["cover"], sans, 96, 800, 520, 1.32, 54)
        sf, sl, ss = fit([post.get("cover_sub", "")], lambda z: sans(z, False), 40, 800, 120, 1.5)
        h = 150 + len(ls) * step + 30 + len(sl) * ss + 56
        im = self.card(h, BRAND, "지금")
        d, y = ImageDraw.Draw(im), 132
        for t in ls:
            d.text((52, y), t, font=f, fill=(26, 24, 40)); y += step
        y += 26
        for t in sl:
            d.text((52, y), t, font=sf, fill=(120, 118, 134)); y += ss
        im, p = shadowed(im, 26, 20, 90)
        s.paste(im, 88 - p, 640 - p)
        # 아래에 이어지는 알림
        for k, t in enumerate(x["title"] for x in post["slides"][:2]):
            n = box(904 - 40 * (k + 1), 108, tuple(int(a * .55 + 255 * .45) for a in c["bot"]), 34)
            ImageDraw.Draw(n).text((48, 28), t, font=sans(36), fill=(255, 255, 255))
            s.add(n, 88 + 20 * (k + 1), 640 + h + 28 + k * 128, 0.4 + 0.25 * k)
        return s

    def body(self, post, i):
        sl, c, n = post["slides"][i], self.c, len(post["slides"])
        s = Scene(self.background(), BODY_SEC)
        self.brand(s, c["fg"], 262)
        f, ls, step = fit([sl["title"]], sans, 88, 880, 250, 1.3, 54)
        y = s.lines(ls, f, c["fg"], 96, 400, step) + 60
        bf, bl, bs = fit(sl["body"], lambda z: sans(z, False), 54, 800, 1420 - y - 220, 1.6)
        im = self.card(150 + len(bl) * bs + 50, "알림", f"{i + 1}/{n}")
        im, p = shadowed(im, 26, 20, 90)
        s.add(im, 88 - p, y - p, 0.1)
        s.lines(bl, bf, (34, 32, 48), 140, y + 140, bs, 0.45)
        return s


# ── 4. 형광펜 노트 ──────────────────────────────────────
class Note(Style):
    PAL = [
        dict(bg=(250, 246, 232), line=(216, 210, 190), fg=(30, 34, 46), hl=(255, 222, 66), btn=(30, 34, 46), btn_fg=(255, 236, 140), mg=(232, 110, 96)),
        dict(bg=(222, 236, 250), line=(184, 206, 230), fg=(18, 40, 78), hl=(255, 170, 190), btn=(18, 40, 78), btn_fg=(255, 226, 232), mg=(110, 150, 210)),
        dict(bg=(226, 242, 224), line=(188, 216, 186), fg=(20, 56, 40), hl=(255, 190, 92), btn=(20, 56, 40), btn_fg=(255, 232, 190), mg=(90, 160, 120)),
    ]

    def background(self):
        im = Image.new("RGB", (W, H), self.c["bg"])
        d = ImageDraw.Draw(im)
        for y in range(170, H, 92):
            d.rectangle([0, y, W, y + 2], fill=self.c["line"])
        d.rectangle([64, 0, 67, H], fill=self.c["mg"])
        return im

    def cover(self, post):
        c = self.c
        s = Scene(self.background(), COVER_SEC)
        self.brand(s, c["fg"], 262, 112)
        f, ls, step = fit(post["cover"], sans, 118, 850, 700, 1.36, 60)
        y = 960 - len(ls) * step // 2 - 60
        # 형광펜은 글자 뒤에 있어야 하므로 글자도 같은 층에 다시 얹는다
        for k, t in enumerate(ls):
            yy = y + k * step
            if k == len(ls) - 1:
                w, h = tw(t, f) + 44, int(f.size * 1.45)
                im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                hb = box(w - 8, int(f.size * 0.58), c["hl"], 8)
                im.paste(hb, (0, int(f.size * 0.72)), hb)
                ImageDraw.Draw(im).text((22, 0), t, font=f, fill=c["fg"])
                s.paste(text_im(t, f, c["fg"]), 112 - 8, yy)
                s.add(im, 112 - 22, yy, 0.45, "wipe")
            else:
                s.paste(text_im(t, f, c["fg"]), 112 - 8, yy)
        sf, sl, ss = fit([post.get("cover_sub", "")], lambda z: sans(z, False), 42, 850, 130, 1.5)
        s.lines(sl, sf, c["fg"], 112, y + len(ls) * step + 50, ss)
        return s

    def body(self, post, i):
        sl, c = post["slides"][i], self.c
        s = Scene(self.background(), BODY_SEC)
        self.brand(s, c["fg"], 262, 112)
        t, title = number_of(post, i)
        if t:
            num, f = box(112, 112, c["btn"], 56), sans(58)
            ImageDraw.Draw(num).text(((112 - tw(t, f)) // 2, 12), t, font=f, fill=c["btn_fg"])
            s.paste(num, 112, 400)
        f, ls, step = fit([title], sans, 86, 850, 250, 1.36, 52)
        y = 560 if t else 440
        for k, t in enumerate(ls):
            hb = box(tw(t, f) + 36, int(f.size * 0.5), c["hl"], 8)
            s.paste(hb, 112 - 18, y + int(f.size * 0.78))
            s.paste(text_im(t, f, c["fg"]), 104, y)
            y += step
        bf, bl, bs = fit(sl["body"], lambda z: sans(z, False), 56, 850, 1440 - y - 50, 1.68)
        s.lines(bl, bf, c["fg"], 112, y + 56, bs, 0.3, 0.22, "left")
        return s


# ── 5. 대화창 ───────────────────────────────────────────
class Chat(Style):
    PAL = [
        dict(bg=(98, 84, 214), fg=(255, 255, 255), me=(255, 226, 108), me_fg=(40, 32, 70), btn=(255, 226, 108), btn_fg=(40, 32, 70)),
        dict(bg=(236, 96, 132), fg=(255, 255, 255), me=(46, 28, 56), me_fg=(255, 240, 246), btn=(46, 28, 56), btn_fg=(255, 240, 246)),
        dict(bg=(30, 132, 200), fg=(255, 255, 255), me=(255, 236, 150), me_fg=(16, 48, 80), btn=(255, 236, 150), btn_fg=(16, 48, 80)),
    ]

    def background(self):
        return Image.new("RGB", (W, H), self.c["bg"])

    # 말풍선 위에 적는 이름 (없는 회차는 '회사에서 들은 말')
    WHO = {6: "입사 3주 차 직원", 17: "회의 끝나고", 23: "대표님"}

    def bubble(self, w, h, fill, mine=False):
        def draw(d):
            d.rounded_rectangle([0 if mine else 36, 0, w * 2 - (36 if mine else 0) - 1, h * 2 - 1], radius=84, fill=fill + (255,))
            if mine:
                d.polygon([(w * 2 - 110, h * 2 - 90), (w * 2, h * 2), (w * 2 - 160, h * 2 - 1)], fill=fill + (255,))
            else:
                d.polygon([(110, h * 2 - 90), (0, h * 2), (160, h * 2 - 1)], fill=fill + (255,))
        return shape(w, h, draw)

    def cover(self, post):
        c = self.c
        s = Scene(self.background(), COVER_SEC)
        self.brand(s, c["fg"], 262)
        f, ls, step = fit(post["cover"], sans, 112, 790, 620, 1.3, 58)
        w = min(920, max(tw(t, f) for t in ls) + 150)
        h = len(ls) * step + 130
        y = 850 - h // 2
        s.lines([self.WHO.get(post["week"], "회사에서 들은 말")], sans(38), c["fg"], 104, y - 74, 60)
        im = self.bubble(w, h, (255, 255, 255))
        d = ImageDraw.Draw(im)
        for k, t in enumerate(ls):
            d.text((74, 54 + k * step), t, font=f, fill=(28, 26, 44))
        s.paste(im, 78, y)
        # 답장
        r, rf = "어휴…", sans(76)
        im = self.bubble(tw(r, rf) + 130, 164, c["me"], True)
        ImageDraw.Draw(im).text((56, 26), r, font=rf, fill=c["me_fg"])
        s.add(im, W - 84 - im.width, y + h + 60, 0.7, "pop")
        return s

    def body(self, post, i):
        sl, c = post["slides"][i], self.c
        s = Scene(self.background(), BODY_SEC)
        self.brand(s, c["fg"], 262)
        f, ls, step = fit([sl["title"]], sans, 74, 760, 210, 1.3, 46)
        w = max(tw(t, f) for t in ls) + 130
        h = len(ls) * step + 80
        im = self.bubble(w, h, c["me"], True)
        for k, t in enumerate(ls):
            ImageDraw.Draw(im).text((52, 32 + k * step), t, font=f, fill=c["me_fg"])
        s.paste(im, W - 84 - w, 400)
        # 본문은 말풍선 두 개로 나눠 차례로 도착
        body = sl["body"]
        cut = (len(body) + 1) // 2
        y, t0 = 400 + h + 70, 0.3
        bf, _all, bs = fit(body, lambda z: sans(z, False), 54, 760, 640, 1.55)
        for part in (body[:cut], body[cut:]):
            if not part:
                continue
            bl = [x for ln in part for x in wrap(_probe, ln, bf, 760)]
            bw, bh = max(tw(t, bf) for t in bl) + 140, len(bl) * bs + 80
            im = self.bubble(bw, bh, (255, 255, 255))
            for k, t in enumerate(bl):
                ImageDraw.Draw(im).text((72, 34 + k * bs), t, font=bf, fill=(34, 32, 50))
            s.add(im, 78, y, t0, "pop")
            y += bh + 34
            t0 += 0.75
        return s


# ── 6. 큰 글씨 포스터 ───────────────────────────────────
class Poster(Style):
    PAL = [
        dict(bg=(255, 205, 40), alt=(24, 24, 28), fg=(24, 24, 28), pt=(232, 70, 40), btn=(24, 24, 28), btn_fg=(255, 222, 100)),
        dict(bg=(28, 78, 216), alt=(255, 238, 220), fg=(255, 255, 255), pt=(255, 150, 90), btn=(255, 238, 220), btn_fg=(20, 40, 120)),
        dict(bg=(232, 74, 48), alt=(255, 240, 226), fg=(255, 250, 244), pt=(60, 14, 10), btn=(60, 14, 10), btn_fg=(255, 230, 214)),
        dict(bg=(58, 72, 48), alt=(238, 230, 200), fg=(244, 240, 222), pt=(220, 150, 60), btn=(238, 230, 200), btn_fg=(44, 54, 36)),
    ]

    def plain(self):
        return Image.new("RGB", (W, H), self.c["bg"])

    def background(self, flip=False):
        c = self.c
        im = Image.new("RGB", (W, H), c["alt"] if flip else c["bg"])
        d = shape(W, H, lambda d: (
            d.ellipse([1380, 2560, 2760, 3940], fill=c["pt"] + (255,)),
            d.ellipse([1700, 2880, 2440, 3620], fill=(c["alt"] if flip else c["bg"]) + (255,))))
        im.paste(d, (0, 0), d)
        return im

    def cover(self, post):
        c = self.c
        s = Scene(self.background(), COVER_SEC)
        self.brand(s, c["fg"], 262)
        f, ls, step = fit(post["cover"], sans, 158, 900, 820, 1.2, 72)
        y = s.lines(ls, f, c["fg"], 90, 420, step)
        s.add(Image.new("RGBA", (420, 18), c["pt"] + (255,)), 96, y + 40, 0.35, "wipe")
        sf, sl, ss = fit([post.get("cover_sub", "")], sans, 44, 820, 130, 1.45)
        s.lines(sl, sf, c["fg"], 96, y + 96, ss)
        return s

    def body(self, post, i):
        sl, c = post["slides"][i], self.c
        flip = i % 2 == 0
        bg, fg = (c["alt"], c["bg"]) if flip else (c["bg"], c["fg"])
        # 글자가 잘 보이도록 밝은 배경에는 어두운 글자를 쓴다
        lum = lambda v: v[0] * .3 + v[1] * .59 + v[2] * .11
        dark, light = (24, 24, 28), (255, 252, 244)
        txt = dark if lum(bg) > 140 else light
        head = fg if abs(lum(fg) - lum(bg)) > 90 else txt
        s = Scene(self.background(flip), BODY_SEC)
        self.brand(s, txt, 262)
        num, title = number_of(post, i)
        if num:
            s.lines([num], sans(250), c["pt"], 90, 320, 250)
        else:
            s.paste(Image.new("RGBA", (150, 18), c["pt"] + (255,)), 96, 420)
        f, ls, step = fit([title], sans, 100, 890, 270, 1.24, 60)
        y = s.lines(ls, f, head, 96, 670 if num else 480, step, 0.0, 0.1, "left") + 50
        bf, bl, bs = fit(sl["body"], sans, 56, 890, 1460 - y, 1.55)
        s.lines(bl, bf, txt, 96, y, bs, 0.35)
        return s


STYLES = {"receipt": Receipt, "sticky": Sticky, "phone": Phone,
          "note": Note, "chat": Chat, "poster": Poster}


# ── 영상으로 묶기 ───────────────────────────────────────
def style_for(post: dict) -> Style:
    name, variant = PLAN.get(post["week"], ("poster", post["week"]))
    if post.get("reel_style") in STYLES:
        name = post["reel_style"]
    return STYLES[name](variant)


def scenes(post: dict, book: dict) -> tuple[Style, list[Scene]]:
    st = style_for(post)
    return st, [st.cover(post),
                *(st.body(post, i) for i in range(len(post["slides"]))),
                st.cta(post, book)]


def _transition(a, b, move):
    n = int(TRANS * FPS)
    for k in range(1, n + 1):
        p = k / (n + 1)
        e = p * p * (3 - 2 * p)
        f = Image.new("RGB", (W, H))
        if move == "up":
            o = int(H * e)
            f.paste(a, (0, -o)); f.paste(b, (0, H - o))
        else:
            o = int(W * e)
            f.paste(a, (-o, 0)); f.paste(b, (W - o, 0))
        yield f


def build(post: dict, book: dict, out_path: str) -> str:
    """한 회차의 영상을 만든다. 첫 화면에 제목이 다 보이므로 커버로 그대로 쓰면 된다."""
    if not video.ffmpeg_available():
        raise RuntimeError("ffmpeg 가 설치되어 있지 않습니다. (sudo apt-get install -y ffmpeg)")
    st, scs = scenes(post, book)
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    total = sum(s.sec for s in scs) + int(TRANS * FPS) / FPS * (len(scs) - 1)

    bgm = video.find_bgm()
    if bgm:
        audio = ["-stream_loop", "-1", "-i", bgm]
        af = ["-af", f"volume={video.BGM_VOLUME},afade=t=out:st={max(0, total - 2):.2f}:d=2"]
    elif os.path.exists(MUSIC):
        at = MUSIC_ORDER.index(type(st).__name__.lower()) * MUSIC_SLOT
        audio = ["-ss", str(at), "-t", f"{total:.2f}", "-i", MUSIC]
        af = ["-af", f"apad,afade=t=out:st={max(0, total - 1):.2f}:d=1"]
    else:
        log.warning("음악 파일(src/reels_music.m4a)이 없어 무음 영상으로 만듭니다.")
        # 릴스는 소리 트랙이 없는 영상을 거부할 수 있어 무음 트랙을 넣는다
        audio, af = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"], []

    tmp = out_path[:-4] + ".part.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           *audio, "-map", "0:v:0", "-map", "1:a:0", *af,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
           "-profile:v", "high", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-t", f"{total:.2f}", "-movflags", "+faststart", tmp]
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
        try:
            for k, s in enumerate(scs):
                for im, rep in s.frames():
                    raw = im.tobytes()
                    for _ in range(rep):
                        p.stdin.write(raw)
                if k + 1 < len(scs):
                    for im in _transition(s.last(), scs[k + 1].bg, st.move):
                        p.stdin.write(im.tobytes())
            p.stdin.close()
        except BrokenPipeError:
            pass
        if p.wait() != 0:
            err.seek(0)
            raise RuntimeError("ffmpeg 실패:\n" + err.read().decode(errors="replace")[-600:])
    os.replace(tmp, out_path)
    log.info("영상 생성 완료: %s (%s, %.0f초, %.1fMB)", out_path,
             type(st).__name__, total, os.path.getsize(out_path) / 1048576)
    return out_path
