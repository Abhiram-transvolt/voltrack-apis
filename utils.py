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
