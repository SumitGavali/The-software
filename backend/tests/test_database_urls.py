import pytest

from app.config import Settings
from app.database import build_engine


def test_cors_origins_are_trimmed_and_empty_values_ignored():
    settings = Settings(cors_origins="https://app.example, , https://admin.example ")

    assert settings.allowed_origins == ["https://app.example", "https://admin.example"]


@pytest.mark.parametrize(
    "url",
    [
        "postgres://user:password@localhost/rfq",
        "postgresql://user:password@localhost/rfq",
    ],
)
def test_postgres_urls_use_installed_psycopg_driver(url):
    engine = build_engine(url)
    try:
        assert engine.url.drivername == "postgresql+psycopg"
    finally:
        engine.dispose()
