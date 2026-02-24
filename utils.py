from datetime import datetime
from zoneinfo import ZoneInfo


UTC = ZoneInfo("UTC")
IST = ZoneInfo("Asia/Kolkata")


def _normalize_epoch(epoch: int | str) -> float:
    """
    Converts epoch (seconds or milliseconds) to seconds (float).
    """
    epoch = int(epoch)

    # If epoch is in milliseconds (13+ digits)
    if epoch > 10_000_000_000:
        return epoch / 1000.0

    # Otherwise assume seconds
    return float(epoch)


def ist_start_to_epoch_ms(date_str: str) -> int:
    dt_ist = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=IST)
    return int(dt_ist.astimezone(UTC).timestamp() * 1000)


def ist_end_to_epoch_ms(date_str: str) -> int:
    dt_ist = datetime.strptime(
        f"{date_str} 23:59:59",
        "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=IST)
    return int(dt_ist.astimezone(UTC).timestamp() * 1000)


def epoch_to_ist_date(epoch: int | str) -> str:
    seconds = _normalize_epoch(epoch)
    dt_utc = datetime.fromtimestamp(seconds, tz=UTC)
    dt_ist = dt_utc.astimezone(IST)
    return dt_ist.strftime("%Y-%m-%d")


def epoch_to_ist_datetime(epoch: int | str) -> str:
    seconds = _normalize_epoch(epoch)
    dt_utc = datetime.fromtimestamp(seconds, tz=UTC)
    dt_ist = dt_utc.astimezone(IST)
    return dt_ist.strftime("%Y-%m-%d %H:%M:%S")