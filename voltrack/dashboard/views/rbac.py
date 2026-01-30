"""
Views for RBAC (Role-Based Access Control) operations
"""
from django.shortcuts import redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from ..services.rbacService import RBACService
from ..models import Project

@login_required
@require_POST
def set_active_project(request, project_id):
    """
    Set the active project for the current user's session
    """
    try:
        project = RBACService.set_active_project(request, project_id)
        
        # Check if it's an AJAX request
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'project_id': project.id,
                'project_name': project.name,
                'message': f'Switched to project: {project.name}'
            })
        
        # For regular POST, redirect to referrer or dashboard
        next_url = request.GET.get('next', request.META.get('HTTP_REFERER', 'dashboard:dashboard'))
        return redirect(next_url)
        
    except Exception as e:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': False,
                'error': str(e)
            }, status=400)
        
        # For regular POST, redirect back with error
        return redirect('dashboard:dashboard')


@login_required
def get_user_projects(request):
    """
    API endpoint to get user's accessible projects
    """
    projects = RBACService.get_user_projects(request.user)
    active_project = RBACService.get_active_project(request)
    
    projects_data = [
        {
            'id': project.id,
            'name': project.name,
            'is_active': project.id == active_project.id if active_project else False
        }
        for project in projects
    ]
    
    return JsonResponse({
        'projects': projects_data,
        'active_project_id': active_project.id if active_project else None
    })
