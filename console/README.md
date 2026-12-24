# baton console

This folder is the Angular workspace of baton's web interfaces: the console people open in a browser, the live
board that Claude and ChatGPT show inside a chat, and the component library both use. The server serves the built
console on the same address as the API.

## What's inside

| Project | What it is |
| --- | --- |
| `projects/console` | The console: the seven modules of [the console map](../docs/console.md), sign-in, and the device approval page |
| `projects/live-board` | The MCP App board for Claude and ChatGPT, built as one file with its script, styles, and fonts inlined |
| `projects/baton-ui` | The components, styles, design tokens, and API client the two apps share |
| `e2e/` | Playwright flows of the console, against a fixture server or a running baton |

## Build

You need Node.js and npm. Install the locked dependencies once, then build:

```bash
npm ci
npm run build
npm run build:board
```

`npm run build` writes the console to `dist/console/browser`, which the server's `dev` profile serves at `/`; set
`PYFLY_BATON_CONSOLE_DIR` to serve another build. `npm run build:board` writes the live board to
`dist/live-board/mcp-app/index.html`, which `/mcp` serves.

## Work on the console

```bash
npm start
```

The development server listens on `http://127.0.0.1:4280` and sends `/v1` and `/auth` to the baton server at
`http://127.0.0.1:8000`, so sign-in and the API work while the console reloads on every change. Start the server
first, as [Getting started](../docs/getting-started.md) shows.

## Check it

| Command | What it checks |
| --- | --- |
| `npm test` | The unit tests of the component library, the console, and the live board |
| `npm run lint` | The lint rules |
| `npm run test:e2e` | The console's flows in a browser, with Playwright |
| `npm run check:generated` | That the brand tokens and the API client match the brand files and the REST contract |

After a change to the REST contract, `npm run generate:api` writes the API client again; after a change to the
brand, `npm run sync:brand` copies the tokens.

## See also

[Console map](../docs/console.md) · [Console design](../docs/design/console.md) ·
[MCP App design](../docs/design/mcp-app.md) · [Design system](../DESIGN.md)
