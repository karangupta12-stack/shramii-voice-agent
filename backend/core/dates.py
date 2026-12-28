from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


def tomorrow() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1)
