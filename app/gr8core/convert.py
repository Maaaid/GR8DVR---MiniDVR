"""General media converter (any ffmpeg-readable video -> MP4/MOV/MKV/GIF/audio), rotate, preview frames."""
import json, os, shutil, tempfile
import subprocess as _sp
from . import accel, procs, weave

_NOWIN = {'creationflags': 0x08000000} if os.name == 'nt' else {}   # previews are not cancellable jobs

VIDEO_EXT = ('.mts', '.m2ts', '.ts', '.avi', '.mov', '.mp4', '.m4v', '.mkv', '.wmv', '.mpg', '.mpeg', '.vob',
             '.3gp', '.flv', '.webm', '.dv', '.mod', '.tod')
ROTATIONS = {'0°': '', '90° ⟳': 'transpose=1', '90° ⟲': 'transpose=2', '180°': 'transpose=1,transpose=1',
             'Mirror': 'hflip'}
FORMATS = {   # label: (extension, video args, audio args, description)
    'MP4 · H.264 (plays everywhere)': ('.mp4', ['-c:v', 'libx264', '-pix_fmt', 'yuv420p'], ['-c:a', 'aac', '-b:a', '192k'],
                                      'Best for phones, Instagram, WhatsApp, iPhone and PC editing.'),
    'MP4 · H.265 (half the size)': ('.mp4', ['-c:v', 'libx265', '-pix_fmt', 'yuv420p', '-tag:v', 'hvc1'], ['-c:a', 'aac', '-b:a', '192k'],
                                   'Smaller files at the same quality. Newer devices only.'),
    'MOV · ProRes 422 (editing)': ('.mov', ['-c:v', 'prores_ks', '-profile:v', '3', '-pix_fmt', 'yuv422p10le'], ['-c:a', 'pcm_s16le'],
                                  'Huge files, perfect for Premiere / Resolve / Final Cut.'),
    'MKV · H.264 (archive)': ('.mkv', ['-c:v', 'libx264', '-pix_fmt', 'yuv420p'], ['-c:a', 'flac'],
                             'Same picture as MP4 with lossless FLAC audio.'),
    'GIF (short clips)': ('.gif', [], [], 'Animated GIF, 480 px wide, 15 fps. Keep clips short.'),
    'MP3 · audio only': ('.mp3', ['-vn'], ['-c:a', 'libmp3lame', '-b:a', '256k'], 'Just the sound.'),
}
QUALITY = {'High': '16', 'Medium': '20', 'Small': '24'}
# Mini DVR sound clean-up. The DVR's 12-bit audio input is overdriven by a camcorder's line-level output (a third of
# the samples can sit flat at full scale): adeclip rebuilds the flattened peaks, highpass removes the DC offset and
# rumble, loudnorm brings the level to -16 LUFS with a -1.5 dBFS true-peak ceiling so AAC no longer overshoots.
# loudnorm resamples to 192 kHz internally: always pair it with -ar 48000.
CLEAN_AF = 'adeclip,highpass=f=25,loudnorm=I=-16:TP=-1.5:LRA=11'
CLEAN_DESC = 'Mini DVR clean-up (clipped peaks rebuilt, DC removed, level -16 LUFS)'
CLEAN_HELP = ("The Mini DVR's sound input is made for a small FPV microphone: a camcorder's audio output overdrives "
              'it, so loud parts come out flattened and harsh.\n\nON: rebuilds the flattened peaks, removes the '
              'rumble and brings the volume to a normal level (-16 LUFS) without crackles.\nOFF: the sound exactly as recorded.\n\n'
              "Best results: lower the camcorder's audio level going into the DVR (headphone output with the "
              'volume down, or an attenuator cable).')


class ProbeError(Exception):
    pass


