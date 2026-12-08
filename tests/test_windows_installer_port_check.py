"""install.ps1 must not launch onto a port a stale daemon already holds.

Its health probe could not tell a new daemon from an old one on port 8080: the new
process fails to bind and exits, but the first probe can land first, get the OLD
daemon's 200, and report success while traffic keeps reaching the stale node.
Matching PIDs afterwards is unreliable on Windows (a venv's python.exe is a launcher
that spawns the real interpreter), so the check is made BEFORE launching.
Audit finding M-03746d9108. Exercised for real by CI's install-windows job; checked
statically here, where there is no PowerShell.
"""

from pathlib import Path

PS1 = (Path(__file__).resolve().parent.parent / "install.ps1").read_text(encoding="utf-8")


def test_an_existing_listener_is_detected_before_launch() -> None:
    launch = PS1.index("$Daemon = Start-Process")
    check = PS1.find("Get-NetTCPConnection -LocalPort $NodePort -State Listen")
    assert 0 <= check < launch, "install.ps1 launches without checking the port is free"


def test_a_held_port_stops_the_install_and_names_the_holder() -> None:
    launch = PS1.index("$Daemon = Start-Process")
    block = PS1[PS1.find("Get-NetTCPConnection -LocalPort $NodePort -State Listen") : launch]
    assert "OwningProcess" in block and "exit 1" in block
