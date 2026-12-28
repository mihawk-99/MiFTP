#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# The runner has the Apple SDK and Rosetta. Keep the pinned Intel
# libraries in a separate prefix so no host libraries leak into the app.
set -euo pipefail
work=$(mktemp -d "$RUNNER_TEMP/miftp-deps.XXXXXXXX")
export MAMBA_ROOT_PREFIX="$work/packages"
curl -fsSL --retry 4 \
  https://conda.anaconda.org/conda-forge/osx-arm64/micromamba-2.10.0-1.tar.bz2 \
  -o "$work/tool.tar.bz2"
echo "9288bb5412a65b1f71ee0651292750fe53c91bd49561707a5d4d164d6afdeb6f  $work/tool.tar.bz2" | shasum -a 256 -c -
tar -xjf "$work/tool.tar.bz2" -C "$work" bin/micromamba
"$work/bin/micromamba" create --no-rc -y --platform osx-64 --prefix "$1" --file packaging/macos-x86_64.lock