def probe(path, timeout=120):
    """Duration, size, interlacing, rotation of the first video stream. Raises ProbeError with the reason."""
    try:
        r = procs.run(['ffprobe', '-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', path],
                      capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise ProbeError('ffprobe (part of GR8DVR) could not be started')
    except procs._sp.TimeoutExpired:
        raise ProbeError(f'took longer than {timeout} s to open (cloud file still downloading?)')
    try:
        j = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    except ValueError:
        j = {}
    if not j.get('streams'):
        msg = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
        raise ProbeError(msg[-1] if msg else 'no audio or video found in this file')
    v = next((s for s in j.get('streams', []) if s.get('codec_type') == 'video'), None)
    fmt = j.get('format', {})
    dur = float(fmt.get('duration', 0) or 0)
    ct = (fmt.get('tags') or {}).get('creation_time') or ((v or {}).get('tags') or {}).get('creation_time')
    if not v:
        return {'duration': dur, 'video': False, 'creation_time': ct, 'format': fmt.get('format_name')}
    fo = v.get('field_order', 'progressive')
    return {'duration': dur, 'video': True, 'width': v.get('width'), 'height': v.get('height'),
            'codec': v.get('codec_name'), 'interlaced': fo not in ('progressive', 'unknown', None),
            'fps': v.get('avg_frame_rate', '0/1'), 'creation_time': ct, 'format': fmt.get('format_name'),
            'rotation': _rot(v)}


def _rot(v):
    for sd in v.get('side_data_list', []) or []:
        if 'rotation' in sd:
            return int(sd['rotation'])
    return int((v.get('tags') or {}).get('rotate', 0) or 0)


def vfilters(info, rotate='0°', deinterlace=True, gif=False):
    f = []
    if deinterlace and info and info.get('interlaced'):
        f.append('bwdif=mode=send_field')            # interlaced camcorder footage (AVCHD 50i/60i, DV) -> smooth 50p/60p
    if ROTATIONS.get(rotate):
        f.append(ROTATIONS[rotate])
    if gif:
        f.append('fps=15,scale=480:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse')
    return ','.join(f)


def command(src, dst, fmt, quality='High', rotate='0°', deinterlace=True, info=None, clean_wav=None):
    """clean_wav: the clip's sound pulled out of a Mini DVR AVI (weave.avi_audio) as a WAV; it replaces the file's
    own audio and gets the CLEAN_AF clean-up."""
    ext, vargs, aargs, _ = FORMATS[fmt]
    gif = ext == '.gif'
    vf = vfilters(info, rotate, deinterlace, gif)
    pre = []
    if vargs and vargs[1] in ('libx264', 'libx265'):     # H.264 / H.265: GPU or CPU as the advanced settings say
        v = accel.video('hevc' if vargs[1] == 'libx265' else 'h264', quality, QUALITY[quality])
        pre, vargs = v['pre'], v['args']
        if v['up']:
            vf = (vf + ',' if vf else '') + v['up']
    cmd = ['ffmpeg', '-hide_banner', '-v', 'error', '-y', *pre, '-i', src]
    if clean_wav and not gif:
        cmd += ['-i', clean_wav] + (['-map', '1:a'] if ext == '.mp3' else ['-map', '0:v:0', '-map', '1:a'])
        aargs = ['-af', CLEAN_AF] + aargs + ['-ar', '48000']
    if ext == '.mp3':
        return cmd + vargs + aargs + ['-progress', 'pipe:1', '-nostats', dst]
    if vf:
        cmd += ['-filter_complex' if gif else '-vf', vf]
    if gif:
        return cmd + ['-an', '-progress', 'pipe:1', '-nostats', dst]
    extra = ['-movflags', '+faststart'] if ext in ('.mp4', '.mov') else []
    return cmd + vargs + aargs + extra + ['-progress', 'pipe:1', '-nostats', dst]


def convert(src, out_dir, fmt, quality='High', rotate='0°', deinterlace=True, on_progress=None, name=None, info=None,
            clean_audio=False):
    """clean_audio: for a Mini DVR recording (weave.is_dvr_avi), run the CLEAN_AF clean-up on its sound; other
    clips are left as they are."""
    info = info or probe(src)
    if info is None:
        raise RuntimeError('not a media file ffmpeg can read')
    ext = FORMATS[fmt][0]
    dst = os.path.join(out_dir, (name or os.path.splitext(os.path.basename(src))[0]) + ext)
    if os.path.abspath(dst) == os.path.abspath(src):
        dst = os.path.splitext(dst)[0] + '_converted' + ext
    os.makedirs(out_dir, exist_ok=True)
    tmp = clean_wav = None
    try:
        if clean_audio and ext != '.gif' and weave.is_dvr_avi(src):
            tmp = tempfile.mkdtemp(prefix='gr8dvr_')
            clean_wav = weave.avi_audio(src, os.path.join(tmp, 'audio.wav'))
        p = procs.Popen(command(src, dst, fmt, quality, rotate, deinterlace, info, clean_wav), stdout=procs.PIPE,
                        stderr=procs.PIPE, text=True)
        dur = info['duration'] or 1
        for line in p.stdout:
            if line.startswith('out_time_us=') and on_progress:
                try:
                    on_progress(min(1.0, int(line.split('=')[1]) / 1e6 / dur))
                except ValueError:
                    pass
        err = p.stderr.read()
        rc = p.wait()
        procs._live.discard(p)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    if procs.cancelled:
        if os.path.exists(dst):
            os.remove(dst)
        raise procs.Cancelled()
    if rc != 0:
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else 'ffmpeg failed')
    if on_progress:
        on_progress(1.0)
    return dst


