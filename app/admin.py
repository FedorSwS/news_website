"""Административный интерфейс, редакционный workflow, RBAC и аудит."""

import re
import secrets
from urllib.parse import urlparse
import time
import bcrypt
from deep_translator import GoogleTranslator, MyMemoryTranslator
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import BASE_DIR, SUPPORTED_LOCALES
from app.database import get_db
from app.models import Article, AuditLog, Category, Role, Translation, User, utcnow

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates" / "admin"))
STATUSES = ("draft", "review", "approved", "published")

# Labels for the editorial interface; article content itself lives in the DB.
ADMIN_TEXTS = {
    "ru": {"brand": "Управление новостями", "news": "Новости", "categories": "Рубрики", "users": "Пользователи", "audit": "Журнал действий", "out": "Выход", "in": "Вход", "login": "Войти", "title": "Заголовок", "content": "Текст", "category": "Рубрика", "image": "URL изображения", "save": "Сохранить", "submit": "На проверку", "add": "Добавить", "delete": "Удалить", "status": "Статус", "author": "Автор", "created": "Создана", "actions": "Действия", "publish": "Опубликовать", "approve": "Утвердить", "return": "На доработку", "translation": "Переводы", "language": "Язык", "action": "Действие", "user": "Пользователь", "time": "Время", "email": "Электронная почта", "password": "Пароль", "slug": "Slug", "name": "Название", "role": "Роль", "no_articles": "Статей пока нет."},
    "en": {"brand": "News management", "news": "News", "categories": "Categories", "users": "Users", "audit": "Audit log", "out": "Log out", "in": "Log in", "login": "Sign in", "title": "Title", "content": "Content", "category": "Category", "image": "Image URL", "save": "Save", "submit": "Submit for review", "add": "Add", "delete": "Delete", "status": "Status", "author": "Author", "created": "Created", "actions": "Actions", "publish": "Publish", "approve": "Approve", "return": "Return for edits", "translation": "Translations", "language": "Language", "action": "Action", "user": "User", "time": "Time", "email": "Email", "password": "Password", "slug": "Slug", "name": "Name", "role": "Role", "no_articles": "No articles yet."},
    "de": {"brand": "Nachrichtenverwaltung", "news": "Nachrichten", "categories": "Kategorien", "users": "Benutzer", "audit": "Aktionsprotokoll", "out": "Abmelden", "in": "Anmelden", "login": "Anmelden", "title": "Titel", "content": "Inhalt", "category": "Kategorie", "image": "Bild-URL", "save": "Speichern", "submit": "Zur Prüfung", "add": "Hinzufügen", "delete": "Löschen", "status": "Status", "author": "Autor", "created": "Erstellt", "actions": "Aktionen", "publish": "Veröffentlichen", "approve": "Genehmigen", "return": "Zurückgeben", "translation": "Übersetzungen", "language": "Sprache", "action": "Aktion", "user": "Benutzer", "time": "Zeit", "email": "E-Mail", "password": "Passwort", "slug": "Slug", "name": "Name", "role": "Rolle", "no_articles": "Noch keine Artikel.", "source_language": "Ausgangssprache", "auto_translate": "Automatisch in leere Spalten übersetzen"},
}

# Human names of interface languages, used by the article forms.
LOCALE_NAMES = {"ru": "русский", "en": "английский", "de": "немецкий"}


# Session identity is always resolved against the current database role.
def current_user(request: Request, db: Session) -> User:
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if isinstance(user_id, int) else None
    if user is None:
        request.session.pop("user_id", None)
        raise HTTPException(status_code=401, detail="Войдите в панель управления.")
    return user


def require(user: User, permission: str) -> None:
    if permission not in user.role.permissions:
        raise HTTPException(status_code=403, detail="Недостаточно прав для этого действия.")


def csrf(request: Request, supplied: str) -> None:
    expected = request.session.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="Недействительный CSRF-токен.")


def audit(db: Session, user: User, action: str, target: str, target_id: int) -> None:
    db.add(AuditLog(user_id=user.id, action=action, target_type=target, target_id=target_id))


def clean(value: str, label: str, limit: int, required: bool = True) -> str:
    value = value.strip()
    if (required and not value) or len(value) > limit:
        raise HTTPException(status_code=422, detail=f"Проверьте поле «{label}» (максимум {limit} символов).")
    return value


def flash(request: Request, message: str) -> RedirectResponse:
    """Stores a one-time notice in the session and returns to the dashboard."""
    request.session["flash"] = message
    return RedirectResponse("/admin/", status_code=303)


def machine_translate(text: str, source: str, target: str) -> str:
    """Runs one string through Google Translate, keeping empty fields untouched."""
    if not text.strip():
        return text
    return GoogleTranslator(source=source, target=target).translate(text) or ""


