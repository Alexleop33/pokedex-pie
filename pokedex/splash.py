"""Birthday intro: Wooper hops onto "Happy Birthday Steph" in a mossy glade.

Everything static (the glade, the mossy letters) is drawn once into surfaces
when the intro starts, so each frame is a few blits plus some drifting spores.
That keeps it smooth on a Pi Zero 2 W. Wooper is a sourced image in
assets/wooper.png; if it's missing the intro still runs without it.
"""
import math
import random
from pathlib import Path

import pygame

ASSETS = Path(__file__).parent / "assets"
MSG = "Happy Birthday Steph"
DURATION = 5.5  # seconds, then the app goes to home
PACE = 1.25     # >1 plays the drop/hop slower; the rest of DURATION holds the idle bob


def _ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def _lerp(a, b, k):
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def _bumps(rng, w, base, amp, n=4):
    """A wavy horizon: the sum of a few random sines."""
    waves = [(rng.uniform(0.004, 0.02), rng.uniform(0, 6.3), rng.uniform(0.3, 1.0))
             for _ in range(n)]
    total = sum(a for _, _, a in waves)
    return [base - amp * sum(a * math.sin(f * x + p) for f, p, a in waves) / total
            for x in range(w + 1)]


def _moss_layer(surf, rng, ys, fill, speck_dark, speck_light, h):
    w = len(ys) - 1
    pygame.draw.polygon(surf, fill, [(0, h)] + [(x, ys[x]) for x in range(0, w + 1, 4)] + [(w, h)])
    # fuzzy top edge + texture specks so it reads as moss, not a flat hill
    for x in range(0, w, 3):
        y = ys[x]
        pygame.draw.circle(surf, fill, (x, int(y) + 2), rng.randint(3, 6))
    for _ in range(w * 2):
        x = rng.randrange(w)
        y = rng.uniform(ys[x] + 2, h)
        c = speck_light if rng.random() < 0.55 else speck_dark
        pygame.draw.circle(surf, c, (x, int(y)), rng.choice((1, 1, 2)))


def _fern(surf, rng, x, y, length, color, lean):
    """A curling fern frond: a bent stem with leaflets that shrink to the tip."""
    pts, ang = [], -math.pi / 2 + lean
    px, py = x, y
    steps = 14
    for i in range(steps):
        ang += lean * 0.12
        px += math.cos(ang) * length / steps
        py += math.sin(ang) * length / steps
        pts.append((px, py))
        leaf = (1 - i / steps) * length * 0.28
        for side in (-1, 1):
            a = ang + side * 1.1
            pygame.draw.line(surf, color, (px, py),
                             (px + math.cos(a) * leaf, py + math.sin(a) * leaf), 2)
    pygame.draw.lines(surf, color, False, [(x, y)] + pts, 3)


