"""
Database router: keeps this admin panel's own identity (users, sessions,
admin log) fully separate from the shared Voltrack Postgres database, and
restricts what this project is even allowed to touch there.

Two databases:
    default   - this project's own SQLite file. auth_user, sessions, the
                admin log, migrations state - everything Django itself needs
                to run. Nothing here is shared with any other application.
    voltrack  - the real Voltrack Postgres database (VOLTRACK_PROD_DB_URL).
                Used ONLY for the access_control app's two models, ApiAuth
                (tmpl_api_auth) and ApiEndpoint (tmpl_api_endpoint), both
                unmanaged. This project never creates, alters, or migrates
                anything on this connection - allow_migrate refuses every app
                against it, including its own, so a stray `migrate` can never
                reach into a database that other applications rely on.
"""


class VoltrackRouter:
    ACCESS_CONTROL_APP = "access_control"

    def db_for_read(self, model, **hints):
        if model._meta.app_label == self.ACCESS_CONTROL_APP:
            return "voltrack"
        return None  # let Django fall back to default for everything else

    def db_for_write(self, model, **hints):
        if model._meta.app_label == self.ACCESS_CONTROL_APP:
            return "voltrack"
        return None

    def allow_relation(self, obj1, obj2, **hints):
        return None  # no cross-database relations exist here

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        """
        Refuse to migrate anything onto 'voltrack'. Both access_control
        models are unmanaged (managed=False) so Django would normally skip
        them anyway - this is the explicit, load-bearing guarantee: nothing
        this project runs can ever CREATE, ALTER, or DROP a table on the
        shared database, regardless of model configuration.
        """
        if db == "voltrack":
            return False
        return db == "default"
