# Licenses of firefly baton's dependencies

firefly baton is licensed under Apache-2.0 ([LICENSE](../../LICENSE)). This page lists the license of every direct
dependency the design names, whether it is compatible with Apache-2.0 for the way baton uses it, and what each
license asks of a distribution (notice files, license texts, source). It also lists the transitive packages whose
license carries a duty.

- **Checked:** 2026-12-21 on `feat/platform-foundation` (commit `550e088`), by the Compliance reviewer (Persephone).
- **How:** Python licenses read from the installed distributions' metadata (`License-Expression`, `License`, and
  license classifiers) in the workspace environment `uv sync` built from `uv.lock`, and from the uv cache for the
  optional and platform-specific packages; npm licenses from `npm view <package> license` and from the installed
  `brand/tools` packages; Keycloak and PostgreSQL from their upstream projects (container images, no package
  metadata). Not legal advice; open points are in [Questions for counsel](#questions-for-counsel).

## What baton distributes

| Artifact | What it carries | Duty |
| --- | --- | --- |
| Server container image (`deploy/docker/Dockerfile`) | baton's server packages, the whole server `.venv` (pyfly and every Python dependency), the Debian-based `python:3.13-slim` base image | Every license and notice file of what it contains; source for GPL and LGPL packages of the base image when the image is given to others |
| PyPI wheels `firefly-baton-*` | baton's own code only; dependencies are installed by the user from PyPI | baton's LICENSE (and NOTICE, once there is one) inside each wheel |
| Console and MCP App bundles (Angular) | Compiled Angular, RxJS, tslib and baton code; Manrope font files; Lucide icon paths | License notices of bundled code, `OFL.txt` with the fonts, Lucide's `LICENSE` with the icons |
| Compose file and Keycloak realm (`deploy/`) | References to the upstream PostgreSQL and Keycloak images by digest; baton's own configuration | None for the images: the operator pulls them from their publishers |

## Direct dependencies named in the design

| Component | Version | License (SPDX) | Source of the datum | How baton uses it | Compatible with Apache-2.0 | Notice duty |
| --- | --- | --- | --- | --- | --- | --- |
| pyfly | 26.11.8 (git tag `v26.11.08`) | Apache-2.0 | package metadata | Server framework, in the server image | Yes | Keep its license and its two notice files (`pyfly/admin/static/assets/brand-NOTICE.md`, `vendor/firefly/NOTICE.md`); they reserve the Firefly marks |
| SQLAlchemy | 2.1.10 | MIT | package metadata | Server persistence | Yes | Keep the license text (in the image's dist-info) |
| Alembic | 1.20.1 | MIT | package metadata | Migrations | Yes | Same |
| asyncpg | 0.32.0 | Apache-2.0 | package metadata | PostgreSQL driver | Yes | Keep the license; it ships no NOTICE |
| httpx | 0.29.0 | BSD-3-Clause | package metadata | SDK HTTP client | Yes | Keep the license; do not use the authors' names to endorse baton |
| keyring | 25.7.0 | MIT | package metadata | CLI credential store | Yes | Keep the license |
| platformdirs | 4.16.0 | MIT | package metadata | CLI data folders | Yes | Keep the license |
| MCP Python SDK (`mcp`, `mcp-types`) | 2.3.0 | MIT | package metadata | MCP server, through pyfly's `mcp` extra | Yes | Keep the license |
| Angular (`@angular/core`, `@angular/cdk`, `@angular/cli`) | 22 (22.3.4 latest on npm) | MIT | `npm view` | Console and MCP App | Yes | Keep license notices in the bundle (`3rdpartylicenses.txt`) |
| lucide-static | 1.52.0 | ISC (parts from Feather, MIT) | installed package, `npm view` | Console icons, copied into `brand/icons/` at build time | Yes | Keep `brand/icons/LICENSE` with the icons, the sprite and any build that inlines them |
| Manrope (`@fontsource/manrope`) | 5.2.8 | OFL-1.1 | installed package, `npm view` | Console font files; outlined glyphs in the wordmark | Yes, as a separate work: the fonts stay under OFL-1.1, never relicensed under Apache-2.0 | Ship `OFL.txt` with every copy of the font files; never sell the fonts on their own. The OFL text in `brand/OFL.txt` declares no reserved font name |
| Keycloak | 26.8.4 image (26.8.2 or later) | Apache-2.0 | upstream project | Separate service the operator runs | Yes; not combined with baton | None while baton only references the upstream image; Apache-2.0 duties apply to a derived image or theme baton publishes |
| PostgreSQL | 17.12 image | PostgreSQL License | upstream project | Separate service the operator runs | Yes; not combined with baton | None while baton only references the upstream image |

Also used by the SDK helpers, as optional extras the user installs:

| Component | Version | License | Note |
| --- | --- | --- | --- |
| claude-agent-sdk | 0.2.200 locked (license read from 0.2.194 in the cache) | MIT | The wheel bundles the Claude Code command-line binary (`claude_agent_sdk/_bundled/claude`), which is Anthropic's proprietary software under Anthropic's own terms, not MIT. baton never copies it into a baton wheel or image; the user who installs the extra accepts Anthropic's terms |
| openai-agents | 0.28.0 | MIT (upstream; not measured) | Pulls `griffelib` (not measured) and `openai` (Apache-2.0, read from 3.69.1 in the cache) |
| @modelcontextprotocol/ext-apps | 2.2.0 latest | MIT | Only if the MCP App build uses it |

## Transitive packages with a duty

All other locked Python packages are under MIT, MIT-0, BSD-2-Clause, BSD-3-Clause, ISC, 0BSD or Apache-2.0, which
ask only that the license text and copyright notice travel with the copy. The server image keeps every
distribution's `dist-info` folder, which carries those texts.

| Package | Version | License | Where | Duty |
| --- | --- | --- | --- | --- |
| prometheus_client | 0.27.0 | Apache-2.0 AND BSD-2-Clause | Server image | Ships a `NOTICE` file: keep it (Apache-2.0 section 4(d)) |
| structlog | 26.1.0 | MIT OR Apache-2.0 | Server image | Ships a `NOTICE` file: keep it |
| certifi | 2026.11.20 | MPL-2.0 | Server image, clients | File-level copyleft: unmodified use is fine; if baton ever changes its files, those files stay MPL-2.0 and their source is published |
| typing_extensions, greenlet (part), pywin32 (Windows clients) | 4.16.0, 3.5.6, 312 | PSF-2.0 (greenlet: MIT AND PSF-2.0) | Server image, clients | Keep the PSF license notice |
| cryptography, packaging | 51.0.1, 26.4 | Apache-2.0 OR BSD-3-Clause / BSD-2-Clause | Server image | Choose either; keep the text |
| rxjs | 7.x | Apache-2.0 | Console bundle | Keep the license notice in the bundle |
| secretstorage, jeepney (Linux clients), pywin32-ctypes (Windows clients) | 3.5.0, 0.9.0, 0.2.3 | BSD-3-Clause, MIT, BSD-3-Clause (upstream; not measured on macOS) | Installed by users | None for baton, which does not bundle them |

No locked package is under the GPL, LGPL, AGPL, SSPL or a non-commercial license. The supply chain collector found
no known advisory in the 88 locked transitive packages it could check; `pyfly` resolves from git, so PyPI advisory
data does not cover it.

## Development and test tools

These come from the `test`, `dev` and `contracts` dependency groups of the root `pyproject.toml` and from
`brand/tools`. The server image installs none of them (`uv sync --locked --no-dev --package firefly-baton-server`
in `deploy/docker/Dockerfile`), and the `firefly-baton-*` wheels do not depend on them.

| Package | Version | License | Group |
| --- | --- | --- | --- |
| pytest, iniconfig, pluggy | 9.2.0, 2.3.1, 1.7.0 | MIT | test |
| pytest-asyncio | 1.5.0 | Apache-2.0 | test |
| hypothesis | 6.177.1 | MPL-2.0 | test |
| sortedcontainers (through hypothesis) | 2.4.0 | Apache-2.0 | test |
| ruff | 0.17.8 | MIT | dev |
| pyright, nodeenv, nodejs-wheel-binaries (Node.js runtime for pyright) | 1.1.414, 1.12.0, 24.19.0 | MIT, BSD, MIT | dev |
| import-linter, grimp | 2.18, 3.21 | BSD-2-Clause | dev |
| jsonschema, jsonschema-specifications, referencing, rpds-py, attrs | 4.26.0, 2025.9.1, 0.37.0, 2026.9.1, 26.1.0 | MIT | contracts |
| @resvg/resvg-js | 2.6.2 | MPL-2.0 | brand build |
| fontkit, @swc/helpers and the other `brand/tools` packages | pinned in its lockfile | MIT, Apache-2.0 | brand build |

**MPL-2.0 tools used only in development create no obligation for baton.** MPL-2.0's conditions (section 3) apply
when someone distributes the covered software itself, in source or executable form. Running Hypothesis in the test
suite, or `@resvg/resvg-js` to render the brand images, distributes neither. Test files that `import hypothesis`
do not become MPL-2.0 either: the license is file-level, covers only Hypothesis's own files, and lets them be part
of a larger work under any license (sections 1.7 and 3.3). The rendered PNG and SVG files are output, not covered
software. Two cases would change this, and the license check catches both: putting Hypothesis or resvg into a
shipped artifact (then keep its license text and say where its source is), or copying and editing one of their
files into baton (that file stays MPL-2.0 and its source must be published).

## baton's own duties

| Duty | Where it comes from | Control |
| --- | --- | --- |
| Give recipients a copy of the Apache-2.0 license | Apache-2.0 section 4(a) | Root `LICENSE`; each `firefly-baton-*` wheel must contain it (today no package folder has a LICENSE file: CO-41) |
| Keep the notices of Apache-2.0 dependencies | Apache-2.0 section 4(d) | The image copies the whole `.venv`, which keeps pyfly's, prometheus_client's and structlog's notices; a generated `THIRD-PARTY-NOTICES` and the SBOM (C-CI-07) make them findable (CO-42) |
| A baton `NOTICE` file | Optional under Apache-2.0, but it is where baton states its copyright and the brand exclusions | Add a root `NOTICE` naming the copyright holder, Manrope (OFL-1.1), Lucide (ISC), and that the Firefly marks are not licensed under Apache-2.0 (CO-43, Q-L1) |
| License notices in the console and MCP App | MIT, ISC, Apache-2.0 notice clauses | Angular `extractLicenses` stays on; the self-contained MCP App HTML carries the notices or links to them, since inlining strips license comments (CO-44) |
| `OFL.txt` with the fonts, `LICENSE` with the icons | OFL-1.1 condition 2; ISC | The console build copies both next to the files it serves (CO-45) |
| Source for GPL and LGPL packages in the base image | GPL-2.0 section 3, GPL-3.0 section 6, LGPL | Before the image is published outside Firefly: the release links the Debian source packages at the image's exact versions, from the SBOM (CO-46) |
| Never redistribute proprietary components | Anthropic's terms for the bundled Claude Code binary | The image and wheels never install the `claude-agent-sdk` extra; a release check lists the image's packages (CO-47) |

## Brand assets

`brand/NOTICE.md` says the Firefly names and marks remain trademarks and that the Apache-2.0 code license grants no
trademark rights (Apache-2.0 section 6 agrees). Two points need counsel before the repository or an image is
published:

- The parent Firefly marks in `brand/source/firefly-*.svg` come from the Firefly brand kit, whose notice (also
  vendored in pyfly) calls the brand's graphic systems proprietary. Copyright in those files is not excluded from
  the repository's Apache-2.0 grant anywhere. A root `NOTICE` that excludes them would close it.
- `brand/NOTICE.md` names "Firefly Software Foundation" as the copyright holder of the baton marks, while the brand
  kit names "Firefly Software Solutions Inc." The legal entity should be one, and the same in `NOTICE`.

## Questions for counsel

| Id | Question |
| --- | --- |
| Q-L1 | Which legal entity holds the copyright in baton and its marks, and should the root `NOTICE` exclude the Firefly parent marks from the Apache-2.0 grant? |
| Q-L2 | If the server image is published outside Firefly, is a link to Debian's source archive at the exact versions enough for the base image's GPL and LGPL packages? |
| Q-L3 | Is outlining Manrope glyphs into the baton wordmark, then licensing the wordmark under Apache-2.0 with reserved trademark rights, consistent with OFL-1.1? (OFL-1.1 lets documents and artwork made with the font carry any license; this confirms the reading.) |

## How to check again

Before each release, and after any dependency change:

```bash
uv sync --locked
.venv/bin/python -I -c "import importlib.metadata as m; [print(d.metadata['Name'], d.version, d.metadata.get('License-Expression') or d.metadata.get('License')) for d in m.distributions()]"
(cd console && npm ci --ignore-scripts && npm query '*' | python3 -I -c "import json,sys; [print(p.get('name'), p.get('version'), p.get('license')) for p in json.load(sys.stdin)]")
dev sec scan
```

A new dependency whose license is not on the allowed list (MIT, MIT-0, BSD-2-Clause, BSD-3-Clause, ISC, 0BSD,
Apache-2.0, PSF-2.0, PostgreSQL, MPL-2.0 unmodified, OFL-1.1 for fonts) needs the Compliance reviewer before it
lands (CO-48).
