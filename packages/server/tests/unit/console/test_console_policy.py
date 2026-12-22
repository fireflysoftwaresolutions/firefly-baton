"""The console's Content-Security-Policy allows exactly the inline scripts its build wrote into ``index.html`` (the
import map of ``ng build``), by their SHA-256, and no script by a ``src`` attribute's text."""

from baton_server.integration.console.site import inline_script_hashes

# Each SHA-256, base64, worked out with openssl for the script text between the tags.
IMPORT_MAP = '{"imports":{"./a.js":"./b.js"}}'
IMPORT_MAP_HASH = "sha256-4g3VGQigHAGZDC8u6H0Bnqu3V5EatBIwcYS+GPtw7rA="
STARTED = "window.started = true;"
STARTED_HASH = "sha256-zoVSi18jtsR7IKR3l6ObXCdaKf30QeIkXK8uzVa0DqY="


def test_every_inline_script_is_allowed_by_its_hash_in_document_order() -> None:
    index = (
        f'<html><head><SCRIPT type="importmap">{IMPORT_MAP}</SCRIPT></head>'
        f'<body><script src="main-ISZMU5GI.js" type="module"></script><script>{STARTED}</script ></body></html>'
    )

    assert inline_script_hashes(index) == (IMPORT_MAP_HASH, STARTED_HASH)


def test_a_page_with_only_script_files_allows_no_inline_script() -> None:
    index = '<html><body><script src="main-ISZMU5GI.js" type="module" integrity="sha384-x"></script></body></html>'

    assert inline_script_hashes(index) == ()
