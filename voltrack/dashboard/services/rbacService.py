from django.shortcuts import get_object_or_404
from ..models import Project, Page, RolePage, UserProjectRole


class RBACService:
    """Service for handling Role-Based Access Control operations"""
    
    @staticmethod
    def get_user_projects(user):
        """Get all active projects the user has access to"""
        return Project.objects.filter(
            userprojectrole__user=user,
            is_active=True
        ).distinct().order_by('name')
    
    @staticmethod
    def get_user_roles_for_project(user, project):
        """Get all roles a user has in a specific project"""
        return UserProjectRole.objects.filter(
            user=user,
            project=project
        ).select_related('role')
    
    @staticmethod
    def has_page_access(user, project_id, page_code):
        """Check if user has access to a specific page in a project"""
        return RolePage.objects.filter(
            role__userprojectrole__user=user,
            role__userprojectrole__project_id=project_id,
            page__code=page_code
        ).exists()
    
    @staticmethod
    def get_active_project(request):
        """Get the currently active project from session"""
        project_id = request.session.get("active_project")
        if project_id:
            try:
                return Project.objects.get(
                    id=project_id,
                    userprojectrole__user=request.user,
                    is_active=True
                )
            except Project.DoesNotExist:
                return None
        return None
        
    @staticmethod
    def set_active_project(request, project_id):
        """Set the active project in the session"""
        project = get_object_or_404(
            Project,
            id=project_id,
            userprojectrole__user=request.user,
            is_active=True
        )
        request.session["active_project"] = project.id
        return project
    
    @staticmethod
    def get_accessible_pages(user, project_id):
        """Get all pages the user can access in a specific project"""
        if not project_id:
            return Page.objects.none()

        pages = Page.objects.filter(
            rolepage__role__userprojectrole__user=user,
            rolepage__project_id=project_id
        ).distinct()

        return pages


# Backwards compatibility
get_user_accessible_pages = RBACService.get_accessible_pages    