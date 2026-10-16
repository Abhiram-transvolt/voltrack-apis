"""
Writes user-action log rows in the background.

The activity logger used to INSERT one row inside every page request, which with a database on another
machine adds a full round trip to each page. Rows are queued here and written in small batches by one
daemon thread per server process. If the server is killed hard, rows still waiting are lost; a normal
shutdown flushes them.
"""
import atexit
import logging
import queue
import threading

logger = logging.getLogger(__name__)

_QUEUE = queue.Queue(maxsize=5000)
_BATCH = 50
_IDLE_SECONDS = 2.0
_lock = threading.Lock()
_thread = None


def enqueue(fields: dict) -> bool:
    """Queue one UserActionLog row (field values by name). False if the queue is full and the row was dropped."""
    _ensure_started()
    try:
        _QUEUE.put_nowait(fields)
        return True
    except queue.Full:
        logger.warning("Action log queue is full; dropping one entry")
        return False


def flush(timeout: float = 10.0) -> None:
    """Wait until everything queued so far has been written (used on shutdown and in tests)."""
    done = threading.Event()

    def waiter():
        _QUEUE.join()
        done.set()

    threading.Thread(target=waiter, daemon=True).start()
    done.wait(timeout)


def _ensure_started():
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_worker, name="action-log-writer", daemon=True)
            _thread.start()


def _worker():
    while True:
        batch = [_QUEUE.get()]                    # sleep until there is something to write
        try:
            while len(batch) < _BATCH:
                batch.append(_QUEUE.get(timeout=0.05))   # gather whatever else arrives in the next moment
        except queue.Empty:
            pass
        _write(batch)
        for _ in batch:
            _QUEUE.task_done()


def _write(batch):
    from django.db import close_old_connections

    from dashboard.models.user_action_log import UserActionLog

    try:
        UserActionLog.objects.bulk_create([UserActionLog(**fields) for fields in batch])
    except Exception:
        logger.exception("Could not write %d action log row(s)", len(batch))
    finally:
        close_old_connections()


atexit.register(flush)
