"""Event-time INTERNAL policy, distinct from future verified channel consent."""


def eligible(account_status,subscription_status,*,notifications_enabled=True,paused=False):
    return (account_status=='ACTIVE' and subscription_status=='ACTIVE'
        and notifications_enabled is True and paused is False)
