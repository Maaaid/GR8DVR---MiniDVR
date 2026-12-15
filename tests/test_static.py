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
accel.load({})
print('advanced settings ok')
