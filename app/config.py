"""Настройки приложения и расположение локальной базы данных."""

import os
from pathlib import Path

# По умолчанию база находится в корне проекта независимо от рабочей папки.
BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'news.db').as_posix()}")
SUPPORTED_LOCALES = ("ru", "en", "de")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "")
