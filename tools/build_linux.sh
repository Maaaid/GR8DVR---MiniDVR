#!/usr/bin/env bash
# Build the GR8DVR Linux executable: dist/GR8DVR-Linux-x86_64.AppImage (one file, ffmpeg/ffprobe/ffplay included).
#   tools/build_linux.sh            build it
#   tools/build_linux.sh --install  build it, then add it to the app menu (~/.local/bin/gr8dvr + a .desktop entry)
# Needs: python3 with tkinter and venv (Arch: tk · Debian/Ubuntu: python3-tk python3-venv), curl, tar with xz.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PYTHON:-python3}
VENV=build/linux-venv
FF=build/ffbin                    # bin/ffmpeg, bin/ffprobe, bin/ffplay + lib/ (they find it through $ORIGIN/../lib)
APPDIR=build/GR8DVR.AppDir
OUT=dist/GR8DVR-Linux-x86_64.AppImage

[ "$(uname -m)" = x86_64 ] || { echo "Only x86_64 is supported (the bundled ffmpeg is x86_64)."; exit 1; }
"$PY" -c 'import tkinter' 2>/dev/null || { echo "$PY has no tkinter: install tk (Arch) or python3-tk (Debian/Ubuntu)."; exit 1; }

[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q 'pyinstaller==6.*' numpy tkinterdnd2

# ffmpeg: BtbN GPL build (libx264/libx265), shared libraries so the three tools share one copy of them
if [ ! -x "$FF/bin/ffmpeg" ]; then
    rm -rf build/ff "$FF" && mkdir -p build/ff "$FF"
    curl -fL --retry 3 -o build/ff/ff.tar.xz \
        https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl-shared.tar.xz
    tar -xJf build/ff/ff.tar.xz -C build/ff
    src=$(dirname "$(find build/ff -type f -path '*/bin/ffmpeg' | head -1)")/..
    mkdir -p "$FF/bin" "$FF/lib"
    cp "$src"/bin/ff* "$FF/bin/"
    cp -P "$src"/lib/*.so* "$FF/lib/"
    cp "$src/LICENSE.txt" "$FF/FFMPEG-LICENSE.txt"
    rm -rf build/ff
fi
encoders=$("$FF/bin/ffmpeg" -hide_banner -encoders)
grep -q libx264 <<<"$encoders" || { echo "The downloaded ffmpeg has no libx264."; exit 1; }

"$VENV/bin/python" tests/test_static.py
"$VENV/bin/python" tests/test_library.py

# the app as a folder (no unpacking at each start), then the ffmpeg tools beside it.
# LD_LIBRARY_PATH: lets PyInstaller find a Tcl/Tk that lives in the Python's own lib folder (mise, pyenv, uv Pythons)
PYLIB=$("$VENV/bin/python" -c 'import sys; print(sys.base_prefix + "/lib")')
LD_LIBRARY_PATH="$PYLIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "$VENV/bin/pyinstaller" --noconfirm --clean --onedir --windowed --name GR8DVR --paths app --collect-all tkinterdnd2 \
    --distpath build/pyi-dist --workpath build/pyi-linux --specpath build \
    --add-data "$PWD/app/gr8core/data:gr8core/data" \
    --add-data "$PWD/app/gr8core/LICENSE-open-minidvr-50i.txt:." \
    --add-data "$PWD/$FF/FFMPEG-LICENSE.txt:." --add-data "$PWD/NOTICES.txt:." \
    app/gr8dvr.py
cp -a "$FF" build/pyi-dist/GR8DVR/_internal/ffbin

# AppImage
rm -rf "$APPDIR" && mkdir -p "$APPDIR/usr"
cp -a build/pyi-dist/GR8DVR "$APPDIR/usr/gr8dvr"
cp app/gr8core/data/icon_256.png "$APPDIR/gr8dvr.png"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
exec "$(dirname "$(readlink -f "$0")")/usr/gr8dvr/GR8DVR" "$@"
EOF
chmod +x "$APPDIR/AppRun"
cat > "$APPDIR/gr8dvr.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=GR8DVR
Comment=MiniDV / Mini DVR import, conversion and firmware builder
Exec=GR8DVR
Icon=gr8dvr
Terminal=false
Categories=AudioVideo;Video;
EOF
TOOL=build/appimagetool-x86_64.AppImage
if [ ! -x "$TOOL" ]; then
    curl -fL --retry 3 -o "$TOOL" \
        https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
    chmod +x "$TOOL"
fi
mkdir -p dist
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT"
echo "Built: $PWD/$OUT ($(du -h "$OUT" | cut -f1))"

if [ "${1:-}" = --install ]; then
    mkdir -p ~/.local/bin ~/.local/share/applications ~/.local/share/icons/hicolor/256x256/apps
    install -m 755 "$OUT" ~/.local/bin/gr8dvr
    install -m 644 app/gr8core/data/icon_256.png ~/.local/share/icons/hicolor/256x256/apps/gr8dvr.png
    sed "s|^Exec=.*|Exec=$HOME/.local/bin/gr8dvr|" "$APPDIR/gr8dvr.desktop" > ~/.local/share/applications/gr8dvr.desktop
    if command -v update-desktop-database >/dev/null; then update-desktop-database ~/.local/share/applications; fi
    echo "Installed: ~/.local/bin/gr8dvr and the GR8DVR entry in the app menu."
fi
