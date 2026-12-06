from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")


class SSRFValidationError(ValueError):
    """Raised when an HTTP Endpoint Mode target URL violates SSRF policy."""


@dataclass(frozen=True)
class ValidatedTarget:
    original_url: str
    pinned_connect_url: str
    hostname: str
    host_header: str
    pinned_ip: str


def is_blocked_ip(ip_str: str) -> bool:
    """Return True if IP falls inside loopback, private, link-local, metadata, or CGNAT space."""
    addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or bool(getattr(addr, "is_site_local", False))
        or not addr.is_global
    ):
        return True

    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return True

    return False


def validate_target_url_syntax(
    raw_url: str, *, allow_insecure_http: bool = False
) -> tuple[str, str, int, str]:
    """Validate URL scheme, host presence, port bounds, and disallow userinfo/fragments."""
    cleaned = raw_url.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise SSRFValidationError("targetUrl must not contain control characters.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    allowed_schemes = {"https", "http"} if allow_insecure_http else {"https"}
    if scheme not in allowed_schemes:
        raise SSRFValidationError(
            f"Unsupported targetUrl scheme '{scheme or '<empty>'}'; expected HTTPS."
        )

    if parsed.username is not None or parsed.password is not None:
        raise SSRFValidationError("targetUrl must not contain embedded user credentials.")

    if parsed.fragment:
        raise SSRFValidationError("targetUrl must not include URL fragments.")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFValidationError("targetUrl must include a valid hostname.")

    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else 80
    elif port < 1 or port > 65535:
        raise SSRFValidationError("targetUrl port is out of valid range.")

    # Reject raw IP literals outside explicit non-blocked cases upfront cleanly via IP check.
    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None and is_blocked_ip(str(ip_literal)):
        raise SSRFValidationError(
            f"targetUrl IP address '{hostname}' resolves into blocked private/internal range."
        )

    host_header = parsed.netloc
    return scheme, hostname, port, host_header


async def resolve_and_pin_host(hostname: str, port: int) -> str:
    """Resolve DNS once and return the first validated public IP, blocking private ranges."""
    try:
        addrinfo = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            port,
            0,
            socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise SSRFValidationError(f"DNS lookup failed for '{hostname}': {exc}") from exc

    if not addrinfo:
        raise SSRFValidationError(f"DNS returned zero addresses for '{hostname}'.")

    validated_ips: list[str] = []
    for _family, _socktype, _proto, _canon, sockaddr in addrinfo:
        ip_raw = str(sockaddr[0])
        if is_blocked_ip(ip_raw):
            raise SSRFValidationError(
                f"Hostname '{hostname}' resolved to blocked address '{ip_raw}'."
            )
        clean_ip = ip_raw.split("%", 1)[0]
        if clean_ip not in validated_ips:
            validated_ips.append(clean_ip)

    return validated_ips[0]


async def prepare_pinned_target(
    raw_url: str,
    *,
    allow_insecure_http: bool = False,
) -> ValidatedTarget:
    """Validate syntax, resolve DNS, reject internal ranges, and pin connect URL to resolved IP."""
    scheme, hostname, port, host_header = validate_target_url_syntax(
        raw_url, allow_insecure_http=allow_insecure_http
    )
    pinned_ip = await resolve_and_pin_host(hostname, port)

    parsed = urlsplit(raw_url.strip())
    formatted_ip = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    default_port = 443 if scheme == "https" else 80
    pinned_netloc = formatted_ip if port == default_port else f"{formatted_ip}:{port}"
    pinned_connect_url = urlunsplit((scheme, pinned_netloc, parsed.path or "/", parsed.query, ""))

    return ValidatedTarget(
        original_url=raw_url.strip(),
        pinned_connect_url=pinned_connect_url,
        hostname=hostname,
        host_header=host_header,
        pinned_ip=pinned_ip,
    )
