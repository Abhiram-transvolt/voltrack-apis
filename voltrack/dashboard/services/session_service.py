from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone
from django.utils.module_loading import import_string

from dashboard.services.rbacService import RBACService


def force_logout_users(user_ids):
    """
    Log the given users out everywhere: delete their sessions (database and cache), forget their
    single-session marker and drop their cached access, so the next login reads fresh permissions.
    Returns the number of sessions ended.
    """
    wanted = {str(uid) for uid in user_ids}
    store = import_string(settings.SESSION_ENGINE + ".SessionStore")
    ended = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        try:
            owner = session.get_decoded().get("_auth_user_id")
        except Exception:
            continue
        if owner in wanted:
            store(session.session_key).delete()     # removes the row and the cached copy
            ended += 1
    for uid in wanted:
        cache.delete(f"user_session:{uid}")
        RBACService.invalidate_user_cache(int(uid))
    return ended
