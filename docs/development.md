# Development

How to check work on baton's code beyond the commands in [AGENTS.md](../AGENTS.md#commands).

## Prove that a test can fail

A test is worth keeping only when it fails for the bug it covers. `dev test prove` checks that by taking your change
away through git, so it finds no test in files that are not committed yet. `tools/prove_in_copy.py` needs no git: it
runs the tests in a copy of the repository, first unchanged, then once for each change you name.

1. Choose the tests, and one change for each behavior they must catch:

   | Change | What the copy holds | Use it for |
   | --- | --- | --- |
   | `--without FILE` | no `FILE` | a new file |
   | `--baseline FILE=SAVED` | the before-copy you saved of `FILE` | an edited file that git does not have yet |
   | `--baseline FILE=HEAD` | git's version of `FILE` | an edited file that git tracks |
   | `--mutant FILE:LINE:OLD=>NEW` | `NEW` in place of `OLD`, which line `LINE` holds once | one rule of the code |

2. Run it from the repository root, with your scratch folder as the work folder:

   ```bash
   uv run python tools/prove_in_copy.py --workdir <your scratch folder> \
     --test packages/server/tests/integration/test_organization_by_slug.py \
     --mutant 'packages/server/src/baton_server/identity/adapters/persistence/identity.py:243:await session.execute(_BIND_UNBOUND_UNIT, {"org": str(org_id)})=>pass'
   ```

   `--test`, `--without`, `--baseline` and `--mutant` can each be given more than once. Paths can be the
   package's own (`src/…`, `tests/…`) with `--package server`, or when only one package holds them. Each pytest
   run stops after `--timeout` seconds, 600 by default.

   To prove what is committed, add `--from-head`: the copy is then the tree of the `HEAD` commit, and each change
   starts from `HEAD`'s version of its file, so `LINE` counts in that version. Other lanes' uncommitted edits in the
   same tree never reach the copy. Reviewers use it; a lane proving tests it has not committed yet runs without it.
   Without `--from-head`, a `--mutant` of a file that differs from `HEAD` prints a warning that says so.

3. Read the report. Each change gets one verdict, and the rows under it show each test with the first line of its
   assertion or exception:

   | Verdict | Meaning | Exit code |
   | --- | --- | --- |
   | `caught` | At least one selected test failed on its behavior. | 0 when every change is caught |
   | `caught by an import only` | Every failing test failed on a `SyntaxError` or an `ImportError` (`ModuleNotFoundError` too): no test reached the behavior. It counts as survived. | 1 |
   | `not proven: failed on import (…)` | pytest stopped at collection on an `ImportError` or a `NameError`, so no test ran. The parentheses hold the error. | 1 |
   | `survived` | No selected test failed. | 1 |
   | `timed out` | The run took longer than `--timeout` and was stopped. A timeout is no failure. | 1 |

   The exit code is 2 when nothing was proven: the baseline fails, a link leads out of the copy, a change cannot be
   made, or the tool failed.

### What it does

- **The copy keeps the repository's layout,** one top-level entry at a time:

  | Entry | In the copy |
  | --- | --- |
  | `packages/`, `contracts/`, `pyproject.toml`, `uv.lock`, `conftest.py`, `.python-version`, and every top-level folder or file that a `--test` or a change names | Copied |
  | `.git`, `.venv`, `node_modules`, the caches (`.pytest_cache`, `.ruff_cache`, `.mypy_cache`, `.grimp_cache`, `.import_linter_cache`), `.hypothesis`, `.runtime` and `reports` | Left out: the copy makes its own |
  | Everything else at the top level, such as `docs/`, `console/`, `brand/`, `.github/`, `README.md` and `AGENTS.md` | Linked to the real entry |

  Code that finds `contracts/` next to its own source finds it in the copy too. **The linked entries are read-only
  for tests:** a test that writes into one writes the real tree. A folder that holds a selected test or a changed
  file is copied, so a test may write there.
- **No link in a copied folder leads out of the copy.** The copy keeps links as links, so a test that writes through
  an absolute link, or through a relative one into a linked entry such as `docs/`, would write the real tree. The
  tool refuses such a link before anything runs. A link that stays inside the copy, such as one into `contracts/`,
  is kept.
- **Changes are written only in the copy.** Each change is made in the copy and undone after its run, always as a file
  of the copy, even when a test turned it into a link. A change to a file that a test turned into a link out of the copy
  is refused. What Python and pytest cached of the file, in the copy's own `__pycache__` folders (the runs leave out
  `PYTHONPYCACHEPREFIX`), is removed after the change is written and after it is undone, because Python trusts a cached
  `.pyc` while the file keeps its size and its time to the second, so a change of the same size would otherwise run the
  code of the version before it. The copy is removed at the end; `--keep` keeps it, for a closer look.
- **The copy has its own environment.** `uv run --frozen pytest` runs in the copy, with the copy's `packages/*/src`
  first on `PYTHONPATH`. A test that starts Python itself imports the copy's code too. Integration tests start
  PostgreSQL with Testcontainers as usual. With a `--pytest` from the real environment, such as
  `.venv/bin/python -m pytest`, a test that starts Python with `-I` or `-E` ignores `PYTHONPATH` and imports the real
  tree's code, not the copy's: keep the default for those tests.
- **The tests must pass unchanged first.** A test that fails anyway would make every change look caught, and a
  skipped test never runs, so a skip stops the run too.
