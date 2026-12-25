#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work="$PWD/output/mac-build"
mkdir -p "$work/Zookeeper.iconset"
export PYINSTALLER_CONFIG_DIR="$work/cache"
if [[ ! "$work/Zookeeper.icns" -nt assets/logos/doodah-logo.png ]]; then
    for size in 16 32 128 256 512; do
        for scale in 1 2; do
            suffix=""
            if [ "$scale" = 2 ]; then suffix="@2x"; fi
            sips -z "$((size*scale))" "$((size*scale))" assets/logos/doodah-logo.png \
                --out "$work/Zookeeper.iconset/icon_${size}x${size}${suffix}.png" >/dev/null
        done
    done
    iconutil -c icns "$work/Zookeeper.iconset" -o "$work/Zookeeper.icns"
fi
ffmpeg=$(.venv/bin/python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')
# Some Python distributions load a companion trust file beside ssl.py.
trust=$(.venv/bin/python -c 'import ssl,pathlib; print(pathlib.Path(ssl.__file__).with_name("codex-rejected-cas.pem"))')
version=$(.venv/bin/python -c 'from zookeeper import __version__; print(__version__)')
dist="$PWD/output/mac/$version"
extra=(--osx-bundle-identifier tv.doodah.zookeeper)
if [[ -f "$trust" ]]; then
    extra+=(--add-data "$trust:.")
fi
.venv/bin/python -m PyInstaller "${extra[@]}" --noconfirm --windowed --name Zookeeper \
    --icon "$work/Zookeeper.icns" \
    --paths "$PWD" --specpath "$work" --workpath "$work/build" --distpath "$dist" \
    --add-data "$PWD/assets/logos:assets/logos" --add-data "$PWD/LICENSE:." \
    --add-binary "$ffmpeg:imageio_ffmpeg/binaries" \
    --add-data "$PWD/zookeeper/mac/yt-dlp:helpers" --collect-all yt_dlp_ejs \
    --hidden-import imageio_ffmpeg.binaries --collect-submodules yt_dlp --copy-metadata yt-dlp "$PWD/zookeeper/mac/launcher.py"
app="$dist/Zookeeper.app"
plist="$app/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
plutil -replace CFBundleVersion -string "$version" "$plist"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
