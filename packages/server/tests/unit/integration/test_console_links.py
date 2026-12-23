"""The console page the ChatGPT search and fetch tools link each record to (contracts/mcp.md): a result opens its
trace in History (docs/design/console.md, "History"), work items and plans their own pages."""

from baton_server.integration.mcp.tools.openai import ConsoleLinks

ORIGIN = "https://baton.example.org/"


def test_a_result_opens_its_trace_in_history() -> None:
    links = ConsoleLinks(ORIGIN)

    assert (
        links.of("res_01mafj0000000000000000000a")
        == "https://baton.example.org/history?from=res_01mafj0000000000000000000a"
    )
    assert links.of("T-iiavaoirkh1g") == "https://baton.example.org/items/T-iiavaoirkh1g"
    assert links.of("P-iiavaoirkh1g") == "https://baton.example.org/plans/P-iiavaoirkh1g"
