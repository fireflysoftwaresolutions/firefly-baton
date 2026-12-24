"""The ledger from the CLI: verify and export the journal, verify state against it, record findings, check their
citations, and read or validate registry schemas (UC-14, R9.4, R44, R48, R50.8).

``baton journal verify --file <export>`` checks an export offline, with the hash rules of contracts/events.md and
nothing from the server, so an auditor can check what a server sent. ``baton citation check`` fetches each cited
source from this device (D87: the client fetches, never the server), never with a baton token.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import stat
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, TextIO, cast

from baton_cli import render, resolve
from baton_cli.context import CONFLICT, DONE, INVALID, CommandError, Context
from baton_cli.registry import Commands
from baton_protocol.canonical import canonical_json, checkpoint_digest, entry_hash
from baton_sdk import BatonClient

ZERO_HASH = "0" * 64
FETCH_LIMIT = 5 * 1024 * 1024


# The journal -------------------------------------------------------------------------------------------------


def _chain(client: BatonClient, context: Context, chain: str | None, project: str | None) -> str:
    if chain:
        return chain
    wanted = resolve.project_id(client, context, project)
    for candidate in client.iterate(client.list_chains):
        if candidate.get("project") == wanted:
            return cast(str, candidate["id"])
    raise CommandError("no journal chain for that project: name one with --chain <chn_ id>", 4)


def journal_verify(context: Context, options: argparse.Namespace) -> int:
    if options.file:
        return _verify_offline(context, options.file)
    body: dict[str, Any] = {}
    for flag in ("from_seq", "to_seq"):
        if getattr(options, flag):
            body[flag] = getattr(options, flag)
    with context.client() as client:
        if options.chain:
            body["chain"] = options.chain
        else:
            body["project"] = resolve.project_id(client, context, options.project)
        result = client.verify_journal(cast(Any, body))
    if result.get("verified"):
        anchored = f", anchored by {result.get('anchored_by')}" if result.get("anchored_by") else ""
        text = (
            f"verified: {result.get('entries')} entries, last hash {result.get('last_hash')}{anchored}; "
            f"{result.get('checkpoints_checked', 0)} checkpoints checked"
        )
        context.emit(result, text)
        return DONE
    where = f" at entry {result.get('at_seq')}" if result.get("at_seq") else ""
    context.emit(result, f"NOT verified: {result.get('failure')}{where}")
    return CONFLICT


def _verify_offline(context: Context, file: str) -> int:
    """Recompute every hash and checkpoint digest of an export (contracts/events.md, "Export format")."""
    path = Path(file).expanduser()
    try:
        handle = path.open(encoding="utf-8")
    except OSError as error:
        raise CommandError(f"cannot read {file}: {error.strerror or error}") from error
    with handle:
        result = verify_export(handle)
    if result["verified"]:
        context.emit(
            result,
            f"verified offline: {result['entries']} entries, last hash {result['last_hash']}; "
            f"{result['checkpoints_checked']} checkpoints checked",
        )
        return DONE
    context.emit(result, f"NOT verified offline: {result['failure']} at line {result['at_line']}")
    return CONFLICT


def verify_export(lines: TextIO) -> dict[str, Any]:
    """The verdict on an export's lines: every entry hash, every link, every checkpoint digest and anchor."""
    previous: str | None = None
    previous_seq: int | None = None
    hashes: dict[int, str] = {}
    entries = checkpoints = 0
    last_checkpoint: str | None = None

    def failed(reason: str, number: int) -> dict[str, Any]:
        return {"verified": False, "failure": reason, "at_line": number, "entries": entries}

    for number, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            return failed("not JSON", number)
        if "format" in line:
            if line.get("format") != "baton-journal-export" or line.get("v") != 1:
                return failed("not a baton journal export", number)
            continue
        if "entry" in line:
            content: Any = line["entry"]
            seq = render.dig(content, "seq")
            if previous is not None and line.get("prev_hash") != previous:
                return failed("reordered", number)
            if previous is None and line.get("prev_hash") not in (ZERO_HASH, None) and seq == 1:
                return failed("altered", number)
            if isinstance(seq, int) and previous_seq is not None and seq != previous_seq + 1:
                return failed("missing", number)
            expected = entry_hash(canonical_json(content), str(line.get("prev_hash") or ZERO_HASH))
            if expected != line.get("hash"):
                return failed("altered", number)
            previous, previous_seq = expected, seq if isinstance(seq, int) else previous_seq
            if isinstance(seq, int):
                hashes[seq] = expected
            entries += 1
            continue
        if "checkpoint" in line:
            body = line["checkpoint"]
            digest = checkpoint_digest(body)
            if digest != line.get("digest"):
                return failed("checkpoint_mismatch", number)
            if last_checkpoint is not None and body.get("prev_checkpoint") != last_checkpoint:
                return failed("checkpoint_chain_broken", number)
            seq = body.get("last_seq")
            if isinstance(seq, int) and seq in hashes and hashes[seq] != body.get("last_hash"):
                return failed("checkpoint_mismatch", number)
            last_checkpoint = digest
            checkpoints += 1
            continue
        return failed("unknown line", number)
    return {
        "verified": True,
        "entries": entries,
        "last_hash": previous,
        "checkpoints_checked": checkpoints,
    }


