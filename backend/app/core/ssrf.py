from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_AWS_IPV6_METADATA = ipaddress.ip_address("fd00:ec2::254")


class SSRFValidationError(ValueError):
    """Raised when an HTTP Endpoint or OpenAI-compatible target URL violates SSRF policy."""


@dataclass(frozen=True)
class ValidatedTarget:
    original_url: str
    pinned_connect_url: str
    hostname: str
    host_header: str
    pinned_ip: str
    is_loopback: bool = False


def is_loopback_ip(ip_str: str) -> bool:
    """Return True if IP address (unwrapping IPv4-mapped IPv6) is strictly loopback."""
    addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def _is_loopback_hostname(hostname: str) -> bool:
    lowered = hostname.strip().lower().rstrip(".")
    if lowered == "localhost":
        return True
    try:
        return is_loopback_ip(lowered)
    except ValueError:
        return False


def is_blocked_ip(ip_str: str, *, allow_local_targets: bool = False) -> bool:
    """Return True if IP is blocked under SSRF policy.

    Cloud metadata, link-local, site-local, multicast, reserved, and unspecified
    addresses are ALWAYS blocked, even when `allow_local_targets=True`.
    """
    addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or bool(getattr(addr, "is_site_local", False))
        or addr == _AWS_IPV6_METADATA
    ):
        return True

    if allow_local_targets and addr.is_loopback:
        return False

    if addr.is_loopback or addr.is_private or not addr.is_global:
        return True

    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return True

    return False


def validate_target_url_syntax(
    raw_url: str,
    *,
    allow_insecure_http: bool = False,
    allow_local_targets: bool = False,
) -> tuple[str, str, int, str]:
    """Validate URL scheme, host presence, port bounds, and disallow userinfo/fragments."""
    cleaned = raw_url.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
        raise SSRFValidationError("targetUrl must not contain whitespace or control characters.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if parsed.username is not None or parsed.password is not None:
        raise SSRFValidationError("targetUrl must not contain embedded user credentials.")

    if parsed.fragment:
        raise SSRFValidationError("targetUrl must not include URL fragments.")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFValidationError("targetUrl must include a valid hostname.")

    http_allowed = allow_insecure_http or (allow_local_targets and _is_loopback_hostname(hostname))
    allowed_schemes = {"https", "http"} if http_allowed else {"https"}
    if scheme not in allowed_schemes:
        raise SSRFValidationError(
            f"Unsupported targetUrl scheme '{scheme or '<empty>'}'; expected HTTPS."
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFValidationError("targetUrl port is invalid.") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    elif port < 1 or port > 65535:
        raise SSRFValidationError("targetUrl port is out of valid range.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None and is_blocked_ip(
        str(ip_literal), allow_local_targets=allow_local_targets
    ):
        raise SSRFValidationError(
            f"targetUrl IP address '{hostname}' resolves into blocked private/internal range."
        )

    host_header = parsed.netloc
    return scheme, hostname, port, host_header


async def resolve_and_pin_host(
    hostname: str,
    port: int,
    *,
    allow_local_targets: bool = False,
    require_loopback: bool = False,
) -> tuple[str, bool]:
    """Resolve DNS once and return `(pinned_ip, is_loopback)`, blocking disallowed ranges."""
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

    validated_ips: list[tuple[str, bool]] = []
    for _family, _socktype, _proto, _canon, sockaddr in addrinfo:
        ip_raw = str(sockaddr[0])
        if is_blocked_ip(ip_raw, allow_local_targets=allow_local_targets):
            raise SSRFValidationError(
                f"Hostname '{hostname}' resolved to blocked address '{ip_raw}'."
            )
        loopback = is_loopback_ip(ip_raw)
        if require_loopback and not loopback:
            raise SSRFValidationError(
                f"Plain HTTP target '{hostname}' resolved to non-loopback address '{ip_raw}'."
            )
        clean_ip = ip_raw.split("%", 1)[0]
        if all(existing != clean_ip for existing, _ in validated_ips):
            validated_ips.append((clean_ip, loopback))

    return validated_ips[0]


async def prepare_pinned_target(
    raw_url: str,
    *,
    allow_insecure_http: bool = False,
    allow_local_targets: bool = False,
) -> ValidatedTarget:
    """Validate syntax, resolve DNS, reject internal ranges, and pin connect URL to resolved IP."""
    scheme, hostname, port, host_header = validate_target_url_syntax(
        raw_url,
        allow_insecure_http=allow_insecure_http,
        allow_local_targets=allow_local_targets,
    )
    require_loopback = scheme == "http" and not allow_insecure_http
    pinned_ip, loopback = await resolve_and_pin_host(
        hostname,
        port,
        allow_local_targets=allow_local_targets,
        require_loopback=require_loopback,
    )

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
        is_loopback=loopback,
    )
