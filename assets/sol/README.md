<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Sol artwork and fonts

- `butterfly.svg` adapts Mihawk's butterfly from `PS5_SMART/ps5/assets/sol/overlay.svg` to a blue and cyan palette. The app uses `butterfly.png` for the window icon and the blue butterflies in the message log. The motion follows `PS5_SMART/examples/ps5smart/kit/sol.hpp` by Mihawk. The butterfly artwork is licensed under GPL-3.0-only.
- `miftp.svg` adds custom white diagonal FTP lettering to the butterfly. Its 256-pixel PNG export is the application and taskbar icon.
- `tide.png` is an original underwater background generated for MiFTP with OpenAI image generation.
- Pango uses the system’s Fira Sans and Fira Sans Condensed fonts when available. Install `ttf-fira-sans` on CachyOS to match the previews.

Regenerate both icon textures from the project root with librsvg. Preserve the SPDX metadata on the exported PNGs.

```sh
rsvg-convert -z 2 assets/sol/butterfly.svg -o assets/sol/butterfly.png
rsvg-convert -w 256 -h 256 assets/sol/miftp.svg -o assets/sol/miftp.png
```

## README artwork

The [MiFTP banner](../../docs/artwork/miftp.webp) is an original moonlit illustration made with OpenAI image generation. The [badges](../../docs/artwork/badges) adapt the badge design and license emblem from Mihawk’s PS5_Mariachii. The [blue butterfly divider](../../docs/artwork/butterfly-line.svg) echoes the two transfer arrows in the banner.

The screenshots in the [desktop guide](../../docs/desktop.md) use sample data. To update them, follow the [preview instructions](../../docs/linux.md#test).
