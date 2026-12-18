"""Добавляет закрепление и повторы задач."""

import sqlalchemy as sa

from alembic import op

revision = "0004_task_planning"
down_revision = "0003_user_themes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Расширяет таблицу задач с безопасными значениями для существующих строк."""
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("task")}
    columns = (
        sa.Column("is_pinned", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("repeat_interval", sa.String(7), nullable=True),
        sa.Column("repeat_day", sa.Integer(), nullable=True),
        sa.Column("repeat_generated", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    for column in columns:
        if column.name not in existing:
            op.add_column("task", column)


def downgrade() -> None:
    """Удаляет параметры планирования."""
    for name in ("repeat_generated", "repeat_day", "repeat_interval", "is_pinned"):
        op.drop_column("task", name)
