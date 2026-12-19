"""Vertical Short cut from one of the creator's own VERTICAL long vlogs (cloud port of the
manual make_vshort.py that made Brenda's owner-approved sample, 18 Dec 2026).

render(plan) -> {"out", "seconds", "pieces", "cards", "first_speech"}; raises Stop on a problem.
plan: {"src": mp4, "words": [[s,e,word],...], "out": mp4, "hook": ["LINE ONE", "*pink line two*"],
       "cuts": [[s,e],...] (source seconds, time order), optional "speed" 1.05, "hook_secs" 4.2,
       "hook_y" 330, "cap_y" 1330, "caps_from" 0 (output s while her own TikTok text is on screen),
       "hook_size" 68, "hook2_size" 58, "max_first_speech" 1.0}
Cuts are snapped to word edges; pauses > 0.45 s inside a cut are jump-cut out. Hook = white CAPS +
pink *italic* line in the top safe area; 1-3 word captions at cap_y (Shorts safe zone: below 16% top,
above 22% bottom, left of 13% right).
"""
import json
import os
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT = str(ROOT / "assets" / "fonts" / "Montserrat-ExtraBold.ttf")
FONT_I = str(ROOT / "assets" / "fonts" / "Montserrat-ExtraBoldItalic.ttf")
MAX_W = 900


class Stop(RuntimeError):
    pass


def snap(cuts, W):
    """Move every cut edge onto word edges: start = first word that ends after a, end = last word that
    starts before b. Returns sorted, non-overlapping cuts."""
    out = []
    for a, b in sorted(cuts):
        inside = [x for x in W if x[1] > a + 0.02 and x[0] < b - 0.02]
        if not inside:
            continue
        s, e = inside[0][0], inside[-1][1]
        if out and s < out[-1][1]:
            s = out[-1][1]
        if e - s > 0.3:
            out.append([round(s, 2), round(e, 2)])
    return out


def fit_hook(hook, size1=68, size2=58):
    """Largest font sizes (down to 50/44) at which both hook lines fit; Stop if they never do."""
    d = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    for s1 in range(size1, 49, -2):
        if d.textlength(hook[0], font=ImageFont.truetype(FONT, s1)) <= MAX_W:
            break
    else:
        raise Stop(f"hook line 1 too wide even at 50 px: {hook[0]}")
    for s2 in range(size2, 43, -2):
        if d.textlength(hook[1], font=ImageFont.truetype(FONT_I, s2)) <= MAX_W:
            break
    else:
        raise Stop(f"hook line 2 too wide even at 44 px: {hook[1]}")
    return s1, s2


def timeline(P, W):
    """Pieces of source to keep (jump-cut pauses), and output-time words."""
    segs = []
    for a, b in P["cuts"]:
        inside = [x for x in W if x[1] > a + 0.02 and x[0] < b - 0.02]
        if not inside:
            raise Stop(f"cut [{a},{b}] has no words")
        s0 = a
        for i in range(len(inside) - 1):
            if inside[i + 1][0] - inside[i][1] > 0.45:
                segs.append([s0, inside[i][1] + 0.12])
                s0 = inside[i + 1][0] - 0.10
        segs.append([s0, b + 0.06])
    segs = [[round(x, 3), round(y, 3)] for x, y in segs if y - x > 0.15]
    sp = float(P.get("speed", 1.05))
    tl, acc = [], 0.0
    for a, b in segs:
        for s, e, w in W:
            if s >= a - 0.05 and e <= b + 0.15:
                tl.append([(acc + max(0, s - a)) / sp, (acc + min(e, b) - a) / sp, w])
        acc += b - a
    return segs, tl, acc / sp


def _clean(w):
    w = re.sub(r"[^\w'’?!.,*-]", "", w).strip(",.")
    for bad, rep in (("fuck", "f**k"), ("shit", "sh*t"), ("Fuck", "F**k"), ("Shit", "Sh*t")):
        w = w.replace(bad, rep)
    return w


def cards_from(tl, caps_from=0.0):
    cards, cur = [], []
    for s, e, w in tl:
        t = _clean(w)
        if not t:
            continue
        if cur and (len(" ".join(x[2] for x in cur) + " " + t) > 16 or len(cur) >= 3 or s - cur[-1][1] > 0.3):
            cards.append([cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)])
            cur = []
        cur.append([s, e, t])
        if w.rstrip().endswith((".", "?", "!", ",")):
            cards.append([cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)])
            cur = []
    if cur:
        cards.append([cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)])
    for k in range(len(cards) - 1):
        cards[k][1] = min(cards[k + 1][0], cards[k][1] + 0.5)
    return [c for c in cards if c[0] >= caps_from - 0.05]


