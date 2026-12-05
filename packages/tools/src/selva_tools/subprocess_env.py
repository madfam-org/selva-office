"""Explicit environments for tool child processes.

A tool's child process never starts from the worker's environment. It gets a
short allowlist of path and locale settings copied from the parent, a private
``HOME``, and only the extra variables its caller names explicitly.
"""

from __future__ import annotations

import fnmatch
import os
import tempfile
from collections.abc import Mapping

#: Variables copied from the parent process when they are set there.
#: Nothing else is inherited.
INHERITED_ENV_VARS: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "TMPDIR",
    "PYTHONUNBUFFERED",
    "PYTHONDONTWRITEBYTECODE",
)

#: ``PATH`` used when the parent process has none.
DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"

#: Variable names that look like credentials. A caller may pass one of these
#: only with ``allow_sensitive=True``. Matched case-insensitively.
SENSITIVE_ENV_NAME_PATTERNS: tuple[str, ...] = (
    "*_KEY",
    "*_TOKEN",
    "*_SECRET",
    "*_PASSWORD",
    "DATABASE_URL",
    "REDIS_URL",
    "*_DSN",
    "*_API_TOKEN",
)

_tool_home: str | None = None


class SensitiveEnvError(ValueError):
    """A credential-like variable was passed without ``allow_sensitive=True``."""


def is_sensitive_env_name(name: str) -> bool:
    """Return True when *name* matches one of :data:`SENSITIVE_ENV_NAME_PATTERNS`."""
    upper = name.upper()
    return any(fnmatch.fnmatchcase(upper, pattern) for pattern in SENSITIVE_ENV_NAME_PATTERNS)


def tool_home() -> str:
    """Return the private directory used as ``HOME`` for tool children.

    One directory per worker process, created on first use with mode 0700
    under the system temp directory, and recreated if it disappears.
    """
    global _tool_home
    if _tool_home is None or not os.path.isdir(_tool_home):
        _tool_home = tempfile.mkdtemp(prefix="selva-tool-home-")
    return _tool_home


def build_subprocess_env(
    extra: Mapping[str, str] | None = None,
    *,
    allow_sensitive: bool = False,
) -> dict[str, str]:
    """Build the complete environment for a tool child process.

    Args:
        extra: Variables the caller passes explicitly. They are added on top
            of the allowlist and may override it (including ``HOME``).
        allow_sensitive: Must be True for *extra* to contain a name matching
            :data:`SENSITIVE_ENV_NAME_PATTERNS`.

    Raises:
        SensitiveEnvError: *extra* holds a credential-like name and
            *allow_sensitive* is False. The message lists names, never values.
    """
    env = {name: os.environ[name] for name in INHERITED_ENV_VARS if os.environ.get(name)}
    env.setdefault("PATH", DEFAULT_PATH)
    env["HOME"] = tool_home()

    if extra:
        if not allow_sensitive:
            rejected = sorted(name for name in extra if is_sensitive_env_name(name))
            if rejected:
                raise SensitiveEnvError(
                    "credential-like environment variables require allow_sensitive=True: "
                    + ", ".join(rejected)
                )
        env.update({str(name): str(value) for name, value in extra.items()})
    return env
