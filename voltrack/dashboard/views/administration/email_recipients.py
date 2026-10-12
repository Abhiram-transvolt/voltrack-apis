"""Admin page: configure To / CC / BCC lists per project (and depot) and use case.

Superuser-only. The email service reads these rules at send time through
email_service.services.recipient_resolver.
"""
import re

from django.conf import settings
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse

from dashboard.models import Project
from email_service.models import (
    EmailRecipientRule,
    EmailRecipientRuleHistory,
    EmailUseCase,
)

_SPLIT_RE = re.compile(r"[,\s;]+")


def is_superuser(user):
    return user.is_superuser


def parse_emails(raw):
    """Split a pasted block into (valid_unique_emails, invalid_entries).

    Accepts commas, semicolons, spaces and new lines as separators.
    """
    valid, invalid, seen = [], [], set()
    allowed_domains = getattr(settings, "EMAIL_RECIPIENT_ALLOWED_DOMAINS", None)
    for token in _SPLIT_RE.split(raw or ""):
        email = token.strip().strip("<>").lower()
        if not email:
            continue
        try:
            validate_email(email)
        except ValidationError:
            invalid.append(token)
            continue
        if allowed_domains and email.rsplit("@", 1)[-1] not in {d.lower() for d in allowed_domains}:
            invalid.append(f"{email} (domain not allowed)")
            continue
        if email not in seen:
            seen.add(email)
            valid.append(email)
    return valid, invalid


class _GeneralScope:
    """Stands in for a project in the page: the system-wide lists (feedback,
    security alerts) that do not belong to any project. Stored with project=NULL."""

    pk = "general"
    name = "General"
    label = "General (not project-specific)"


GENERAL = _GeneralScope()


def _db(project):
    """The value to store/filter in EmailRecipientRule.project (None for General)."""
    return None if project is GENERAL else project


def _scope(request):
    """Resolve the selected (project, depot) from the query string."""
    project = None
    project_id = request.GET.get("project") or request.POST.get("project")
    if project_id == GENERAL.pk:
        return GENERAL, ""
    if project_id and str(project_id).isdigit():
        project = Project.objects.filter(pk=int(project_id), is_active=True).first()
    depot = (request.GET.get("depot") or request.POST.get("depot") or "").strip()
    return project, depot


def _scope_url(project, depot, **extra):
    from urllib.parse import urlencode

    params = {"project": project.pk}
    if depot:
        params["depot"] = depot
    params.update(extra)
    return f"{reverse('dashboard:email_recipients')}?{urlencode(params)}"


def _text(emails):
    return "\n".join(emails or [])


def _build_rows(project, depot, use_cases, posted=None):
    """One editor row per use case; values come from the POST on a failed save."""
    rules = {
        r.use_case_id: r
        for r in EmailRecipientRule.objects.filter(project=_db(project), depot__iexact=depot)
    }
    project_rules = {}
    if depot and project is not GENERAL:
        project_rules = {
            r.use_case_id: r
            for r in EmailRecipientRule.objects.filter(project=project, depot="")
        }

    rows = []
    for uc in use_cases:
        rule = rules.get(uc.pk)
        row = {
            "use_case": uc,
            "rule": rule,
            "inherited": project_rules.get(uc.pk) if not rule else None,
            "inherited_to": "",
            "inherited_cc": "",
            "inherited_bcc": "",
            "status": "custom" if rule else ("inherited" if project_rules.get(uc.pk) else "default"),
            "to": _text(rule.to_list) if rule else "",
            "cc": _text(rule.cc_list) if rule else "",
            "bcc": _text(rule.bcc_list) if rule else "",
            "enabled": rule.is_enabled if rule else True,
            "merge": rule.merge_with_project if rule else False,
            "errors": [],
        }
        inherited = row["inherited"]
        if inherited:
            row["inherited_to"] = _text(inherited.to_list)
            row["inherited_cc"] = _text(inherited.cc_list)
            row["inherited_bcc"] = _text(inherited.bcc_list)
        if posted is not None:
            row["to"] = posted.get(f"to_{uc.pk}", "")
            row["cc"] = posted.get(f"cc_{uc.pk}", "")
            row["bcc"] = posted.get(f"bcc_{uc.pk}", "")
            row["enabled"] = posted.get(f"enabled_{uc.pk}") == "on"
            row["merge"] = posted.get(f"merge_{uc.pk}") == "on"
        rows.append(row)
    return rows


def _record(rule, action, old, new, user):
    EmailRecipientRuleHistory.objects.create(
        rule=rule if action != EmailRecipientRuleHistory.ACTION_DELETED else None,
        project_name=rule.project.name if rule.project_id else GENERAL.name,
        depot=rule.depot,
        use_case_code=rule.use_case.code,
        action=action,
        old_value=old,
        new_value=new,
        changed_by=user,
    )


