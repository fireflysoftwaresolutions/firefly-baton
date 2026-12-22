# Getting started

In this tutorial, you run baton on your own machine, fill it with a demo team, sign in as a team lead, and see who
works on which part of the EU fee report. It takes about 25 minutes.

The demo organization is Acme. Its first project, **EU fee launch**, is research, writing, and data analysis. Ana
Ruiz researches EU card fees, Ben Okafor analyzes the `sales.orders` dataset, and Lea Park, the team lead, writes
the EU fee report with Claude Cowork. A second project, **Payments**, is code.

## Before you begin

You need:

- A macOS or Linux shell. The commands below are for one.
- [git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/), `openssl`, and Docker with Compose. On macOS,
  `colima start` or Docker Desktop provides Docker.
- [Node.js](https://nodejs.org/) 26 with npm, to build the console.
- The ports 5432 (PostgreSQL), 8080 (Keycloak), 8000 (baton), and 9090 (baton's health port) free on `127.0.0.1`.

Everything stays on your machine. PostgreSQL and Keycloak listen on `127.0.0.1` only, and the secrets go to
`deploy/compose/.runtime/`, which git ignores.

## 1. Get the code

```bash
git clone https://github.com/fireflysoftwaresolutions/firefly-baton.git
cd firefly-baton
uv sync
```

`uv sync` installs Python 3.13 if you lack it, the server, the `baton` command, and the demo seed's tools.

## 2. Start PostgreSQL and Keycloak

```bash
uv run python tools/compose_secrets.py
docker compose -f deploy/compose/compose.yaml up --detach --wait
```

The first command writes random passwords and client secrets to `deploy/compose/.runtime/`. The second starts
PostgreSQL 17 and Keycloak, which imports the `baton` realm, and returns when both are healthy.

## 3. Prepare the database

baton's database needs its roles, schemas, and extensions, then its migrations. Run the installation as the
database's superuser:

```bash
docker compose -f deploy/compose/compose.yaml exec -T postgres \
  psql --username=baton --dbname=baton -v ON_ERROR_STOP=1 --quiet < deploy/postgres/install.sql
```

Give the two login roles their own passwords, and keep the two connection URLs in `deploy/compose/.runtime/database.env`:
`baton_owner` runs the migrations, and `baton_app` is what the server connects as.

```bash
owner=$(openssl rand -hex 24) app=$(openssl rand -hex 24)
printf "ALTER ROLE baton_owner PASSWORD '%s';\nALTER ROLE baton_app PASSWORD '%s';\n" "$owner" "$app" \
  | docker compose -f deploy/compose/compose.yaml exec -T postgres psql --username=baton --dbname=baton --quiet
(umask 077; printf 'BATON_OWNER_URL=postgresql+asyncpg://baton_owner:%s@127.0.0.1:5432/baton\nPYFLY_DATA_RELATIONAL_URL=postgresql+asyncpg://baton_app:%s@127.0.0.1:5432/baton\n' \
  "$owner" "$app" > deploy/compose/.runtime/database.env)
```

Run the migrations as `baton_owner`:

```bash
set -a; . deploy/compose/.runtime/database.env; set +a
(cd packages/server && PYFLY_DATA_RELATIONAL_URL="$BATON_OWNER_URL" uv run alembic upgrade head)
```

The last line of the output names the newest migration, such as `Running upgrade 0043 -> 0044`.

## 4. Build the console

The server serves the console from its build in `console/dist/`:

```bash
(cd console && npm ci && npm run build)
```

## 5. Start the server

Open a second terminal in the `firefly-baton` folder, and start the server with the settings of the stack:

```bash
set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a
PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server
```

Leave it running. Back in the first terminal, check that it answers:

```bash
curl -s http://127.0.0.1:8000/v1/meta
```

The answer starts with `{"service":"firefly-baton"` and says `"organization":null`: the deployment has no
organization yet.

## 6. Seed the demo world

The seed creates the demo people's accounts in Keycloak, creates the organization Acme with
`baton-server bootstrap` and Omar Haddad as its first admin, invites everyone else, and then builds the work
through baton's API as each person: teams, projects and their sources, a plan, a board, claims on two sections of
the report, a handoff, and requests in Lea's inbox.

```bash
set -a; . deploy/compose/.runtime/keycloak.env; . deploy/compose/.runtime/database.env; set +a
uv run python -m e2e.harness.seed --server-url=http://127.0.0.1:8000 \
  --database-url="$PYFLY_DATA_RELATIONAL_URL" --keycloak-url=http://localhost:8080 \
  --keycloak-admin-password="$KC_BOOTSTRAP_ADMIN_PASSWORD" --realm=baton --allow-deployment-realm --quiet
```

It ends with a count such as `created 117, already there 16, refused 0`. The seed is idempotent: a second run changes nothing and
says so. Write each option with `=`, as in the command: a generated password can start with `-`.

The demo people sign in with their first name in lowercase (`lea`, `ana`, `ben`, `omar`) and a random password the
seed keeps in `~/.local/state/baton-demo/passwords.json`, readable by you only. Print Lea's:

```bash
uv run python -c 'import json, os; print(json.load(open(os.path.expanduser("~/.local/state/baton-demo/passwords.json")))["baton"]["lea"])'
```

## 7. Sign in as Lea

1. Open `http://127.0.0.1:8000` in your browser.
2. Select **Sign in**, then sign in to Keycloak as `lea` with the password from the last step.
3. The console opens on the **Board**: the people of EU fee launch, their agents and sessions, and the claims they
   hold. Lea's Claude Cowork holds the sections **2 Market size** and **3 Fees by country** of EU fee report.docx.

Look around:

- **Work** shows the EU fee launch work board, where **In progress** holds 4 cards, over its limit of 3.
- **Inbox** holds a handoff from Ana: her Claude Code passes the `drafts/` folder of Pricing share to Lea.
- **Plans**, then **EU fee launch plan**, shows who does what: the responsible and the accountable person of each
  item, and Ana's request to take **Source review for FR fees**.

## 8. Sign in from the terminal

The `baton` command signs a device in with a code that you approve in the console:

```bash
uv run baton login --url http://127.0.0.1:8000
```

It prints the page `http://127.0.0.1:8000/device` and a code such as `DZWC-MQBT`, then waits. Open the page, enter
the code, select **Continue**, check that the page shows this device's request, and select **Approve the device**.
The command ends with `Signed in to Acme at http://127.0.0.1:8000 (device …)`.

Then read the board by person:

```bash
uv run baton board --project acme/eu-fee-launch --by person
```

The first line counts the cards per column, `EU fee launch: Backlog 1 · Ready 4 · In progress 4 of 3 (over its
limit) …`, and each following line is one card with its responsible person.

You now have a running baton with a mixed team. [Connect Claude](connect-claude.md) to work in it from a chat or
from Claude Code.

## Stop and clean up

Stop the server with Ctrl+C in its terminal. Then stop the stack:

```bash
docker compose -f deploy/compose/compose.yaml down
```

The data stays in Docker volumes for next time. To delete it, and the demo passwords with it:

```bash
docker compose -f deploy/compose/compose.yaml down --volumes
rm ~/.local/state/baton-demo/passwords.json
```

## See also

[Work together](work-together.md) · [Connect Claude](connect-claude.md) · [Operations](operations.md) ·
[Local development stack](../deploy/compose/README.md)