def _mushroom(surf, x, y, s, cap, cap_dark):
    pygame.draw.rect(surf, (226, 214, 188), (x - s // 5, y - s, s * 2 // 5, s), border_radius=3)
    pygame.draw.ellipse(surf, cap_dark, (x - s * 3 // 4, y - s - s // 2 + 2, s * 3 // 2, s * 3 // 4))
    pygame.draw.ellipse(surf, cap, (x - s * 3 // 4, y - s - s // 2, s * 3 // 2, s * 2 // 3))
    for dx, dy in ((-0.35, -1.25), (0.2, -1.35), (0.45, -1.15)):
        pygame.draw.circle(surf, (250, 240, 220), (int(x + dx * s), int(y + dy * s)), max(1, s // 9))


def build_glade(w, h, seed=7):
    """The static background: forest light, trunks, mossy banks, ferns, a pond."""
    rng = random.Random(seed)
    bg = pygame.Surface((w, h))
    top, bottom = (16, 46, 40), (10, 28, 22)
    for y in range(h):
        pygame.draw.line(bg, _lerp(top, bottom, y / h), (0, y), (w, y))

    # soft light rays from the upper left
    rays = pygame.Surface((w, h), pygame.SRCALPHA)
    for i in range(5):
        x0 = 60 + i * 120 + rng.randint(-30, 30)
        sw = rng.randint(30, 70)
        pygame.draw.polygon(rays, (190, 240, 170, 14),
                            [(x0, 0), (x0 + sw, 0), (x0 + sw + 260, h), (x0 + 200, h)])
    bg.blit(rays, (0, 0))

    # distant tree trunks with moss on their north side
    for x in (40, 150, 620, 735) + tuple(rng.randint(260, 540) for _ in range(2)):
        tw = rng.randint(26, 46)
        pygame.draw.rect(bg, (20, 36, 30), (x, 0, tw, h))
        pygame.draw.rect(bg, (34, 70, 44), (x, 0, tw // 3, h))
        for _ in range(18):
            pygame.draw.circle(bg, (46, 92, 52), (x + rng.randint(0, tw // 3), rng.randint(0, h)),
                               rng.randint(2, 5))

    # three mossy banks, back to front
    ys_back = _bumps(rng, w, h * 0.70, 40)
    _moss_layer(bg, rng, ys_back, (34, 78, 44), (26, 62, 36), (52, 104, 56), h)
    ys_mid = _bumps(rng, w, h * 0.80, 30)
    _moss_layer(bg, rng, ys_mid, (52, 112, 52), (38, 88, 42), (86, 150, 70), h)

    # a little pond in the middle, for a water Pokémon
    pond = pygame.Rect(w // 2 - 170, int(h * 0.865), 340, 46)
    pygame.draw.ellipse(bg, (24, 56, 70), pond.inflate(14, 8))
    pygame.draw.ellipse(bg, (40, 104, 128), pond)
    pygame.draw.ellipse(bg, (70, 150, 170), pond.inflate(-200, -34).move(-40, -8))
    for dx in (-90, 60):
        pygame.draw.ellipse(bg, (60, 136, 70), (pond.centerx + dx, pond.centery - 4, 34, 12))  # lily pads

    ys_front = _bumps(rng, w, h * 0.93, 18)
    for x in range(w + 1):  # front bank stays out of the pond
        if pond.left - 10 < x < pond.right + 10:
            ys_front[x] = max(ys_front[x], h + 4)
    _moss_layer(bg, rng, ys_front, (74, 140, 58), (54, 112, 46), (120, 182, 84), h)

    # ferns and mushrooms on the banks, away from the centre text
    for x in list(range(10, 230, 44)) + list(range(580, 800, 44)):
        x += rng.randint(-10, 10)
        lean = rng.uniform(0.25, 0.6) * (1 if x < w // 2 else -1)
        _fern(bg, rng, x, ys_mid[min(w, max(0, x))] + 6, rng.randint(50, 90),
              rng.choice(((70, 150, 70), (92, 168, 78), (58, 128, 60))), lean)
    for x, s in ((92, 22), (122, 15), (690, 20), (716, 13), (250, 12)):
        _mushroom(bg, x, int(ys_front[x]) + 6, s, (226, 120, 60), (170, 80, 40))
    for _ in range(40):  # pebbles and clover dots
        x = rng.randrange(w)
        if pond.left - 20 < x < pond.right + 20:
            continue
        pygame.draw.circle(bg, rng.choice(((140, 196, 96), (170, 210, 120))),
                           (x, int(ys_front[x]) + rng.randint(6, 20)), 2)
    return bg


def build_letters(fnt, msg, seed=3):
    """Cream letters with a dark outline and moss tufts growing along their tops."""
    rng = random.Random(seed)
    face = fnt.render(msg, True, (250, 244, 222))
    edge = fnt.render(msg, True, (16, 34, 22))
    pad = 8
    out = pygame.Surface((face.get_width() + pad * 2, face.get_height() + pad * 2), pygame.SRCALPHA)
    for dx in range(-3, 4):
        for dy in range(-3, 5):
            if dx * dx + dy * dy <= 13:
                out.blit(edge, (pad + dx, pad + dy))
    out.blit(face, (pad, pad))
    mask = pygame.mask.from_surface(face)
    fw, fh = face.get_size()
    for x in range(0, fw, 2):
        top = next((y for y in range(fh) if mask.get_at((x, y))), None)
        if top is None or rng.random() < 0.35:
            continue
        c = rng.choice(((86, 160, 70), (110, 180, 80), (66, 134, 58)))
        pygame.draw.circle(out, c, (pad + x, pad + top), rng.choice((2, 3, 3, 4)))
    return out, pad, mask


def _feet_x(img):
    """Middle of Wooper's feet: the centre of the lowest solid pixels."""
    m = pygame.mask.from_surface(img)
    w, h = img.get_size()
    for y in range(h - 1, -1, -1):
        xs = [x for x in range(w) if m.get_at((x, y))]
        if len(xs) > 3:
            return (min(xs) + max(xs)) / 2
    return w / 2


class BirthdayIntro:
    def __init__(self, size, font, draw_heart):
        self.w, self.h = size
        self.draw_heart = draw_heart
        self.glade = build_glade(self.w, self.h).convert()
        self.fade = pygame.Surface((self.w, self.h)).convert()
        self.fade.fill((0, 0, 0))
        self.letters, self.pad, mask = build_letters(font, MSG)
        self.letters = self.letters.convert_alpha()
        self.text_x = (self.w - self.letters.get_width() - 48) // 2
        self.text_y = int(self.h * 0.52)
        # Wooper stands on the tallest letter under the middle of the line
        mid = mask.get_size()[0] // 2
        tops = [y for x in range(mid - 30, mid + 30) for y in range(mask.get_size()[1])
                if mask.get_at((x, y))]
        self.letter_top = self.pad + (min(tops) if tops else 0)
        self.wooper = None
        try:
            self.wooper = pygame.image.load(str(ASSETS / "wooper.png")).convert_alpha()
            self.feet = _feet_x(self.wooper)
        except (pygame.error, FileNotFoundError) as e:
            print("intro: no Wooper image:", e)
        rng = random.Random(11)
        self.spores = [(rng.uniform(0, self.w), rng.uniform(0, self.h), rng.uniform(6, 18),
                        rng.uniform(0, 6.3), rng.choice((2, 2, 3))) for _ in range(26)]

    def draw(self, s, t):
        t /= PACE
        s.blit(self.glade, (0, 0))

        # spores / fireflies drifting up and swaying
        for x0, y0, speed, ph, r in self.spores:
            y = (y0 - t * speed) % self.h
            x = x0 + 10 * math.sin(t * 1.3 + ph)
            glow = 0.5 + 0.5 * math.sin(t * 3 + ph)
            pygame.draw.circle(s, _lerp((90, 130, 60), (230, 250, 150), glow), (int(x), int(y)), r)

        # letters rise in
        a = _ease_out((t - 0.35) / 0.6)
        ty = self.text_y + int(18 * (1 - a))
        if a > 0:
            self.letters.set_alpha(int(255 * a))
            s.blit(self.letters, (self.text_x, ty))
            hx = self.text_x + self.letters.get_width() + 6
            self.draw_heart(s, (hx + 17, ty + self.letters.get_height() // 2), 34,
                            _lerp((0, 0, 0), (255, 110, 140), a))

        if self.wooper:
            self.draw_wooper(s, t)

        # whole scene fades up from black
        k = 1 - _ease_out(t / 0.6)
        if k > 0.01:
            self.fade.set_alpha(int(255 * k))
            s.blit(self.fade, (0, 0))

    def draw_wooper(self, s, t):
        img = self.wooper
        stand_y = self.text_y + self.letter_top + 2  # feet on the top of the letters
        cx = self.text_x + self.letters.get_width() // 2
        t_drop, t_land = 0.95, 1.95  # a slow, floaty fall
        if t < t_drop:
            return
        sx, sy = 1.0, 1.0
        if t < t_land:  # falling in, gravity-style
            k = (t - t_drop) / (t_land - t_drop)
            lift = (1 - k * k) * (stand_y + 10)
        else:
            u = t - t_land
            lift = 0
            if u < 0.18:  # squash on landing
                q = math.sin(math.pi * u / 0.18)
                sx, sy = 1 + 0.14 * q, 1 - 0.14 * q
            elif u < 0.62:  # one happy hop
                k = (u - 0.18) / 0.44
                lift = 34 * 4 * k * (1 - k)
            else:  # then a gentle idle bob
                sy = 1 + 0.025 * math.sin((u - 0.62) * 5)
        if (sx, sy) != (1.0, 1.0):
            iw, ih = img.get_size()
            img = pygame.transform.smoothscale(img, (int(iw * sx), int(ih * sy)))
            feet = self.feet * sx
        else:
            feet = self.feet
        # small shadow on the letters
        sh_w = int(70 * (1 - min(1.0, lift / 200)))
        if sh_w > 8:
            shadow = pygame.Surface((sh_w, 10), pygame.SRCALPHA)
            pygame.draw.ellipse(shadow, (0, 0, 0, 90), shadow.get_rect())
            s.blit(shadow, (cx - sh_w // 2, stand_y - 4))
        s.blit(img, (int(cx - feet), int(stand_y - img.get_height() - lift)))
