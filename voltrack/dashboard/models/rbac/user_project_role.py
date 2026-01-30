from django.contrib.auth.models import User
from django.db import models
from .projects import Project
from .roles import Role
class UserProjectRole(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    role = models.ForeignKey(Role, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "RBAC: User-Project-Role"
        verbose_name_plural = "RBAC: User-Project-Roles"
        unique_together = ("user", "project", "role")
        ordering = ['project', 'user']

    def __str__(self):
        return f"{self.user.username} - {self.project.name} - {self.role.name}"