- **Only a failure on the behavior counts.** An error in collection or setup never reached the test's assertion,
  and a failure on an import never reached the behavior. A test whose body failed counts as failed, even when its
  teardown then failed too, as a fixture that checks what the test left does. A `.py` change that does not compile is refused
  before anything runs, because it fails every import.

### When it reports a problem

| It says | Do this |
| --- | --- |
| `baseline fails: the selected tests must pass unchanged` | Fix the failing or skipped test first, or leave it out. An integration test needs Docker: run `dev docker up`. |
| `survived, no selected test failed` | The tests do not check that change: add the assertion that fails without it, or name the test that does. |
| `(1 error, which is no failure)` | The test cannot set up without the change, such as a fixture that reads a file `--without` removed. Break the behavior with `--mutant` instead. |
| `not proven: failed on import (…)` | A test module imports a name the change takes away, so pytest stopped before any test ran. A `--baseline` before-copy of one file of a change spread over more than one file does this when another changed file imports a name it lacks. Prove each behavior with a `--mutant` on its line, and keep `--baseline` for a file whose names did not change. |
| `caught by an import only` | The tests fail only because the code cannot be imported, as when `--without` removes a module. Break the behavior with `--mutant` instead, so that a test fails on what the code does. |
| `does not compile (…, line N)` | The `--mutant` or `--baseline` gives a `.py` file a syntax error. Choose a change that still compiles, for example a different value. |
| `timed out after N s, which is no failure` | The run took longer than `--timeout`. Give it more seconds, or choose a change that does not make the code hang. |
| `PATH links out of the copy, to …` | `PATH` is a link in a copied folder, absolute or relative, that leads out of the copy, so a test that writes through it would write there. Replace the link with the file or folder it leads to, then run again. |
| `PATH leads out of the copy, to …, through a link a test made` | A selected test replaced `PATH` with a link out of the copy, and the next change would write through it. Change the test so it writes only files of its own, then run again. |
| `nothing proven, the tool failed: …` | The error names what broke, such as a `--pytest` command that cannot start. Fix it and run again; exit 2 means nothing was proven. |
| `line N of FILE does not hold 'OLD' once: …` | Nothing ran. After the colon it names every line that holds `OLD` now, for example `'OLD' is on line 212, not 210`, because an edit before the line moved it. Give the number of the line you mean; the tool never picks one. When the line holds `OLD` more than once, give a longer `OLD`. |
| `cannot find PATH in packages …: name one with --package` | The path is in more than one package: add `--package`. |
| `PATH is not in HEAD` | Git has no version of that file: save its before-copy and pass `--baseline FILE=<that file>`. With `--from-head`, commit the file first, or prove it without `--from-head`. |
| `warning: PATH differs from HEAD, …` | The mutated file has uncommitted changes, yours or another lane's, and the copy runs them. To prove what is committed, run again with `--from-head`. |
| `--from-head needs a git checkout with a commit` | The root is no git checkout, or it has no commit yet: run without `--from-head`. |

## Accept a changed query plan

CI's `query-plans` job loads the NFR-6 data set and compares each hot query's plan with the plans a reviewer accepted
in `packages/server/tests/integration/query_plans.json` ([ADR 0038](adr/0038-performance-budgets-and-caches.md),
R53.3). A plan is compared by its shape: the nodes in their order and depth, each with its index and table, and
none of its estimates or timings. A month partition's scan is one line with its table, since each partition picks
its own index by its own size. When a change alters a plan, the check fails naming the query, with a diff from
the closest accepted plan:

```text
The plan of 'claim check of one path (P2)' is not one a reviewer accepted in packages/server/tests/integration/query_plans.json:
--- accepted
+++ planned
@@ -1,3 +1,3 @@
 Nested Loop
-  Index Scan using claim_patterns_candidates_ix on claim_patterns
+  Seq Scan on claim_patterns
   Index Scan using claims_pkey on claims
```

1. Read the new plan. A sequential scan of a large table, or a hot query that left its index, needs a fix, not an
   acceptance: `test_query_plans.py` fails on those anyway, whatever the file accepts.
2. To accept it, record the plans on your machine, which needs Docker, 17 GB of its disk and about 10 minutes:

   ```bash
   BATON_NFR6=1 BATON_ACCEPT_PLANS=1 uv run pytest packages/server/tests/integration/test_query_plans.py
   ```

   Each plan that is not accepted yet is added beside the query's accepted plans. CI refuses `BATON_ACCEPT_PLANS`.
3. Commit `query_plans.json` in the same pull request, so the reviewer of the pull request reviews the new plan with
   the change that made it. To stop accepting an old plan, delete it from its query's list.

A query keeps more than one accepted plan when it sits on the edge between two: `ANALYZE` samples the large tables,
so a fresh load can give either.

## Run two end-to-end suites side by side

`npm run test:e2e` in `console/` starts its own fixture server and Angular dev server on ports that are free when
the run starts, so two runs side by side never share fixture data. Set `BATON_E2E_PORT` and `BATON_FIXTURE_PORT` to
name the ports, for example to reuse servers already running. Each server the Python end-to-end harness starts
answers health checks on a free management port of its own, never on the default 9090.

## See also

[Test strategy](testing/strategy.md) · [AGENTS.md](../AGENTS.md#tests)
