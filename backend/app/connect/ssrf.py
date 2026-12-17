from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict

from ..config import get_settings
from .errors import ConnectBlocked

log = logging.getLogger(__name__)

ALLOWED_SCHEMES = ("postgresql://", "postgres://")
MAX_URI_LEN = 2048
EXTRA_BLOCKED = [
    ipaddress.ip_network(n)
    for n in (
        "100.64.0.0/10",
        "169.254.0.0/16",
        "0.0.0.0/8",
        "192.0.0.0/24",
        "198.18.0.0/15",
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
    )
]


def parse_uri(uri: str) -> dict[str, Any]:
    settings = get_settings()
    if not isinstance(uri, str) or len(uri) > MAX_URI_LEN:
        raise ConnectBlocked("bad_uri")
    if not uri.lower().startswith(ALLOWED_SCHEMES):
        raise ConnectBlocked("bad_uri")
    try:
        data = conninfo_to_dict(uri)
    except Exception:
        raise ConnectBlocked("bad_uri")
    host = data.get("host") or ""
    if not host or "," in host or host.strip() != host:
        raise ConnectBlocked("bad_uri")
    try:
        port = int(data.get("port", 5432))
    except (TypeError, ValueError):
        raise ConnectBlocked("bad_uri")
    if port not in settings.allowed_connect_ports:
        raise ConnectBlocked("blocked_port")
    if (data.get("sslmode") or "").strip().lower() == "disable":
        raise ConnectBlocked("ssl_required")
    if data.get("sslrootcert") or data.get("sslcert") or data.get("sslkey"):
        raise ConnectBlocked("bad_uri")
    return {**data, "port": port}


def is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or any(ip in net for net in EXTRA_BLOCKED if net.version == ip.version)
    )


def resolve_public_ip(host: str, port: int) -> str:
    settings = get_settings()
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise ConnectBlocked("unreachable")
    ips: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        ips.add(ip)
    if not ips:
        raise ConnectBlocked("unreachable")
    if not settings.allow_private_hosts:
        if any(is_blocked_ip(ip) for ip in ips):
            raise ConnectBlocked("blocked_host")
    chosen = sorted(ips, key=lambda i: (i.version, int(i)))[0]
    return str(chosen)


def _map_connect_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "password authentication failed" in text or "authentication failed" in text or "no password supplied" in text:
        return "auth_failed"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if "ssl" in text:
        return "ssl_required"
    if "does not exist" in text and "database" in text:
        return "unreachable"
    return "unreachable"


def open_pinned_connection(uri: str, read_only: bool = True) -> psycopg.Connection:
    settings = get_settings()
    data = parse_uri(uri)
    pinned = resolve_public_ip(data["host"], data["port"])
    kwargs: dict[str, Any] = {
        "host": data["host"],
        "hostaddr": pinned,
        "port": data["port"],
        "dbname": data.get("dbname") or data.get("database"),
        "sslmode": settings.byod_connect_sslmode,
        "connect_timeout": 5,
        "application_name": "text2sql-agent",
    }
    if data.get("user"):
        kwargs["user"] = data["user"]
    if data.get("password") is not None:
        kwargs["password"] = data["password"]
    try:
        conn = psycopg.connect(**kwargs)
    except Exception as exc:
        category = _map_connect_error(exc)
        log.info("BYOD connect failed category=%s", category)
        raise ConnectBlocked(category) from None
    if read_only:
        try:
            conn.read_only = True
        except Exception:
            pass
    return conn


def connect_readonly(uri: str) -> psycopg.Connection:
    return open_pinned_connection(uri, read_only=True)
