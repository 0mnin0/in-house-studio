"""Colour, grain, cut, text, sound and the AI label. Runs with the Python of ComfyUI (torch, av, numpy, scipy, Pillow).

In: a 10-bit ProRes master or any other video. Out: MP4 for social networks, 24 frames per second.
"""
import json
import math
import os
import struct
import sys
import zlib
from fractions import Fraction

import av
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FORMATS = {"portrait": (1080, 1920), "landscape": (1920, 1080), "feed": (1080, 1350), "square": (1080, 1080)}
RATE = 24
SOUND_RATE = 48000
TOOL = "in-house-studio"

# contrast around a pivot, shadows and lights as a colour shift (red, green, blue),
# halation = red edge around bright spots as on film, glow = soft light, edge = darker towards the edge
LOOKS = {
    "neutral": dict(contrast=1.00, pivot=0.42, black=0.000, colour=1.00, shadows=(0, 0, 0), lights=(0, 0, 0), halation=0.00, glow=0.00, edge=0.00, grain=0.010),
    "cinema":  dict(contrast=1.12, pivot=0.40, black=0.008, colour=0.95, shadows=(-0.010, 0.001, 0.016), lights=(0.018, 0.006, -0.014), halation=0.20, glow=0.08, edge=0.14, grain=0.020),
    "night":   dict(contrast=1.10, pivot=0.34, black=0.010, colour=0.97, shadows=(-0.012, 0.000, 0.022), lights=(0.024, 0.008, -0.018), halation=0.30, glow=0.12, edge=0.16, grain=0.024),
    "warm":    dict(contrast=1.08, pivot=0.42, black=0.010, colour=0.98, shadows=(0.004, 0.000, 0.004), lights=(0.022, 0.010, -0.016), halation=0.22, glow=0.10, edge=0.12, grain=0.018),
    "clear":   dict(contrast=1.08, pivot=0.44, black=0.003, colour=1.02, shadows=(-0.004, 0.000, 0.006), lights=(0.006, 0.002, -0.004), halation=0.06, glow=0.04, edge=0.06, grain=0.010),
}


def device():
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


# ------------------------------------------------------------------ Reading

def facts(file):
    with av.open(file) as c:
        v = c.streams.video[0]
        rate = float(v.average_rate or v.guessed_rate or RATE)
        n = v.frames or 0
        length = float(v.duration * v.time_base) if v.duration else (float(c.duration) / 1e6 if c.duration else 0)
        return dict(width=v.width, height=v.height, rate=rate, frames=n or int(round(length * rate)), seconds=length, sound=bool(c.streams.audio))


def frames(file, start=0.0, end=None, rate=RATE):
    """Gives frames as float32 (height, width, 3) from 0 to 1 in an even beat of "rate"."""
    with av.open(file) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        source = float(s.average_rate or RATE)
        due = start
        stop = end if end is not None else float("inf")
        for i, fr in enumerate(c.decode(s)):
            t = i / source
            if t + 0.5 / source < due - 1e-6:
                continue
            if due >= stop - 1e-6:
                return
            if "10" not in fr.format.name and "16" not in fr.format.name:
                fr = fr.reformat(format="yuv422p10le", threads=1)    # otherwise the conversion makes 8-bit sources darker
            a = fr.reformat(format="rgb48le", src_colorspace="ITU709", threads=1).to_ndarray().astype(np.float32) / 65535.0
            while t + 0.5 / source >= due - 1e-6 and due < stop - 1e-6:
                yield a
                due += 1.0 / rate
            if source <= rate * 1.01 and due >= stop - 1e-6:
                return


def sound(file, start=0.0, end=None):
    """Sound as (2, n) at 48 kHz or None."""
    with av.open(file) as c:
        if not c.streams.audio:
            return None
        r = av.AudioResampler(format="fltp", layout="stereo", rate=SOUND_RATE)
        parts = [x.to_ndarray() for fr in c.decode(c.streams.audio[0]) for x in r.resample(fr)]
        parts += [x.to_ndarray() for x in r.resample(None)]
    if not parts:
        return None
    a = np.concatenate(parts, 1)
    return a[:, int(start * SOUND_RATE): None if end is None else int(end * SOUND_RATE)]


