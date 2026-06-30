from storages.backends.s3boto3 import S3Boto3Storage


class StaticStorage(S3Boto3Storage):
    location = "prod-voltrack/static"
    default_acl = None
    file_overwrite = True


class MediaStorage(S3Boto3Storage):
    location = "prod-voltrack/media"
    default_acl = None
    file_overwrite = False