def page(request: Request, db: Session, user: User | None = None, error: str = ""):
    if user is None:
        user = current_user(request, db)
    # A notice saved by flash() is shown once and then dropped from the session.
    error = error or request.session.pop("flash", "")
    articles = db.scalars(select(Article).options(joinedload(Article.author), joinedload(Article.category), joinedload(Article.translations)).order_by(Article.created_at.desc())).unique().all()
    categories = db.scalars(select(Category).order_by(Category.slug)).all() if "manage_categories" in user.role.permissions or "create_articles" in user.role.permissions else []
    context = {"request": request, "user": user, "csrf_token": request.session.setdefault("csrf_token", secrets.token_urlsafe(32)), "articles": articles, "categories": categories, "locales": SUPPORTED_LOCALES, "error": error, "roles": [], "users": [], "audit_logs": []}
    if "manage_users" in user.role.permissions:
        context["users"] = db.scalars(select(User).options(joinedload(User.role)).order_by(User.name)).all()
        context["roles"] = db.scalars(select(Role).order_by(Role.name)).all()
    if "view_audit" in user.role.permissions:
        context["audit_logs"] = db.scalars(select(AuditLog).options(joinedload(AuditLog.user)).order_by(AuditLog.timestamp.desc()).limit(100)).all()
    return templates.TemplateResponse(request=request, name="dashboard.html", context=context)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "csrf_token": request.session.setdefault("csrf_token", secrets.token_urlsafe(32))})


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    email = clean(email, "электронная почта", 254).lower()
    user = db.scalar(select(User).where(User.email == email))
    # bcrypt truncates after 72 bytes; reject longer inputs consistently.
    valid_password = len(password.encode("utf-8")) <= 72 and bool(user) and bcrypt.checkpw(password.encode("utf-8"), user.password_hash.encode("utf-8"))
    if not valid_password:
        return RedirectResponse("/admin/login?error=1", status_code=303)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    return RedirectResponse("/admin/", status_code=303)


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form(...)):
    csrf(request, csrf_token)
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    try:
        return page(request, db)
    except HTTPException as exc:
        if exc.status_code == 401:
            return RedirectResponse("/admin/login", status_code=303)
        raise


@router.post("/articles/save")
def save_article(request: Request, article_id: int = Form(0), category_id: int = Form(...), title: str = Form(...), content: str = Form(...), image_url: str = Form(""), source_locale: str = Form("ru"), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "create_articles" if article_id == 0 else "edit_own_articles")
    # The author chooses which supported language the draft is written in.
    if source_locale not in SUPPORTED_LOCALES:
        raise HTTPException(status_code=422, detail="Выберите язык ru, en или de.")
    title, content = clean(title, "заголовок", 250), clean(content, "текст", 100000)
    image_url = clean(image_url, "URL изображения", 2048, required=False)
    if image_url:
        parsed = urlparse(image_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise HTTPException(status_code=422, detail="URL изображения должен начинаться с http:// или https://.")
    category = db.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=422, detail="Выберите существующую рубрику.")
    article = db.get(Article, article_id) if article_id else None
    if article_id and (article is None or article.author_id != user.id or article.status not in ("draft")):
        raise HTTPException(status_code=404, detail="Статья недоступна для редактирования.")
    if article is None:
        article = Article(author_id=user.id, status="draft", category_id=category.id)
        db.add(article)
        db.flush()
    article.category_id, article.image_url = category.id, image_url or None
    translation = db.scalar(select(Translation).where(Translation.article_id == article.id, Translation.locale == source_locale))
    if translation is None:
        translation = Translation(article_id=article.id, locale=source_locale, title=title, summary=content[:1000], content=content, meta_description=content[:320])
        db.add(translation)
    else:
        translation.title, translation.summary, translation.content, translation.meta_description = title, content[:1000], content, content[:320]
    audit(db, user, "article_created" if article_id == 0 else "article_updated", "Article", article.id)
    db.commit()
    return RedirectResponse("/admin/", status_code=303)


@router.post("/articles/{article_id}/submit")
def submit_article(article_id: int, request: Request, csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "submit_articles")
    article = db.get(Article, article_id)
    if article is None or article.author_id != user.id or article.status != "draft":
        raise HTTPException(status_code=409, detail="На проверку можно отправить только свой черновик.")
    if not db.scalar(select(Translation.id).where(Translation.article_id == article.id)):
        raise HTTPException(status_code=422, detail="Сначала заполните русскую версию статьи.")
    article.status = "review"
    audit(db, user, "article_submitted", "Article", article.id)
    db.commit()
    return RedirectResponse("/admin/", status_code=303)


