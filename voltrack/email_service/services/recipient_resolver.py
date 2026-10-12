"""Resolve To / CC / BCC lists for an email use case from the database.

Lookup order for (use_case, project, depot):
  1. the rule for that depot (if a depot is given and a rule exists),
     optionally merged on top of the project-wide rule;
  2. the project-wide rule (depot = '');
  3. nothing: no addresses are returned and an error is logged. Recipient
     lists live only in the database (admin page "Email Recipients"), never
     in code, so an unconfigured scope sends nothing rather than guessing.

A rule that exists but is switched off disables that email for its scope.
"""
import logging
import re
from dataclasses import dataclass, field
from typing import List, Optional


logger = logging.getLogger(__name__)

SOURCE_RULE = "rule"
SOURCE_NONE = "none"
SOURCE_DISABLED = "disabled"


@dataclass
class ResolvedRecipients:
    to: List[str] = field(default_factory=list)
    cc: List[str] = field(default_factory=list)
    bcc: List[str] = field(default_factory=list)
    enabled: bool = True
    source: str = SOURCE_RULE


def _norm(value: Optional[str]) -> str:
    """Normalise a project key so 'Star Cement', 'STAR_CEMENT' and 'star-cement' match."""
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _dedupe(emails) -> List[str]:
    seen, result = set(), []
    for email in emails or []:
        email = (email or "").strip()
        key = email.lower()
        if email and key not in seen:
            seen.add(key)
            result.append(email)
    return result


def _clean(to, cc, bcc):
    """Dedupe each list and keep an address only in its highest-priority list
    (To > CC > BCC), so nobody receives the same mail twice."""
    to = _dedupe(to)
    taken = {e.lower() for e in to}
    cc = [e for e in _dedupe(cc) if e.lower() not in taken]
    taken |= {e.lower() for e in cc}
    bcc = [e for e in _dedupe(bcc) if e.lower() not in taken]
    return to, cc, bcc


def find_project(project_key):
    """Return the dashboard Project matching a project key (e.g. a log's `depot`)."""
    from dashboard.models import Project

    wanted = _norm(project_key)
    if not wanted:
        return None
    for project in Project.objects.all():
        if _norm(project.name) == wanted:
            return project
    return None


def _unconfigured(use_case_code, project_key, reason) -> ResolvedRecipients:
    logger.error(
        "[EMAIL] no recipients configured for %s / %s (%s); nothing will be sent. "
        "Add a list on the Email Recipients admin page.",
        use_case_code, project_key or "general", reason,
    )
    return ResolvedRecipients(source=SOURCE_NONE)


def resolve_recipients(use_case_code: str, project_key, depot: Optional[str] = None) -> ResolvedRecipients:
    """Return the recipients for ``use_case_code`` in a project (and depot)."""
    from email_service.models import EmailRecipientRule

    project = find_project(project_key)
    if project is None:
        return _unconfigured(use_case_code, project_key, "no matching project")

    rules = {
        (r.depot or "").strip().lower(): r
        for r in EmailRecipientRule.objects.filter(
            project=project, use_case__code=use_case_code, use_case__is_active=True
        )
    }
    project_rule = rules.get("")
    depot_rule = rules.get((depot or "").strip().lower()) if (depot or "").strip() else None

    chosen = depot_rule or project_rule
    if chosen is None:
        return _unconfigured(use_case_code, project.name, "no rule")

    if not chosen.is_enabled:
        return ResolvedRecipients(enabled=False, source=SOURCE_DISABLED)

    to, cc, bcc = list(chosen.to_list or []), list(chosen.cc_list or []), list(chosen.bcc_list or [])
    if depot_rule and depot_rule.merge_with_project and project_rule and project_rule.is_enabled:
        to = list(project_rule.to_list or []) + to
        cc = list(project_rule.cc_list or []) + cc
        bcc = list(project_rule.bcc_list or []) + bcc

    to, cc, bcc = _clean(to, cc, bcc)
    if not to:
        return _unconfigured(use_case_code, project.name, "rule has no To recipients")

    return ResolvedRecipients(to=to, cc=cc, bcc=bcc, source=SOURCE_RULE)


def resolve_general_recipients(use_case_code: str) -> ResolvedRecipients:
    """Recipients for a general (not project-specific) use case, e.g. feedback."""
    from email_service.models import EmailRecipientRule

    rule = EmailRecipientRule.objects.filter(
        project__isnull=True, use_case__code=use_case_code, use_case__is_active=True
    ).first()
    if rule is None:
        return _unconfigured(use_case_code, None, "no general list")
    if not rule.is_enabled:
        return ResolvedRecipients(enabled=False, source=SOURCE_DISABLED)

    to, cc, bcc = _clean(rule.to_list, rule.cc_list, rule.bcc_list)
    if not to:
        return _unconfigured(use_case_code, None, "list has no To recipients")
    return ResolvedRecipients(to=to, cc=cc, bcc=bcc, source=SOURCE_RULE)
