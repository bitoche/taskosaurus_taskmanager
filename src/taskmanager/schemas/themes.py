"""Контракт личных тем оформления."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Preset = Literal["solarized-light", "monokai", "nord", "solarized-dark"]
ThemeId = Preset | UUID


class ThemeColors(BaseModel):
    """Цвета для палитры пользовательской темы."""

    model_config = ConfigDict(extra="forbid")

    background: HexColor
    surface: HexColor
    text: HexColor
    accent: HexColor
    spotlight: HexColor


class CustomTheme(BaseModel):
    """Именованная тема с базовым режимом компонентов браузера."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: UUID
    name: str = Field(min_length=1, max_length=48)
    mode: Literal["light", "dark"]
    colors: ThemeColors


class ThemePreferences(BaseModel):
    """Личные темы и ревизия для сохранения с разных устройств."""

    model_config = ConfigDict(extra="forbid")

    revision: int = Field(default=0, ge=0)
    active_theme: ThemeId | None = None
    custom_themes: list[CustomTheme] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_theme_ids(self) -> "ThemePreferences":
        ids = {theme.id for theme in self.custom_themes}
        if len(ids) != len(self.custom_themes):
            raise ValueError("Идентификаторы тем должны быть уникальными")
        if isinstance(self.active_theme, UUID) and self.active_theme not in ids:
            raise ValueError("Выбранная тема должна быть в списке тем")
        return self
