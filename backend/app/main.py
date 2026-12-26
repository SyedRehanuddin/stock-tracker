"""The API: signing in, the tracker and the Telegram bot. hosted.py puts the website and a front door around it."""

try:
    from fastapi import FastAPI
except ModuleNotFoundError as exc:
    raise RuntimeError(
        "BuyYet dependencies are missing "
        f"({exc}). From the V2 root, use your virtual environment's interpreter: "
        "python -m pip install -r backend/requirements.txt"
    ) from exc


from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from .auth.forgotten import router as forgotten_router
from .auth.routes import router
from .auth.schemas import TOO_COMMON
from .auth.service import AuthFailure
from .browser.routes import router as browser_router
from .browser.middleware import browser_security
from .tracker.routes import router as tracker_router
from .tracker.bot import router as bot_router
from .tracker.bought import router as bought_router
from .tracker.choice_routes import router as choices_router
from .tracker.compare_routes import router as compare_router
from .tracker.cutout_routes import router as cutouts_router
from .tracker.email_routes import router as email_router
from .tracker.sharing import router as sharing_router


def create_app(*, database_settings=None, auth_settings=None, browser_settings=None) -> FastAPI:
    """Construct routes only; never read private settings, connect or create tables."""
    application = FastAPI(title="BuyYet")
    application.state.database_settings = database_settings
    application.state.auth_settings = auth_settings
    application.state.browser_settings = browser_settings
    application.include_router(router)
    application.include_router(tracker_router)
    application.include_router(bought_router)
    application.include_router(bot_router)
    application.include_router(email_router)
    application.include_router(choices_router)
    application.include_router(sharing_router)
    application.include_router(compare_router)
    application.include_router(cutouts_router)
    application.include_router(browser_router)
    application.include_router(forgotten_router)
    application.middleware('http')(browser_security)

    @application.exception_handler(AuthFailure)
    async def auth_failure(request, error):
        return JSONResponse(status_code=error.status,content={'detail':error.detail},headers=error.headers)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        # FastAPI's default response includes input values, including passwords.
        common = any(one['type'] == 'common_password' for one in error.errors())
        return JSONResponse(status_code=422,content={'detail':TOO_COMMON if common else 'Invalid request.'})

    @application.get('/health',status_code=200)
    async def health() -> dict[str,str]:
        """Process liveness without consulting storage or external services."""
        return {"status":"ok","app":"BuyYet"}

    return application


app = create_app()
