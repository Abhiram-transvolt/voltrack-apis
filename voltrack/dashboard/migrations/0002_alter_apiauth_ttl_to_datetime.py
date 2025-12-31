# Generated manually to alter ttl column from integer to timestamp

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dashboard', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            # PostgreSQL: Alter the column type from integer to timestamp
            sql="""
                ALTER TABLE tmpl_api_auth 
                ALTER COLUMN ttl TYPE TIMESTAMP WITH TIME ZONE 
                USING CASE 
                    WHEN ttl = 0 THEN NULL
                    WHEN ttl > 0 THEN created_at + (ttl || ' seconds')::INTERVAL
                    ELSE NULL
                END;
            """,
            reverse_sql="""
                ALTER TABLE tmpl_api_auth 
                ALTER COLUMN ttl TYPE INTEGER 
                USING CASE 
                    WHEN ttl IS NULL THEN 0
                    ELSE EXTRACT(EPOCH FROM (ttl - created_at))::INTEGER
                END;
            """
        ),
    ]
