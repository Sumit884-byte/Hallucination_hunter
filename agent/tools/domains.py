"""Host-name matching that respects domain boundaries."""
from typing import Iterable
from urllib.parse import urlparse

# Suffixes where the registrable domain is three labels, not two.
_TWO_PART_SUFFIXES = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "co.in", "org.in", "ac.in", "gov.in",
    "nic.in", "com.au", "net.au", "org.au", "edu.au", "gov.au", "co.jp", "co.nz",
    "com.br", "co.za", "com.cn", "com.sg",
}


def host_of(url: str) -> str:
    """Lower-case host without port or a leading `www.`; '' when unparsable."""
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def host_matches(host: str, domain: str) -> bool:
    """True for the domain itself or a subdomain — never a lookalike."""
    return host == domain or host.endswith("." + domain)


def host_in(host: str, domains: Iterable[str]) -> bool:
    return any(host_matches(host, d) for d in domains)


def site_of(url: str) -> str:
    """Approximate registrable domain, used to count independent publishers."""
    labels = host_of(url).split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    size = 3 if ".".join(labels[-2:]) in _TWO_PART_SUFFIXES else 2
    return ".".join(labels[-size:])
