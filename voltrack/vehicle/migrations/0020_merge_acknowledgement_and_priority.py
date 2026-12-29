from django.db import migrations


class Migration(migrations.Migration):
    """Joins the two lines of work that both grew from 0016: the acknowledgement / external team / CAPA
    changes (0017 to 0019) and the status-change notes and priority (0017 to 0018). They touch different
    fields, so there is nothing to reconcile."""

    dependencies = [
        ("vehicle", "0019_capa_preventive_maintenance"),
        ("vehicle", "0018_intervention_priority"),
    ]

    operations = []
