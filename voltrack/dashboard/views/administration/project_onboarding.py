"""Administration > Onboard Project (superusers only)."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import DatabaseError, transaction
from django.db.models import Count
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string

from dashboard import coming_soon, spv_registry as reg
from dashboard.models import Depot, GroupAccess, OnboardedProject, Project, Vehicle
from dashboard.services import project_onboarding as onboarding
from dashboard.services.project_data_check import (PAGES, check_project_data, clean_vehicle_number,
                                                 in_page_order, iter_project_data, suggest_vendors, vendor_refused)
from dashboard.services.vehicle_file import read_vehicle_numbers

TEMPLATE = "dashboard/administration/project_onboarding.html"
STEPS = ("Project and vehicles", "Features", "Vendors and settings", "Check data", "Access and depots",
         "Review and save")
FIRST_STEP_FIELDS = {"name", "code", "vendor", "fleet_size", "color"}


def _storage_ready():
    try:
        with transaction.atomic():
            OnboardedProject.objects.exists()
        return True
    except DatabaseError:
        return False


def _records(post):
    return {
        "groups": [g for g in post.getlist("groups") if g.isdigit()],
        "depots": onboarding.parse_lines(post.get("depots")),
        "vehicles": onboarding.parse_lines(post.get("vehicles")),
    }


def _summary(key, verb, result):
    text = f"{key} {verb}. {result['vehicles_added']} vehicle(s) added."
    if result["vehicles_skipped"]:
        text += " Already in the system, left unchanged: " + ", ".join(result["vehicles_skipped"][:30])
    return text


def _results_context(results, args, checked_key, typed_vehicle, use_button):
    """What the results block needs, including a vendor suggestion when the vendor was refused."""
    spv, config, twins_spv = args[0], args[1], args[2]
    suggestions = suggest_vendors(spv, twins_spv, config.vendor) if vendor_refused(results) else []
    return {"check": in_page_order(results), "checked_key": checked_key, "check_vehicle": typed_vehicle,
            "suggestions": suggestions, "tried_vendor": config.vendor, "use_button": use_button}


def _stream_check(args, kwargs, checked_key, typed_vehicle, use_button):
    """The data check as JSON lines: the page names, each result as it arrives, then the table."""
    def lines():
        yield json.dumps({"pages": [page for page, _, _ in PAGES]}) + "\n"
        results = []
        for result in iter_project_data(*args, **kwargs):
            results.append(result)
            yield json.dumps({"page": result["page"], "status": result["status"]}) + "\n"
        if vendor_refused(results):
            yield json.dumps({"note": "Looking for a vendor the APIs accept..."}) + "\n"
        context = _results_context(results, args, checked_key, typed_vehicle, use_button)
        yield json.dumps({"html": render_to_string("dashboard/partials/_onboard_check_results.html", context)}) + "\n"

    response = StreamingHttpResponse(lines(), content_type="application/x-ndjson")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"      # or a proxy holds the progress back until the end
    return response


def _project_rows():
    rbac = {p.name: p for p in Project.objects.annotate(groups=Count("group_accesses", distinct=True))}
    depots = dict(Depot.objects.order_by().values_list("project__name").annotate(n=Count("id")))
    vehicles = {}
    for name, n in Vehicle.objects.order_by().values_list("project_name").annotate(n=Count("id")):
        key = (name or "").upper()
        vehicles[key] = vehicles.get(key, 0) + n
    rows = []
    for key, config in reg.SPV_REGISTRY.items():
        project = rbac.get(key)
        rows.append({
            "key": key, "title": reg.display_title(key), "config": config,
            "added": key not in reg.BUILT_IN_PROJECTS,
            "groups": project.groups if project and project.is_active else 0,
            "depots": depots.get(key, 0), "vehicles": vehicles.get(key, 0),
        })
    return rows


@login_required
@user_passes_test(lambda user: user.is_superuser)
def project_onboarding(request):
    if request.method == "POST" and request.POST.get("action") == "read_file":
        numbers, error = read_vehicle_numbers(request.FILES.get("file"))
        return JsonResponse({"numbers": numbers, "error": error})
    ready = _storage_ready()
    onboarding.refresh_projects(force=True)
    editing = request.GET.get("edit", "")
    if not ready or editing in reg.BUILT_IN_PROJECTS or editing not in reg.SPV_REGISTRY:
        editing = ""
    setup = request.GET.get("setup", "")     # access, depots and vehicles only
    if setup not in reg.SPV_REGISTRY:
        setup = ""
    pages_for = request.GET.get("pages", "")     # which pages show "Coming soon", any project
    if pages_for not in reg.SPV_REGISTRY:
        pages_for = ""
    blank = {"color": onboarding.unused_color(), "features": [], "coming_soon": []}
    form, errors, check, checked_key, check_extra = blank, {}, None, "", {}
    vehicle = clean_vehicle_number(request.POST.get("check_vehicle"))
    pasted = onboarding.parse_lines(request.POST.get("vehicles"))
    bad_vehicle = bool((request.POST.get("check_vehicle") or "").strip()) and not vehicle
    in_place = request.headers.get("X-Requested-With") == "fetch"     # the check, with progress
    to_check = None

    if request.method == "POST":
        action = request.POST.get("action", "")
        form = {**request.POST.dict(), "features": request.POST.getlist("features"),
                "coming_soon": request.POST.getlist("coming_soon")}
        if bad_vehicle and action in ("check_project", "check_form"):
            messages.error(request, "That does not look like a vehicle number.")
            form = blank if action == "check_project" else form
        elif action == "check_project":
            checked_key = request.POST.get("key", "")
            config = reg.config_for(checked_key)
            if config:
                to_check = (checked_key, config, reg.twins_spv_for(checked_key), vehicle), {}
            form = blank
        elif action == "check_form":
            vehicle = vehicle or clean_vehicle_number(pasted[0] if pasted else "")
            key = editing or onboarding.key_from_name(form.get("name"))
            vendor = (form.get("vendor") or "").strip().lower()
            if key and vendor:
                checked_key = key
                # Every feature on, so the check asks the services a ticked project would use.
                config = onboarding.config_from_form({**form, "vendor": vendor}, key)
                to_check = ((key, config, (form.get("twins_spv") or "").strip() or key.lower(), vehicle),
                            {"note_features": False})
            else:
                errors["name"] = "Enter a name and a vendor to test them."
        elif action == "setup" and setup:
            result = onboarding.add_records(setup, **_records(request.POST))
            messages.success(request, _summary(setup, "set up", result))
            return redirect(request.path)
        elif not ready:
            messages.error(request, "The database table is missing. Run the migration first.")
        elif action == "pages" and pages_for:
            onboarding.set_coming_soon(pages_for, form["coming_soon"], request.user)
            count = len(reg.config_for(pages_for).coming_soon)
            messages.success(request, f'{pages_for}: {count} page(s) now show "Coming soon".')
            return redirect(request.path)
        elif action == "remove":
            key = request.POST.get("key", "")
            if onboarding.remove_project(key):
                messages.success(request, f"{key} was removed. Its depots and vehicles are kept.")
            return redirect(request.path)
        elif action == "save":
            clean, errors = onboarding.validate(form, existing_key=editing or None)
            if not errors:
                result = onboarding.save_project(clean, request.user, **_records(request.POST))
                verb = "added" if result["created"] else "updated"
                messages.success(request, _summary(clean["key"], verb, result))
                return redirect(request.path)
    elif editing:
        row = OnboardedProject.objects.get(key=editing)
        form = {**row.config, "name": editing}
    elif pages_for:
        form = {**blank, "coming_soon": sorted(reg.config_for(pages_for).coming_soon)}

    if to_check:
        args, kwargs = to_check
        wizard_check = request.POST.get("action") == "check_form"       # the wizard can apply a suggested vendor
        if in_place:
            return _stream_check(args, kwargs, checked_key, request.POST.get("check_vehicle", ""), wizard_check)
        check = check_project_data(*args, **kwargs)
        check_extra = _results_context(check, args, checked_key, request.POST.get("check_vehicle", ""), wizard_check)

    # The list of projects and the step-by-step form are two separate screens.
    action = request.POST.get("action", "")
    wizard = bool(setup or editing or pages_for or "new" in request.GET or action in ("check_form", "save"))
    step = request.POST.get("step", "")
    step = int(step) if step.isdigit() and 1 <= int(step) <= len(STEPS) else 1
    if errors:
        step = 1 if FIRST_STEP_FIELDS & set(errors) else 3

    return render(request, TEMPLATE, {
        "presets": onboarding.presets(), "taken_names": onboarding.taken_names(),
        "wizard": wizard, "steps": STEPS, "step": step,
        "pages_for": pages_for, "soon_pages": coming_soon.labels(),
        "ready": ready, "editing": editing, "setup": setup, "form": form, "errors": errors,
        "check": check, "checked_key": checked_key, "check_vehicle": request.POST.get("check_vehicle", ""),
        "suggestions": check_extra.get("suggestions", []), "tried_vendor": check_extra.get("tried_vendor", ""),
        "use_button": check_extra.get("use_button", False),
        "advanced": onboarding.advanced_fields(form, errors), "setting_names": onboarding.SETTING_NAMES,
        "setting_text_names": onboarding.SETTING_TEXT_NAMES,
        "projects": _project_rows(),
        "colors": onboarding.COLORS, "feature_labels": onboarding.FEATURE_LABELS.items(),
        "groups": GroupAccess.objects.select_related("group").order_by("group__name"),
        # A new form starts with your own group ticked, so you are not locked out of the project.
        "selected_groups": request.POST.getlist("groups") if request.method == "POST" else [
            str(pk) for pk in GroupAccess.objects.filter(group__user=request.user).values_list("pk", flat=True)],
        "vendors": sorted({config.vendor for config in reg.SPV_REGISTRY.values()}),
        "used_codes": sorted({config.code for config in reg.SPV_REGISTRY.values()} | {reg.DEFAULT_PROJECT_CODE}),
        "typed_depots": request.POST.get("depots", ""), "typed_vehicles": request.POST.get("vehicles", ""),
    })
