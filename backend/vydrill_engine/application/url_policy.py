"""URL validation and policy enforcement (architecture §16.2).

Guards against SSRF, DNS rebinding and protocol smuggling. The rules:

* Only HTTPS is accepted by default (HTTP only for adapters that require it).
* ``file://``, ``ftp://``, ``gopher://`` and custom schemes are rejected.
* Loopback, private, link-local, multicast, reserved and cloud-metadata
  addresses are blocked.
* Redirects are re-validated at every hop.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ..domain.errors import InvalidUrlError, SecurityError, SsrfBlockedError

ALLOWED_SCHEMES = frozenset({"https"})
#: Schemes explicitly rejected regardless of adapter requirements.
FORBIDDEN_SCHEMES = frozenset({"file", "ftp", "ftps", "gopher", "data", "javascript", "ws", "wss"})

#: Cloud metadata endpoints that must never be reachable.
_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data.ec2.internal",
    }
)

#: Hostnames that always denote the local machine, even when DNS is not
#: resolved. Blocking these by name closes the loopback bypass.
_LOCAL_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
    }
)


@dataclass(slots=True)
class UrlPolicyResult:
    """Outcome of validating a source URL."""

    valid: bool
    url: str
    scheme: str = ""
    host: str = ""
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "url": self.url,
            "scheme": self.scheme,
            "host": self.host,
            "reason": self.reason,
        }


class UrlPolicyService:
    """Validate source URLs against the security policy."""

    def __init__(
        self,
        *,
        allowed_schemes: frozenset[str] = ALLOWED_SCHEMES,
        host_allowlist: list[str] | None = None,
        resolve_dns: bool = True,
    ) -> None:
        self.allowed_schemes = allowed_schemes
        self.host_allowlist = host_allowlist
        self.resolve_dns = resolve_dns

    # -- validation ---------------------------------------------------------

    def validate(self, raw_url: str) -> UrlPolicyResult:
        """Validate ``raw_url``, returning a structured result.

        This never raises for ordinary invalid input — the UI needs the
        reason, not a stack trace.
        """
        url = (raw_url or "").strip()
        if not url:
            return UrlPolicyResult(False, url, reason="No URL was provided.")

        if len(url) > 2048:
            return UrlPolicyResult(False, url, reason="URL is too long (max 2048 characters).")

        try:
            parts = urlsplit(url)
        except ValueError as exc:
            return UrlPolicyResult(False, url, reason=f"Malformed URL: {exc}")

        scheme = (parts.scheme or "").lower()
        host = (parts.hostname or "").lower()

        if not scheme:
            return UrlPolicyResult(
                False, url, reason="URL is missing a scheme (expected https://)."
            )
        if scheme in FORBIDDEN_SCHEMES:
            return UrlPolicyResult(
                False, url, scheme, host, reason=f"The '{scheme}://' scheme is not allowed."
            )
        if scheme not in self.allowed_schemes:
            allowed = ", ".join(sorted(self.allowed_schemes))
            return UrlPolicyResult(
                False,
                url,
                scheme,
                host,
                reason=f"Scheme '{scheme}' is not allowed (use {allowed}).",
            )
        if not host:
            return UrlPolicyResult(False, url, scheme, host, reason="URL is missing a hostname.")

        if host in _METADATA_HOSTS:
            return UrlPolicyResult(
                False,
                url,
                scheme,
                host,
                reason="This host is a cloud metadata endpoint and is blocked.",
            )

        if host in _LOCAL_HOSTNAMES or host.endswith(".localhost"):
            return UrlPolicyResult(
                False, url, scheme, host, reason="Loopback hostnames are not allowed."
            )

        if self.host_allowlist and not any(
            host == allowed or host.endswith(f".{allowed}") for allowed in self.host_allowlist
        ):
            return UrlPolicyResult(
                False, url, scheme, host, reason="This host is not on the approved source list."
            )

        literal_problem = self._check_ip_literal(host)
        if literal_problem:
            return UrlPolicyResult(False, url, scheme, host, reason=literal_problem)

        if self.resolve_dns:
            dns_problem = self._check_dns(host)
            if dns_problem:
                return UrlPolicyResult(False, url, scheme, host, reason=dns_problem)

        return UrlPolicyResult(True, url, scheme, host)

    def validate_or_raise(self, raw_url: str) -> str:
        """Validate and return the normalised URL, raising on rejection."""
        result = self.validate(raw_url)
        if not result.valid:
            raise InvalidUrlError(result.reason or "The URL was rejected by policy.")
        return result.url

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _check_ip_literal(host: str) -> str | None:
        """Reject private/reserved IP literals embedded in the URL."""
        candidate = host.strip("[]")
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            return None  # Not a literal; DNS check handles it.
        return _classify_address(address)

    def _check_dns(self, host: str) -> str | None:
        """Resolve the hostname and reject private/reserved answers."""
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            # DNS failures are transient; the adapter will report them later.
            return None

        for info in infos:
            sockaddr = info[4]
            address_text = sockaddr[0] if sockaddr else None
            if not address_text:
                continue
            try:
                address = ipaddress.ip_address(address_text)
            except ValueError:
                continue
            problem = _classify_address(address)
            if problem:
                return problem
        return None


def _classify_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """Return a rejection reason for a blocked address, or None if allowed."""
    # IPv4-mapped IPv6 (::ffff:127.0.0.1) must be unwrapped before checking.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return _classify_address(address.ipv4_mapped)

    if address.is_loopback:
        return "Loopback addresses are not allowed."
    if address.is_private:
        return "Private network addresses are not allowed."
    if address.is_link_local:
        return "Link-local addresses are not allowed."
    if address.is_multicast:
        return "Multicast addresses are not allowed."
    if address.is_reserved:
        return "Reserved addresses are not allowed."
    if address.is_unspecified:
        return "Unspecified addresses are not allowed."
    return None


def assert_safe_url(raw_url: str, policy: UrlPolicyService | None = None) -> str:
    """Convenience wrapper used by source adapters."""
    service = policy or UrlPolicyService()
    return service.validate_or_raise(raw_url)


__all__ = [
    "ALLOWED_SCHEMES",
    "FORBIDDEN_SCHEMES",
    "SecurityError",
    "SsrfBlockedError",
    "UrlPolicyResult",
    "UrlPolicyService",
    "assert_safe_url",
]
