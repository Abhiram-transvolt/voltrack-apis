"""
Endpoint Code Resolver

Answers "which endpoint code is this request for" fast enough to run before
every request is allowed through.

request.scope["route"] — the free, already-matched route Starlette gives a
handler — is NOT available at this point: it is only populated once the
router itself processes the request, which happens *inside* call_next(), and
the access/rate-limit decision has to be made *before* that. So this module
does its own matching, built from tmpl_api_endpoint once at startup.

Measured against the live app: 73 of 75 routes have a fixed path (query
parameters only), so those resolve via a plain dict at ~0.3us. Only the two
batch job routes carry a real path parameter and need pattern matching, at
~150us worst case. Both are negligible next to the ~1.6ms the two Redis round
trips in the auth/rate-limit path already cost.
"""

import re
import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_exact: Dict[str, Tuple[str, int]] = {}                # path -> (template, code)
_patterns: List[Tuple[re.Pattern, str, int]] = []      # compiled regex, template, code


def load(rows: List[Tuple[int, str]]) -> None:
    """
    (Re)build the resolver from (code, endpoint_template) pairs.

    Called once at startup with the active rows from tmpl_api_endpoint. Routes
    with no "{param}" go into the exact-match dict; anything with one is
    compiled into a regex once here, not on every request.
    """
    global _exact, _patterns
    exact, patterns = {}, []

    for code, template in rows:
        if "{" not in template:
            exact[template] = (template, code)
        else:
            regex = re.compile("^" + re.sub(r"\{[^/}]+\}", r"[^/]+", template) + "$")
            patterns.append((regex, template, code))

    _exact, _patterns = exact, patterns
    logger.info(
        "Endpoint resolver loaded: %d exact routes, %d parameterized",
        len(_exact), len(_patterns)
    )


def _match(path: str) -> Optional[Tuple[str, int]]:
    """Shared lookup: exact dict first, then the small parameterized set."""
    hit = _exact.get(path)
    if hit is not None:
        return hit

    for regex, template, code in _patterns:
        if regex.match(path):
            return template, code

    return None


def resolve(path: str) -> Optional[int]:
    """
    Return the endpoint code for a request path, or None if nothing matches.

    None is not an error: it means the path doesn't correspond to a known
    route (a 404, or a request to an excluded path), and no access or
    rate-limit decision should be made for it.
    """
    hit = _match(path)
    return hit[1] if hit else None


def resolve_template(path: str) -> Optional[str]:
    """
    Return the route TEMPLATE for a request path (e.g. the string stored in
    the usage log), or None if nothing matches. Same lookup as resolve(),
    just returning the other half of the pair so both call sites share one
    source of truth instead of matching the path twice.
    """
    hit = _match(path)
    return hit[0] if hit else None


def is_loaded() -> bool:
    """False before the first load() call, e.g. very early in startup."""
    return bool(_exact) or bool(_patterns)
