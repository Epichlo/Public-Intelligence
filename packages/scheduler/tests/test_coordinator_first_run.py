"""The Scheduler can be started, and can be given its verification key by path.

`python -m scheduler.main` was the README's run command and did nothing: the module
had no `__main__` block, so it imported the app and exited 0. `SCHEDULER_HOST` and
`SCHEDULER_PORT` were read by nothing. See specs/coordinator-first-run.md.
"""

from pathlib import Path

import pytest

from scheduler import main as scheduler_main
from scheduler.core.config import Settings


def test_the_cli_defaults_to_the_configured_host_and_port() -> None:
    settings = Settings(host="127.0.0.1", port=18999)

    args = scheduler_main.build_arg_parser(settings).parse_args([])

    assert (args.host, args.port) == ("127.0.0.1", 18999)


def test_cli_flags_override_the_settings() -> None:
    settings = Settings(host="127.0.0.1", port=18999)

    args = scheduler_main.build_arg_parser(settings).parse_args(
        ["--host", "0.0.0.0", "--port", "9"]
    )

    assert (args.host, args.port) == ("0.0.0.0", 9)


def test_cli_main_serves_the_app_on_the_parsed_address(monkeypatch: pytest.MonkeyPatch) -> None:
    served: dict[str, object] = {}

    def fake_run(app: object, **kwargs: object) -> None:
        served["app"] = app
        served.update(kwargs)

    monkeypatch.setattr("uvicorn.run", fake_run)

    scheduler_main.cli_main(["--host", "127.0.0.1", "--port", "18998"])

    assert served == {"app": scheduler_main.app, "host": "127.0.0.1", "port": 18998}


def test_a_key_path_is_read(tmp_path: Path) -> None:
    key_file = tmp_path / "public.pem"
    key_file.write_text("PEM BODY\n", encoding="utf-8")

    key = scheduler_main.resolve_public_key(None, str(key_file), "SCHEDULER_JWT_PUBLIC_KEY")

    assert key == "PEM BODY\n"


def test_a_key_value_still_works() -> None:
    assert scheduler_main.resolve_public_key("VALUE", None, "SCHEDULER_JWT_PUBLIC_KEY") == "VALUE"


def test_no_key_configured_is_none_so_the_gateway_stays_closed() -> None:
    assert scheduler_main.resolve_public_key(None, None, "SCHEDULER_JWT_PUBLIC_KEY") is None


def test_an_unreadable_key_path_stops_startup_and_names_the_setting(tmp_path: Path) -> None:
    missing = tmp_path / "nope.pem"

    with pytest.raises(RuntimeError) as raised:
        scheduler_main.resolve_public_key(None, str(missing), "SCHEDULER_JWT_PUBLIC_KEY")

    assert "SCHEDULER_JWT_PUBLIC_KEY_PATH" in str(raised.value)
    assert str(missing) in str(raised.value)


def test_an_empty_key_file_stops_startup(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pem"
    empty.write_text("  \n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="is empty"):
        scheduler_main.resolve_public_key(None, str(empty), "SCHEDULER_JWT_PUBLIC_KEY")


def test_value_and_path_together_are_refused(tmp_path: Path) -> None:
    key_file = tmp_path / "public.pem"
    key_file.write_text("PEM BODY\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not both"):
        scheduler_main.resolve_public_key("VALUE", str(key_file), "SCHEDULER_JWT_PUBLIC_KEY")


def test_the_path_settings_bind_to_their_environment_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCHEDULER_JWT_PUBLIC_KEY_PATH", "/keys/a.pem")
    monkeypatch.setenv("SCHEDULER_JWT_PUBLIC_KEY_PATH_SECONDARY", "/keys/b.pem")

    settings = Settings()

    assert settings.jwt_public_key_path == "/keys/a.pem"
    assert settings.jwt_public_key_path_secondary == "/keys/b.pem"