def _center(d, text, f, y, fill, stroke):
    w = d.textlength(text, font=f)
    d.text(((1080 - w) / 2, y), text, font=f, fill=fill, stroke_width=stroke, stroke_fill="black")


def render(P):
    W = P["words"]
    out = Path(P["out"])
    tmp = out.parent / f"tmp_{out.stem}"
    tmp.mkdir(parents=True, exist_ok=True)
    P["cuts"] = snap(P["cuts"], W)
    if not P["cuts"]:
        raise Stop("no usable cuts")
    segs, tl, total = timeline(P, W)
    cards = cards_from(tl, float(P.get("caps_from", 0)))
    s1, s2 = fit_hook(P["hook"], P.get("hook_size", 68), P.get("hook2_size", 58))

    ov = []
    hy = int(P.get("hook_y", 330))
    im = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    _center(d, P["hook"][0], ImageFont.truetype(FONT, s1), hy, "white", 8)
    _center(d, P["hook"][1], ImageFont.truetype(FONT_I, s2), hy + int(s1 * 1.4), (255, 92, 168), 7)
    im.save(tmp / "hook.png")
    ov.append((tmp / "hook.png", 0, float(P.get("hook_secs", 4.2))))
    fc, fc_small = ImageFont.truetype(FONT, P.get("cap_size", 66)), ImageFont.truetype(FONT, 54)
    cy = int(P.get("cap_y", 1330))
    for k, (s, e, t) in enumerate(cards):
        im = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        _center(d, t, fc if d.textlength(t, font=fc) <= MAX_W else fc_small, cy, "white", 7)
        p = tmp / f"c{k:03d}.png"
        im.save(p)
        ov.append((p, s, e))

    sp = float(P.get("speed", 1.05))
    parts = [f"[0:v]trim={a}:{b},setpts=PTS-STARTPTS[v{k}];[0:a]atrim={a}:{b},asetpts=PTS-STARTPTS,"
             f"afade=t=in:d=0.02,afade=t=out:st={b - a - 0.03:.3f}:d=0.03[a{k}]" for k, (a, b) in enumerate(segs)]
    fcx = (";".join(parts) + ";" + "".join(f"[v{k}][a{k}]" for k in range(len(segs)))
           + f"concat=n={len(segs)}:v=1:a=1[cv0][ca0]")
    col = P.get("color", "eq=contrast=1.04:saturation=1.06")
    fcx += (f";[cv0]setpts=PTS/{sp},scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,{col},"
            f"fps=30[base];[ca0]atempo={sp}[ca]")
    inputs, last = ["-i", str(P["src"])], "base"
    for k, (p, s, e) in enumerate(ov):
        _im = Image.open(p)
        bb = _im.getbbox() or (0, 0, 2, 2)
        _im.crop(bb).save(p)
        inputs += ["-i", str(p)]
        fcx += f";[{last}][{k + 1}:v]overlay={bb[0]}:{bb[1]}:enable='between(t,{s:.3f},{e:.3f})'[o{k}]"
        last = f"o{k}"
    (tmp / "fc.txt").write_text(fcx, encoding="utf-8")
    cmd = (["ffmpeg", "-v", "error", "-y"] + inputs + ["-filter_complex_script", str(tmp / "fc.txt"),
           "-map", f"[{last}]", "-map", "[ca]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise Stop("ffmpeg failed: " + (r.stderr or "")[-400:])

    # guard: speech must start within max_first_speech seconds (the hook line is spoken at once)
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    a = decode_audio(str(out), sampling_rate=16000)[:16000 * 6]
    ts = get_speech_timestamps(a, VadOptions(min_silence_duration_ms=250, speech_pad_ms=0))
    first = ts[0]["start"] / 16000 if ts else 99.0
    if first > float(P.get("max_first_speech", 1.0)):
        raise Stop(f"first speech only at {first:.2f}s - the Short must open on her first spoken line")
    return {"out": str(out), "seconds": round(total, 2), "pieces": len(segs), "cards": len(cards),
            "first_speech": round(first, 2), "cuts": P["cuts"],
            "spoken": " ".join(w for _, _, w in tl)}


def sheet(video, out_jpg, n=13):
    """n frames of the finished Short in one strip (for Claude's visual check)."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(video)], capture_output=True, text=True).stdout)
    cols = 7
    rows = (n + cols - 1) // cols
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
                    f"fps={n}/{dur:.3f},scale=200:-2,tile={cols}x{rows}", "-frames:v", "1", "-q:v", "4",
                    str(out_jpg)], check=True)
    return out_jpg


if __name__ == "__main__":
    import sys
    plan = json.load(open(sys.argv[1], encoding="utf-8"))
    if isinstance(plan.get("words"), str):
        plan["words"] = json.load(open(plan["words"], encoding="utf-8"))
    print(render(plan))
    os.sys.exit(0)
