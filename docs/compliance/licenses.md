# Licenses of firefly baton's dependencies

firefly baton is licensed under Apache-2.0 ([LICENSE](../../LICENSE)). This page lists the license of every direct
dependency the design names, whether it is compatible with Apache-2.0 for the way baton uses it, and what each
license asks of a distribution (notice files, license texts, source). It also lists the transitive packages whose
license carries a duty.

- **Checked:** 2026-12-21 on `feat/platform-foundation` (commit `550e088`), by the Compliance reviewer (Persephone).
- **Updated:** 2026-12-22, with the release's packaging: `NOTICE` in the wheels and the image, CPython's dbm modules
  removed from the image, the integration zips, the console's packages in the SBOM, and the vendored Public Suffix
  List. 2026-12-24: the clients ship as files of the GitHub release and never on PyPI or another index
  ([ADR 0054](../adr/0054-clients-ship-from-the-github-release-never-an-index.md)).
- **How:** Python licenses read from the installed distributions' metadata (`License-Expression`, `License`, and
  license classifiers) in the workspace environment `uv sync` built from `uv.lock`, and from the uv cache for the
  optional and platform-specific packages; npm licenses from `npm view <package> license` and from the installed
  `brand/tools` packages; Keycloak and PostgreSQL from their upstream projects (container images, no package
  metadata). Not legal advice; open points are in [Questions for counsel](#questions-for-counsel).

## What baton distributes

| Artifact | What it carries | Duty |
| --- | --- | --- |
| Server container image (`deploy/docker/Dockerfile`) | baton's server packages, the whole server `.venv` (pyfly and every Python dependency), the built console (`/app/console`) and MCP App live board (`/app/mcp-app/index.html`), the database migrations (`/app/alembic.ini`, `/app/migrations`), baton's `LICENSE` and `NOTICE` (`/app`), and the Debian-based `python:3.13-slim` base image without CPython's `_dbm` and `_gdbm` modules and without GNU dbm's library (`libgdbm6t64`) | Every license and notice file of what it contains; source for GPL and LGPL packages of the base image when the image is given to others |
| Client wheels and sdists `firefly-baton-*` on the GitHub release, never on PyPI or another index | baton's own code only; the third-party packages they need are downloaded onto the person's computer from PyPI, each by its hash | baton's `LICENSE` and `NOTICE` inside each wheel and sdist (`license-files`; `tools/build_integrations.py` writes the copies from the root files), which the release workflow checks for all four (`tools/check_packaging.py`) |
| The CLI's install scripts and requirements file on the GitHub release (`install.sh`, `install.ps1`, `firefly-baton-cli-requirements.txt`) | baton's own scripts, and the list of every package the CLI installs with its version and hashes; no third-party code | baton's `LICENSE` and `NOTICE` travel in the same release, inside each wheel and sdist |
| Integration zips on the GitHub release (`baton-skill`, `baton-claude-code-plugin`, `baton-codex-plugin`, `baton-chatgpt-app`, `baton-claude-code-cloud`, `baton-codex-cloud`) | baton's skill, plugins, ChatGPT app and cloud setups | baton's `LICENSE` at each archive's top folder, and in both plugins' copy of the skill; `tools/build_integrations.py` writes every copy from the root file |
| Console and MCP App bundles (Angular) | Compiled Angular, RxJS, tslib and baton code; Manrope font files; Lucide icon paths | License notices of bundled code, `OFL.txt` with the fonts, Lucide's `LICENSE` with the icons |
| Compose file and Keycloak realm (`deploy/`) | References to the upstream PostgreSQL and Keycloak images by digest; baton's own configuration | None for the images: the operator pulls them from their publishers |

baton redistributes no third-party Python package to people who install the clients. The install script downloads
them onto the person's computer from PyPI, or from the organization's mirror, each checked by its hash; it downloads
uv 0.13.7 from uv's own GitHub release, and uv downloads the CPython 3.13 it installs with from its publisher. Each
comes from its publisher under its own license.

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
| Mozilla's Public Suffix List | `2026-12-21_22-43-41_UTC` (its `// VERSION:` header) | MPL-2.0 | Vendored in the server package, `packages/server/src/baton_server/identity/adapters/dns/public_suffix_list.dat`, so in the image too | Unmodified, with its header and its license notice; root `NOTICE` names it and its source. Refreshing it replaces the whole file from <https://publicsuffix.org/list/public_suffix_list.dat>; if baton ever edits it, the edited file stays MPL-2.0 and its source is published |
| typing_extensions, greenlet (part), pywin32 (Windows clients) | 4.16.0, 3.5.6, 312 | PSF-2.0 (greenlet: MIT AND PSF-2.0) | Server image, clients | Keep the PSF license notice |
| cryptography, packaging | 51.0.1, 26.4 | Apache-2.0 OR BSD-3-Clause / BSD-2-Clause | Server image | Choose either; keep the text |
| rxjs | 7.x | Apache-2.0 | Console bundle | Keep the license notice in the bundle |
| secretstorage, jeepney (Linux clients), pywin32-ctypes (Windows clients) | 3.5.0, 0.9.0, 0.2.3 | BSD-3-Clause, MIT, BSD-3-Clause (upstream; not measured on macOS) | Installed by users | None for baton, which does not bundle them |

No locked package is under the GPL, LGPL, AGPL, SSPL or a non-commercial license. The supply chain collector found
no known advisory in the 88 locked transitive packages it could check; `pyfly` resolves from git, so PyPI advisory
data does not cover it.

### Added since the first review

| Package | Version | License | Where | Duty |
| --- | --- | --- | --- | --- |
| marked | 18.4.2 | MIT | The console's runtime bundle | Keep the license text (Angular `extractLicenses`) |
| zod | 4.6.7 | MIT | The console's runtime bundle, through a dependency | Same |
| @standard-schema/spec | 1.1.0 | MIT | The console's runtime bundle, through a dependency | Same |
| fastapi, uvicorn, starlette, pyjwt, pyotp, bcrypt, redis, hiredis, opentelemetry packages, python-multipart, tzdata, croniter, mako, truststore, aiosqlite | As locked in `uv.lock` | MIT, BSD, or Apache-2.0 | The server image | Keep the license texts (each `dist-info` in the image) |

Among the server image's packages, only pyfly, prometheus_client, and structlog ship `NOTICE` files, which the image
keeps. The console ships no font files today.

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
| Give recipients a copy of the Apache-2.0 license | Apache-2.0 section 4(a) | Root `LICENSE`; each `firefly-baton-*` wheel and sdist carries it, and the release workflow checks all four (CO-41). The server image carries it at `/app/LICENSE` and in the server distribution's `.dist-info/licenses` (`license-files` in `packages/server/pyproject.toml`), and each of the six integration zips carries it at its top folder (`tools/build_integrations.py` writes the copies; `tools/tests/test_build_integrations.py` opens every zip). |
| Keep the notices of Apache-2.0 dependencies | Apache-2.0 section 4(d) | The root `NOTICE` quotes the `NOTICE` files of prometheus_client and structlog and names pyfly's two notice files; the image ships it as `/app/NOTICE` beside the whole `.venv`, which keeps the originals. `tools/ci_image.py` fails the image when an installed distribution ships a notice file that `NOTICE` does not quote (one in its `.dist-info`) or name (one elsewhere in the distribution). The release SBOM lists every package (CO-42). |
| A baton `NOTICE` file | Optional under Apache-2.0, but it is where baton states its copyright and the brand exclusions | Root `NOTICE`: the product's name and its copyright line (`Copyright 2026 Firefly Software Foundation`); that the Firefly and baton names and marks are not licensed under Apache-2.0 (with `brand/NOTICE.md` for the brand files), Lucide (ISC, the icons derived from Feather under MIT), Manrope (OFL-1.1), and Mozilla's Public Suffix List (MPL-2.0, with its source), then the dependencies' notices. Each `firefly-baton-*` wheel and sdist carries it. The image carries it at `/app/NOTICE`, and `tools/ci_image.py` checks that it is the repository's (CO-43). Q-L1 still asks which legal entity holds the copyright. |
| License notices in the console and MCP App | MIT, ISC, Apache-2.0 notice clauses | Angular `extractLicenses` stays on. The image's `/app/console/3rdpartylicenses.txt` lists the bundled packages and adds Lucide's license (`brand/icons/LICENSE`), whose icon paths the console's scripts hold. The live board is one file, `/app/mcp-app/index.html`, which carries the licenses of its bundled packages, Lucide and Manrope in a `third-party-licenses` block. `tools/ci_image.py` checks both in the built image (CO-44). |
| `OFL.txt` with the fonts, `LICENSE` with the icons | OFL-1.1 condition 2; ISC | The console ships no font files. The live board embeds Manrope and carries `brand/OFL.txt` in its license block; Lucide's `LICENSE` travels in the console's license list and in the board (CO-45). |
| The SBOM lists what the image ships | Supply chain transparency (C-CI-07) | The release's SPDX SBOM is syft's scan of the image plus the console's production npm packages, the 11 entries of `console/package-lock.json` not marked dev (`@angular/common`, `compiler`, `core`, `forms`, `platform-browser` and `router` 22.3.4, rxjs 7.8.2, tslib 2.9.1, marked 18.4.2, zod 4.6.7 and `@standard-schema/spec` 1.1.0), merged by `tools/release_sbom.py`: the image holds them only as built files, so syft alone lists none. The release workflow attests it on the published image with cosign |
| Source for GPL and LGPL packages in the base image | GPL-2.0 section 3, GPL-3.0 section 6, LGPL | Before the image is published outside Firefly: the release links the Debian source packages at the image's exact versions, from the SBOM (CO-46) |
| Never redistribute proprietary components | Anthropic's terms for the bundled Claude Code binary | The image and wheels never install the `claude-agent-sdk` extra; a release check lists the image's packages (CO-47) |

## Brand assets

`brand/NOTICE.md` says the Firefly names and marks remain trademarks and that the Apache-2.0 code license grants no
trademark rights (Apache-2.0 section 6 agrees). Two points need counsel before the repository or an image is
published:

- The parent Firefly marks in `brand/source/firefly-*.svg` come from the Firefly brand kit, whose notice (also
  vendored in pyfly) calls the brand's graphic systems proprietary. Copyright in those files is not excluded from
  the repository's Apache-2.0 grant explicitly. The root `NOTICE` now says that the Firefly and baton names and
  marks are not licensed under Apache-2.0 and points to `brand/NOTICE.md`; counsel confirms whether that covers the
  copyright in those files (Q-L1).
- `brand/NOTICE.md` and the root `NOTICE` name "Firefly Software Foundation" as the copyright holder, while the
  brand kit names "Firefly Software Solutions Inc." The legal entity should be one, and the same everywhere.

## Questions for counsel

| Id | Question |
| --- | --- |
| Q-L1 | Which legal entity holds the copyright in baton and its marks, and should the root `NOTICE` exclude the Firefly parent marks from the Apache-2.0 grant? |
| Q-L2 | If the server image is published outside Firefly, is a link to Debian's source archive at the exact versions enough for the base image's GPL and LGPL packages? The image removes CPython's `_dbm` and `_gdbm` modules (`lib-dynload/_dbm*.so`, `_gdbm*.so`), and with them GNU dbm's library, `libgdbm6t64` (GPL-3.0-or-later), which only `_gdbm` used; `tools/ci_image.py` checks that none of the three is left. The base image's `libdb5.3t64` (Sleepycat) stays, used only by Debian's `libpam-modules`; baton never imports `dbm`. Is Debian's source link enough for it too? |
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
Apache-2.0, PSF-2.0, PostgreSQL, MPL-2.0 unmodified, OFL-1.1 for fonts, BlueOak-1.0.0 for development packages,
CC-BY-4.0 for build data such as `caniuse-lite`) needs the Compliance reviewer before it
lands (CO-48).