def journal_export(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        chain = _chain(client, context, options.chain, options.project)
        lines = client.export_journal(
            chain=chain, from_seq=options.from_seq, to_seq=options.to_seq, from_=options.since, to=options.until
        )
        if options.output:
            target = Path(options.output).expanduser()
            count = 0
            with _owner_only(target) as handle:
                for line in lines:
                    handle.write(line + "\n")
                    count += 1
            context.warn(
                f"wrote {count} lines of {chain} to {target}; check it offline with baton journal verify --file"
            )
        else:
            for line in lines:
                context.out.write(line + "\n")
    return DONE


def _owner_only(target: Path) -> TextIO:
    """``target``, emptied and open to write, that only its owner can read, whatever the umask: an export can hold
    reasons members wrote. A new file is created 0600, never changed after, so no other account can open it even while
    it is empty and keep reading it; a file there before keeps its own mode on open, so it is made 0600 before the
    first line, and emptied only then: a file whose mode cannot be set (EPERM for another owner's file, ENOTSUP or
    EINVAL on some network and FUSE file systems) is left as it was. A pipe or a device keeps its mode. The file stdout
    or stderr already writes, as ``--output /dev/stdout >> export.log`` makes it, is written through that stream's own
    descriptor, as the shell's redirect says (appending after what it holds), and keeps its mode."""
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0)
    try:
        descriptor, existed = os.open(target, flags | os.O_EXCL, 0o600), False
    except FileExistsError:
        descriptor, existed = os.open(target, flags, 0o600), True
    try:
        if existed and (stream := _standard_stream(descriptor)) is not None:
            shared = os.dup(stream)  # /dev/stdout opens the file anew on Linux, at its start and without O_APPEND
            os.close(descriptor)
            descriptor = shared
        elif existed and stat.S_ISREG(os.fstat(descriptor).st_mode):
            if os.name == "posix":
                try:
                    os.fchmod(descriptor, 0o600)
                except OSError as refused:
                    raise CommandError(
                        f"cannot make {target} readable by you only ({refused.strerror}), so it is left as it was: "
                        "write the export to a file of your own"
                    ) from None
            os.ftruncate(descriptor, 0)
        return os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
    except BaseException:
        os.close(descriptor)
        raise


def _standard_stream(descriptor: int) -> int | None:
    """Stdout's or stderr's descriptor when ``descriptor`` is the same regular file, otherwise None. With a stream
    closed (``>&-``), the export's own file takes its number, which is then no stream at all. Only a regular file is
    compared: Windows' fstat gives NUL and the console one device and inode, so they would look like one file."""
    opened = os.fstat(descriptor)
    if not stat.S_ISREG(opened.st_mode):
        return None
    for stream in (1, 2):
        if stream == descriptor:
            continue
        try:
            if os.path.samestat(opened, os.fstat(stream)):
                return stream
        except OSError:  # that stream is closed
            continue
    return None


