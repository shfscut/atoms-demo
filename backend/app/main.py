import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from starlette.staticfiles import StaticFiles

from app import api
from app.agents.alex import run_alex
from app.agents.emma import run_emma
from app.agents.tina import run_tina
from app.agents.trace import delete_old_daily
from app.builder import break_app, build
from app.db import create_tables, session_factory
from app.limits import LimitReached
from app.runs.manager import CannotBreak, NothingToRetry, ProjectBusy, RunManager
from app.runs.restore import CannotRestore
from app.seed import seed_examples
from app.session import IsExample, NotFound

log = logging.getLogger(__name__)

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class _Assets(StaticFiles):
    """Built files. Their names contain a hash of the content, so browsers may keep them forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


@asynccontextmanager
async def _lifespan(app: FastAPI):
    await create_tables()
    async with session_factory()() as db:
        await seed_examples(db)
    await app.state.manager.recover()
    cleaning = asyncio.create_task(delete_old_daily())
    yield
    cleaning.cancel()
    await app.state.manager.close()


def create_app(manager: RunManager | None = None) -> FastAPI:
    app = FastAPI(title="Atoms Demo", lifespan=_lifespan)
    app.state.manager = manager or RunManager(
        run_alex=run_alex, run_emma=run_emma, run_tina=run_tina, build=build, break_app=break_app
    )
    app.include_router(api.router)

    @app.exception_handler(NotFound)
    async def not_found(request: Request, error: NotFound):
        return _error(404, "not_found", "找不到这个项目")

    @app.exception_handler(IsExample)
    async def is_example(request: Request, error: IsExample):
        return _error(409, "example", "示例不能直接修改，请先复制一份")

    @app.exception_handler(ProjectBusy)
    async def busy(request: Request, error: ProjectBusy):
        return _error(409, "busy", "有任务正在进行，请等它完成或先停止")

    @app.exception_handler(CannotBreak)
    async def cannot_break(request: Request, error: CannotBreak):
        return _error(409, "cannot_break", "这个应用暂时没法弄坏")

    @app.exception_handler(CannotRestore)
    async def cannot_restore(request: Request, error: CannotRestore):
        return _error(409, "cannot_restore", "只能恢复运行正常的版本")

    @app.exception_handler(NothingToRetry)
    async def nothing_to_retry(request: Request, error: NothingToRetry):
        return _error(409, "nothing_to_retry", "没有可以重试的失败")

    @app.exception_handler(LimitReached)
    async def limit(request: Request, error: LimitReached):
        return _error(429, "limit", str(error))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        about_prompt = any({"prompt", "content"} & set(e["loc"]) for e in error.errors())
        return _error(422, "invalid", "请输入 1 到 2000 字的需求" if about_prompt else "请求格式不正确")

    @app.get("/healthz")
    async def healthz():
        try:
            async with session_factory()() as db:
                await db.execute(text("SELECT 1"))
        except Exception:
            log.exception("The database is not reachable")
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        return {"status": "ok"}

    @app.api_route("/api", include_in_schema=False)
    @app.api_route("/api/{path:path}", include_in_schema=False)
    async def unknown_api(path: str = ""):
        return _error(404, "not_found", "没有这个接口")

    if DIST.is_dir():
        app.mount("/assets", _Assets(directory=DIST / "assets"))

        @app.get("/{path:path}", include_in_schema=False)
        async def page(path: str):
            # The page itself decides what to show for its address.
            return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
