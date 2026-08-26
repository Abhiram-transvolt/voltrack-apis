import os

from storages.backends.s3boto3 import S3Boto3Storage

# Real bug found during AWS migration: this prefix used to be hardcoded to
# "prod-voltrack" regardless of env, so uat and prod silently overwrote each
# other's files in the shared tmpl-static-assests bucket. Fixed, then refined
# per user direction: static assets (build artifacts, identical across envs)
# are shared from one common location; media (user-uploaded content) must
# stay env-split so envs never see/overwrite each other's uploads.
_ENV_PREFIX = f"{os.getenv('PROJECT_ENVIRONMENT', 'prod')}-voltrack"


class StaticStorage(S3Boto3Storage):
    location = "voltrack/static"
    default_acl = None
    file_overwrite = True


class MediaStorage(S3Boto3Storage):
    location = f"{_ENV_PREFIX}/media"
    default_acl = None
    file_overwrite = False
