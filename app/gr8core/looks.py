"""The GR8DVR looks (0 = none, 1-8 on the DVR's \u25b6 button), applied per segment from the per-frame stamps
(JPEG COM "B5n"/"B2n", n = 0..8) - or, picked in the app after filming, one look for the whole clip.

1.2 line-up (from the GR8DVR base project): the subtle cinematic grades are gone; Black Fix is a lighter touch; the
colour ramps and Aerochrome stay; slots 6-8 are effects that react to what is in front of the lens - light, movement
and bright highlights."""
import struct

# Black Fix: lifts the analog grey floor to a real black without crushing shadow detail (1.0 was much stronger).
BF = "curves=all='0/0 0.07/0 0.18/0.12 0.5/0.48 1/1',eq=saturation=1.05"


def _chain(f):
    """A plain one-input look."""
    return lambda i, o, fps: f"[{i}]{f},format=yuv420p[{o}]"


def _trails(i, o, fps):
    """Light Trails: only the bright parts of the picture are kept on a slow fade and screened back on top, so
    lamps, sun glints and white clothes leave comet tails when the camera or the subject moves."""
    decay = 0.9 if fps > 30 else 0.81
    return (f"[{i}]{BF},format=gbrp,split[{o}a][{o}b];"
            f"[{o}b]curves=all='0/0 0.78/0 0.92/0.55 1/1',lagfun=decay={decay}[{o}t];"
            f"[{o}a][{o}t]blend=all_mode=screen,format=yuv420p[{o}]")


def _trichrome(i, o, fps):
    """Trichrome (Harris shutter): red, green and blue are taken a moment apart. Anything still keeps its true
    colours; anything that moves splits into a rainbow ghost - the more it moves, the wider the split."""
    k = max(1, round(0.06 * fps))
    return (f"[{i}]{BF},format=gbrp,split=3[{o}r][{o}g][{o}b];"
            f"[{o}r]colorchannelmixer=gg=0:bb=0[{o}r1];"
            f"[{o}g]colorchannelmixer=rr=0:bb=0,tpad=start={k}:start_mode=clone[{o}g1];"
            f"[{o}b]colorchannelmixer=rr=0:gg=0,tpad=start={2 * k}:start_mode=clone[{o}b1];"
            f"[{o}r1][{o}g1]blend=all_mode=addition:shortest=1[{o}rg];"
            f"[{o}rg][{o}b1]blend=all_mode=addition:shortest=1,format=yuv420p[{o}]")


def _halation(i, o, fps):
    """Halation: the red-orange glow film gets around bright light. It only appears where the scene is bright -
    sky, sun on skin, lamps - and grows with the brightness."""
    return (f"[{i}]{BF},format=gbrp,split[{o}a][{o}b];"
            f"[{o}b]curves=all='0/0 0.55/0 1/1',gblur=sigma=20,"
            f"colorchannelmixer=rr=1.3:gg=0.45:bb=0.15[{o}h];"
            f"[{o}a][{o}h]blend=all_mode=screen:all_opacity=1,format=yuv420p[{o}]")


LOOKS = {
    0: ('None', 'Original picture, no grade', _chain('null')),
    1: ('Black Fix', 'Real blacks instead of the analog grey floor, a light touch', _chain(BF)),
    2: ('Thermal', 'Heat-camera false colour (inferno)', _chain(BF + ",format=yuv444p,pseudocolor=preset=inferno")),
    3: ('Viridis', 'Viridis colour ramp', _chain(BF + ",format=yuv444p,pseudocolor=preset=viridis")),
    4: ('Turbo', 'Turbo colour ramp', _chain(BF + ",format=yuv444p,pseudocolor=preset=turbo")),
    5: ('Aerochrome IR', 'Infrared film: foliage turns pink-red',
        _chain(BF + ",colorchannelmixer=rr=0.15:rg=0.85:gr=0.85:gg=0.15:bb=1,eq=saturation=1.25:contrast=1.05")),
    6: ('Light Trails', 'Bright lights leave comet tails when things move', _trails),
    7: ('Trichrome', 'Movement splits into red, green and blue ghosts', _trichrome),
    8: ('Halation', 'Film glow around bright light', _halation),
}
MOVING = (6, 7)          # looks that need the frames before to show (trails, colour ghosts)

# Look picked in the app after filming: None = the looks stamped on the DVR while filming; 0-8 = that look on the
# whole clip, whatever was picked on the DVR.
AS_FILMED = 'As filmed'


def choice_label(look):
    return AS_FILMED if look is None else f'{look}  {LOOKS[look][0]}'


CHOICES = [AS_FILMED] + [choice_label(n) for n in LOOKS]


def from_label(label):
    return None if label == AS_FILMED else int(label.split()[0])


