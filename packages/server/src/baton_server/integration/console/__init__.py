"""The built console, served by the server under ``/`` with its cache policy and a strict Content-Security-Policy
(ADR 0018): ``site`` says which paths are the console's and which headers its answers carry, ``filter`` serves them
on pyfly's filter chain from the folder ``baton.console.dir`` names, and ``reports`` takes the browser's violation
reports of the console's style trial."""

from baton_server.integration.console.filter import ConsoleFilter
from baton_server.integration.console.reports import CspReportFilter

__all__ = ["ConsoleFilter", "CspReportFilter"]
