from django.db import migrations

# Migration 0003 defines these two as *partial* unique indexes. A database that ran an earlier draft of
# 0003 can still hold the old versions: for example a plain, deferrable UNIQUE (use_case_id) under the
# name uniq_email_rule_general_usecase. That one allows only a single rule per email type across ALL
# projects, so saving a second project's list fails at COMMIT with
#   duplicate key value violates unique constraint "uniq_email_rule_general_usecase"
# Drop whatever is there under those names and create them as the models declare them. On a database
# that is already correct this changes nothing but rebuilds two small indexes.
REPAIR = """
ALTER TABLE email_service_emailrecipientrule DROP CONSTRAINT IF EXISTS uniq_email_rule_general_usecase;
DROP INDEX IF EXISTS uniq_email_rule_general_usecase;
ALTER TABLE email_service_emailrecipientrule DROP CONSTRAINT IF EXISTS uniq_email_rule_project_depot_usecase;
DROP INDEX IF EXISTS uniq_email_rule_project_depot_usecase;
CREATE UNIQUE INDEX uniq_email_rule_project_depot_usecase
    ON email_service_emailrecipientrule (project_id, depot, use_case_id) WHERE project_id IS NOT NULL;
CREATE UNIQUE INDEX uniq_email_rule_general_usecase
    ON email_service_emailrecipientrule (use_case_id) WHERE project_id IS NULL;
"""


class Migration(migrations.Migration):

    dependencies = [("email_service", "0004_overdue_digest_use_case")]

    operations = [migrations.RunSQL(REPAIR, migrations.RunSQL.noop)]
