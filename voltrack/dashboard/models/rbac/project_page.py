from django.db import models
from .projects import Project
from .page import Page
class ProjectPage(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    page = models.ForeignKey(Page, on_delete=models.CASCADE)

    class Meta:
        verbose_name = "RBAC: Project-Page"
        verbose_name_plural = "RBAC: Project-Pages"
        unique_together = ("project", "page")
        ordering = ['project', 'page']

    def __str__(self):
        return f"{self.project.name} - {self.page.name}"