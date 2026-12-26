"""Hard limits. A use is counted before the request is sent, so a crash can never overspend."""
from datetime import timedelta
from hashlib import sha256
from math import ceil

from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert

from ..auth.models import UNKNOWN_PEER, AuthRateLimit
from ..database.base import utc_now
from .models import TrackerUsage

PRODUCTS_PER_USER = 5
PRODUCTS_IN_TOTAL = 60
BOUGHT_PER_USER = 100
FOLLOW_BOUGHT_DAYS = 10    # Many products can be returned for about that long.
CHECK_EVERY_HOURS = 6      # At the soonest. With more products each one waits longer, see check_every().
CHECKS_PER_DAY = 120
CHECK_NOW_PER_DAY = 5
COMPARE_PER_DAY = 10       # Products to look up as the second shop of one that is followed
FULLER_EVERY_DAYS = 3      # One scheduled check in three days asks for the fuller reply instead. Same price, one credit.
FULLER_PER_DAY = 25        # Enough for every product. If that service breaks, this is all it can waste.

# Bright Data gives 5,000 free credits a month and does NOT stop at zero, so we stop early.
BRIGHTDATA_PER_MONTH = 4500
# Anyone can open several accounts, so these count the whole site. The scheduled checks need up to 120.
BRIGHTDATA_PER_DAY = 145
CHECK_NOW_PER_DAY_ALL = 25
SECOND_ASKS_PER_DAY = 10    # When somebody is waiting and the first request is slow
NEW_PRODUCTS_PER_DAY_ALL = 25
NEW_PRODUCTS_PER_DAY = 6           # For one person
NEW_PRODUCTS_UNREACHED = 15        # For everybody together who gets no messages yet. The rest is kept for the others.
UNREACHED_DAYS = 7                 # A product is checked this long for somebody no message can reach.
BRIGHTDATA_CHECK_NOW_UNTIL = 4200  # The rest is kept for the scheduled checks.
BRIGHTDATA_KEEP_FREE = 500         # Also stop when their own counter shows this few left.
# Scrape.do gives 1,000 free checks a month. It refuses at zero, so this only keeps one person from using them all.
SCRAPEDO_PER_MONTH, SCRAPEDO_PER_USER = 950, 100
# SerpApi, for Flipkart, gives 250 a month and also refuses at zero.
SERPAPI_PER_MONTH, SERPAPI_PER_USER = 240, 40
# Of those, what the first look at a new product may use, and what may stand in while Bright Data has no answer.
# At least 450 and 120 are always left for the PIN codes before alerts.
SCRAPEDO_FIRST_PER_MONTH, SCRAPEDO_BACKUP_PER_MONTH, SCRAPEDO_BACKUP_PER_DAY = 300, 200, 25
SERPAPI_FIRST_PER_MONTH, SERPAPI_BACKUP_PER_MONTH, SERPAPI_BACKUP_PER_DAY = 70, 50, 6
SPECS_ASKS_PER_MONTH = 3  # SerpApi, for one product whose specifications Bright Data mixed up. They count as backup checks.
BACKUP_AFTER_HOURS = 10  # One missed check is no reason to use it. Two in a row are, or somebody who is waiting.
# One-time credit, shared by everyone: Clair about 380 PIN checks, ASA about 995.
CLAIR_IN_TOTAL, CLAIR_PER_USER = 350, 30
ASA_IN_TOTAL, ASA_PER_USER = 900, 90

# Brevo gives 300 free emails a day for the whole account, which other projects may share.
MAILS_PER_DAY_ALL = 200
# Each kind has its own part of those, so that none can use up the emails of another.
ALERT_MAILS_PER_DAY_ALL, ALERT_MAILS_PER_DAY = 100, 10
ADDRESS_CHECKS_PER_DAY_ALL, ADDRESS_CHECKS_PER_DAY = 40, 3
PASSWORD_LINKS_PER_DAY_ALL, PASSWORD_LINKS_PER_DAY = 50, 6
PASSWORD_NOTICES_PER_DAY_ALL = 10
# Anybody can type in an address that is not theirs. Until its owner has confirmed it, it gets less.
UNPROVEN_LINKS_PER_DAY_ALL, UNPROVEN_LINKS_PER_DAY = 30, 3
# From one internet connection. A home, a school or a phone company can share one, so these only stop what could
# be somebody else's address, and never signing in or a confirmed address.
MAILS_ASKED_PER_VISITOR = 10
ACCOUNTS_PER_VISITOR = 20

CUTOUTS_PER_DAY = 12  # GitHub gives 2,000 free minutes a month, and one takes about two.
CUTOUT_STARTS_PER_DAY = 15

BOT_MESSAGES_PER_MINUTE = 30  # From one chat. More are ignored.


def check_every(products):
    """Hours between two checks of one product, so that all of them together stay within CHECKS_PER_DAY."""
    return max(CHECK_EVERY_HOURS, ceil(products * 24 / CHECKS_PER_DAY))


def address(email):
    """Names an address in a counter without showing it. A new account for the same address does not start again at 0."""
    return sha256(('counter\0' + email).encode()).hexdigest()[:32]


def take_visitor(session, name, peer, limit):
    """Count one use today for whoever has this internet address. The address itself is not saved."""
    if peer == UNKNOWN_PEER:
        return True  # Everyone would share one counter. The limits for the whole site still hold.
    return take(session, f'{name}:{sha256(("visitor\0" + peer).encode()).hexdigest()[:32]}:{utc_now():%Y-%m-%d}', limit)


def forget(session):
    """Daily counters and sign-in limits that ended long ago. They can still point at a person who has left."""
    before = utc_now() - timedelta(days=2)
    session.execute(delete(TrackerUsage).where(TrackerUsage.name.regexp_match(r':\d{4}-\d\d-\d\d$'),
                                               func.right(TrackerUsage.name, 10) < f'{before:%Y-%m-%d}'))
    session.execute(delete(AuthRateLimit).where(AuthRateLimit.window_started_at < before))


def take(session, name, limit):
    """Count one use unless the limit is reached. Safe when several checks run at once."""
    if limit < 1:
        return False
    statement = insert(TrackerUsage).values(name=name, used=1)
    return session.scalar(statement.on_conflict_do_update(index_elements=[TrackerUsage.name],
        set_={'used': TrackerUsage.used + 1}, where=TrackerUsage.used < limit).returning(TrackerUsage.used)) is not None
