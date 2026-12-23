# Getting started

In this tutorial, you run baton on your own machine, fill it with a demo team, sign in to the console as the team
lead, connect the `baton` command, and open the team's market research item. It takes about 15 minutes. Once the
downloads are on your machine, the commands themselves run in about 5.

The demo organization is Acme. Its first project, **EU fee launch**, is research, writing, and data analysis. Ana
Ruiz researches what card acquirers charge in each EU country, in the market research item **EU fee benchmarks**.
Ben Okafor analyzes the `sales.orders` dataset, and Lea Park, the team lead, writes the EU fee report with Claude
Cowork. A second project, **Payments**, is code.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/diagrams/local-stack-dark.svg">
  <img src="images/diagrams/local-stack-light.svg" alt="Your browser and the baton command reach one baton server on 127.0.0.1:8000, which serves both the console and the API. The server keeps its data in PostgreSQL 17 and leaves sign-in to Keycloak; both run in Docker from deploy/compose." width="100%">
</picture>

PostgreSQL and Keycloak run in Docker, and the baton server runs beside them. The server serves the console and the
API on one address, `http://127.0.0.1:8000`, so your browser and the `baton` command talk to the same place.

## Before you begin

You need:

- A macOS or Linux shell. The commands below are for one.
- [git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/), `openssl`, and Docker with Compose. On macOS,
  `colima start` or Docker Desktop provides Docker.
