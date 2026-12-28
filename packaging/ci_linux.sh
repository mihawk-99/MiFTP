#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# Run in a clean Debian 13 job, after installing build prerequisites.
set -euo pipefail

arch=$(uname -m)
case "$arch" in
    x86_64)
        suffix=x86_64
        digest=22bc7b4896607dfc0d69dab91db54416b94367b81646e77d12054f682866ec9a ;;
    aarch64)
        suffix=arm64
        digest=d91624e00ac7560d213b17b6e0e44bd147710971a15a4fbd6985bf6efb506d7e ;;
    *) echo "Unsupported architecture $arch" >&2; exit 1 ;;
esac
work=$(mktemp -d "$RUNNER_TEMP/miftp.XXXXXXXX")
export BLOOD_CPU=generic BLOOD_NO_VERDICT_CACHE=1 XDG_CACHE_HOME="$work/cache"
SOURCE_DATE_EPOCH=$(git -c safe.directory="$PWD" log -1 --format=%ct "$MIFTP_REVISION")
export SOURCE_DATE_EPOCH
mkdir "$work/compiler" out
curl -fsSL --retry 4 "https://github.com/anomalyco/blood/releases/download/v0.0.23/blood-0.0.23-linux-$suffix.tar.gz" -o "$work/blood.tar.gz"
echo "$digest  $work/blood.tar.gz" | sha256sum -c -
tar -xzf "$work/blood.tar.gz" -C "$work/compiler"
export PATH="$work/compiler:$PATH"
cp package.lock "$work/lock"
blood pkg fetch
cmp "$work/lock" package.lock
export BLOOD_OFFLINE=1
# First check creates Blood's per-checkout workspace store. Fetching the
# lockfile dependencies alone does not initialize it on a fresh runner.
blood check
cmp "$work/lock" package.lock
blood --frozen check

if [[ "$1" == cross ]]; then
    python3 packaging/cross_object.py "$2" "out/$2.o"
    exit
fi

blood --frozen build --opt 3 -o miftp
python3 tests/cli_test.py
if [[ -f tests/transfer_type_test.py ]]; then
    python3 tests/transfer_type_test.py
fi
python3 packaging/release_test.py
python3 packaging/prerelease_test.py
runtime="$work/runtime-$arch"
curl -fsSL --retry 4 "https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-$arch" -o "$runtime"
wayland=736d12ac67c20c60dc406dc49bb06be878501f86
repo="$work/wayland.git"
git init --bare "$repo"
git -c safe.directory="$repo" -C "$repo" fetch --depth=1 https://gitlab.freedesktop.org/wayland/wayland.git "$wayland" ||
    git -c safe.directory="$repo" -C "$repo" fetch --depth=1 https://github.com/wayland-mirror/wayland.git "$wayland"
git -c safe.directory="$repo" -C "$repo" -c tar.umask=0002 archive --format=tar --prefix=wayland-1.24.0/ "$wayland" > "$work/wayland.tar"
curl -fsSL --retry 4 https://gitlab.freedesktop.org/api/v4/projects/890/packages/generic/fontconfig/2.18.4/fontconfig-2.18.4.tar.xz -o "$work/fontconfig.tar.xz"
python3 packaging/build.py appimage --standalone --runtime "$runtime" --wayland-source "$work/wayland.tar" \
    --fontconfig-source "$work/fontconfig.tar.xz"
exe="out/MiFTP-linux-$suffix"
mv build/packaging/MiFTP-*-"$arch" "$exe"
mv build/packaging/MiFTP-*-"$arch".AppImage "$exe.AppImage"
python3 packaging/verify.py --glibc --desktop "$exe.AppImage"
xvfb-run -a -s "-screen 0 1280x960x24 -nolisten tcp" \
    python3 packaging/portable_test.py --native --secure "$exe" "$exe.AppImage"
desktop_tests=(FirstLaunchTest.test_menus)
if grep -q 'def test_transfer_type(' tests/first_launch_test.py; then
    desktop_tests+=(FirstLaunchTest.test_transfer_type)
fi
MIFTP_BIN="$PWD/$exe" python3 tests/first_launch_test.py "${desktop_tests[@]}"
if [[ -f tests/browsing_test.py ]] && grep -q 'def test_live_directory_' tests/browsing_test.py; then
    MIFTP_BIN="$PWD/$exe" python3 tests/browsing_test.py -k live_directory
fi
