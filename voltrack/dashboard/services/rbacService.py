"""
RBAC Service for enforcing Role-Based Access Control
Handles project and page-level access validation
"""

from django.contrib.auth.models import User
from django.core.cache import cache

_CACHE_TTL = 300  # 5 minutes — aligned with Redis TTL


class RBACService:
    """Service for RBAC operations"""

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_access(user: User):
        """
        Returns (project_ids: frozenset[int], page_codes: frozenset[str]).

        One Redis round-trip per user per 5 minutes.  All public methods
        call this so they never hit the DB on a warm cache.
        """
        cache_key = f"rbac:access:{user.id}"
        result = cache.get(cache_key)
        if result is not None:
            return result

        try:
            user_group = user.profile.group
            if not user_group:
                result = (frozenset(), frozenset())
            else:
                from dashboard.models import GroupAccess
                ga = (
                    GroupAccess.objects
                    .filter(group=user_group)
                    .prefetch_related("projects", "pages")
                    .first()
                )
                if not ga:
                    result = (frozenset(), frozenset())
                else:
                    project_ids = frozenset(
                        ga.projects.filter(is_active=True).values_list("id", flat=True)
                    )
                    page_codes = frozenset(
                        ga.pages.values_list("code", flat=True)
                    )
                    result = (project_ids, page_codes)
        except Exception as e:
            print(f"[RBAC ERROR] _get_access failed for user {user.id}: {e}")
            return (frozenset(), frozenset())  # Don't cache transient failures

        cache.set(cache_key, result, _CACHE_TTL)
        return result

    @staticmethod
    def invalidate_user_cache(user_id: int) -> None:
        """Drop the cached access entries for one user (call from signals)."""
        cache.delete_many([f"rbac:access:{user_id}", f"rbac:ctx:{user_id}"])

    @staticmethod
    def get_context_bundle(user: User) -> dict:
        """
        Everything the page templates need about a user's access (group, projects, pages), read once
        per user per 5 minutes instead of on every request. ``state`` is:
          "none"       - the user has no profile
          "no_group"   - a profile without a group
          "no_access"  - a group with no access configuration
          "ok"         - full access configuration
        """
        cache_key = f"rbac:ctx:{user.id}"
        hit = cache.get(cache_key)
        if hit is not None:
            return hit

        empty = {
            "state": "none", "group": None, "group_name": "", "projects": [], "project_ids": [],
            "project_codes": [], "pages": [], "page_codes": frozenset(),
        }
        try:
            group = user.profile.group
            if group is None:
                bundle = {**empty, "state": "no_group"}
            else:
                from dashboard.models import GroupAccess
                ga = GroupAccess.objects.filter(group=group).first()
                if ga is None:
                    bundle = {**empty, "state": "no_access", "group": group, "group_name": group.name}
                else:
                    projects = list(ga.projects.all())
                    pages = list(ga.pages.all())
                    bundle = {
                        "state": "ok", "group": group, "group_name": group.name,
                        "projects": projects, "project_ids": [p.id for p in projects],
                        "project_codes": [p.name for p in projects],
                        "pages": pages, "page_codes": frozenset(p.code for p in pages),
                    }
        except Exception as e:
            print(f"[RBAC ERROR] get_context_bundle failed for user {user.id}: {e}")
            return empty  # a missing profile or a transient failure is not cached

        cache.set(cache_key, bundle, _CACHE_TTL)
        return bundle

    @staticmethod
    def get_user_project_names(user: User) -> list:
        """Names of the active projects the user may use (same set as ``get_user_projects``)."""
        if not user.is_authenticated:
            return []
        bundle = RBACService.get_context_bundle(user)
        return [p.name for p in bundle["projects"] if p.is_active]

    @staticmethod
    def _project_id_for_name(normalized_code: str):
        """Project id for a name, remembered for 5 minutes (a missing project is remembered too)."""
        key = f"rbac:project-id:{normalized_code.upper()}"
        hit = cache.get(key)
        if hit is not None:
            return hit or None
        from dashboard.models import Project
        project_id = Project.objects.filter(name__iexact=normalized_code).values_list("id", flat=True).first()
        cache.set(key, project_id or 0, _CACHE_TTL)
        return project_id

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @staticmethod
    def has_project_access(user: User, project_id: int) -> bool:
        """
        Check if user has access to a specific project.
        ENFORCES RBAC FOR EVERYONE - NO SUPERUSER BYPASS
        """
        if not user.is_authenticated:
            return False
        project_ids, _ = RBACService._get_access(user)
        return project_id in project_ids

    @staticmethod
    def has_page_access(user: User, project_id: int, page_code: str) -> bool:
        """
        Check if user has access to a specific page within a project.
        ENFORCES RBAC FOR EVERYONE - NO SUPERUSER BYPASS
        """
        if not user.is_authenticated:
            return False
        project_ids, page_codes = RBACService._get_access(user)
        return project_id in project_ids and page_code in page_codes

    @staticmethod
    def get_user_projects(user: User):
        """
        Get all active projects accessible to a user.
        ENFORCES RBAC FOR EVERYONE - NO SUPERUSER BYPASS

        Returns:
            QuerySet of Project objects (may be empty). Never returns None.
        """
        if not user.is_authenticated:
            return []

        project_ids, _ = RBACService._get_access(user)
        if not project_ids:
            return []

        from dashboard.models import Project
        return Project.objects.filter(id__in=project_ids, is_active=True)

    # Legacy fallback codes: a group holding the key on the left was, under the
    # pre-split sidebar, shown every page on the right. Migration 0022 back-fills
    # the real codes, but honor the fallback here too so a 1210-only grant added
    # later stays consistent between the sidebar and this check.
    _LEGACY_PAGE_FALLBACKS = {
        "101": {"1210"},
        "102": {"1210"},
        "103": {"1210"},
    }

    @staticmethod
    def can_access_page(user: User, page_code: str) -> bool:
        """
        Check if the user's group has been granted a specific page code.

        Page grants in this schema are global to the group (``GroupAccess.pages``
        is not per-project), so this mirrors the ``code in user_page_codes``
        checks the sidebar template performs. Project scoping is enforced
        separately by ``can_access_project_url``.
        ENFORCES RBAC FOR EVERYONE - NO SUPERUSER BYPASS
        """
        if not user.is_authenticated:
            return False
        if not page_code:
            return False
        _, page_codes = RBACService._get_access(user)
        if page_code in page_codes:
            return True
        return bool(RBACService._LEGACY_PAGE_FALLBACKS.get(page_code, set()) & page_codes)

    @staticmethod
    def get_user_page_codes(user: User) -> set:
        """
        Get all page codes accessible to a user.

        Returns:
            set of page code strings (may be empty). Never returns None.
        """
        if not user.is_authenticated:
            return set()
        _, page_codes = RBACService._get_access(user)
        return set(page_codes)

    @staticmethod
    def can_access_project_url(user: User, project_code: str) -> bool:
        """
        Check if user can access a specific project by its URL code.
        Used by middleware and context processors to prevent URL-based bypass.
        """
        if not user.is_authenticated:
            return False

        try:
            from dashboard.project_routing import normalize_project_code

            normalized_code = normalize_project_code(project_code)
            if not normalized_code:
                return False

            project_id = RBACService._project_id_for_name(normalized_code)
            if not project_id:
                return False

            return RBACService.has_project_access(user, project_id)

        except Exception as e:
            print(f"[RBAC ERROR] can_access_project_url failed: {e}")
            return False