- [Node.js](https://nodejs.org/) 26 with npm, to build the console.
- About 2 GB free on Docker's disk. The PostgreSQL and Keycloak images take about 1.5 GB.
- The ports 5432 (PostgreSQL), 8080 (Keycloak), 8000 (baton), and 9090 (baton's health port) free on `127.0.0.1`.

On macOS with Colima, clone the repository inside your home folder. By default, Colima shares only your home folder
with Docker: from anywhere else, Keycloak starts without its realms, and the seed in step 6 fails.

Everything stays on your machine. PostgreSQL and Keycloak listen on `127.0.0.1` only, and the secrets go to
`deploy/compose/.runtime/`, which git ignores.

## 1. Get the code

This step gives you the baton server, the `baton` command, and the demo seed in one Python environment.

```bash
git clone https://github.com/fireflysoftwaresolutions/firefly-baton.git
cd firefly-baton
uv sync
```

`uv sync` installs Python 3.13 if you lack it, then baton's packages into `.venv/`.

## 2. Start PostgreSQL and Keycloak

PostgreSQL keeps baton's data, and Keycloak signs people in.

```bash
uv run python tools/compose_secrets.py
docker compose -f deploy/compose/compose.yaml up --detach --wait
```

The first command writes random passwords and client secrets to `deploy/compose/.runtime/`. Its last line names a
command that starts the server: skip it for now, because step 5 starts the server with the database's settings as
well. The second command starts PostgreSQL 17 and Keycloak, which imports the `baton` realm, and returns when both
are healthy: about 15 seconds once the images are on your machine.

## 3. Prepare the database

The server needs its roles, schemas, and tables in place before it starts. One command makes them:

```bash
uv run python tools/compose_database.py
```

It runs `deploy/postgres/install.sql` as the database's superuser, gives the login roles `baton_owner` (runs the
migrations) and `baton_app` (what the server connects as) their own passwords, keeps the two connection URLs in
`deploy/compose/.runtime/database.env`, and runs the migrations as `baton_owner`. It ends with a line such as
`migrated (44 ran): Running upgrade 0043 -> 0044, …`, then a `next:` line with the command that starts the server.

It is safe to run again: after you pull new migrations, or after a failure, once you fix what its message names. A
second run keeps the passwords and says `the database already has the newest migration`. The
[local stack's guide](../deploy/compose/README.md#database) lists its messages and what to do about each.

## 4. Build the console

The server serves the console itself, from this build, on the same address as the API.

```bash
(cd console && npm ci && npm run build)
```

npm may print `npm warn deprecated` lines; they do not affect the build. The build ends with
`Output location: …/console/dist/console`.

## 5. Start the server

This is baton itself: the API, the console, and the MCP endpoint, on `http://127.0.0.1:8000`.

Open a second terminal in the `firefly-baton` folder, and start the server with the settings of the stack and the
database:

```bash
set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a
PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server
```

The same command works on Linux. Only chat connectors, which this tutorial leaves off, need another address there,
because Keycloak then calls the server back from its container
([Chat connectors](../deploy/compose/README.md#chat-connectors)).

It is ready in a few seconds, when its log shows `server_started` with `port=8000`. Leave it running. Back in the
first terminal, check that it answers:

```bash
curl -s http://127.0.0.1:8000/v1/meta
```

The answer starts with `{"service":"firefly-baton"` and says `"organization":null`: the deployment has no
organization yet.

## 6. Seed the demo world

The seed gives you a team with work in progress, so the console has something to show. It works in Keycloak's
`operator` realm, where the console signs people in: the realm already holds Omar, Lea, Ana, Ben, and Cara with the
stack's shared password, and the seed creates the accounts of the other demo people. Then it creates the organization
Acme with `baton-server bootstrap` and Omar Haddad as its first administrator, invites everyone else, and builds the
work through baton's API as each person: teams, projects with their sources, a plan, a board, claims on two sections
of the report, a handoff, and requests in Lea's inbox.

```bash
set -a; . deploy/compose/.runtime/keycloak.env; . deploy/compose/.runtime/database.env; set +a
uv run python -m e2e.harness.seed --server-url=http://127.0.0.1:8000 \
  --database-url="$PYFLY_DATA_RELATIONAL_URL" --keycloak-url=http://localhost:8080 \
  --keycloak-admin-password="$KC_BOOTSTRAP_ADMIN_PASSWORD" --realm=operator \
  --realm-password="$BATON_EMULATION_PASSWORD" --quiet
```

It takes about 25 seconds and ends with a count such as `created 117, already there 16, refused 0`. The seed is
idempotent: a second run prints `nothing changed: the demo world was already complete`. Write each option with `=`,
as in the command: a generated password can start with `-`.

The demo people sign in with their first name in lowercase (`lea`, `ana`, `ben`, `omar`) and the password the seed
keeps in `~/.local/state/baton-demo/passwords.json`, readable by you only: the stack's shared password for the people
the realm already held, a random one for the others. Print Lea's:

```bash
uv run python -c 'import json, os; print(json.load(open(os.path.expanduser("~/.local/state/baton-demo/passwords.json")))["operator"]["lea"])'
```

## 7. Sign in to the console as Lea

Here you see the team's work the way its lead does.

1. Open `http://127.0.0.1:8000` in your browser. The page says **Sign in to Acme**.
2. Select **Sign in**. Keycloak's page, **Sign in to your account**, opens on `localhost:8080`. Sign in as `lea`
   with the password from the last step.
3. The console opens on the **Board**: "4 people and 7 agent sessions in Acme," what each session works in, and the
   claims it holds. Lea's Claude Cowork holds the sections **2 Market size** and **3 Fees by country** of EU fee
   report.docx. At the top of the page, **Needs you** shows the newest requests for Lea.

Look around, in the menu on the left:

- **Work**, under **EU fee launch**, shows the project's work board. **In progress** holds 4 cards, over its limit
  of 3; one of them is Ana's market research item, **EU fee benchmarks**.
- **Inbox** holds 4 things for Lea. Among them, Ana's Claude Code hands her the `drafts/` folder of Pricing share,
  and Ana asks to take **Source review for FR fees**.
- **Plans**, then **EU fee launch plan**, shows who does what: the responsible and the accountable person of each
  item, and Ana's request under **Needs you**, with **Accept** and **Decline…**.

## 8. Connect the baton command

The `baton` command reaches baton from a terminal, for you and for your agents' hooks. It signs a device in with a
code that you approve in the console:

```bash
uv run baton login --url http://127.0.0.1:8000
```

It prints `To sign in, open http://127.0.0.1:8000/device and enter the code` and a code such as `DZWC-MQBT`, then
waits. The code expires in 10 minutes.

1. Open `http://127.0.0.1:8000/device` in the browser where Lea is signed in.
2. Enter the code, and select **Continue**.
3. Check that the page shows the same code, then select **Approve** followed by the device's name, such as
   **Approve macos device 3**. You can change the name first; your team sees it next to your sessions.

The page says the device is signed in, and the command ends with
`Signed in to Acme at http://127.0.0.1:8000 (device …)`.

Then read the board by person:

```bash
uv run baton board --project acme/eu-fee-launch --by person
```

The first line counts the cards per column, `EU fee launch: Backlog 1 · Ready 4 · In progress 4 of 3 (over its
limit) …`. Each following line is one card: its column, who it is assigned to, its id, and its title. A card names
who holds it as the console does: a person, the person with their agent (`Ana Ruiz · Claude`), a team
(`Payments team`), or `Nobody yet`. Ana's market research item, which her Claude works on, and the Payments team's
**4 Recommendation** read like this, with ids of their own:

```text
Ready        Payments team             DOC-iiag8vt0qk2m  4 Recommendation
In progress  Ana Ruiz · Claude         RS-iiag8vspj005   EU fee benchmarks
```

## 9. Open your first work item

A work item is one piece of the team's work, with the people on it. Open the market research item
**EU fee benchmarks**: copy its id from the board, the `RS-` id on its line (`RS` marks a research item, and each
seed makes new ids). Then show it:

```bash
uv run baton task show ITEM_ID
```

Replace `ITEM_ID` with the id you copied. The command prints the item on one line: its id, its state
`in_progress`, its bucket `now`, and its title. Add `--json` to see every field.

To see the whole item, go back to the console, open **Work**, and select the card **EU fee benchmarks**. Its page
shows Ana's lock on the item, the research question under **What it is** ("What do card acquirers charge for EU
payments, by country?"), the sessions' results, **Who does what**, and **Details** such as its priority and
milestone.

You now have a running baton with a mixed team. [Connect Claude](connect-claude.md) to work in it from a chat or
from Claude Code, or read [Work together](work-together.md) to plan, take, and hand over work.

## Install the baton command on your team's machines

In this tutorial, `uv run baton` runs the command from your clone. Your teammates install a released `baton` on its
own, on macOS 14 or later, Windows 11, or Linux with glibc 2.31 or later:

| System | Install |
| --- | --- |
| macOS | `brew install fireflysoftwaresolutions/baton/firefly-baton-cli`, or the pipx or uv command below |
| Windows 11 | In PowerShell, install uv with `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"`, then run the uv command below |
| Linux | The pipx command below, or the uv command |

Each release publishes `firefly-baton-cli-requirements.txt`, which pins every package the CLI installs to the
version the release was tested with. pipx checks every file against its hashes; uv takes only its versions:

```bash
pipx upgrade-shared
pipx install --pip-args="-c https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt" firefly-baton-cli
uv tool install --constraints https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/firefly-baton-cli-requirements.txt firefly-baton-cli
```

Then sign in to your server:

```bash
baton login --url https://baton.example.org
```

uv brings its own Python. To move to the next release, run the same command again with `--force` after `install`;
`uv tool upgrade` keeps the version the file pinned. To import a devkit handoff repository, install
`"firefly-baton-cli[devkit]"` instead. To watch a folder that is not git, such as a synced SharePoint, OneDrive or
Google Drive folder, install `"firefly-baton-cli[watch]"` (both extras: `"firefly-baton-cli[devkit,watch]"`); the
Homebrew formula includes it. If the shell then says `baton: command not found`
(PowerShell: `baton is not recognized`), run `uv tool update-shell` and open a new terminal. These commands install
baton's releases from PyPI and its Homebrew tap: until baton's first release, use `uv run baton` in a clone, as
in this tutorial.

## Stop and clean up

Sign the device out first, while the server still runs. The command revokes the device's token, removes it from
your credential store, and prints `Signed out of http://127.0.0.1:8000.`:

```bash
uv run baton logout
```

Stop the server with Ctrl+C in its terminal. It ends the console's live connection and stops within 2 seconds,
even with the console's tab open. On Windows, Ctrl+Break stops it the same way, and a second Ctrl+Break forces the
stop as a second Ctrl+C does. On Windows another process cannot send the server `SIGTERM`, only end it outright, so
the drain that `SIGTERM` starts (see the [Operations guide](operations.md)) applies on Linux and macOS only. Then
stop the stack:

```bash
docker compose -f deploy/compose/compose.yaml down
```

The data stays in Docker volumes for next time. To delete it, and the demo passwords with it:

```bash
docker compose -f deploy/compose/compose.yaml down --volumes
rm ~/.local/state/baton-demo/passwords.json
```

## If a step fails

| What you see | What to do |
| --- | --- |
| The seed stops with `404 Not Found` for `http://localhost:8080/admin/realms/operator/users`. | Keycloak has no `operator` realm, because Docker could not read the realm files: on Colima, the clone is outside your home folder. In that clone, run `docker compose -f deploy/compose/compose.yaml down --volumes`. Then clone the repository again inside your home folder, and start from step 1. |
| `tools/compose_database.py` stops with a message. | The [local stack's guide](../deploy/compose/README.md#database) says what each message means and what to do. |
| Ctrl+C takes up to 30 seconds to stop the server. | A request was still in progress: the server gives it up to 30 seconds to finish, then stops. To stop it at once, press Ctrl+C again (or Ctrl+Break again on Windows): the log says `a forced stop closes the open connections`, the server stops within 2 seconds, and that request gets no answer. |
| A teammate's shell says `baton: command not found` after `uv tool install`. | Run `uv tool update-shell` (`pipx ensurepath` after pipx), then open a new terminal: the tool folder joins the `PATH` there. |
| `baton` fails on Windows with the Microsoft Store Python. | Install it with uv, which brings its own Python: the Store Python keeps its files in another folder than the one baton reads. |

## See also

[Work together](work-together.md) · [Connect Claude](connect-claude.md) · [Operations](operations.md) ·
[Local development stack](../deploy/compose/README.md)
