"""Добавляет настройки тем в профили пользователей."""

import sqlalchemy as sa

from alembic import op

revision = "0003_user_themes"
down_revision = "0002_multi_user"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет поле, если оно ещё не создано при старте приложения."""
    columns = sa.inspect(op.get_bind()).get_columns("users")
    if not any(column["name"] == "theme_preferences" for column in columns):
        op.add_column("users", sa.Column("theme_preferences", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Удаляет поле настроек тем."""
    op.drop_column("users", "theme_preferences")
