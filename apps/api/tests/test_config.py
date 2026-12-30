"""The settings must load from the example file that the README tells people to copy."""

from pathlib import Path

import pytest

from app.core.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[3] / ".env.example"


def test_settings_load_from_env_example(monkeypatch):
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)

    origins = Settings(_env_file=ENV_EXAMPLE).ALLOWED_ORIGINS

    assert origins == ["http://localhost:3000"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://a.example", ["https://a.example"]),
        ("https://a.example, https://b.example", ["https://a.example", "https://b.example"]),
        ('["https://a.example", "https://b.example"]', ["https://a.example", "https://b.example"]),
        ("", []),
    ],
)
def test_allowed_origins_formats(monkeypatch, value, expected):
    monkeypatch.setenv("ALLOWED_ORIGINS", value)

    origins = Settings(_env_file=None).ALLOWED_ORIGINS

    assert origins == expected
