# `firefly-baton-protocol`

`firefly-baton-protocol` holds the wire rules that every firefly baton client and the server must apply the same
way. The server, the `baton` command, the SDK and the devkit importer all import it, so a path or a hash computed
on a Windows laptop matches the one the server computes.

| Module | What it holds |
| --- | --- |
| `baton_protocol.paths` | Path normalization (POSIX, repository-relative, NFC) and the claim pattern language |
| `baton_protocol.hooks` | The canonical hook event that every host adapter produces |
| `baton_protocol.ids` | The TypeID codec for platform record ids |
| `baton_protocol.canonical` | Canonical JSON and journal hashing |
| `baton_protocol.problems` | The problem type slugs of the REST API |

## Requirements

- Python 3.11 or later, on macOS, Windows, and Linux.
- No dependencies outside the standard library. The hook start path imports this package, so it stays light.

## See also

[Repository layout](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md) ·
[Claims and the pattern language](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/claims.md) ·
[Hook contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/hooks.md)
