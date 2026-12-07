"""One exception hierarchy for every portal.

Callers (the CLI and the Lambda handler) only need to catch :class:`PortalError`;
the subclass tells them what went wrong and which HTTP status to answer with.
"""

from __future__ import annotations


class PortalError(Exception):
    """Base class. ``http_status`` is what the Lambda API answers with."""

    http_status = 502
    code = "portal_error"

    def __init__(self, message: str, *, portal_code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        #: The portal's own error code, when it sends one (e.g. GST's ``SWEB_9000``).
        self.portal_code = portal_code


class InputError(PortalError):
    """The caller sent something malformed (bad CNR, bad GSTIN, bad date)."""

    http_status = 400
    code = "invalid_input"


class NotFound(PortalError):
    """The portal answered, but has no record for this query."""

    http_status = 404
    code = "not_found"


class CaptchaRejected(PortalError):
    """Wrong or expired captcha. Captchas are single-use: fetch a new one."""

    http_status = 422
    code = "captcha_rejected"


class SessionExpired(PortalError):
    """The sealed session token is too old, tampered with, or for another portal."""

    http_status = 401
    code = "session_expired"


class InvalidRequest(PortalError):
    """The portal rejected the request shape itself.

    On eCourts this usually means the rotating anti-bot header went stale.
    """

    http_status = 502
    code = "invalid_request"


class PortalBlocked(PortalError):
    """A firewall (WAF) or geo-block page came back instead of data."""

    http_status = 503
    code = "portal_blocked"


class PortalUnavailable(PortalError):
    """Network failure, timeout, or 5xx that survived every retry."""

    http_status = 504
    code = "portal_unavailable"


class UnexpectedResponse(PortalError):
    """The portal answered with a shape we do not recognise (it probably changed)."""

    http_status = 502
    code = "unexpected_response"
