"""Tests for nexus-api Settings validation."""

from __future__ import annotations

import warnings

import pytest

from nexus_api.config import Settings


def _make_settings(**overrides: object) -> Settings:
    """Create a Settings instance that ignores .env files."""
    defaults: dict[str, object] = {
        "database_url": "postgresql+asyncpg://selva:selva@localhost:5432/selva",
        "redis_url": "redis://localhost:6379",
        "environment": "development",
        "dev_auth_bypass": False,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


# Outside development the settings refuse the publicly known default secrets, so
# a test about anything else has to bring its own.
_OWN_SECRETS: dict[str, object] = {
    "colyseus_secret": "own-colyseus-secret-for-tests",
    "consent_ledger_signing_secret": "own-consent-secret-for-tests",
    "worker_api_token": "own-worker-token-for-tests",
}


class TestDatabaseURLValidation:
    """DATABASE_URL must start with 'postgresql' or 'sqlite'."""

    def test_postgresql_url_accepted(self) -> None:
        settings = _make_settings(
            database_url="postgresql+asyncpg://user:pass@localhost/db",
        )
        assert settings.database_url.startswith("postgresql")

    def test_sqlite_url_accepted(self) -> None:
        settings = _make_settings(database_url="sqlite+aiosqlite://")
        assert settings.database_url.startswith("sqlite")

    def test_invalid_url_raises(self) -> None:
        with pytest.raises(ValueError, match="DATABASE_URL must start with"):
            _make_settings(database_url="mysql://localhost/db")


class TestRedisURLValidation:
    """REDIS_URL must start with 'redis'."""

    def test_redis_url_accepted(self) -> None:
        settings = _make_settings(redis_url="redis://localhost:6379")
        assert settings.redis_url.startswith("redis")

    def test_rediss_url_accepted(self) -> None:
        settings = _make_settings(redis_url="rediss://secure-redis:6380")
        assert settings.redis_url.startswith("rediss")

    def test_invalid_url_raises(self) -> None:
        with pytest.raises(ValueError, match="REDIS_URL must start with"):
            _make_settings(redis_url="http://not-redis:6379")


class TestValidationErrorsDoNotLeakCredentials:
    """Validation errors must never echo a DSN password (not even a prefix)."""

    _PW = "Fake-Pa55word-xyz"  # obviously fake test value

    def test_bad_database_scheme_masks_password(self) -> None:
        # "postgres://" (no "ql") fails the scheme check; the old message
        # echoed url[:20], i.e. the start of the password.
        with pytest.raises(ValueError) as exc:
            _make_settings(database_url=f"postgres://selva:{self._PW}@db.data:5432/selva")
        message = str(exc.value)
        assert "got: postgres://selva:***@db.data:5432/selva" in message
        assert self._PW[:4] not in message

    def test_bad_redis_scheme_masks_password(self) -> None:
        with pytest.raises(ValueError) as exc:
            _make_settings(redis_url=f"http://:{self._PW}@redis.data:6379/8")
        message = str(exc.value)
        assert "got: http://:***@redis.data:6379/8" in message
        assert self._PW[:4] not in message

    def test_pydantic_input_value_is_hidden(self) -> None:
        """hide_input_in_errors: no ``input_value={...}`` dump of raw env values."""
        with pytest.raises(ValueError) as exc:
            _make_settings(
                redis_url="http://not-redis:6379",
                database_url=f"postgresql://selva:{self._PW}@db.data/selva",
            )
        message = str(exc.value)
        assert "input_value" not in message
        assert self._PW not in message


class TestDevAuthBypass:
    """DEV_AUTH_BYPASS should warn in non-development environments."""

    def test_no_warning_in_development(self) -> None:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            _make_settings(dev_auth_bypass=True, environment="development")
        auth_warnings = [x for x in w if "DEV_AUTH_BYPASS" in str(x.message)]
        assert len(auth_warnings) == 0

    def test_warns_in_production(self) -> None:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            _make_settings(dev_auth_bypass=True, environment="production", **_OWN_SECRETS)
        auth_warnings = [x for x in w if "DEV_AUTH_BYPASS" in str(x.message)]
        assert len(auth_warnings) == 1
        assert "security risk" in str(auth_warnings[0].message).lower()

    def test_warns_in_staging(self) -> None:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            _make_settings(dev_auth_bypass=True, environment="staging", **_OWN_SECRETS)
        auth_warnings = [x for x in w if "DEV_AUTH_BYPASS" in str(x.message)]
        assert len(auth_warnings) == 1


class TestColyseusSecret:
    """The COLYSEUS_SECRET default is refused outside development."""

    _DEFAULT = "change-me-in-production"

    def test_default_accepted_in_development(self) -> None:
        settings = _make_settings(colyseus_secret=self._DEFAULT, environment="development")
        assert settings.colyseus_secret == self._DEFAULT

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_default_refused_elsewhere(self, environment: str) -> None:
        secrets = {**_OWN_SECRETS, "colyseus_secret": self._DEFAULT}
        with pytest.raises(ValueError, match="COLYSEUS_SECRET must be set"):
            _make_settings(environment=environment, **secrets)

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_own_secret_accepted(self, environment: str) -> None:
        settings = _make_settings(environment=environment, **_OWN_SECRETS)
        assert settings.colyseus_secret == _OWN_SECRETS["colyseus_secret"]


class TestOtherDefaultSecrets:
    """Production also refuses the other two publicly known defaults."""

    @pytest.mark.parametrize(
        ("field", "default"),
        [
            ("consent_ledger_signing_secret", "dev-default-CHANGE-ME"),
            ("worker_api_token", "dev-bypass"),
        ],
    )
    def test_default_refused_in_production(self, field: str, default: str) -> None:
        with pytest.raises(ValueError, match=field.upper()):
            _make_settings(environment="production", **{**_OWN_SECRETS, field: default})


class TestDefaultSettingsValid:
    """Default Settings must pass validation in development mode."""

    def test_defaults_pass_in_development(self) -> None:
        settings = _make_settings(environment="development")
        assert settings.environment == "development"
        assert settings.database_url.startswith("postgresql")
        assert settings.redis_url.startswith("redis")
