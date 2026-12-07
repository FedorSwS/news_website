"""Создание локальной схемы и демонстрационных данных; повторный запуск безопасен."""

import bcrypt
from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import Article, Category, Role, Translation, User, utcnow

# Демонстрационные пароли предназначены только для локальной разработки.
PASSWORD = "demo12345"
ROLES = {
    "Admin": ["manage_users", "manage_categories", "manage_languages", "view_audit", "manage_articles"],
    "Editor": ["review_articles", "publish_articles"],
    "Author": ["create_articles", "edit_own_articles", "submit_articles"],
    "Translator": ["edit_translations"],
    "Reader": ["read_articles"],
}
CATEGORIES = [
    ("community", "Общество", "Community", "Gesellschaft"),
    ("events", "События", "Events", "Veranstaltungen"),
]
NEWS = [
    ("community", "Общественная встреча", "Жители встретились для обсуждения инициатив.", "Community meeting", "Residents met to discuss local initiatives."),
    ("events", "День добровольца", "Организация приглашает участников на день добровольца.", "Volunteer day", "The organisation invites participants to volunteer day."),
]


def seed() -> None:
    """Добавить отсутствующие роли, аккаунты, рубрики и публикации."""
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as db:
        roles = {}
        for name, permissions in ROLES.items():
            role = db.scalar(select(Role).where(Role.name == name))
            if role is None:
                role = Role(name=name, permissions=permissions)
                db.add(role)
            roles[name] = role
        db.flush()

        # Существующие аккаунты и их пароли не перезаписываются.
        for name, role in roles.items():
            email = f"{name.lower()}@example.com"
            if db.scalar(select(User).where(User.email == email)) is None:
                hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt()).decode()
                db.add(User(name=name, email=email, password_hash=hashed, role=role))
        db.flush()
        author = db.scalar(select(User).where(User.email == "author@example.com"))

        categories = {}
        for slug, ru, en, de in CATEGORIES:
            category = db.scalar(select(Category).where(Category.slug == slug))
            if category is None:
                category = Category(slug=slug, name_ru=ru, name_en=en, name_de=de)
                db.add(category)
            categories[slug] = category
        db.flush()

        # Названия служат ключами только для демонстрационных публикаций.
        for slug, title_ru, text_ru, title_en, text_en in NEWS:
            existing = db.scalar(select(Translation.id).where(Translation.locale == "ru", Translation.title == title_ru))
            if existing is not None:
                continue
            article = Article(category=categories[slug], author=author, status="published", published_at=utcnow())
            for locale, title, text in (("ru", title_ru, text_ru), ("en", title_en, text_en)):
                article.translations.append(Translation(locale=locale, title=title, summary=text, content=text, meta_description=text))
            db.add(article)


if __name__ == "__main__":
    seed()
    print("Демонстрационные данные готовы.")
