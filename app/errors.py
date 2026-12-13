"""A három hibaosztály, amit a rétegek használnak.

- `ConfigError`: induláskor kiderülő, javítható konfigurációs hiba.
- `ApiError`: a HTTP réteg válasza (státuszkód + gépi ok-kód + magyar üzenet).
- `JobError`: feldolgozási hiba; a `retryable` csak a naplózásban és a
  dokumentációban számít, automatikus újrapróbálás nincs.
"""

from __future__ import annotations


class ConfigError(Exception):
    """Érvénytelen konfiguráció; a folyamat nem indul el."""


class ApiError(Exception):
    """A kliensnek visszaadott hiba."""

    def __init__(
        self,
        status: int,
        reason: str,
        message: str,
        detail: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.message = message
        self.detail = detail
        self.headers = headers or {}


class JobError(Exception):
    """Feldolgozási hiba, gépi ok-kóddal."""

    def __init__(self, reason: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.retryable = retryable
