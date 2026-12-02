import logging, json, sys
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from . import cache
from .api import router
from .api_ext import router as ext_router
from .auth import hash_password
from .common import DomainError
from .config import settings
from .db import Base, SessionLocal, engine
from .models import Student


class JsonFormatter(logging.Formatter):
    def format(self, r):
        return json.dumps({"ts": self.formatTime(r), "level": r.levelname, "logger": r.name, "msg": r.getMessage()})


def setup_logging():
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[h], force=True)


def init_db():
    if settings.auto_create_tables:       # dev/test convenience; production uses `alembic upgrade head`
        Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if not db.scalar(select(Student).where(Student.email == settings.admin_email)):
            try:
                db.add(Student(email=settings.admin_email, name="Admin", role="admin",
                               password_hash=hash_password(settings.admin_password)))
                db.commit()
            except IntegrityError:        # another replica seeded it first
                db.rollback()


def create_app() -> FastAPI:
    setup_logging()
    app = FastAPI(title="RealTimeScheduler", version="2.0.0",
                  description="Fairness-aware lab, seat and GPU scheduling. All /api routes need a Bearer token "
                              "from /api/auth/login except register/login.")
    cache.install_publish_hooks()
    app.include_router(router)
    app.include_router(ext_router)

    @app.on_event("startup")
    def _startup():
        init_db()

    @app.exception_handler(DomainError)
    async def _de(request, exc):
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.get("/health")
    def health():
        with SessionLocal() as db:
            db.execute(text("select 1"))
        return {"status": "ok", "redis": cache.status()}

    dist = Path(settings.frontend_dist) if settings.frontend_dist else None
    if dist and dist.is_dir():            # optional: serve the built React app from the API process
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


app = create_app()
