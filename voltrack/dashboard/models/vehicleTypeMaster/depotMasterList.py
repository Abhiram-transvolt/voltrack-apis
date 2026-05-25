from django.db import models

from dashboard.models.rbac.projects import Project


class Depot(models.Model):
	project = models.ForeignKey(
		Project,
		on_delete=models.CASCADE,
		related_name="depots",
	)
	name = models.CharField(max_length=150)
	is_active = models.BooleanField(default=True)

	class Meta:
		verbose_name = "Depot"
		verbose_name_plural = "Depots"
		ordering = ["project__name", "name"]
		unique_together = (
			"project",
			"name",
		)

	def __str__(self):
		return f"{self.project.name} - {self.name}"
