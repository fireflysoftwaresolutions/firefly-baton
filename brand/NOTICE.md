# Brand source and license notice

Firefly names, wordmarks, and marks remain protected trademarks. The repository's Apache-2.0 code license grants no
trademark rights.

## Canonical parent mark

The four files under `source/firefly-*.svg` were copied byte for byte from the firefly koinon brand source, and
match the firefly agentic studio copies. That source identifies `fireflyframework/brand-kit` revision
`b64a50e289b853cab54e5d59bc1b092b48c5eec4` and canonical upstream `firefly-oss/brand-kit` revision
`3fc4834068fc531dad6fcff4719af2bb5b6d5c9e`. Parent geometry, spark, chevron and trail are unchanged. The parent
generator is not redistributed here.

## Product identity

The baton mark (a lowercase b whose bowl is a running track and whose ascender is a separate amber baton), the
custom b of the baton wordmark, the lockups, the relay illustration in the banners and the social preview were
created for firefly baton. They are copyright 2026 Firefly Software Foundation and distributed under Apache-2.0,
with trademark rights reserved separately. Keep the parent endorsement and the divider in family lockups.

The wordmark and banner lettering are outlines of Manrope 500 from `@fontsource/manrope` 5.2.8
(`manrope-latin-500-normal.woff`). In the custom b, Manrope's stem stops at the x-height and an amber capsule
replaces the ascender; the other letters are unchanged glyphs.

## Palette and tokens

`tokens.json` derives from the Firefly design system tokens in `fireflysoftwaresolutions/brand-kit` revision
`eb8f3fae894c517c5d39c3d4ffc07547f8e17a1b` (tokens version 1.3.1). Charcoal, paper, amber, ink, muted, gold,
stone, line, graphite, steel, slate and olive are exact values. The dark status inks follow the firefly agentic
studio console; the light status inks and the claim and session state colors are new for baton and checked
against WCAG 2.2 AA (`contrast.json`).

## Fonts

Manrope is copyright 2019 The Manrope Project Authors and distributed under the SIL Open Font License 1.1. Keep
`OFL.txt` with every copy of the font files, including documentation and app distributions. The font
author's copyright and reserved name terms are in that license. `fonts/manrope-latin-wght-normal.woff2` (variable
200 to 800) and `fonts/manrope-latin-500-normal.woff2` were copied from the firefly koinon brand source. Font
embedding transfers no trademark rights to the Firefly marks.

## Icons

`icons/` holds the console icons: Lucide 1.52.0 from `lucide-static` 1.52.0, a pinned build-only dependency of
`brand/tools` (decision D35). Lucide is copyright Lucide Icons and Contributors and distributed under the ISC
license; parts derive from Feather (MIT). Keep `icons/LICENSE` with every copy of the icon files, the sprite, and
any build that inlines them. The build copies each icon's paths unchanged and adds only the shared stroke
attributes and `aria-hidden`.
