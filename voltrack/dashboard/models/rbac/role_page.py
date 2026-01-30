from django.db import models
from .roles import Role
from .projects import Project
from .page import Page
class RolePage(models.Model):
    role = models.ForeignKey(Role, on_delete=models.CASCADE)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    page = models.ForeignKey(Page, on_delete=models.CASCADE)

    class Meta:
        verbose_name = "RBAC: Role-Page Permission"
        verbose_name_plural = "RBAC: Role-Page Permissions"
        unique_together = ("role", "project", "page")
        ordering = ['project', 'role', 'page']

    def __str__(self):
        return f"{self.role.name} - {self.page.name} ({self.project.name})"