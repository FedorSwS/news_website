"""Точка входа приложения и подключение публичных маршрутов."""

import os
import secrets

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from app.admin import router as admin_router
from app.public import router

# Секрет из окружения сохраняет сессии между перезапусками и процессами.
app = FastAPI(title="News website")
app.add_middleware(SessionMiddleware, secret_key=os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32), same_site="lax", https_only=os.getenv("SESSION_HTTPS_ONLY", "false").lower() == "true")
# Админ-маршруты подключаем раньше публичных, чтобы /admin не перехватывался шаблоном /{locale}.
app.include_router(admin_router)
app.include_router(router)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """Главная по умолчанию ведёт на русский раздел без автоопределения языка."""
    return RedirectResponse("/ru/", status_code=302)
