"""What can go wrong in the service's rules, without HTTP.

The API turns each kind into its status code in one place (``nvc.service.api.errors``); the
detail is shown to the user as it is: a sentence, or for a rejected bundle the missing parts
and a sentence.
"""

from __future__ import annotations

Detail = str | dict[str, object]


class DomainError(Exception):
    def __init__(self, detail: Detail) -> None:
        super().__init__(detail if isinstance(detail, str) else detail.get("message", ""))
        self.detail = detail


class Invalid(DomainError):
    """The request cannot be read: a malformed code, a bundle without its parts."""


class NotSignedIn(DomainError):
    """No device key and no live session."""


class NotAllowed(DomainError):
    """Signed in, but this kind of caller may not do this."""


class NotFound(DomainError):
    """Missing, or belongs to someone else: the two are never told apart."""


class NotReady(DomainError):
    """The thing exists but is not in a state for this yet."""


class Gone(DomainError):
    """A link that was used or has expired."""


class TooLarge(DomainError):
    """An upload over the size limit."""


class TooMany(DomainError):
    """A rate limit or the cap of active builds."""
