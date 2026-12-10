from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import Group, User
from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
import json

from dashboard.models import Project, Page, GroupAccess, UserProfile


def is_admin(user):
    """Check if user is admin (superuser or staff)"""
    return user.is_superuser or user.is_staff


@login_required
@user_passes_test(is_admin)
def manage_group_access(request):
    """View to manage group access to projects and pages."""
    # Get all data
    groups = Group.objects.all().order_by('name')
    projects = Project.objects.filter(is_active=True).order_by('name')
    pages = Page.objects.all().order_by('section', 'code')
    
    # Get users with their group information
    users = User.objects.filter(is_active=True).select_related('profile__group').order_by('username')
    user_data = []
    for user in users:
        try:
            profile = user.profile
            group = profile.group
            user_data.append({
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'group_id': group.id if group else None,
                'group_name': group.name if group else 'No Group',
                'is_superuser': user.is_superuser,
                'is_staff': user.is_staff,
            })
        except UserProfile.DoesNotExist:
            user_data.append({
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'group_id': None,
                'group_name': 'No Group',
                'is_superuser': user.is_superuser,
                'is_staff': user.is_staff,
            })
    
    # Prepare group access data
    group_access_data = []
    for group in groups:
        try:
            group_access = GroupAccess.objects.get(group=group)
            projects_list = list(group_access.projects.values_list('name', flat=True))
            pages_list = list(group_access.pages.values_list('code', flat=True))
        except GroupAccess.DoesNotExist:
            projects_list = []
            pages_list = []
        
        group_access_data.append({
            'id': group.id,
            'name': group.name,
            'users_count': UserProfile.objects.filter(group=group).count(),
            'projects': projects_list,
            'pages': pages_list,
        })
    
    # Convert to JSON for JavaScript
    projects_json = json.dumps([{'id': p.id, 'name': p.name} for p in projects])
    pages_json = json.dumps([{'id': p.id, 'name': p.name, 'code': p.code} for p in pages])
    groups_json = json.dumps(group_access_data)
    users_json = json.dumps(user_data)
    
    context = {
        'groups': groups,
        'projects': projects,
        'pages': pages,
        'users': user_data,
        'group_access_data': group_access_data,
        'projects_json': projects_json,
        'pages_json': pages_json,
        'groups_json': groups_json,
        'users_json': users_json,
    }
    
    return render(request, 'dashboard/administration/manage_group_access.html', context)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def update_group_projects(request, group_id):
    """
    API endpoint to update a group's project access.
    Expects JSON with list of project IDs.
    """
    try:
        group = get_object_or_404(Group, id=group_id)
        group_access, created = GroupAccess.objects.get_or_create(group=group)
        
        # Get project IDs from request
        project_ids = request.POST.getlist('project_ids[]')
        
        # Clear existing projects and add new ones
        group_access.projects.clear()
        group_access.projects.add(*project_ids)
        
        print(f"[ADMIN] User {request.user.username} updated group {group.name} projects: {project_ids}")
        
        return JsonResponse({
            'status': 'success',
            'message': f'Updated projects for group {group.name}'
        })
    
    except Exception as e:
        print(f"[ADMIN ERROR] Error updating group projects: {e}")
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=400)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def update_group_pages(request, group_id):
    """
    API endpoint to update a group's page access.
    Expects JSON with list of page IDs.
    """
    try:
        group = get_object_or_404(Group, id=group_id)
        group_access, created = GroupAccess.objects.get_or_create(group=group)
        
        # Get page IDs from request
        page_ids = request.POST.getlist('page_ids[]')
        
        # Clear existing pages and add new ones
        group_access.pages.clear()
        group_access.pages.add(*page_ids)
        
        print(f"[ADMIN] User {request.user.username} updated group {group.name} pages: {page_ids}")
        
        return JsonResponse({
            'status': 'success',
            'message': f'Updated pages for group {group.name}'
        })
    
    except Exception as e:
        print(f"[ADMIN ERROR] Error updating group pages: {e}")
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=400)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["GET"])
def get_group_access(request, group_id):
    """
    API endpoint to get a group's current access to projects and pages.
    Returns JSON with lists of accessible project and page IDs.
    """
    try:
        group = get_object_or_404(Group, id=group_id)
        group_access = GroupAccess.objects.filter(group=group).first()
        
        if not group_access:
            return JsonResponse({
                'project_ids': [],
                'page_ids': [],
            }, status=200)
        
        project_ids = list(group_access.projects.values_list('id', flat=True))
        page_ids = list(group_access.pages.values_list('id', flat=True))
        
        return JsonResponse({
            'project_ids': project_ids,
            'page_ids': page_ids,
        }, status=200)
    
    except Exception as e:
        print(f"[ADMIN ERROR] Error getting group access: {e}")
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=400)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def create_group(request):
    """Create a new Django auth Group for RBAC access management."""
    name = (request.POST.get("name") or "").strip()
    if not name:
        messages.error(request, "Group name is required.")
        return redirect("dashboard:manage_group_access")

    group, created = Group.objects.get_or_create(name=name)
    if created:
        messages.success(request, f"Group '{name}' created.")
    else:
        messages.warning(request, f"Group '{name}' already exists.")

    return redirect("dashboard:manage_group_access")


