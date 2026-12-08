"""SSRF guard: the server process connects only to public addresses.

The server fetches addresses other people hand it (a pasted link's feed,
a lookup's cover, a redirect's Location). Behind the owner's proxy it sits
on a home LAN next to the router, the Proxmox UI and a cloud metadata
service, so every outbound TCP connection is checked AT CONNECT TIME,
after DNS, on the address actually dialled: a redirect, a second A record
or a DNS answer that changed since the last look is checked the same way.

install() replaces socket.create_connection, which http.client (and so
urllib, and so every vibb module) calls for each connection it opens.
VIBB_ALLOW_PRIVATE_FETCH=1 leaves it off (tests that fake the internet on
127.0.0.1)."""

import ipaddress
import socket

ORIGINAL = socket.create_connection
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


class Blocked(ConnectionRefusedError):
    """A connection to a non-public address the guard refused."""


def blocked(addr):
    """True for every address the server must not dial: loopback, private,
    link-local (cloud metadata 169.254.169.254 included), CGNAT, multicast,
    unspecified, reserved, documentation ranges; IPv4 and IPv6, and IPv4
    hiding inside IPv6 (mapped, NAT64, 6to4). Unparseable -> blocked."""
    try:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    except ValueError:
        return True
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return blocked(ip.ipv4_mapped)
        if ip in _NAT64:
            return blocked(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in _NAT64_LOCAL or ip.teredo is not None:
            return True
        if ip.sixtofour is not None and blocked(ip.sixtofour):
            return True
    elif ip in _CGNAT:
        return True
    return (ip.is_loopback or ip.is_private or ip.is_link_local
            or ip.is_multicast or ip.is_unspecified or ip.is_reserved
            or not ip.is_global)


def guarded_create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
                              source_address=None, **kw):
    """socket.create_connection, but only to public addresses. Resolves
    once, drops every blocked answer, dials the remaining LITERAL
    addresses (no second lookup that could answer differently)."""
    host, port = address[0], address[1]
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    allowed = [sa for _f, _t, _p, _c, sa in infos if not blocked(sa[0])]
    if not allowed:
        raise Blocked(f"refused to connect to {host}: not a public address")
    err = None
    for sa in allowed:
        try:
            return ORIGINAL((sa[0], sa[1]), timeout, source_address)
        except OSError as e:
            err = e
    raise err


_INSTALLED = [False]


def install(allow_private=False):
    """Turn the guard on for the whole process (idempotent)."""
    if allow_private or _INSTALLED[0]:
        return False
    socket.create_connection = guarded_create_connection
    _INSTALLED[0] = True
    return True
