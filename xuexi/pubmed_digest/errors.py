"""Project-specific exceptions with user-facing messages."""


class DigestError(Exception):
    """Base class for expected, user-actionable errors."""


class ConfigError(DigestError):
    """Invalid configuration or missing environment variable."""


class StateError(DigestError):
    """The state files are unreadable or have an unsupported schema."""


class PubMedError(DigestError):
    """PubMed E-utilities returned an error or unusable XML/JSON."""


class TranslationError(DigestError):
    """A single article could not be translated."""


class TelegramError(DigestError):
    """A Telegram message could not be delivered."""


class HttpError(DigestError):
    """Non-retryable HTTP response, or retries exhausted."""

    def __init__(self, status: int, body: str = "", retry_after: float | None = None):
        self.status = status
        self.body = body
        self.retry_after = retry_after
        detail = f"HTTP {status}"
        if body:
            detail += f": {body}"
        super().__init__(detail)


class NetworkError(DigestError):
    """Network failure after the configured retries."""
