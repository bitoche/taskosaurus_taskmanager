"""Добавляет пользовательские шаблоны задач."""

import sqlalchemy as sa

from alembic import op

revision = "0006_task_templates"
down_revision = "0005_lazy_repeats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создаёт хранилище шаблонов."""
    if sa.inspect(op.get_bind()).has_table("task_template"):
        return
    op.create_table(
        "task_template",
        sa.Column("template_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("link_to_taskmanager", sa.String(500)),
        sa.Column("task_priority_id", sa.Integer, sa.ForeignKey("task_priority.priority_id", ondelete="SET NULL")),
        sa.Column("tag_ids", sa.JSON, nullable=False),
    )
    op.create_index("ix_task_template_user_id", "task_template", ["user_id"])


def downgrade() -> None:
    """Удаляет таблицу шаблонов."""
    op.drop_table("task_template")