# ------------------------------------------------------------------ Look

def _gauss(x, sigma):
    r = max(1, int(sigma * 3))
    t = torch.arange(-r, r + 1, device=x.device, dtype=x.dtype)
    w = torch.exp(-0.5 * (t / sigma) ** 2)
    w = (w / w.sum()).view(1, 1, -1)
    c = x.shape[1]
    x = F.conv2d(F.pad(x, (r, r, 0, 0), mode="replicate"), w.view(1, 1, 1, -1).repeat(c, 1, 1, 1), groups=c)
    return F.conv2d(F.pad(x, (0, 0, r, r), mode="replicate"), w.view(1, 1, -1, 1).repeat(c, 1, 1, 1), groups=c)


class Look:
    def __init__(self, name="cinema", size=(1080, 1920), grain=1.0, strength=1.0, seed=7):
        if name not in LOOKS:
            raise ValueError(f"There is no look called {name}. Choose from: {', '.join(LOOKS)}")
        self.v = dict(LOOKS[name])
        self.W, self.H = size
        self.grain, self.strength, self.seed, self.nr = grain, strength, seed, 0
        self.d = device()
        y, x = torch.meshgrid(torch.linspace(-1, 1, self.H, device=self.d), torch.linspace(-1, 1, self.W, device=self.d), indexing="ij")
        r = torch.sqrt((x * 0.85) ** 2 + (y * 0.95) ** 2) / 1.27
        self.edge = (1 - self.v["edge"] * strength * torch.clamp((r - 0.35) / 0.65, 0, 1) ** 2)[None, None]
        self.luma = torch.tensor([0.2126, 0.7152, 0.0722], device=self.d).view(1, 3, 1, 1)

    def crop(self, x):
        """Fills the whole format and cuts off what sticks out, from the middle."""
        h, w = x.shape[-2:]
        if (w, h) == (self.W, self.H):
            return x
        s = max(self.W / w, self.H / h)
        if abs(s - 1) > 0.02:
            nw, nh = max(self.W, round(w * s)), max(self.H, round(h * s))
            x = F.interpolate(x, size=(nh, nw), mode="bicubic", align_corners=False, antialias=s < 1).clamp(0, 1)
            if s > 1.05:                                             # a little sharper after enlarging
                x = (x + 0.35 * min(1.0, s - 1) * (x - _gauss(x, 1.1))).clamp(0, 1)
            h, w = nh, nw
        elif w < self.W or h < self.H:                               # almost right: stretch a tiny bit
            x = F.interpolate(x, size=(max(h, self.H), max(w, self.W)), mode="bicubic", align_corners=False).clamp(0, 1)
            h, w = x.shape[-2:]
        top, left = (h - self.H) // 2, (w - self.W) // 2
        return x[..., top:top + self.H, left:left + self.W]

    def colour(self, x):
        v, st = self.v, self.strength
        if v["halation"] or v["glow"]:
            lin = x ** 2.2
            bright = torch.clamp(((x * self.luma).sum(1, keepdim=True) - 0.62) / 0.38, 0, 1) ** 1.5
            small = F.interpolate(lin * bright, scale_factor=0.25, mode="area")
            halo = _gauss(small, max(1.0, self.H * 0.0065 / 4))
            wide = _gauss(F.interpolate(small, scale_factor=0.5, mode="area"), max(1.0, self.H * 0.030 / 8))
            tint = torch.tensor([1.0, 0.34, 0.12], device=x.device).view(1, 3, 1, 1)
            halo = F.interpolate((halo * self.luma).sum(1, keepdim=True) * tint, size=x.shape[-2:], mode="bilinear", align_corners=False)
            wide = F.interpolate(wide, size=x.shape[-2:], mode="bilinear", align_corners=False)
            lin = lin + st * (v["halation"] * halo * (1 - bright) + v["glow"] * wide)
            x = lin.clamp(0, 1) ** (1 / 2.2)
        c, p = 1 + (v["contrast"] - 1) * st, v["pivot"]
        x = torch.where(x < p, p * (x / p).clamp(min=0) ** c, 1 - (1 - p) * ((1 - x) / (1 - p)).clamp(min=0) ** c)
        x = v["black"] * st + (1 - v["black"] * st - 0.006 * st) * x
        lum = (x * self.luma).sum(1, keepdim=True)
        shadows = torch.tensor(v["shadows"], device=x.device).view(1, 3, 1, 1)
        lights = torch.tensor(v["lights"], device=x.device).view(1, 3, 1, 1)
        x = x + st * ((1 - lum) ** 3 * torch.clamp(lum * 12, 0, 1) * shadows + lum ** 2 * lights)
        x = lum + (x - lum) * (1 + (v["colour"] - 1) * st)
        return x * self.edge

    def add_grain(self, x):
        """Film grain. It also hides the bands that would show in dark gradients."""
        g = torch.Generator(device=x.device).manual_seed(self.seed * 100003 + self.nr)
        self.nr += 1
        lum = (x * self.luma).sum(1, keepdim=True).clamp(0, 1)
        fine = torch.randn(1, 1, self.H, self.W, generator=g, device=x.device)
        fine = 0.75 * fine + 0.9 * _gauss(fine, 0.8)
        colours = torch.randn(1, 3, self.H, self.W, generator=g, device=x.device)
        s = self.v["grain"] * self.grain * (0.35 + 1.3 * torch.sqrt(lum * (1 - lum)))
        x = x + s * (0.8 * fine + 0.25 * colours)
        return x + (torch.rand(1, 1, self.H, self.W, generator=g, device=x.device) - 0.5) / 255

    def __call__(self, a, text=None):
        with torch.inference_mode():
            x = torch.from_numpy(a).to(self.d).permute(2, 0, 1)[None]
            x = self.colour(self.crop(x))
            if text is not None:
                x = x * (1 - text[:, 3:4]) + text[:, :3] * text[:, 3:4]
            return self.add_grain(x).clamp(0, 1)


