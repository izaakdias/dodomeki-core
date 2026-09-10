"""Outbound webhook destination validation.

Webhook URLs are tenant-controlled input. Production delivery therefore allows
HTTPS only and rejects destinations that resolve to local or otherwise
non-routable address space, preventing the worker from becoming an SSRF proxy.
"""

from __future__ import annotations

import socket
from ipaddress import IPv4Address, IPv6Address, ip_address
from urllib.parse import urlsplit

IPAddress = IPv4Address | IPv6Address

_LOCAL_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
}


class WebhookURLValidationError(ValueError):
    """Raised when a webhook destination is unsafe for outbound delivery."""


def _is_non_public(address: IPAddress) -> bool:
    return any(
        (
            address.is_private,
            address.is_loopback,
            address.is_link_local,
            address.is_multicast,
            address.is_reserved,
            address.is_unspecified,
        )
    )


def _resolved_addresses(host: str, port: int) -> set[IPAddress]:
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise WebhookURLValidationError("webhook host could not be resolved") from exc
    addresses: set[IPAddress] = set()
    for result in results:
        try:
            addresses.add(ip_address(result[4][0]))
        except (IndexError, ValueError):
            continue
    if not addresses:
        raise WebhookURLValidationError("webhook host did not resolve to an address")
    return addresses


def validate_webhook_url(
    url: str,
    *,
    environment: str = "local",
    resolve_dns: bool = False,
) -> str:
    """Validate and return a webhook URL suitable for storage or delivery."""

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise WebhookURLValidationError("webhook URL must use http or https")
    if not parsed.hostname:
        raise WebhookURLValidationError("webhook URL must include a host")
    if parsed.username or parsed.password:
        raise WebhookURLValidationError("webhook URL must not contain embedded credentials")
    if parsed.fragment:
        raise WebhookURLValidationError("webhook URL must not contain a fragment")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise WebhookURLValidationError("webhook URL contains an invalid port") from exc

    if environment == "local":
        return url

    if parsed.scheme != "https":
        raise WebhookURLValidationError("production webhooks must use HTTPS")

    host = parsed.hostname.rstrip(".").lower()
    if host in _LOCAL_HOSTNAMES or host.endswith((".localhost", ".internal")):
        raise WebhookURLValidationError("webhook destination cannot be a local or internal host")

    try:
        literal_address = ip_address(host)
    except ValueError:
        literal_address = None
    if literal_address is not None and _is_non_public(literal_address):
        raise WebhookURLValidationError("webhook destination must be publicly routable")

    if resolve_dns:
        addresses = _resolved_addresses(host, port)
        if any(_is_non_public(address) for address in addresses):
            raise WebhookURLValidationError("webhook destination must resolve only to public addresses")
    return url
