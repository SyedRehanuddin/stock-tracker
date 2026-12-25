"""Minimal, service-independent ASGI application for StockTracker V2."""

try:
    from fastapi import FastAPI
except ModuleNotFoundError as exc:
    raise RuntimeError(
        "StockTracker V2 dependencies are missing "
        f"({exc}). From the V2 root, use your virtual environment's interpreter: "
        "python -m pip install -r backend/requirements.txt"
    ) from exc


from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from .auth.routes import router
from .auth.service import AuthFailure
from .watchlist.routes import router as watchlist_router
from .observations.routes import router as observation_router
from .events.routes import router as event_router
from .notifications.routes import router as notification_router
from .telegram.routes import router as telegram_router
from .settings.routes import router as settings_router
from .browser.routes import router as browser_router
from .browser.middleware import browser_security
from .tracking_reads.routes import router as tracking_read_router
from .tracking_preferences.routes import router as tracking_preference_router
from .tracker.routes import router as tracker_router
from .tracker.bot import router as bot_router
from .tracker.bought import router as bought_router
from .tracker.choice_routes import router as choices_router
from .tracker.compare_routes import router as compare_router
from .tracker.email_routes import router as email_router
from .tracker.sharing import router as sharing_router
from .real_checks.private_routes import router as clair_private_router


def create_app(*, database_settings=None, auth_settings=None, watchlist_settings=None, browser_settings=None,
               tracking_preview=False,clair_private=False,clair_private_ui=False,asa_private=False,recovery_transport=None) -> FastAPI:
    """Construct routes only; never read private settings, connect or create tables."""
    application = FastAPI(title="StockTracker V2")
    application.state.database_settings = database_settings
    application.state.auth_settings = auth_settings
    application.state.watchlist_settings = watchlist_settings
    application.state.browser_settings = browser_settings
    if recovery_transport is not None:
        from .auth.recovery import FictionalRecoverySink
        if (type(recovery_transport) is not FictionalRecoverySink or database_settings is None
                or database_settings.url.database != 'stocktracker_v2_test'
                or database_settings.url.username != 'stocktracker_app'
                or database_settings.url.host not in {'localhost','127.0.0.1','::1'}):
            raise ValueError('Fictional account recovery requires explicit guarded test construction.')
    application.state.recovery_transport = recovery_transport
    # Explicit embedding-only local preview. Never loaded from .env or enabled
    # on the normal exported app; request gates also require HTTPS + loopback.
    application.state.tracking_preview = tracking_preview is True
    application.state.clair_private = clair_private is True and tracking_preview is True
    application.state.asa_private = asa_private is True and tracking_preview is True
    if clair_private_ui is True:
        if not application.state.clair_private:
            raise ValueError('Private Clair UI requires explicit private HTTPS construction')
        from .real_checks.private_ui import install_private_ui
        install_private_ui(application)
    application.include_router(router)
    application.include_router(watchlist_router)
    application.include_router(tracker_router)
    application.include_router(bought_router)
    application.include_router(bot_router)
    application.include_router(email_router)
    application.include_router(choices_router)
    application.include_router(sharing_router)
    application.include_router(compare_router)
    application.include_router(observation_router)
    application.include_router(event_router)
    application.include_router(notification_router)
    application.include_router(telegram_router)
    application.include_router(settings_router)
    application.include_router(browser_router)
    from .auth.recovery_routes import router as recovery_router
    application.include_router(recovery_router)
    from .auth.forgotten import router as forgotten_router
    application.include_router(forgotten_router)
    if application.state.tracking_preview:
        application.include_router(tracking_read_router)
        application.include_router(tracking_preference_router)
    if application.state.clair_private:
        from .notification_delivery.private_routes import router as private_delivery_router
        application.include_router(private_delivery_router)
        application.include_router(clair_private_router)
        from .real_checks.monitoring_routes import router as monitoring_router
        application.include_router(monitoring_router)
        from .real_checks.recurring_routes import router as recurring_router
        application.include_router(recurring_router)
    if application.state.asa_private:
        from .real_checks.asa_routes import router as asa_private_router
        application.include_router(asa_private_router)
    application.middleware('http')(browser_security)

    @application.exception_handler(AuthFailure)
    async def auth_failure(request, error):
        return JSONResponse(status_code=error.status,content={'detail':error.detail},headers=error.headers)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        # FastAPI's default response includes input values, including passwords.
        return JSONResponse(status_code=422,content={'detail':'Invalid request.'})

    @application.middleware('http')
    async def auth_cache_policy(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(('/api/auth','/api/watchlist','/api/tracker','/api/notifications','/api/telegram','/api/settings')):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Pragma'] = 'no-cache'
        return response

    @application.get('/health',status_code=200)
    async def health() -> dict[str,str]:
        """Process liveness without consulting storage or external services."""
        return {"status":"ok","app":"StockTracker V2"}

    return application


app = create_app()
