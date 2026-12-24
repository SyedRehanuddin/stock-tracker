"""Hard limits. A use is counted before the request is sent, so a crash can never overspend."""
from sqlalchemy.dialects.postgresql import insert

from .models import TrackerUsage

PRODUCTS_PER_USER = 5
PRODUCTS_IN_TOTAL = 30
CHECK_EVERY_HOURS = 6
CHECK_NOW_PER_DAY = 5

# Bright Data gives 5,000 free credits a month and does NOT stop at zero, so we stop early.
BRIGHTDATA_PER_MONTH = 4500
# Anyone can open several accounts, so these count the whole site. 30 products need 120 checks a day.
BRIGHTDATA_PER_DAY = 145
CHECK_NOW_PER_DAY_ALL = 25
NEW_PRODUCTS_PER_DAY_ALL = 25
BRIGHTDATA_CHECK_NOW_UNTIL = 4200  # The rest is kept for the scheduled checks.
BRIGHTDATA_KEEP_FREE = 500         # Also stop when their own counter shows this few left.
# One-time credit, shared by everyone: Clair about 380 PIN checks, ASA about 995.
CLAIR_IN_TOTAL, CLAIR_PER_USER = 350, 30
ASA_IN_TOTAL, ASA_PER_USER = 900, 90

# Brevo gives 300 free emails a day for the whole account, which other projects may share.
MAILS_PER_DAY_ALL = 200
PASSWORD_LINKS_PER_DAY = 6
# Alerts and address checks stop here, so at least 100 a day are always left for forgotten passwords.
ALERT_MAILS_PER_DAY_ALL, ALERT_MAILS_PER_DAY = 100, 10
ADDRESS_CHECKS_PER_DAY = 3

BOT_MESSAGES_PER_MINUTE = 30  # From one chat. More are ignored.


def take(session, name, limit):
    """Count one use unless the limit is reached. Safe when several checks run at once."""
    if limit < 1:
        return False
    statement = insert(TrackerUsage).values(name=name, used=1)
    return session.scalar(statement.on_conflict_do_update(index_elements=[TrackerUsage.name],
        set_={'used': TrackerUsage.used + 1}, where=TrackerUsage.used < limit).returning(TrackerUsage.used)) is not None
