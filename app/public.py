"""Локализованные публичные страницы, подписка и RSS-ленты."""

import json
import secrets
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import quote
from xml.etree.ElementTree import Element, SubElement, tostring

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import BASE_DIR, CONTACT_EMAIL, SUPPORTED_LOCALES
from app.database import get_db
from app.models import Article, Category, Subscriber, Translation

router = APIRouter()
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))

# Тексты интерфейса хранятся отдельно от переводов публикаций в базе.
TEXTS = {
    "ru": {"site": "Новости организации", "home": "Новости", "about": "Об организации", "rss": "RSS", "search": "Поиск", "search_placeholder": "Ключевые слова", "category": "Рубрика", "all_categories": "Все рубрики", "date": "Дата публикации", "apply": "Применить", "empty": "Новости не найдены.", "subscribe": "Подписаться на новости", "email": "Электронная почта", "subscribe_button": "Подписаться", "subscribed": "Спасибо! Подписка оформлена.", "invalid_email": "Введите корректный адрес электронной почты.", "already_subscribed": "Этот адрес уже подписан.", "read_more": "Читать далее", "share": "Поделиться", "author": "Автор", "mission": "Мы объединяем людей и поддерживаем общественные инициативы.", "contacts": "Контакты", "contact_text": "Свяжитесь с нами по электронной почте:", "description": "Новости и инициативы общественной организации", "back": "К новостям", "skip_to_content": "Перейти к содержимому", "menu": "Открыть меню"},
    "en": {"site": "Organisation news", "home": "News", "about": "About us", "rss": "RSS", "search": "Search", "search_placeholder": "Keywords", "category": "Category", "all_categories": "All categories", "date": "Publication date", "apply": "Apply", "empty": "No news found.", "subscribe": "Subscribe to news", "email": "Email address", "subscribe_button": "Subscribe", "subscribed": "Thank you! You are subscribed.", "invalid_email": "Enter a valid email address.", "already_subscribed": "This address is already subscribed.", "read_more": "Read more", "share": "Share", "author": "Author", "mission": "We bring people together and support community initiatives.", "contacts": "Contact", "contact_text": "Contact us by email:", "description": "News and initiatives from our community organisation", "back": "Back to news", "skip_to_content": "Skip to content", "menu": "Open menu"},
    "de": {"site": "Nachrichten der Organisation", "home": "Nachrichten", "about": "Über uns", "rss": "RSS", "search": "Suche", "search_placeholder": "Suchbegriffe", "category": "Kategorie", "all_categories": "Alle Kategorien", "date": "Veröffentlichungsdatum", "apply": "Anwenden", "empty": "Keine Nachrichten gefunden.", "subscribe": "Nachrichten abonnieren", "email": "E-Mail-Adresse", "subscribe_button": "Abonnieren", "subscribed": "Vielen Dank! Sie haben sich angemeldet.", "invalid_email": "Bitte geben Sie eine gültige E-Mail-Adresse ein.", "already_subscribed": "Diese Adresse ist bereits angemeldet.", "read_more": "Weiterlesen", "share": "Teilen", "author": "Autor", "mission": "Wir bringen Menschen zusammen und unterstützen gesellschaftliche Initiativen.", "contacts": "Kontakt", "contact_text": "Kontaktieren Sie uns per E-Mail:", "description": "Nachrichten und Initiativen unserer Organisation", "back": "Zurück zu den Nachrichten", "skip_to_content": "Zum Inhalt springen", "menu": "Menü öffnen"},
}


def check_locale(locale: str) -> None:
    """Не допускаем неизвестные языки в запросах и ссылках."""
    if locale not in SUPPORTED_LOCALES:
        raise HTTPException(status_code=404)


def context(request: Request, locale: str, path: str = "", languages=SUPPORTED_LOCALES, **extra):
    """Подготовить общие метаданные и токен для шаблонов."""
    check_locale(locale)
    token = request.session.setdefault("csrf_token", secrets.token_urlsafe(32))
    root = str(request.base_url).rstrip("/")
    urls = [(language, f"/{language}/{path}") for language in languages]
    return {"request": request, "locale": locale, "text": TEXTS[locale], "locales": urls,
            "alternates": [(lang, root + url) for lang, url in urls],
            "canonical": root + f"/{locale}/{path}", "title": TEXTS[locale]["site"],
            "description": TEXTS[locale]["description"], "csrf_token": token, **extra}


def published_query(locale: str):
    """Выбирать только опубликованные статьи с переводом на нужный язык."""
    return (select(Article, Translation).join(Translation)
            .where(Article.status == "published", Article.published_at.is_not(None), Translation.locale == locale)
            .options(joinedload(Article.category), joinedload(Article.author)))


