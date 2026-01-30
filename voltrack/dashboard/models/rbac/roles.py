from django.db import models
from .projects import Project
class Role(models.Model):
    name = models.CharField(max_length=50)
    is_system = models.BooleanField(default=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    class Meta:
        verbose_name = "RBAC: Role"
        verbose_name_plural = "RBAC: Roles"
        unique_together = ("name", "project")
        ordering = ['project', 'name']

    def __str__(self):
        return self.name