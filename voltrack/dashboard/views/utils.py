import random
import string
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from ..vendor_spv_list import VENDOR_SPV_LIST


def generate_otp():
    """Generate a 6-digit OTP"""
    return "".join(random.choices(string.digits, k=6))


@login_required
@require_POST
def set_project(request):
    """
    API endpoint to set the active project in user's session.

    POST Parameters:
        project (str): Project name from VENDOR_SPV_LIST keys

    Returns:
        JSON: {success: bool, project: str, spv_list: list}
    """
    project = request.POST.get("project", "").strip()

    if not project:
        return JsonResponse(
            {"success": False, "error": "Project name is required"}, status=400
        )

    if project not in VENDOR_SPV_LIST:
        return JsonResponse(
            {"success": False, "error": f"Invalid project: {project}"}, status=400
        )

    # Store project in session
    request.session["selected_project"] = project

    return JsonResponse(
        {"success": True, "project": project, "spv_list": VENDOR_SPV_LIST[project]}
    )