def _unique_copy_name(base):
    """Return a Group name like 'Base (Copy)', 'Base (Copy 2)'... not yet in use."""
    # auth Group.name is max_length=150
    base = base[:130]
    candidate = f"{base} (Copy)"
    n = 2
    while Group.objects.filter(name__iexact=candidate).exists():
        candidate = f"{base} (Copy {n})"
        n += 1
    return candidate


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def duplicate_group(request, group_id):
    """Replicate a group's project/page access into a new group (users are not copied)."""
    source = get_object_or_404(Group, id=group_id)
    name = (request.POST.get("name") or "").strip() or _unique_copy_name(source.name)

    if len(name) > 150:
        return JsonResponse(
            {"status": "error", "message": "Group name must be 150 characters or fewer."},
            status=400,
        )
    if Group.objects.filter(name__iexact=name).exists():
        return JsonResponse(
            {"status": "error", "message": f"A group named '{name}' already exists."},
            status=400,
        )

    with transaction.atomic():
        new_group = Group.objects.create(name=name)
        source_access = GroupAccess.objects.filter(group=source).first()
        new_access = GroupAccess.objects.create(
            group=new_group,
            access=dict(source_access.access) if source_access and source_access.access else {},
        )
        if source_access:
            new_access.projects.set(source_access.projects.all())
            new_access.pages.set(source_access.pages.all())

    print(f"[ADMIN] User {request.user.username} duplicated group {source.name} -> {new_group.name}")
    return JsonResponse({
        "status": "success",
        "message": f"Group '{new_group.name}' created from '{source.name}'.",
        "group_id": new_group.id,
    })


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def delete_group(request, group_id):
    """Delete a group. Its users stay but are left without a group."""
    group = get_object_or_404(Group, id=group_id)
    name = group.name
    # The SET_NULL on UserProfile.group is a queryset update, so no post_save signal fires for the
    # members: note them now and clear their RBAC cache ourselves once the delete has committed.
    member_ids = list(UserProfile.objects.filter(group=group).values_list("user_id", flat=True))
    affected = len(member_ids)

    with transaction.atomic():
        # UserProfile.group is SET_NULL; GroupAccess cascades with the group.
        # Also drop the group from auth's own user<->group relation.
        group.user_set.clear()
        group.delete()
    # Outside the atomic block (so it has committed); a cached entry must never outlive the group.
    from dashboard.services.rbacService import RBACService
    for uid in member_ids:
        RBACService.invalidate_user_cache(uid)

    print(f"[ADMIN] User {request.user.username} deleted group {name} ({affected} users unassigned)")
    return JsonResponse({
        "status": "success",
        "message": f"Group '{name}' deleted. {affected} user(s) now have no group.",
    })
