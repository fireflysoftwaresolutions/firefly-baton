"""The world's devices: what a simulated machine keeps on disk matches what its device login registered."""

from __future__ import annotations

from pathlib import Path

from e2e.harness.world import Acme


def test_a_devices_machine_keeps_the_installation_id_its_login_registered(acme: Acme, tmp_path: Path) -> None:
    device = acme.device("ana", "ana-air", platform="macos", root=tmp_path / "ana-air")
    try:
        kept = device.machine.data_dir / "installation-id"
        # baton login keeps the id whose hash it registers; without it the CLI makes an id of its own at its first
        # replay, and the server refuses "a replay from another installation".
        assert kept.is_file(), "the machine keeps no installation id"
        assert kept.read_text(encoding="utf-8") == f"{device.login.install_id}\n"
    finally:
        device.owner.api.call(
            "revokeDevice", path={"deviceId": device.login.device_id}, body={"reason": "end of the test"}
        ).expect(200)
