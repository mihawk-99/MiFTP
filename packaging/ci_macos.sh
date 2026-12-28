#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# One Apple silicon runner can test both targets, including Intel via Rosetta.
# Use distinct library, output and signing directories for each architecture.
set -euo pipefail
/usr/bin/arch -x86_64 /usr/bin/true
work=$(mktemp -d "$RUNNER_TEMP/miftp-deps.XXXXXXXX")
export MAMBA_ROOT_PREFIX="$work/packages"
curl -fsSL --retry 4 \
  https://conda.anaconda.org/conda-forge/osx-arm64/micromamba-2.10.0-1.tar.bz2 \
  -o "$work/tool.tar.bz2"
echo "9288bb5412a65b1f71ee0651292750fe53c91bd49561707a5d4d164d6afdeb6f  $work/tool.tar.bz2" | shasum -a 256 -c -
tar -xjf "$work/tool.tar.bz2" -C "$work" bin/micromamba
export MACOSX_DEPLOYMENT_TARGET=15.0
for arch in arm64 x86_64; do
    platform=osx-arm64
    if [[ "$arch" == x86_64 ]]; then platform=osx-64; fi
    target="macos-$arch"
    prefix="$work/$arch"
    "$work/bin/micromamba" create --no-rc -y --platform "$platform" --prefix "$prefix" \
        --file "packaging/$target.lock"
    python packaging/build_macos.py "objects/$target.o" "out/MiFTP-$target" --arch "$arch" \
        --signing-stage "staging/$target" --library-prefix "$prefix"
    python -u packaging/portable_test.py --native --secure "out/MiFTP-$target"
    python packaging/sign_macos.py "staging/$target" --arch "$arch" --rehearse
done