def clip_segments(st, look=None, use_looks=True, rate=50.0):
    """Segments (start s, end s, look) for a clip: one look on everything when picked in the app, else the DVR
    stamps (or no look at all when the looks are switched off)."""
    if look is not None:
        return [(0.0, None, look)]
    if not use_looks:
        return [(0.0, None, 0)]
    return segments([p for _, p in st], rate=rate)


def is_graded(look=None, use_looks=True):
    """True when the clip comes out with a look (file name ..._GR8DVR.mp4), False for ..._original.mp4."""
    if look is not None:
        return look != 0
    return use_looks


def vf(look, fps=50):
    """The look as a plain -vf chain (preview frame, ffplay)."""
    return LOOKS[look][2]('in', 'out', fps)


# Overscan crop (as a CRT hid it): drops the bottom lines where the DVR's encoder can overtake the capture,
# the WSS dots on the top line and the side edges; keeps 4:3, square pixels.
# PAL 576 lines -> 768x576, NTSC 480 lines -> 640x480 (both square-pixel 4:3).
# wide (the "Stretch to 16:9" option): the same picture stretched sideways to 1024x576 / 854x480, for cameras that
# film 16:9 and send it squeezed into the 4:3 analog picture (people look too thin in 4:3).
OVERSCAN_CROP = {576: 'crop=660:540:30:4', 480: 'crop=660:450:30:3'}


def out_size(lines, wide=False):
    """Output frame size for a woven picture of `lines` lines (576 PAL / 480 NTSC)."""
    ntsc = bool(lines) and lines <= 480
    if wide:
        return (854, 480) if ntsc else (1024, 576)
    return (640, 480) if ntsc else (768, 576)


def scale(lines=576, overscan=True, wide=False):
    """Crop (overscan) and scale to the square-pixel output size."""
    ntsc = bool(lines) and lines <= 480
    w, h = out_size(lines, wide)
    crop = OVERSCAN_CROP[480 if ntsc else 576] + ',' if overscan else ''
    return f'{crop}scale={w}:{h}:flags=lanczos,setsar=1'


def stamps(avi):
    """(fps_mode, preset) per recorded field from the JPEG COM stamp: "B5n" = 50p/60p, "B2n" = 25p/30p,
    legacy "BZn" = 50p; unstamped = (1, 0)."""
    import os
    size = os.path.getsize(avi)
    with open(avi, 'rb') as f:
        head = f.read(1 << 16)
        movi = head.find(b'movi') - 4
        tail_n = min(size, 8 << 20)
        f.seek(size - tail_n)
        tail = f.read()
        i = tail.rfind(b'idx1')
        if movi < 0 or i < 0:
            return []
        n = struct.unpack('<I', tail[i + 4:i + 8])[0] // 16
        if i + 8 + 16 * n > len(tail):
            f.seek(size - tail_n + i)
            tail, i = f.read(8 + 16 * n), 0
        out = []
        for k in range(n):
            cid, _, off, sz = struct.unpack('<4sIII', tail[i + 8 + 16 * k:i + 24 + 16 * k])
            if cid != b'00dc':
                continue
            f.seek(movi + off + 8)
            fr = f.read(min(sz, 1024))
            c = fr.find(b'\xff\xfe')
            t = fr[c + 4:c + 7] if c >= 0 else b''
            if len(t) == 3 and t[:1] == b'B' and 0 <= t[2] - 48 <= 8:
                out.append((0 if t[1:2] == b'2' else 1, t[2] - 48))
            else:
                out.append((1, 0))
    return out


def segments(tags, rate=50.0):
    segs, start = [], 0
    for j in range(1, len(tags) + 1):
        if j == len(tags) or tags[j] != tags[start]:
            segs.append((start / rate, j / rate, tags[start]))
            start = j
    return segs or [(0.0, 0.0, 0)]


def fps_mode(st):
    """Clip output mode: the mode most of the clip was filmed in (1 = 50p/60p, 0 = 25p/30p)."""
    return 1 if not st or sum(m for m, _ in st) * 2 >= len(st) else 0


def filter_graph(segs, overscan=True, looks=True, pre='', lines=576, fps=50, wide=False):
    """One branch per segment: trim, base (deinterlace/crop/scale), its look; then concat into [v].
    `fps` is the output frame rate, which the time-based effects use to keep the same feel at 25p and 50p.
    wide: stretch to 16:9 (see out_size)."""
    base = (pre + ',' if pre else '') + scale(lines, overscan, wide)
    if not looks:
        segs = [(0.0, None, 0)]
    fc, labels = [], []
    for k, (a, b, p) in enumerate(segs):
        end = '' if (k == len(segs) - 1 or b is None) else f':end={b:.4f}'
        fc.append(f"[0:v]trim=start={a:.4f}{end},setpts=PTS-STARTPTS,{base}[s{k}]")
        fc.append(LOOKS[p][2](f's{k}', f'v{k}', fps))
        labels.append(f'[v{k}]')
    fc.append(''.join(labels) + f'concat=n={len(labels)}:v=1:a=0[v]')
    return ';'.join(fc)
