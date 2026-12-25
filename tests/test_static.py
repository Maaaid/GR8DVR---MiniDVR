"""CI checks that need no vendor file: patch data shape and looks graph."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
from gr8core import firmware, looks
fw = firmware.info()
import hashlib
b = open(os.path.join(os.path.dirname(__file__), '..', 'app', 'gr8core', 'data', 'vendor', 'CRESFW_eachine.BIN'), 'rb').read()
assert hashlib.sha256(b).hexdigest() == fw['vendor_sha256'], 'bundled Eachine firmware is the exact original'
assert fw['version'] and len(fw['vendor_sha256']) == 64 and len(fw['cresfw_sha256']) == 64
assert all(isinstance(o, int) and len(a) == len(b) for o, a, b in fw['patches']), 'patch entries must keep size'
assert max(o + len(b) // 2 for o, a, b in fw['patches']) <= fw['ram_size']
assert sum(len(b) // 2 for o, a, b in fw['patches']) < 8192, 'patch data only, no vendor image'
g = looks.filter_graph(looks.segments([1] * 10 + [5] * 10 + [0] * 5))
assert g.count('[0:v]trim') == 3 and 'concat=n=3' in g
# 1.2 looks: Thermal moved to slot 2, the moving looks build their own small graphs
g = looks.filter_graph([(0, 1, 1), (1, 2, 2), (2, None, 7)], fps=25)
assert 'pseudocolor=preset=inferno' in g and 'tpad=start=2' in g and g.endswith('concat=n=3:v=1:a=0[v]')
assert 'tpad=start=3' in looks.filter_graph([(0, None, 7)], fps=50), 'colour ghosts timed by the output fps'
assert [looks.LOOKS[n][0] for n in (2, 6, 7, 8)] == ['Thermal', 'Light Trails', 'Trichrome', 'Halation']
# look picked in the app after filming: it replaces the DVR stamps on the whole clip
st = [(1, 1)] * 10 + [(1, 5)] * 10
assert looks.clip_segments(st) == looks.segments([1] * 10 + [5] * 10)
assert looks.clip_segments(st, look=6) == [(0.0, None, 6)] == looks.clip_segments(st, look=6, use_looks=False)
assert looks.clip_segments(st, use_looks=False) == [(0.0, None, 0)]
assert looks.is_graded(None, True) and not looks.is_graded(None, False) and not looks.is_graded(0, True)
assert looks.is_graded(8, False), 'a look picked in the app is applied even with the DVR looks off'
assert all(looks.from_label(looks.choice_label(n)) == n for n in [None, *looks.LOOKS])
assert len(looks.CHOICES) == 10 and all(looks.vf(n).startswith('[in]') and looks.vf(n).endswith('[out]')
                                       for n in looks.LOOKS)
# Stretch to 16:9: the whole picture, wider; 4:3 unchanged
assert looks.scale(576) == 'crop=660:540:30:4,scale=768:576:flags=lanczos,setsar=1'
assert looks.scale(480, overscan=False) == 'scale=640:480:flags=lanczos,setsar=1'
assert looks.out_size(576, True) == (1024, 576) and looks.out_size(480, True) == (854, 480)
assert 'crop=660:540:30:4,scale=1024:576' in looks.filter_graph([(0, None, 1)], wide=True)
print('looks ok')
print('static tests ok:', fw['name'], fw['version'], len(fw['patches']), 'patches')
firmware.build(b, 4, 0); print('build from bundled firmware ok')

# Mini DVR sound: detection by its 12-bit samples in 32760-byte chunks, extraction, clean-up command
import struct, tempfile, wave
from gr8core import convert, weave


def tiny_avi(path, sample):
    """Minimal AVI holding one 32760-byte audio chunk (idx1 offsets from 'movi', as the DVR and ffmpeg write)."""
    pcm = struct.pack('<h', sample) * (32760 // 2)
    strh = b'strh' + struct.pack('<I', 56) + b'auds' + bytes(52)
    strf = b'strf' + struct.pack('<I', 16) + struct.pack('<HHIIHH', 1, 1, 8000, 16000, 2, 16)
    hdrl = b'LIST' + struct.pack('<I', 4 + len(strh) + len(strf)) + b'hdrl' + strh + strf
    chunk = b'01wb' + struct.pack('<I', len(pcm)) + pcm
    movi = b'LIST' + struct.pack('<I', 4 + len(chunk)) + b'movi' + chunk
    idx1 = b'idx1' + struct.pack('<I', 16) + b'01wb' + struct.pack('<III', 16, 4, len(pcm))
    body = b'AVI ' + hdrl + movi + idx1
    open(path, 'wb').write(b'RIFF' + struct.pack('<I', len(body)) + body)


with tempfile.TemporaryDirectory() as td:
    dvr, other = os.path.join(td, 'dvr.avi'), os.path.join(td, 'other.avi')
    tiny_avi(dvr, 0x1230)                                 # low 4 bits zero: 12-bit DVR samples
    tiny_avi(other, 0x1234)
    assert weave.is_dvr_avi(dvr) and not weave.is_dvr_avi(other), 'Mini DVR recognised by its 12-bit audio'
    wav = weave.avi_audio(dvr, os.path.join(td, 'a.wav'))
    with wave.open(wav) as wf:
        assert wf.getnframes() == 16380 and struct.unpack('<h', wf.readframes(1))[0] == 0x1230, 'every sample kept'
cmd = convert.command('in.avi', 'out.mp4', 'MP4 · H.264 (plays everywhere)', info={}, clean_wav='a.wav')
assert cmd[cmd.index('-af') + 1] == convert.CLEAN_AF and cmd[cmd.index('-ar') + 1] == '48000'
assert cmd[cmd.index('-map'):cmd.index('-map') + 4] == ['-map', '0:v:0', '-map', '1:a'], 'cleaned sound replaces the AVI audio'
assert '-af' not in convert.command('in.avi', 'out.mp4', 'MP4 · H.264 (plays everywhere)', info={}), 'clean-up only when asked'
print('Mini DVR sound clean-up ok')

# Advanced settings: CPU by default, unknown saved values fall back, GPU ids map to the right ffmpeg encoder
from gr8core import accel
accel.load({'adv_speed': 'nonsense', 'adv_threads': 'Half of the cores'})
assert accel.CONFIG['speed'] == accel.DEFAULTS['speed'] and accel.CONFIG['gpu'] == 'off'
v = accel.video('h264', 'High')
assert v['gpu'] is None and v['args'][:6] == ['-c:v', 'libx264', '-crf', '16', '-preset', 'medium'] and '-threads' in v['args']
assert accel.video('hevc', 'Small')['args'][:3] == ['-c:v', 'libx265', '-crf']
assert accel._gpu_args('vaapi:/dev/dri/renderD128', 'h264', 'High')[:2] == ['-c:v', 'h264_vaapi']
assert accel._gpu_args('amf', 'hevc', 'Medium')[:2] == ['-c:v', 'hevc_amf']
assert accel._hw('vaapi:/dev/dri/renderD129')[1] == 'format=nv12,hwupload' and accel._hw('amf') == ([], '')
accel.CONFIG['speed'] = 'Fastest (larger files)'
assert accel.video('h264', 'High')['args'][5] == 'superfast'
nv = accel._gpu_args('nvenc', 'h264', 'High')
assert nv[nv.index('-preset') + 1] == 'p1' and 'speed' in accel._gpu_args('amf', 'h264', 'High')
accel.load({})
assert accel._gpu_args('nvenc', 'h264', 'High')[3] == 'p5', 'Balanced = the previous NVENC preset'
print('advanced settings ok')

# Recent AVI videos: found by arrival date, newest first, old and tiny files skipped, nothing written
import tempfile, time as _t
from gr8core import library
with tempfile.TemporaryDirectory() as d:
    sub = os.path.join(d, 'card copy')
    os.makedirs(sub)
    for n in ('PICT0001.AVI', 'PICT0002.AVI', 'notes.txt'):
        with open(os.path.join(sub, n), 'wb') as fh:
            fh.write(b'\0' * 100000)
    with open(os.path.join(d, 'tiny.avi'), 'wb') as fh:
        fh.write(b'\0' * 10)
    got = library.recent_files([(d, 2)], ('.avi',), 3600)
    assert sorted(os.path.basename(g[0]) for g in got) == ['PICT0001.AVI', 'PICT0002.AVI'], got
    assert library.recent_files([(d, 0)], ('.avi',), 3600) == [], 'depth limit'
    class St:                                         # a clip copied 2 h ago (mtime and ctime both old)
        st_mtime = st_ctime = _t.time() - 7200
    assert library.arrived(St) < _t.time() - 3600
    class Fut:                                        # Mini DVR clock-less date in 2030, copied 2 h ago
        st_mtime, st_ctime = _t.time() + 4 * 365 * 86400, _t.time() - 7200
    assert abs(library.arrived(Fut) - Fut.st_ctime) < 1, 'future dates ignored'
print('recent AVI ok')

# Result size estimate: Mini DVR close to the real 364 MB (CPU) / 586 MB (GPU) of a 231 s clip; smaller settings shrink
i = {'duration': 231.2, 'width': 640, 'height': 480, 'fps': '25/1'}
h264 = 'MP4 · H.264 (plays everywhere)'
cpu = convert.estimate(i, h264, dvr=True, duration=231.2)
assert 330e6 < cpu < 420e6 and 530e6 < convert.estimate(i, h264, dvr=True, duration=231.2, gpu=True) < 650e6
hd = {'duration': 60, 'width': 1920, 'height': 1080, 'fps': '25/1', 'interlaced': True}
big = convert.estimate(hd, h264, size=17e6 / 8 * 60)
assert big <= 17e6 / 8 * 60 * 1.4, 'never far above the source'
assert convert.estimate(hd, h264, 'Small', size=17e6 / 8 * 60) < big and convert.estimate(hd, 'MP4 · H.265 (half the size)') < convert.estimate(hd, h264)
assert convert.estimate({}, h264) == 0 and convert.free_space('/no/such/folder/at/all') is not None
print('size estimate ok')


# Themes: both palettes complete, light by default, the saved choice wins over the computer's
import gr8w95
assert all(set(p) == set(gr8w95.NAMES) for p in gr8w95.PALETTES.values())
assert gr8w95.THEME == 'light' and gr8w95.FACE == gr8w95.PALETTES['light']['FACE']
gr8w95.use_theme('dark')
assert gr8w95.FACE == gr8w95.PALETTES['dark']['FACE'] and gr8w95.RINGS['raised'][0][0] == gr8w95.PALETTES['dark']['HI']
gr8w95.use_theme('nonsense')
assert gr8w95.THEME == 'light'
assert library.theme({'theme': 'dark'}) == 'dark' and library.theme({'theme': 'light'}) == 'light'
assert library.theme({'theme': 'auto'}) in ('light', 'dark') and isinstance(library.system_dark(), bool)
print('themes ok')