@router.post("/articles/{article_id}/translation")
def save_translation(article_id: int, request: Request, locale: str = Form(...), title: str = Form(...), summary: str = Form(...), content: str = Form(...), meta_description: str = Form(...), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "edit_translations")
    if locale not in SUPPORTED_LOCALES:
        raise HTTPException(status_code=422, detail="Выберите язык ru, en или de.")
    article = db.get(Article, article_id)
    if article is None or article.status == "draft":
        raise HTTPException(status_code=404, detail="Статья не найдена или ещё не отправлена на проверку.")
    fields = (clean(title, "заголовок", 250), clean(summary, "краткое описание", 5000), clean(content, "текст", 100000), clean(meta_description, "meta description", 320))
    translation = db.scalar(select(Translation).where(Translation.article_id == article.id, Translation.locale == locale))
    if translation is None:
        db.add(Translation(article_id=article.id, locale=locale, title=fields[0], summary=fields[1], content=fields[2], meta_description=fields[3]))
    else:
        translation.title, translation.summary, translation.content, translation.meta_description = fields
    audit(db, user, f"translation_saved_{locale}", "Article", article.id)
    db.commit()
    return RedirectResponse("/admin/", status_code=303)

@router.post("/articles/{article_id}/auto-translate")
def auto_translate_article(article_id: int, request: Request, csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "edit_translations")
    article = db.get(Article, article_id)
    if article is None or article.status == "draft":
        raise HTTPException(status_code=404, detail="Статья не найдена или ещё в черновиках.")
    existing = {t.locale: t for t in article.translations}
    if not existing:
        raise HTTPException(status_code=422, detail="Нет исходного текста для перевода.")
    source_locale = "ru" if "ru" in existing else next(iter(existing))
    src = existing[source_locale]
    locale_map = {"ru": "ru-RU", "en": "en-GB", "de": "de-DE"}
    try:
        joined_source = f"{src.title}\n|||\n{src.content}"
        for loc in SUPPORTED_LOCALES:
            if loc not in existing:
                raw = MyMemoryTranslator(
                    source=locale_map[source_locale],
                    target=locale_map[loc]
                ).translate(joined_source) or ""
                if "|||" in raw:
                    tr_title, tr_content = [part.strip() for part in raw.split("|||", 1)]
                else:
                    tr_title, tr_content = raw[:250].strip(), raw.strip()
                db.add(Translation(
                    article_id=article.id,
                    locale=loc,
                    title=tr_title[:250],
                    summary=tr_content[:1000],
                    content=tr_content,
                    meta_description=tr_content[:320],
                ))
        audit(db, user, f"auto_translated_from_{source_locale}", "Article", article.id)
        db.commit()
    except Exception as exc:
        db.rollback()
        return flash(request, f"Ошибка сервиса автоперевода: {exc}")
    return RedirectResponse("/admin/", status_code=303)



@router.post("/articles/{article_id}/status")
def change_status(article_id: int, request: Request, status: str = Form(...), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "review_articles")
    if status not in ("draft", "approved", "published"):
        raise HTTPException(status_code=422, detail="Недопустимый статус статьи.")
    article = db.get(Article, article_id)
    if article is None or article.status not in ("review", "approved"):
        raise HTTPException(status_code=409, detail="Можно модерировать только статьи на проверке или утверждённые.")
    if status in ("approved", "published"):
        locales = set(db.scalars(select(Translation.locale).where(Translation.article_id == article.id)).all())
        if not locales:
            raise HTTPException(status_code=422, detail="Добавьте хотя бы одну версию статьи перед утверждением.")
    article.status = status
    article.published_at = utcnow() if status == "published" else None
    audit(db, user, f"article_status_{status}", "Article", article.id)
    db.commit()
    return RedirectResponse("/admin/", status_code=303)


@router.post("/categories")
def add_category(request: Request, slug: str = Form(...), name_ru: str = Form(...), name_en: str = Form(...), name_de: str = Form(""), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "manage_categories")
    slug = clean(slug, "slug", 100).lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise HTTPException(status_code=422, detail="Slug должен содержать латинские буквы, цифры и дефисы.")
    category = Category(slug=slug, name_ru=clean(name_ru, "название RU", 150), name_en=clean(name_en, "название EN", 150), name_de=clean(name_de, "название DE", 150, required=False) or None)
    db.add(category)
    try:
        db.flush()
        audit(db, user, "category_created", "Category", category.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такая рубрика уже существует.")
    return RedirectResponse("/admin/", status_code=303)


@router.post("/categories/{category_id}/delete")
def delete_category(category_id: int, request: Request, csrf_token: str = Form(...), db: Session = Depends(get_db)):
    csrf(request, csrf_token)
    user = current_user(request, db)
    require(user, "manage_categories")
    category = db.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Рубрика не найдена.")
    if category.articles:
        raise HTTPException(status_code=409, detail="Нельзя удалить рубрику, используемую статьями.")
    audit(db, user, "category_deleted", "Category", category.id)
    db.delete(category)
    db.commit()
    return RedirectResponse("/admin/", status_code=303)