def _save_rows(request, project, depot, use_cases):
    """Validate every row, then write them all (or none). Returns (saved, rows_with_errors)."""
    rows = _build_rows(project, depot, use_cases, posted=request.POST)
    parsed = {}
    has_errors = False

    for row in rows:
        uc = row["use_case"]
        to_list, to_bad = parse_emails(row["to"])
        cc_list, cc_bad = parse_emails(row["cc"])
        bcc_list, bcc_bad = parse_emails(row["bcc"])
        for label, bad in (("To", to_bad), ("CC", cc_bad), ("BCC", bcc_bad)):
            if bad:
                row["errors"].append(f"{label}: invalid address(es) - {', '.join(bad)}")
        untouched = not (to_list or cc_list or bcc_list) and row["rule"] is None
        if not untouched and row["enabled"] and not to_list:
            row["errors"].append("To is required while this email is enabled.")
        if row["errors"]:
            has_errors = True
        parsed[uc.pk] = (to_list, cc_list, bcc_list, untouched)

    if has_errors:
        return 0, rows

    saved = 0
    with transaction.atomic():
        for row in rows:
            uc = row["use_case"]
            to_list, cc_list, bcc_list, untouched = parsed[uc.pk]
            if untouched:
                continue
            merge = bool(depot) and row["merge"]
            rule = row["rule"]
            if rule is None:
                rule = EmailRecipientRule.objects.create(
                    project=_db(project), depot=depot, use_case=uc,
                    to_list=to_list, cc_list=cc_list, bcc_list=bcc_list,
                    merge_with_project=merge, is_enabled=row["enabled"],
                    updated_by=request.user,
                )
                _record(rule, EmailRecipientRuleHistory.ACTION_CREATED, None, rule.snapshot(), request.user)
                saved += 1
                continue
            old = rule.snapshot()
            rule.to_list, rule.cc_list, rule.bcc_list = to_list, cc_list, bcc_list
            rule.merge_with_project, rule.is_enabled = merge, row["enabled"]
            if rule.snapshot() == old:
                continue
            rule.updated_by = request.user
            rule.save()
            _record(rule, EmailRecipientRuleHistory.ACTION_UPDATED, old, rule.snapshot(), request.user)
            saved += 1
    return saved, None


@login_required
@user_passes_test(is_superuser)
def email_recipients(request):
    project, depot = _scope(request)
    is_general = project is GENERAL
    use_cases = (
        list(EmailUseCase.objects.filter(is_active=True, is_project_scoped=not is_general))
        if project else []
    )
    rows = None

    if request.method == "POST" and project:
        action = request.POST.get("action")
        if action == "delete_rule":
            rule = EmailRecipientRule.objects.filter(
                pk=request.POST.get("rule_id"), project=_db(project)
            ).select_related("project", "use_case").first()
            if rule:
                old = rule.snapshot()
                with transaction.atomic():
                    _record(rule, EmailRecipientRuleHistory.ACTION_DELETED, old, None, request.user)
                    rule.delete()
            return redirect(_scope_url(project, depot, removed=1))
        if action == "save":
            saved, rows = _save_rows(request, project, depot, use_cases)
            if rows is None:
                return redirect(_scope_url(project, depot, saved=saved))

    if project and rows is None:
        rows = _build_rows(project, depot, use_cases)

    # Overview of every configured scope, so the admin can jump straight to one
    scopes = {}
    for r in EmailRecipientRule.objects.select_related("project", "use_case"):
        entry = scopes.setdefault(
            (r.project_id, r.depot.lower()),
            {"project": r.project or GENERAL, "depot": r.depot, "count": 0, "disabled": 0},
        )
        entry["count"] += 1
        entry["disabled"] += 0 if r.is_enabled else 1
    scope_list = sorted(
        scopes.values(),
        key=lambda e: (e["project"] is GENERAL, e["project"].name.lower(), e["depot"].lower()),
    )
    for entry in scope_list:
        entry["url"] = _scope_url(entry["project"], entry["depot"])

    depot_options = []
    if project and not is_general:
        depot_options = sorted(
            {d for d in EmailRecipientRule.objects.filter(project=project).exclude(depot="").values_list("depot", flat=True)},
            key=str.lower,
        )

    depot_pills = []
    if project and not is_general:
        depot_pills.append({"label": "All depots", "url": _scope_url(project, ""), "active": not depot})
        names = list(depot_options)
        if depot and depot.lower() not in {d.lower() for d in names}:
            names.append(depot)  # a depot being set up that has no saved list yet
        for name in names:
            depot_pills.append({
                "label": name,
                "url": _scope_url(project, name),
                "active": name.lower() == depot.lower(),
                "new": name.lower() not in {d.lower() for d in depot_options},
            })

    stats = {
        "projects": len({e["project"].pk for e in scope_list if e["project"] is not GENERAL}),
        "lists": sum(e["count"] for e in scope_list),
        "disabled": sum(e["disabled"] for e in scope_list),
    }

    context = {
        "stats": stats,
        "depot_pills": depot_pills,
        "projects": Project.objects.filter(is_active=True).order_by("name"),
        "project": project,
        "is_general": is_general,
        "depot": depot,
        "depot_options": depot_options,
        "rows": rows,
        "has_use_cases": bool(use_cases),
        "scopes": scope_list,
        "saved": request.GET.get("saved"),
        "removed": request.GET.get("removed"),
        "has_error": bool(rows and any(r["errors"] for r in rows)),
        "allowed_domains": getattr(settings, "EMAIL_RECIPIENT_ALLOWED_DOMAINS", None),
    }
    return render(request, "dashboard/administration/email_recipients.html", context)