def verify_state(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if options.families:
        body["families"] = [family.strip() for family in options.families.split(",") if family.strip()]
    if options.position:
        body["up_to_position"] = options.position
    with context.client() as client:
        if options.project:
            body["project"] = resolve.project_id(client, context, options.project)
        result = client.verify_state(cast(Any, body))
    checked = render.counts(cast(dict[str, Any], result.get("checked") or {}))
    if result["agree"]:
        context.emit(result, f"state agrees with the journal up to position {result['position']}: {checked}")
        return DONE
    difference = cast(dict[str, Any], result.get("difference") or {})
    field = difference.get("field") or f"missing in {difference.get('missing_in')}"
    context.emit(
        result,
        f"state DISAGREES with the journal: {difference.get('family')} {difference.get('subject')} {field} "
        f"(journal position {difference.get('journal_position')})",
    )
    return CONFLICT


# Findings and citations --------------------------------------------------------------------------------------


def finding_record(context: Context, options: argparse.Namespace) -> int:
    retrieved = options.retrieved or dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if len(options.cite) != len(options.quote):
        raise CommandError("give one --quote for each --cite, in the same order")
    citations = [
        {"uri": uri, "retrieved_at": retrieved, "selector": {"type": "TextQuoteSelector", "exact": quote}}
        for uri, quote in zip(options.cite, options.quote, strict=True)
    ]
    body: dict[str, Any] = {"statement": options.statement, "citations": citations}
    for flag in ("confidence", "topic", "item"):
        if getattr(options, flag):
            body[flag] = getattr(options, flag)
    with context.client() as client:
        project = resolve.optional_project(client, context, options.project)
        if project:
            body["project"] = project
        if context.environment.get("BATON_SESSION"):
            body["session"] = context.environment["BATON_SESSION"]
        finding = client.record_finding(cast(Any, body))
    result = finding["result"]
    context.emit(finding, f"Recorded finding {result['id']} with {len(citations)} citations.")
    return DONE


class _Text(HTMLParser):
    """The visible text of an HTML page, without scripts and styles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def normalized(text: str) -> str:
    """Text as a quote is compared: entities decoded, whitespace collapsed, case folded."""
    return " ".join(html.unescape(text).split()).casefold()


def page_text(body: bytes, content_type: str) -> str:
    charset = re.search(r"charset=([\w-]+)", content_type)
    text = body.decode(charset.group(1) if charset else "utf-8", errors="replace")
    if "html" in content_type or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        parser = _Text()
        parser.feed(text)
        return " ".join(parser.parts)
    return text


def check_citation(citation: dict[str, Any], fetch: Any) -> dict[str, Any] | None:
    """One citation's outcome: ``unchanged``, ``changed``, ``gone`` or ``unreachable``; ``None`` when it cannot be
    checked from this device (it cites a baton result, or its quote was erased)."""
    uri = citation.get("uri") or (f"https://doi.org/{citation['doi']}" if citation.get("doi") else None)
    quote = render.dig(citation, "quote", "exact")
    if not uri or not quote or not str(uri).startswith(("http://", "https://")):
        return None
    observed = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    headers = {"User-Agent": "baton-citation-check"}
    if citation.get("etag"):
        headers["If-None-Match"] = str(citation["etag"])
    if citation.get("last_modified"):
        headers["If-Modified-Since"] = str(citation["last_modified"])
    outcome: dict[str, Any] = {"citation": citation["id"], "observed_at": observed}
    try:
        status, content_type, body = fetch(uri, headers)
    except OSError:
        return {**outcome, "outcome": "unreachable"}
    outcome["http_status"] = status
    if status == 304:
        return {**outcome, "outcome": "unchanged"}
    if status in (404, 410):
        return {**outcome, "outcome": "gone"}
    if status >= 400:
        return {**outcome, "outcome": "unreachable"}
    found = normalized(str(quote)) in normalized(page_text(body, content_type))
    return {**outcome, "outcome": "unchanged" if found else "changed"}


def _fetch(uri: str, headers: dict[str, str]) -> tuple[int, str, bytes]:
    """GET ``uri`` from this device with a plain client: no baton token, at most 5 redirects and 5 MiB."""
    import httpx

    try:
        timeout = httpx.Timeout(10.0, connect=5.0)
        with (
            httpx.Client(follow_redirects=True, max_redirects=5, timeout=timeout) as http,
            http.stream("GET", uri, headers=headers) as response,
        ):
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size > FETCH_LIMIT:
                    break
            return response.status_code, response.headers.get("Content-Type", ""), b"".join(chunks)
    except httpx.HTTPError as error:
        raise OSError(str(error)) from error


def citation_check(context: Context, options: argparse.Namespace, fetch: Any = None) -> int:
    with context.client() as client:
        finding = client.get_finding(options.result)
        outcomes = [check_citation(cast(dict[str, Any], c), fetch or _fetch) for c in finding["citations"]]
        checked = [outcome for outcome in outcomes if outcome is not None]
        if not checked:
            raise CommandError(f"{options.result} has no citation this device can check (a web address with a quote)")
        kinds = {outcome["outcome"] for outcome in checked}
        verdict = "passed" if kinds == {"unchanged"} else ("failed" if kinds & {"changed", "gone"} else "partial")
        summary = ", ".join(
            f"{sum(o['outcome'] == k for o in checked)} {k}"
            for k in ("unchanged", "changed", "gone", "unreachable")
            if k in kinds
        )
        body: dict[str, Any] = {
            "kind": "fact_check",
            "outcome": verdict,
            "summary": summary,
            "evidence": {"citations": checked},
        }
        if context.environment.get("BATON_SESSION"):
            body["session"] = context.environment["BATON_SESSION"]
        check = client.record_check(options.result, cast(Any, body))
    rows = [[o["citation"], o["outcome"], o.get("http_status")] for o in checked]
    context.emit(check, render.lines(f"fact check {verdict}: {summary}", render.table(rows)))
    return DONE if verdict == "passed" else CONFLICT


# Schemas -----------------------------------------------------------------------------------------------------


def schema_get(context: Context, options: argparse.Namespace) -> int:
    with context.client() as client:
        version = options.version
        if version is None:
            versions = list(
                client.iterate(
                    client.list_schema_versions, kind=options.kind, name=options.name, namespace=options.namespace
                )
            )
            live = [v for v in versions if not v.get("withdrawn_at")]
            if not live:
                raise CommandError(f"no published version of {options.kind}/{options.name}", 4)
            version = max(v["version"] for v in live)
        found = client.get_schema_version(
            options.kind, options.name, str(version), namespace=options.namespace, as_of=options.as_of
        )
    document = found.get("document")
    context.emit(found, json.dumps(document, indent=2, ensure_ascii=False) if document is not None else found["ref"])
    return DONE


def schema_validate(context: Context, options: argparse.Namespace) -> int:
    path = Path(options.file).expanduser()
    try:
        instance = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise CommandError(f"cannot read {options.file}: {error.strerror or error}") from error
    except ValueError as error:
        raise CommandError(f"{options.file} is not JSON: {error}") from error
    body: dict[str, Any] = {"schema": options.ref, "instance": instance}
    if options.pointer:
        body["pointer"] = options.pointer
    with context.client() as client:
        result = client.validate_against_schema(cast(Any, body))
    if result["valid"]:
        context.emit(result, f"{path.name} is valid against {options.ref}.")
        return DONE
    errors = [
        f"  {render.dig(e, 'pointer') or render.dig(e, 'path') or '/'}: {render.dig(e, 'message')}"
        for e in cast(list[Any], result["errors"])
    ]
    context.emit(result, render.lines(f"{path.name} is NOT valid against {options.ref}:", *errors))
    return INVALID


def register(commands: Commands) -> None:
    journal = commands.group(
        "journal",
        "the hash-chained journal: verify it on the server or offline, and export it",
        examples=(
            "baton journal verify --project acme/market-study",
            "baton journal export --project acme/market-study --output acme-market-study.jsonl",
            "baton journal verify --file acme-market-study.jsonl",
        ),
    )
    verify = journal.add("verify", "verify a chain (exit 3 when it does not verify)", journal_verify)
    scope = verify.add_mutually_exclusive_group()
    scope.add_argument("--chain", metavar="<chn_ id>")
    scope.add_argument("--project")
    scope.add_argument("--file", help="an export file to check offline, with nothing from the server")
    verify.add_argument("--from-seq", type=int)
    verify.add_argument("--to-seq", type=int)
    for parser in (
        journal.add("export", "export a chain as JSON lines with its checkpoints", journal_export),
        commands.add("export", "export a journal chain as JSON lines, verifiable offline", journal_export),
    ):
        where = parser.add_mutually_exclusive_group()
        where.add_argument("--chain", metavar="<chn_ id>")
        where.add_argument("--project")
        parser.add_argument("--from-seq", type=int)
        parser.add_argument("--to-seq", type=int)
        parser.add_argument("--since", metavar="<time>", help="entries from this time on")
        parser.add_argument("--until", metavar="<time>", help="entries before this time")
        parser.add_argument("--output", "-o", help="a file to write, that only you can read (default: standard output)")

    check = commands.group("verify", "check that what baton reports agrees with its journal")
    state = check.add(
        "state", "fold the journal and compare it with the state (exit 0 only on agreement)", verify_state
    )
    state.add_argument("--project")
    state.add_argument("--families", metavar="claims,work_items,handoffs,runs")
    state.add_argument("--position", type=int, help="verify up to this journal position (default: the head)")

    finding = commands.group(
        "finding",
        "findings: a statement with the sources it cites",
        examples=(
            'baton finding record --statement "Germany pays up to 70% of a heat pump in 2026" '
            '--cite https://example.org/beg-2026 --quote "bis zu 70 Prozent"',
        ),
    )
    record = finding.add("record", "record a finding; the CLI fetches nothing", finding_record)
    record.add_argument("--statement", required=True)
    record.add_argument("--cite", action="append", required=True, metavar="<uri>")
    record.add_argument(
        "--quote", action="append", required=True, help="the exact words the source says, one per --cite"
    )
    record.add_argument("--retrieved", metavar="<time>", help="when you read the sources (default: now)")
    record.add_argument("--confidence", choices=["low", "medium", "high"])
    record.add_argument("--topic")
    record.add_argument("--item", help="the work item the finding serves")
    record.add_argument("--project")

    citation = commands.group("citation", "re-check what a finding cites")
    recheck = citation.add(
        "check",
        "fetch each cited page from this device, compare the quote, and record a fact check "
        "(exit 3 unless every citation is unchanged)",
        citation_check,
    )
    recheck.add_argument("result", metavar="<res_ id>")

    schema = commands.group(
        "schema",
        "registry documents: item types, playbooks, result, check and evidence kinds",
        examples=("baton schema get item-type research", "baton schema validate org:item-type/research@2 item.json"),
    )
    get = schema.add("get", "one version of a registry document (default: the newest)", schema_get, read=True)
    get.add_argument("kind", help="item-type, playbook, result-kind, check-kind, evidence-kind, …")
    get.add_argument("name")
    get.add_argument("--version", type=int)
    get.add_argument("--namespace", choices=["baton", "org"])
    validate = schema.add(
        "validate", "validate a JSON file against a registry reference (exit 2 when invalid)", schema_validate
    )
    validate.add_argument("ref", metavar="<namespace>:<kind>/<name>@<version>")
    validate.add_argument("file")
    validate.add_argument("--pointer", help="a JSON pointer to the schema inside the document")