def eight_bit(x):
    return (x[0].permute(1, 2, 0) * 255).round().to(torch.uint8).cpu().numpy()


# ------------------------------------------------------------------ Text

def font(size, file=None):
    own = os.path.join(os.path.dirname(os.path.abspath(__file__)), "font", "InterDisplay-SemiBold.otf")
    return ImageFont.truetype(file or own, size)


def text_image(text, size=(1080, 1920), height=0.70, points=None, colour=(255, 255, 255), file=None):
    """Text in the middle, in the safe area: 10 % left and right, apps cover about 12 % at the top and 20 % at the bottom."""
    W, H = size
    points = points or round(W * 0.062)
    f = font(points, file)
    picture = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    z = ImageDraw.Draw(picture)

    def wrap(paragraph, width):
        out, line = [], ""
        for word in paragraph.split():
            longer = (line + " " + word).strip()
            if z.textlength(longer, font=f) > width and line:
                out.append(line)
                line = word
            else:
                line = longer
        return out + [line]
    lines = []
    for paragraph in text.split("\n"):
        full = wrap(paragraph, W * 0.80)
        for narrow in range(30, 81, 2):                              # lines of equal length instead of one lonely word at the end
            short = wrap(paragraph, W * narrow / 100)
            if len(short) == len(full):
                full = short
                break
        lines += full
    step = round(points * 1.28)
    y0 = round(H * height - step * len(lines) / 2)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    s = ImageDraw.Draw(shadow)
    for layer, fill in ((s, (0, 0, 0, 170)), (z, tuple(colour) + (255,))):
        for i, line in enumerate(lines):
            x = (W - z.textlength(line, font=f)) / 2
            layer.text((x, y0 + i * step), line, font=f, fill=fill)
    shadow = shadow.filter(ImageFilter.GaussianBlur(points * 0.22))
    a = np.asarray(Image.alpha_composite(shadow, picture)).astype(np.float32) / 255
    return torch.from_numpy(a.copy()).permute(2, 0, 1)[None].to(device())


# ------------------------------------------------------------------ Sound