@router.get("/{locale}/", response_class=HTMLResponse, name="home")
def home(request: Request, locale: str, q: str = "", category: str = "", date: str = "", db: Session = Depends(get_db)):
    check_locale(locale)
    if len(q) > 200 or len(category) > 100:
        raise HTTPException(status_code=422, detail="Invalid filter")
    query = published_query(locale)
    # Каждый поисковый термин должен встречаться в одном из полей перевода.
    for word in q.split():
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.where(Translation.title.ilike(pattern, escape="\\") | Translation.summary.ilike(pattern, escape="\\") | Translation.content.ilike(pattern, escape="\\"))
    if category:
        query = query.join(Category).where(Category.slug == category)
    if date:
        try:
            day = __import__("datetime").date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid date")
        start = datetime.combine(day, time.min, tzinfo=timezone.utc)
        query = query.where(Article.published_at >= start, Article.published_at < start + timedelta(days=1))
    items = db.execute(query.order_by(Article.published_at.desc(), Article.id.desc())).all()
    categories = db.scalars(select(Category).order_by(Category.slug)).all()
    message = request.session.pop("message", None)
    error = request.session.pop("error", None)
    return templates.TemplateResponse(request=request, name="index.html", context=context(request, locale, items=items, categories=categories, filters={"q": q, "category": category, "date": date}, message=message, error=error))


@router.get("/{locale}/articles/{article_id}", response_class=HTMLResponse)
def article_page(request: Request, locale: str, article_id: int, db: Session = Depends(get_db)):
    check_locale(locale)
    result = db.execute(published_query(locale).where(Article.id == article_id)).first()
    if result is None:
        raise HTTPException(status_code=404)
    article, translation = result
    languages = db.scalars(select(Translation.locale).where(Translation.article_id == article.id)).all()
    path = f"articles/{article.id}"
    canonical = str(request.base_url).rstrip("/") + f"/{locale}/{path}"
    # JSON-LD экранирует HTML-разметку, чтобы текст статьи не закрыл script.
    schema = {"@context": "https://schema.org", "@type": "NewsArticle", "headline": translation.title,
              "description": translation.meta_description, "datePublished": article.published_at.isoformat(),
              "author": {"@type": "Person", "name": article.author.name}, "inLanguage": locale,
              "mainEntityOfPage": canonical}
    if article.image_url and article.image_url.startswith(("https://", "http://")):
        schema["image"] = article.image_url
    schema_json = json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    ctx = context(request, locale, path, languages, article=article, translation=translation, schema_json=schema_json, share_url=quote(canonical, safe=""))
    ctx.update(title=translation.title, description=translation.meta_description)
    return templates.TemplateResponse(request=request, name="article.html", context=ctx)


@router.get("/{locale}/about", response_class=HTMLResponse)
def about(request: Request, locale: str):
    ctx = context(request, locale, "about", contact_email=CONTACT_EMAIL)
    ctx["title"] = ctx["text"]["about"]
    return templates.TemplateResponse(request=request, name="about.html", context=ctx)


@router.post("/{locale}/subscribe")
def subscribe(request: Request, locale: str, email: str = Form(...), csrf_token: str = Form(...), db: Session = Depends(get_db)):
    check_locale(locale)
    expected = request.session.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    try:
        normalized = validate_email(email.strip(), check_deliverability=False).normalized
        if len(normalized) > 254:
            raise EmailNotValidError("Email too long")
    except EmailNotValidError:
        request.session["error"] = TEXTS[locale]["invalid_email"]
    else:
        # Уникальность адреса проверяется базой также при одновременных запросах.
        try:
            db.add(Subscriber(email=normalized, locale=locale))
            db.commit()
            request.session["message"] = TEXTS[locale]["subscribed"]
        except IntegrityError:
            db.rollback()
            request.session["error"] = TEXTS[locale]["already_subscribed"]
    return RedirectResponse(f"/{locale}/", status_code=303)


@router.get("/{locale}/rss.xml")
def rss(request: Request, locale: str, db: Session = Depends(get_db)):
    check_locale(locale)
    root = str(request.base_url).rstrip("/")
    feed = Element("rss", version="2.0")
    channel = SubElement(feed, "channel")
    for key, value in (("title", TEXTS[locale]["site"]), ("link", f"{root}/{locale}/"), ("description", TEXTS[locale]["description"]), ("language", locale)):
        SubElement(channel, key).text = value
    # XML-библиотека самостоятельно экранирует все пользовательские данные.
    for article, translation in db.execute(published_query(locale).order_by(Article.published_at.desc(), Article.id.desc())).all():
        item = SubElement(channel, "item")
        link = f"{root}/{locale}/articles/{article.id}"
        published = article.published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        for key, value in (("title", translation.title), ("link", link), ("guid", link), ("description", translation.summary), ("pubDate", format_datetime(published))):
            SubElement(item, key).text = value
    return Response(tostring(feed, encoding="utf-8", xml_declaration=True), media_type="application/rss+xml")
