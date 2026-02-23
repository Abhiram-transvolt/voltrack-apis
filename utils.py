from datetime import datetime
from zoneinfo import ZoneInfo

def ist_start_to_epoch_ms(date_str: str) -> int:
    dt_ist = datetime.strptime(date_str, "%Y-%m-%d").replace(
        tzinfo=ZoneInfo("Asia/Kolkata")
    )
    return int(dt_ist.astimezone(ZoneInfo("UTC")).timestamp() * 1000)


def ist_end_to_epoch_ms(date_str: str) -> int:
    dt_ist = datetime.strptime(
        f"{date_str} 23:59:59",
        "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return int(dt_ist.astimezone(ZoneInfo("UTC")).timestamp() * 1000)


# Convert epoch milliseconds to IST date string (YYYY-MM-DD)
def epoch_ms_to_ist_date(epoch_ms: int) -> str:
    dt_utc = datetime.utcfromtimestamp(epoch_ms / 1000).replace(tzinfo=ZoneInfo("UTC"))
    dt_ist = dt_utc.astimezone(ZoneInfo("Asia/Kolkata"))
    return dt_ist.strftime("%Y-%m-%d")

# Convert epoch milliseconds to IST datetime string (YYYY-MM-DD HH:MM:SS)
def epoch_ms_to_ist_datetime(epoch_ms: int) -> str:
    dt_utc = datetime.utcfromtimestamp(epoch_ms / 1000).replace(tzinfo=ZoneInfo("UTC"))
    dt_ist = dt_utc.astimezone(ZoneInfo("Asia/Kolkata"))
    return dt_ist.strftime("%Y-%m-%d %H:%M:%S")
