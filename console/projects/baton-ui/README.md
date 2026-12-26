# baton-ui

baton-ui is the component library the console and the live board share: the components, the styles and design
tokens, the brand icons, and the API client generated from baton's contract. It is not published; both apps import
it from this workspace through the path mappings in `console/tsconfig.json`.

## What's inside

| Path | What it holds |
| --- | --- |
| `src/core.ts` (`baton-ui/core`) | What the shell needs at start: the API client, the page header, the sidebar, identity marks, the banner, tooltips and the icon. Keep it small, since the console loads it before any page |
| `src/public-api.ts` (`baton-ui`) | Every component, from the board and the inbox item to the session picker and the trace outline |
| `src/lib/api/` | The API types and operations, generated from `contracts/openapi.yaml`; never edit them by hand |
| `src/lib/icon/` | `bt-icon` and its registry; the console loads the icon table with its pages, and the live board registers it at start |
| `src/styles/` | The design system: tokens, the system stylesheet, and one stylesheet per screen family |
| `src/brand/` | The brand assets copied from `brand/` by `npm run sync:brand` |
| `testing/` | The shared test setup the three projects use |

The design rules live in [DESIGN.md](../../../DESIGN.md), and the console's design in
[docs/design/console.md](../../../docs/design/console.md).

## Work on it

Run these from `console/`:

```bash
npx ng test baton-ui --watch=false   # the library's unit tests
npx ng lint baton-ui
npm run generate:api                 # after a change to contracts/openapi.yaml
npm run check:generated              # what CI runs: generated files match the contract and the brand
```

A change here reaches both apps, so run their tests too (`npm test` runs all three projects).

## See also

[The console workspace](../../README.md) · [Contracts](../../../contracts/README.md)