def loudness(a):
    """Integrated loudness after ITU-R BS.1770-4 in LUFS, a = (2, n) at 48 kHz."""
    from scipy.signal import lfilter
    y = lfilter([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585], a, axis=1)
    y = lfilter([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621], y, axis=1)
    n, step = int(0.4 * SOUND_RATE), int(0.1 * SOUND_RATE)
    if y.shape[1] < n:
        y = np.pad(y, ((0, 0), (0, n - y.shape[1])))
    e = np.array([np.mean(y[:, i:i + n] ** 2, axis=1).sum() for i in range(0, y.shape[1] - n + 1, step)])
    e = e[-0.691 + 10 * np.log10(np.maximum(e, 1e-12)) > -70]
    if not len(e):
        return -70.0
    limit = -0.691 + 10 * np.log10(e.mean()) - 10
    e = e[-0.691 + 10 * np.log10(e) > limit]
    return float(-0.691 + 10 * np.log10(e.mean()))


def limiter(a, ceiling_db=-1.5):
    """Looks ahead: quieter 5 ms before a peak, back again within 120 ms."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    ceiling = 10 ** (ceiling_db / 20)
    peak = np.maximum(np.abs(a).max(0), 1e-9)
    g = np.minimum(1.0, ceiling / peak)
    v = int(0.005 * SOUND_RATE)
    g = uniform_filter1d(minimum_filter1d(g, 2 * v + 1), 2 * v + 1)
    back, out = math.exp(-1 / (0.120 * SOUND_RATE)), np.empty_like(g)
    value = 1.0
    for i, z in enumerate(g):
        value = z if z < value else min(z, 1 - (1 - value) * back)
        out[i] = value
    return np.clip(a * out, -ceiling, ceiling)


def level(a, target=-14.0, at_most=12.0):
    """Brings the sound to the loudness of social networks. Very quiet atmosphere is raised by "at_most" dB at the most."""
    now = loudness(a)
    if now <= -69:
        return a, now, 0.0
    plus = min(target - now, at_most)
    return limiter(a * 10 ** (plus / 20)), now, plus


def fade(a, fade_in=0.0, fade_out=0.0):
    n = a.shape[1]
    e, x = min(n, int(fade_in * SOUND_RATE)), min(n, int(fade_out * SOUND_RATE))
    a = a.copy()
    if e:
        a[:, :e] *= np.sin(np.linspace(0, np.pi / 2, e))
    if x:
        a[:, n - x:] *= np.cos(np.linspace(0, np.pi / 2, x))
    return a


# ------------------------------------------------------------------ Writing

MP4_XMP = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
PNG_XMP = b"XML:com.adobe.xmp"


def label_ai(file):
    """Writes "made with AI" into a PNG, MP4 or MOV so that machines can read it (IPTC DigitalSourceType as XMP). Picture and sound stay the same."""
    packet = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
              '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
              'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
              'Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia" '
              f'xmp:CreatorTool="{TOOL}"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode("utf-8")
    if file.lower().endswith(".png"):
        with open(file, "rb") as f:
            b = f.read()
        if PNG_XMP not in b:
            part = b"iTXt" + PNG_XMP + b"\0\0\0\0\0" + packet
            at = 8 + 12 + int.from_bytes(b[8:12], "big")             # right after the first part, before the picture
            with open(file + ".part", "wb") as f:
                f.write(b[:at] + struct.pack(">I", len(part) - 4) + part + struct.pack(">I", zlib.crc32(part)) + b[at:])
            os.replace(file + ".part", file)
        return file
    with open(file, "r+b") as f:
        size = os.path.getsize(file)
        while (at := f.tell()) < size:                               # walk over the boxes: already labelled? complete?
            head = f.read(24)
            n = int.from_bytes(head[:4], "big")
            if head[4:8] == b"uuid" and head[8:] == MP4_XMP:
                return file
            n = int.from_bytes(head[8:16], "big") if n == 1 else n
            if n < 8 or at + n > size:
                raise ValueError(f"{os.path.basename(file)} is not a complete video")
            f.seek(at + n)
        f.write(struct.pack(">I", 24 + len(packet)) + b"uuid" + MP4_XMP + packet)
    return file


class Writer:
    """H.264, 8 bit, up to 20 Mbit/s, plus AAC. Social networks take that as it is. Every file gets the AI label."""

    def __init__(self, file, size, rate=RATE, quality=16, with_sound=True):
        self.file, self.part = file, file + ".part.mp4"
        os.makedirs(os.path.dirname(os.path.abspath(file)), exist_ok=True)
        self.c = av.open(self.part, "w", format="mp4", options={"movflags": "+faststart"})
        self.rate = Fraction(rate).limit_denominator(1001)
        v = self.v = self.c.add_stream("libx264", rate=self.rate)
        cc = v.codec_context
        cc.width, cc.height = size
        cc.pix_fmt = "yuv420p"
        cc.options = {"crf": str(quality), "preset": "slow", "profile": "high", "maxrate": "20M", "bufsize": "20M", "g": str(rate * 2),
                      "x264-params": "aq-mode=3:deblock=-1,-1:colorprim=bt709:transfer=bt709:colormatrix=bt709:range=tv"}
        cc.thread_type = "AUTO"
        cc.colorspace, cc.color_primaries, cc.color_trc, cc.color_range = 1, 1, 1, 1
        self.a = self.c.add_stream("aac", rate=SOUND_RATE, options={"b": "256k"}) if with_sound else None
        if self.a:
            self.a.codec_context.layout = "stereo"
        self.n = 0

    def frame(self, a):
        f = av.VideoFrame.from_ndarray(a, format="rgb24").reformat(format="yuv420p", dst_colorspace="ITU709", dst_color_range="MPEG", interpolation="LANCZOS", threads=1)
        f.pts, f.time_base = self.n, 1 / self.rate
        self.n += 1
        for p in self.v.encode(f):
            self.c.mux(p)

    def finish(self, a=None):
        for p in self.v.encode():
            self.c.mux(p)
        if self.a is not None and a is not None:
            a = a.astype(np.float32)
            for i in range(0, a.shape[1], 1024):
                f = av.AudioFrame.from_ndarray(np.ascontiguousarray(a[:, i:i + 1024]), format="fltp", layout="stereo")
                f.sample_rate, f.pts, f.time_base = SOUND_RATE, i, Fraction(1, SOUND_RATE)
                for p in self.a.encode(f):
                    self.c.mux(p)
            for p in self.a.encode():
                self.c.mux(p)
        self.c.close()
        label_ai(self.part)
        os.replace(self.part, self.file)
        return self.file


# ------------------------------------------------------------------ One clip, one film

def clip(file, target, look="cinema", format="portrait", grain=1.0, strength=1.0, start=0.0, end=None, loop=False, loud=-14.0, silent=False):
    """A master becomes a finished clip."""
    size = FORMATS[format]
    e = facts(file)
    stop = end if end is not None else e["frames"] / e["rate"]
    if loop:
        stop -= 1.0 / e["rate"]                                      # the last frame is the first one again
    lk = Look(look, size, grain, strength)
    a = None if silent else sound(file, start, stop)
    w = Writer(target, size, with_sound=a is not None)
    for b in frames(file, start, stop):
        w.frame(eight_bit(lk(b)))
    info = {"frames": w.n}
    if a is not None:
        n = int(w.n / RATE * SOUND_RATE)
        a = np.pad(a[:, :n], ((0, 0), (0, max(0, n - a.shape[1]))))
        if loop:                                                     # blend the end into the beginning, so the seam cannot be heard
            x = min(int(0.25 * SOUND_RATE), n // 4)
            f = np.linspace(0, 1, x)
            a[:, :x] = a[:, :x] * np.sqrt(f) + a[:, n - x:] * np.sqrt(1 - f)
            a = np.concatenate([a[:, :n - x], a[:, n - x:] * np.linspace(1, 0.7, x)], 1)
        else:
            a = fade(a, 0.02, 0.15)
        a, now, plus = level(a, loud)
        info.update(loudness_before=round(now, 1), raised_db=round(plus, 1))
    w.finish(a)
    return info


def film(plan, folder="."):
    """A cut list becomes a film. See scenes/example_film.json."""
    size = FORMATS[plan.get("format", "portrait")]
    lk = Look(plan.get("look", "cinema"), size, plan.get("grain", 1.0), plan.get("strength", 1.0))
    path = lambda p: p if os.path.isabs(p) else os.path.join(folder, p)
    scenes = plan["scenes"]
    places, length = [], 0.0
    for i, sc in enumerate(scenes):
        e = facts(path(sc["file"]))
        start, end = float(sc.get("from", 0)), float(sc.get("to", e["frames"] / e["rate"]))
        blend = float(sc.get("blend", 0)) if i else 0.0              # cross-fade from the scene before, in seconds
        if end - start <= blend:
            raise ValueError(f"Scene {i + 1} is shorter than its blend")
        at = length - blend
        places.append(dict(file=path(sc["file"]), start=start, end=end, blend=blend, at=at, volume=float(sc.get("volume", 0))))
        length = at + (end - start)
    total = int(round(length * RATE))
    texts = [(float(t["from"]), float(t["to"]), text_image(t["text"], size, t.get("height", 0.70), t.get("points"), file=plan.get("font"))) for t in plan.get("texts", [])]

    track = np.zeros((2, int(total / RATE * SOUND_RATE) + 1), np.float32)
    for i, p in enumerate(places):
        a = sound(p["file"], p["start"], p["end"])
        if a is None:
            continue
        after = places[i + 1]["blend"] if i + 1 < len(places) else 0
        a = fade(a * 10 ** (p["volume"] / 20), p["blend"] or 0.04, after or 0.06)
        o = int(round(p["at"] * SOUND_RATE))
        n = min(a.shape[1], track.shape[1] - o)
        track[:, o:o + n] += a[:, :n]
    if plan.get("music"):
        m = plan["music"]
        a = sound(path(m["file"]), float(m.get("from", 0)))[:, :track.shape[1]]
        a = fade(a * 10 ** ((float(m.get("lufs", -18)) - loudness(a)) / 20), float(m.get("fade_in", 0.3)), float(m.get("fade_out", 1.2)))
        track[:, :a.shape[1]] += a

    w = Writer(path(plan["target"]), size, with_sound=bool(np.abs(track).max() > 0))
    fade_in, fade_out = float(plan.get("fade_in", 0)), float(plan.get("fade_out", 0))

    def write(x):
        t = w.n / RATE
        text = None
        for a, b, picture in texts:
            if a <= t < b:
                text = picture.clone()
                text[:, 3:4] *= max(0.0, min(1.0, (t - a) / 0.30, (b - t) / 0.30))
        d = 1.0
        if fade_in:
            d = min(d, t / fade_in)
        if fade_out:
            d = min(d, (total / RATE - t) / fade_out)
        w.frame(eight_bit(lk((x * max(0.0, d)) if d < 1 else x, text)))

    over = []                                                        # frames that blend into the next scene
    for i, p in enumerate(places):
        after = int(round((places[i + 1]["blend"] if i + 1 < len(places) else 0) * RATE))
        count = int(round((p["end"] - p["start"]) * RATE))
        keep = []
        for nr, b in enumerate(frames(p["file"], p["start"], p["end"])):
            if nr < len(over):
                f, v = (nr + 1) / (len(over) + 1), over[nr]
                if v.shape != b.shape:
                    raise ValueError("Blends only work between clips of the same size")
                b = (v ** 2.2 * (1 - f) + b ** 2.2 * f) ** (1 / 2.2)
            if after and nr >= count - after:
                keep.append(b.astype(np.float32))
            else:
                write(b.astype(np.float32))
        over = keep
    info = {"seconds": round(w.n / RATE, 2), "frames": w.n}
    a = None
    if w.a is not None:
        n = int(w.n / RATE * SOUND_RATE)
        a, now, plus = level(fade(track[:, :n], 0.02, max(0.2, fade_out)), float(plan.get("loud", -14)))
        info.update(loudness_before=round(now, 1), raised_db=round(plus, 1))
    info["file"] = w.finish(a)
    return info


# ------------------------------------------------------------------ Looking at results

def sheet(files, target, columns=6, width=300, titles=None):
    """Contact sheet: one row per clip with frames from beginning to end. For Claude and for you."""
    rows = []
    for i, d in enumerate(files):
        if d.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            picks = [np.asarray(Image.open(d).convert("RGB"))]
        else:
            every = list(frames(d, rate=8))
            picks = [(every[round(j * (len(every) - 1) / (columns - 1))] * 255).astype(np.uint8) for j in range(columns)]
        rows.append((titles[i] if titles else os.path.basename(d), [Image.fromarray(p).resize((width, round(p.shape[0] * width / p.shape[1])), Image.LANCZOS) for p in picks]))
    head = 34
    out = Image.new("RGB", (max(len(r) for _, r in rows) * (width + 6), sum(r[0].height + head for _, r in rows)), (14, 14, 16))
    z, f, y = ImageDraw.Draw(out), font(20), 0
    for t, row in rows:
        z.text((6, y + 5), t, font=f, fill=(235, 235, 235))
        for j, b in enumerate(row):
            out.paste(b, (j * (width + 6), y + head))
        y += row[0].height + head
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    out.save(target, quality=90)
    return target


def measure(file):
    """Numbers for a first selection. They don't replace looking, they only find the big mistakes."""
    small = []
    for b in frames(file):
        h, w = b.shape[:2]
        t = torch.from_numpy(b).permute(2, 0, 1)[None]
        g = F.interpolate(t, size=(round(h * 192 / w), 192), mode="area")[0].numpy()
        small.append((g * np.array([0.2126, 0.7152, 0.0722], np.float32)[:, None, None]).sum(0))
    x = np.stack(small)
    diff = np.abs(np.diff(x, axis=0)).mean((1, 2))
    light = x.mean((1, 2))
    smooth = np.convolve(np.pad(light, 3, mode="edge"), np.ones(7) / 7, "valid")
    sharp = [float(np.abs(4 * b[1:-1, 1:-1] - b[:-2, 1:-1] - b[2:, 1:-1] - b[1:-1, :-2] - b[1:-1, 2:]).mean()) for b in x]
    mid = float(np.median(diff)) + 1e-6
    m = dict(movement=round(mid * 1000, 2), flicker=round(float(np.std(light - smooth)) * 1000, 2),
             sharpness_start=round(float(np.mean(sharp[:6])) * 1000, 2), sharpness_end=round(float(np.mean(sharp[-6:])) * 1000, 2),
             jump_at_start=round(float(diff[:4].max()) / mid, 1), biggest_jump=round(float(diff.max()) / mid, 1),
             biggest_jump_at=round(float(diff.argmax() + 1) / RATE, 2))
    warnings = []
    if m["movement"] < 0.6:
        warnings.append("almost stands still")
    if m["biggest_jump"] > 8 and diff.max() > 0.02:
        warnings.append(f"hard jump at {m['biggest_jump_at']} s")
    if m["flicker"] > 6:
        warnings.append("flickers")
    if m["sharpness_end"] < 0.6 * m["sharpness_start"]:
        warnings.append("gets soft towards the end")
    m["warnings"] = warnings
    return m


def side_by_side(files, titles, target, width=540):
    """Several clips at the same time next to each other, to compare the engines."""
    f, height, w = font(26), None, None
    sources = [frames(d) for d in files]
    while True:
        row = []
        for q, t in zip(sources, titles):
            b = next(q, None)
            if b is None:
                return w.finish()
            height = height or round(b.shape[0] * width / b.shape[1]) // 2 * 2
            i = Image.fromarray((b * 255).astype(np.uint8)).resize((width, height), Image.LANCZOS)
            z = ImageDraw.Draw(i)
            z.rectangle((0, 0, width, 42), fill=(0, 0, 0))
            z.text((12, 7), t, font=f, fill=(255, 255, 255))
            row.append(np.asarray(i))
        a = np.concatenate(row, 1)
        w = w or Writer(target, (a.shape[1], a.shape[0]), with_sound=False)
        w.frame(np.ascontiguousarray(a))


if __name__ == "__main__":
    print(json.dumps(facts(sys.argv[1]), indent=1))
