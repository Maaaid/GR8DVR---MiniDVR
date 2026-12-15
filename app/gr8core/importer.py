"""Import DVR recordings: weave both fields (open-minidvr-50i weave), overscan crop, looks, MP4."""
import argparse, glob, os, shutil, tempfile
from . import looks, procs, weave

weave.subprocess = procs

def find_clips(folder):
    """AVI recordings in a card root, its DCIM folders, or a plain folder."""
    pats = ['DCIM/*/*.AVI', 'DCIM/*/*.avi', '*.AVI', '*.avi']
    seen, out = set(), []
    for p in pats:
        for f in sorted(glob.glob(os.path.join(folder, p))):
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen and os.path.getsize(f) > 64 * 1024:
                seen.add(k); out.append(f)
    return out


def weave_args(bob=True, pcm=False):
    return argparse.Namespace(bob=bob, both=False, prores=False, crf='14', w704=False, widescreen=False, wss=20.0,
                              parity='auto', pause=False, files=[], pcm=pcm)


def import_clip(src, dst_dir, use_looks=True, overscan=True, keep_576i=False, log=print, out_name=None, rotate='0°',
                clean_audio=True, on_grade=None):
    """Returns the list of files written. out_name = file name without extension. clean_audio: convert.CLEAN_AF on
    the sound (the woven intermediate keeps it as PCM, so it is encoded only once). on_grade(0..1): progress of the
    final grading/encoding step (the weave step reports through weave's own % output)."""
    name = os.path.splitext(os.path.basename(src))[0]
    stem = out_name or name
    os.makedirs(dst_dir, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix='gr8dvr_')
    try:
        st = looks.stamps(src)
        p50 = looks.fps_mode(st) == 1
        mid = os.path.join(tmpdir, name + ('_p50.mkv' if p50 else '_i25.mkv'))
        log(f'{name}: weaving fields -> {"50p/60p smooth" if p50 else "25p/30p cinematic"}')
        field_rate = weave.convert(src, mid, weave_args(p50, pcm=True)) or 50.0
        if keep_576i:
            log(f'{name}: 576i master')
            master = os.path.join(dst_dir, stem + '_576i.mp4')
            weave.convert(src, master, weave_args(False))
        segs = looks.segments([p for _, p in st], rate=field_rate) if use_looks else [(0.0, None, 0)]
        for a, b, p in segs:
            if b is not None:
                log(f'  {a:7.2f}s - {b:7.2f}s  preset {p} {looks.LOOKS[p][0]}')
        out = os.path.join(dst_dir, stem + ('_GR8DVR.mp4' if use_looks else '_original.mp4'))
        log(f'{name}: grading -> {os.path.basename(out)}')
        from .convert import probe, ROTATIONS, CLEAN_AF
        try:
            mi = probe(mid)
        except Exception:                                    # noqa: BLE001
            mi = {}
        lines, dur = mi.get('height') or 576, mi.get('duration') or 0
        graph = looks.filter_graph(segs, overscan, use_looks, pre='' if p50 else 'bwdif=mode=send_frame',
                                   lines=lines)
        vout = '[v]'
        if ROTATIONS.get(rotate):
            graph += f';[v]{ROTATIONS[rotate]}[vr]'
            vout = '[vr]'
        cmd = ['ffmpeg', '-v', 'error', '-y', '-i', mid, '-filter_complex', graph, '-map', vout, '-map', '0:a?',
               '-c:v', 'libx264', '-crf', '16', '-preset', 'slow', '-pix_fmt', 'yuv420p',
               *(['-af', CLEAN_AF] if clean_audio else []), '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
               '-movflags', '+faststart', '-progress', 'pipe:1', '-nostats', out]
        p = procs.Popen(cmd, stdout=procs.PIPE, stderr=procs.PIPE, text=True)
        for line in p.stdout:
            if line.startswith('out_time_us=') and on_grade and dur:
                try:
                    on_grade(min(1.0, int(line.split('=')[1]) / 1e6 / dur))
                except ValueError:
                    pass
        err = p.stderr.read()
        rc = p.wait()
        procs._live.discard(p)
        if procs.cancelled:
            if os.path.exists(out):
                os.remove(out)
            raise procs.Cancelled()
        if rc:
            raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else f'ffmpeg failed ({rc})')
        return [out] + ([master] if keep_576i else [])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
