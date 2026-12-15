"""Import DVR recordings: weave both fields (open-minidvr-50i weave), overscan crop, looks, MP4."""
import argparse, glob, os
from . import accel, looks, procs, weave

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


def weave_args(bob=True, encoder=None):
    return argparse.Namespace(bob=bob, both=False, prores=False, crf='14', w704=False, widescreen=False, wss=20.0,
                              parity='auto', pause=False, files=[], encoder=encoder)


def import_clip(src, dst_dir, use_looks=True, overscan=True, keep_576i=False, log=print, out_name=None, rotate='0°',
                clean_audio=True, quality='High'):
    """Returns the list of files written. out_name = file name without extension.

    One pass: weave.py streams the woven frames straight into the ffmpeg that deinterlaces, crops, grades with the
    looks, cleans the sound (clean_audio: convert.CLEAN_AF) and encodes - on the GPU or the CPU as the advanced
    settings say (accel). Progress is weave's own % output (fields read)."""
    from .convert import ROTATIONS, CLEAN_AF
    name = os.path.splitext(os.path.basename(src))[0]
    stem = out_name or name
    os.makedirs(dst_dir, exist_ok=True)
    st = looks.stamps(src)
    p50 = looks.fps_mode(st) == 1
    out = os.path.join(dst_dir, stem + ('_GR8DVR.mp4' if use_looks else '_original.mp4'))
    v = accel.video('h264', quality)
    log(f'{name}: weaving, grading and encoding -> {os.path.basename(out)} '
        f'({"50p/60p smooth" if p50 else "25p/30p cinematic"}, {v["gpu"] or "CPU"})')

    def encoder(w):
        segs = looks.segments([p for _, p in st], rate=w['field_rate']) if use_looks else [(0.0, None, 0)]
        for a, b, p in segs:
            if b is not None:
                log(f'  {a:7.2f}s - {b:7.2f}s  preset {p} {looks.LOOKS[p][0]}')
        dein = 'bwdif=mode=send_field:parity=tff' if p50 else 'bwdif=mode=send_frame:parity=tff'
        graph = looks.filter_graph(segs, overscan, use_looks, pre=f"setfield=tff,{dein},setsar={w['sar']}",
                                   lines=w['height'])
        vout = '[v]'
        if ROTATIONS.get(rotate):
            graph += f';[v]{ROTATIONS[rotate]}[vr]'
            vout = '[vr]'
        if v['up']:
            graph += f";{vout}{v['up']}[vh]"
            vout = '[vh]'
        return ['ffmpeg', '-v', 'error', '-y', *v['pre'], *w['raw'], '-i', w['audio'],
                '-filter_complex', graph, '-map', vout, '-map', '1:a?', *v['args'],
                *(['-af', CLEAN_AF] if clean_audio else []), '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
                '-movflags', '+faststart', '-shortest', out]

    def stopped():
        if os.path.exists(out):
            os.remove(out)
        raise procs.Cancelled()

    try:
        weave.convert(src, out, weave_args(p50, encoder))
    except weave.Failed:
        if procs.cancelled:
            stopped()
        raise
    if procs.cancelled:
        stopped()
    if keep_576i:
        log(f'{name}: 576i master')
        master = os.path.join(dst_dir, stem + '_576i.mp4')
        weave.convert(src, master, weave_args(False))
    return [out] + ([master] if keep_576i else [])
