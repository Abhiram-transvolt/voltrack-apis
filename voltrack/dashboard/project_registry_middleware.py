from dashboard.services.project_onboarding import refresh_projects


class ProjectRegistryMiddleware:
    """Keeps projects added from the Onboard Project screen loaded in this process."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        refresh_projects()
        return self.get_response(request)
