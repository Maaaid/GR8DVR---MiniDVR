"""Advanced performance settings: hardware (GPU) video encoding, CPU encoder speed and threads, priority.

GPU encoders are found by a real one-second test encode, not only by ffmpeg listing them (a listed encoder often
lacks its driver):
  Linux    VAAPI (AMD Radeon through Mesa, Intel) on each /dev/dri/renderD* node, NVENC (NVIDIA), QSV (Intel)
  Windows  AMF (AMD Radeon), NVENC (NVIDIA), QSV (Intel)
  macOS    VideoToolbox (Apple Silicon and Intel Macs)
When the chosen GPU is missing or fails its test, conversions fall back to the CPU (x264 / x265), so a setting
saved on a gaming PC still works on a laptop.
"""
import glob, os, sys, threading
import subprocess as _sp

_NOWIN = {'creationflags': 0x08000000} if os.name == 'nt' else {}

SPEEDS = {   # label: x264/x265 preset
    'Best quality (slowest)': 'slow',
    'Balanced (recommended)': 'medium',
    'Fast': 'veryfast',
    'Fastest (larger files)': 'superfast',
}
# The same speed choice for the graphics card encoders that have presets (VAAPI and VideoToolbox have none).
GPU_SPEED = {   # x264 preset -> (NVENC preset, AMF quality, QSV preset)
    'slow': ('p6', 'quality', 'slower'),
    'medium': ('p5', 'balanced', 'medium'),
    'veryfast': ('p3', 'speed', 'faster'),
    'superfast': ('p1', 'speed', 'veryfast'),
}
THREADS = {  # label: function of the logical CPU count -> encoder threads (None = ffmpeg decides: all of them)
    'All cores (fastest)': lambda n: None,
    'Leave 2 cores free': lambda n: max(1, n - 2),
    'Half of the cores': lambda n: max(1, n // 2),
}
DEFAULTS = {'gpu': 'off', 'speed': 'Balanced (recommended)', 'threads': 'All cores (fastest)', 'low_priority': True,
            'animation': True}
CONFIG = dict(DEFAULTS)                     # the live settings; the app loads and saves them (library settings)

GPU_QP = {'High': 18, 'Medium': 22, 'Small': 26}          # constant quantiser ~ the CPU's CRF 16 / 20 / 24
VT_Q = {'High': 70, 'Medium': 60, 'Small': 50}            # VideoToolbox quality 1-100
VENDORS = {'0x1002': 'AMD', '0x8086': 'Intel', '0x10de': 'NVIDIA'}

_found, _lock = None, threading.Lock()


def load(settings):
    """Take the advanced settings out of the app's saved settings (unknown values fall back to the defaults)."""
    for k, v in DEFAULTS.items():
        val = settings.get(f'adv_{k}', v)
        if k == 'speed' and val not in SPEEDS or k == 'threads' and val not in THREADS:
            val = v
        CONFIG[k] = val


def saved():
    return {f'adv_{k}': v for k, v in CONFIG.items()}


def _vendor(node):
    try:
        with open(f'/sys/class/drm/{os.path.basename(node)}/device/vendor') as f:
            return VENDORS.get(f.read().strip(), 'GPU')
    except OSError:
        return 'GPU'


def _candidates():
    """(id, label, codec family) of the GPU encoders worth testing on this system."""
    out = []
    if sys.platform == 'darwin':
        out.append(('videotoolbox', 'Apple GPU (VideoToolbox)'))
    elif os.name == 'nt':
        out += [('amf', 'AMD Radeon (AMF)'), ('nvenc', 'NVIDIA (NVENC)'), ('qsv', 'Intel (Quick Sync)')]
    else:
        for node in sorted(glob.glob('/dev/dri/renderD*')):
            out.append((f'vaapi:{node}', f'{_vendor(node)} GPU (VAAPI, {os.path.basename(node)})'))
        out += [('nvenc', 'NVIDIA (NVENC)'), ('qsv', 'Intel (Quick Sync)')]
    return out


def _hw(enc_id):
    """(options before the inputs, filter to append to the video chain) for a GPU encoder."""
    if enc_id.startswith('vaapi:'):
        node = enc_id.split(':', 1)[1]
        return ['-init_hw_device', f'vaapi=gr8:{node}', '-filter_hw_device', 'gr8'], 'format=nv12,hwupload'
    return [], ''


def preset():
    return SPEEDS.get(CONFIG.get('speed'), 'medium')


def _gpu_args(enc_id, codec, quality):
    family = enc_id.split(':')[0]
    q = str(GPU_QP.get(quality, 18))
    nv, amf, qsv = GPU_SPEED.get(preset(), GPU_SPEED['medium'])
    tag = ['-tag:v', 'hvc1'] if codec == 'hevc' else []
    if family == 'vaapi':
        return ['-c:v', f'{codec}_vaapi', '-qp', q] + tag
    if family == 'amf':
        return (['-c:v', f'{codec}_amf', '-quality', amf, '-rc', 'cqp', '-qp_i', q, '-qp_p', q]
                + (['-qp_b', q] if codec == 'h264' else []) + ['-pix_fmt', 'nv12'] + tag)
    if family == 'nvenc':
        return ['-c:v', f'{codec}_nvenc', '-preset', nv, '-rc', 'constqp', '-qp', q, '-pix_fmt', 'yuv420p'] + tag
    if family == 'qsv':
        return ['-c:v', f'{codec}_qsv', '-global_quality', q, '-preset', qsv, '-pix_fmt', 'nv12'] + tag
    if family == 'videotoolbox':
        return ['-c:v', f'{codec}_videotoolbox', '-q:v', str(VT_Q.get(quality, 70)), '-pix_fmt', 'yuv420p'] + tag
    raise ValueError(enc_id)


def _test(enc_id):
    pre, up = _hw(enc_id)
    vf = 'format=yuv420p' + (',' + up if up else '')
    cmd = (['ffmpeg', '-v', 'error', *pre, '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25', '-t', '1',
            '-vf', vf] + _gpu_args(enc_id, 'h264', 'High') + ['-f', 'null', '-'])
    try:
        return _sp.run(cmd, capture_output=True, timeout=30, **_NOWIN).returncode == 0
    except (OSError, _sp.TimeoutExpired):
        return False


def detect(force=False):
    """[(id, label)] of the GPU encoders that really work here (tested once, then remembered)."""
    global _found
    with _lock:
        if _found is None or force:
            _found = [(i, label) for i, label in _candidates() if _test(i)]
        return list(_found)


def gpu():
    """The GPU encoder id to use now, or None for the CPU."""
    want = CONFIG.get('gpu', 'off')
    if want == 'off':
        return None
    ok = [i for i, _ in detect()]
    if want == 'auto':                    # a dedicated card (AMD / NVIDIA) before the processor's own Intel graphics
        dedicated = [i for i in ok if i != 'qsv' and not (i.startswith('vaapi:') and _vendor(i[6:]) == 'Intel')]
        return (dedicated or ok or [None])[0]
    return want if want in ok else (ok[0] if ok else None)


def active():
    """The GPU encoder in use, without running the tests (None while they run or on the CPU): for the UI thread."""
    return gpu() if CONFIG.get('gpu', 'off') != 'off' and _found is not None else None


def threads():
    n = THREADS.get(CONFIG.get('threads'), THREADS[DEFAULTS['threads']])(os.cpu_count() or 4)
    return ['-threads', str(n)] if n else []


def video(codec='h264', quality='High', crf=None):
    """How to encode the video: dict(pre=[options before the inputs], up='filter to append to the video chain'
    (empty on the CPU), args=[encoder options], gpu=label or None). codec: h264 | hevc. crf: CPU CRF override."""
    enc = gpu()
    if enc:
        pre, up = _hw(enc)
        label = dict(detect()).get(enc, enc)
        return {'pre': pre, 'up': up, 'args': _gpu_args(enc, codec, quality), 'gpu': label}
    crf = crf or {'High': '16', 'Medium': '20', 'Small': '24'}.get(quality, '16')
    lib = 'libx265' if codec == 'hevc' else 'libx264'
    return {'pre': [], 'up': '', 'gpu': None,
            'args': ['-c:v', lib, '-crf', str(crf), '-preset', preset(), '-pix_fmt', 'yuv420p'] + threads()
            + (['-tag:v', 'hvc1'] if codec == 'hevc' else [])}


def describe():
    """One line for the conversion settings box. Never runs the GPU tests (it is called on the UI thread)."""
    cpu = f"CPU encoding (x264 {preset()})"
    if CONFIG.get('gpu', 'off') == 'off':
        return cpu
    if _found is None:
        return 'GPU encoding (checking the graphics card…)'
    g = gpu()
    return f'GPU encoding: {dict(_found).get(g, g)}' if g else cpu + ' - no working GPU encoder found'