def preview_png(src, t=0.0, rotate='0°', width=320, info=None, size=None, look=None, look_fps=50):
    """One frame as PNG bytes (for the preview pane). size='320:240' forces a shape (DVR field pictures).
    look: a GR8DVR look number to show on the frame (looks.LOOKS), look_fps the rate it is tuned for. The moving
    looks (trails, colour ghosts) need the frames before: those start decoding a little earlier and drop them."""
    from . import looks
    vf = vfilters(info, rotate, deinterlace=True)
    vf = (vf + ',' if vf else '') + (f'scale={size}' if size else f'scale={width}:-2')
    rot = ''
    if size and ROTATIONS.get(rotate):
        vf, rot = f'scale={size}', ROTATIONS[rotate]
    warm = 0.0
    if look is not None:
        nominal = _rate((info or {}).get('fps')) or 25.0
        if look in looks.MOVING:
            warm = min(t, 24 / nominal)
        skip = round(warm * nominal)
        vf = (f'[in]{vf}[lk0];' + looks.LOOKS[look][2]('lk0', 'lk1', look_fps)
              + f";[lk1]{f'trim=start_frame={skip},' if skip else ''}{rot or 'null'}[out]")
    elif rot:
        vf += ',' + rot
    t -= warm
    pre = max(0.0, t - 3.0)                      # coarse seek, then accurate decode (robust on .mts/.ts)
    for seek in (['-ss', f'{pre:.2f}', '-i', src, '-ss', f'{t - pre:.2f}'], ['-i', src, '-ss', f'{t:.2f}']):
        r = _sp.run(['ffmpeg', '-v', 'error'] + seek + ['-frames:v', '1', '-vf', vf,
                     '-f', 'image2pipe', '-vcodec', 'png', '-'], capture_output=True, **_NOWIN)
        if r.stdout:
            return r.stdout
    return b''


def is_dvr_fields(path, info):
    """A raw Mini DVR D1 recording: MJPEG .AVI holding one field per frame (704x288 PAL / 704x240 NTSC).
    A plain conversion would play ~4x too slow with the sound running out early, so these go through the importer."""
    return bool(info and info.get('video') and path.lower().endswith('.avi') and info.get('codec') == 'mjpeg'
                and info.get('width') == 704 and info.get('height') in (288, 240))


def describe(info, fmt, quality, rotate, deinterlace, path='', clean=False):
    """Plain-language list of exactly what will happen to this clip. clean: a Mini DVR recording, sound clean-up on."""
    if not info:
        return 'Reading the clip…'
    if is_dvr_fields(path, info):
        return ('Mini DVR recording (one half-picture per frame).\n'
                'Both fields woven to full 576/480 lines, real speed, sound in sync, your looks applied.\n'
                'Output: MP4 · H.264 (the format choice does not apply).')
    ext, vargs, _, desc = FORMATS[fmt]
    lines = []
    if info.get('video'):
        lines.append(f"Source: {info.get('codec', '?').upper()} {info['width']}×{info['height']} "
                     f"{'interlaced' if info.get('interlaced') else 'progressive'}, {_fps(info.get('fps'))} fps, "
                     f"{info['duration']:.1f} s")
        if deinterlace and info.get('interlaced') and ext != '.mp3':
            lines.append(f"Deinterlace: bwdif, each field becomes a frame → {_fps(info.get('fps'), 2)} fps smooth motion")
        if ROTATIONS.get(rotate):
            lines.append(f'Rotate: {rotate}')
    if ext == '.gif':
        lines.append('Output: GIF, 480 px wide, 15 fps, optimised palette, no sound')
    elif ext == '.mp3':
        lines.append('Output: MP3 256 kbit/s, sound only' + (f' · {CLEAN_DESC}' if clean else ''))
    else:
        codec = {'libx264': 'H.264', 'libx265': 'H.265 (HEVC)', 'prores_ks': 'ProRes 422 HQ'}[vargs[1]]
        q = f", quality {quality.lower()} · {accel.describe()}" if vargs[1] != 'prores_ks' else ''
        lines.append(f'Video: {codec}{q}, same resolution')
        lines.append('Audio: ' + {'.mov': 'uncompressed PCM', '.mkv': 'lossless FLAC'}.get(ext, 'AAC 192 kbit/s')
                     + (f', {CLEAN_DESC}' if clean else ''))
        lines.append(f'Container: {ext[1:].upper()}' + (' with fast-start (plays while downloading)'
                                                        if ext in ('.mp4', '.mov') else ''))
    return '\n'.join(lines)


