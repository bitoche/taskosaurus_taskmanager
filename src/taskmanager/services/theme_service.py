"""Чтение и сохранение личных тем оформления."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from taskmanager.core.exceptions import DomainError, EntityNotFoundError
from taskmanager.models import User
from taskmanager.schemas.themes import ThemePreferences


class ThemeRevisionConflict(DomainError):
    """Темы были изменены после загрузки на клиент."""


class ThemeService:
    """Хранит палитры в профиле владельца."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def read(user: User) -> ThemePreferences:
        """Возвращает темы пользователя или начальное состояние."""
        return ThemePreferences.model_validate(user.theme_preferences or {})

    async def save(self, user_id: int, preferences: ThemePreferences) -> ThemePreferences:
        """Сохраняет настройки, если клиент работал с актуальной ревизией."""
        user = await self.session.scalar(
            select(User).where(User.user_id == user_id).with_for_update().execution_options(populate_existing=True)
        )
        if user is None:
            raise EntityNotFoundError("Пользователь", user_id)
        current = self.read(user)
        if current.revision != preferences.revision:
            raise ThemeRevisionConflict("Темы изменились на другом устройстве. Проверьте обновлённый список.")
        saved = preferences.model_copy(update={"revision": current.revision + 1})
        user.theme_preferences = saved.model_dump(mode="json")
        await self.session.flush()
        return saved
