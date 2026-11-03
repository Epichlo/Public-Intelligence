"""accepted_env_names must not accept a name pydantic-settings will not read.

It added PREFIX_FIELD for every field before looking at validation_alias, but an
explicit alias REPLACES the prefixed form (its own comment says so). Over-accepting
is the dangerous direction: it silences the "you set something nothing reads"
warning for exactly the broken variable. Audit finding M-c8b3c62349.
"""

import pytest
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from tests.env_binding import accepted_env_names


class _Aliased(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="X_")
    foo: str = Field(default="unset", validation_alias=AliasChoices("OTHER_FOO"))
    bar: str = "unset"


def test_pydantic_ignores_the_prefixed_name_of_an_aliased_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The premise, measured rather than assumed.
    monkeypatch.setenv("X_FOO", "set")
    assert _Aliased().foo == "unset"
    monkeypatch.setenv("OTHER_FOO", "set")
    assert _Aliased().foo == "set"


def test_the_helper_does_not_accept_it_either() -> None:
    names = accepted_env_names(_Aliased)
    assert "X_FOO" not in names
    assert {"OTHER_FOO", "X_BAR"} <= names