def _fps(r, mul=1):
    try:
        a, b = (r or '0/1').split('/')
        v = float(a) / float(b) * mul
        return f'{v:.2f}'.rstrip('0').rstrip('.')
    except (ValueError, ZeroDivisionError):
        return '?'


# ------------------------------------------------------------ how big will the result be?
# Measured on real Mini DVR clips (768x576 woven 50p, noisy analog picture): x264 CRF 16 ~13 Mbit/s,
# VAAPI QP 18 ~20 Mbit/s. Other clips: the same bits per pixel, a little fewer on larger (cleaner) pictures,
# never much more than the source itself.
DVR_MBPS = {'High': 13.0, 'Medium': 8.0, 'Small': 5.0}
Q_SCALE = {'High': 1.0, 'Medium': 0.62, 'Small': 0.38}
GPU_SCALE = 1.55                       # GPU encoders need more bits for the same picture
AUDIO_MBPS = {'aac': 0.2, 'flac': 0.8, 'pcm_s16le': 1.6, 'libmp3lame': 0.26}


def _rate(fps):
    try:
        a, b = str(fps or '0/1').split('/') if '/' in str(fps) else (fps, 1)
        return float(a) / float(b) if float(b) else 0.0
    except (TypeError, ValueError):
        return 0.0


def estimate(info, fmt, quality='High', dvr=False, duration=None, size=None, deinterlace=True, smooth=True,
             gpu=False, fast=False, master=False, wide=False):
    """Rough size in bytes of the converted file (shown as 'about …', used to check the free disk space).
    dvr: a Mini DVR clip (always an H.264 MP4); smooth: its 50p/60p (False: 25p/30p); master: + the 576i master;
    wide: stretched to 16:9 (a third more pixels, but no new detail: about 15 % more bits)."""
    info = info or {}
    dur = duration or info.get('duration') or 0
    if dur <= 0:
        return 0
    k = (GPU_SCALE if gpu else 1.0) * (1.2 if fast else 1.0)
    if dvr:
        mbps = DVR_MBPS.get(quality, 13.0) * k * (1.0 if smooth else 0.6) * (1.15 if wide else 1.0) + AUDIO_MBPS['aac']
        if master:
            mbps += DVR_MBPS['High'] * 0.8
        return int(mbps * 1e6 / 8 * dur)
    ext, vargs, aargs, _ = FORMATS[fmt]
    audio = AUDIO_MBPS.get(aargs[1] if len(aargs) > 1 else '', 0.2)
    if ext == '.mp3':
        return int(audio * 1e6 / 8 * dur)
    w, h = info.get('width') or 0, info.get('height') or 0
    fps = _rate(info.get('fps')) or 25.0
    if deinterlace and info.get('interlaced'):
        fps *= 2
    if ext == '.gif':
        return int(1.0e6 * min(dur, 600))                    # ~1 MB a second at 480 px, 15 fps
    if not (w and h):
        return int(audio * 1e6 / 8 * dur)
    px = w * h * fps
    if vargs[1] == 'prores_ks':
        return int((px * 3.5 / 1e6 + audio) * 1e6 / 8 * dur)  # ProRes 422 HQ: ~3.5 bits a pixel
    bpp = 0.59 * (442368 / (w * h)) ** 0.5                   # 0.59 = the Mini DVR's 13 Mbit/s at 768x576x50
    mbps = px * bpp / 1e6
    if size:                                                 # never far above the source's own bitrate
        mbps = min(mbps, size * 8 / dur / 1e6 * 1.3)
    mbps *= Q_SCALE.get(quality, 1.0) * k * (0.55 if vargs[1] == 'libx265' else 1.0)
    return int((mbps + audio) * 1e6 / 8 * dur)


def free_space(folder):
    """Free bytes on the disk that holds folder (or its nearest existing parent); None if unknown."""
    import shutil
    p = os.path.abspath(folder)
    while p and not os.path.isdir(p):
        q = os.path.dirname(p)
        if q == p:
            break
        p = q
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None
