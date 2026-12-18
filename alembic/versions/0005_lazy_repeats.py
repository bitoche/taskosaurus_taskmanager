"""Выделяет шаблоны повторений и материализованные даты."""

from calendar import monthrange
from datetime import timedelta
from uuid import uuid4

import sqlalchemy as sa

from alembic import op

revision = "0005_lazy_repeats"
down_revision = "0004_task_planning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Сохраняет существующие задачи и связывает однозначно узнаваемые старые копии."""
    bind = op.get_bind()
    series = op.create_table(
        "task_repeat_series",
        sa.Column("series_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("anchor_date", sa.Date, nullable=False),
        sa.Column("anchor_day", sa.Integer, nullable=False),
        sa.Column("repeat_interval", sa.String(7)),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("link_to_taskmanager", sa.String(500)),
        sa.Column("task_priority_id", sa.Integer, sa.ForeignKey("task_priority.priority_id", ondelete="SET NULL")),
        sa.Column("tag_ids", sa.JSON, nullable=False),
        sa.Column("skipped_dates", sa.JSON, nullable=False),
    )
    op.create_index("ix_task_repeat_series_user_id", "task_repeat_series", ["user_id"])
    if bind.dialect.name == "sqlite":
        op.execute(
            "ALTER TABLE task ADD COLUMN repeat_series_id VARCHAR(36) "
            "REFERENCES task_repeat_series(series_id) ON DELETE SET NULL"
        )
    else:
        op.add_column(
            "task",
            sa.Column(
                "repeat_series_id", sa.String(36), sa.ForeignKey("task_repeat_series.series_id", ondelete="SET NULL")
            ),
        )
    op.add_column("task", sa.Column("repeat_occurrence_date", sa.Date))
    op.create_index("uq_task_repeat_occurrence", "task", ["repeat_series_id", "repeat_occurrence_date"], unique=True)
    metadata = sa.MetaData()
    task = sa.Table("task", metadata, autoload_with=bind)
    link = sa.Table("task_tag_x_task", metadata, autoload_with=bind)
    rows = list(
        bind.execute(
            sa.select(task)
            .where(task.c.repeat_interval.is_not(None), task.c.due_date.is_not(None))
            .order_by(task.c.task_id)
        ).mappings()
    )
    assignments = {}
    for row in bind.execute(sa.select(link.c.task_id, link.c.task_tag_id)):
        assignments.setdefault(row.task_id, []).append(row.task_tag_id)
    pending = {}
    for row in rows:
        due = row["due_date"]
        interval = row["repeat_interval"]
        identity = (
            row["user_id"],
            interval,
            row["title"],
            row["description"],
            row["link_to_taskmanager"],
            row["task_priority_id"],
            tuple(sorted(assignments.get(row["task_id"], []))),
        )
        matches = pending.pop((identity, due), [])
        if len(matches) == 1:
            series_id = matches[0]
        else:
            series_id = str(uuid4())
            bind.execute(
                series.insert().values(
                    series_id=series_id,
                    user_id=row["user_id"],
                    anchor_date=due,
                    anchor_day=row["repeat_day"] or due.day,
                    repeat_interval=interval,
                    title=row["title"],
                    description=row["description"],
                    link_to_taskmanager=row["link_to_taskmanager"],
                    task_priority_id=row["task_priority_id"],
                    tag_ids=assignments.get(row["task_id"], []),
                    skipped_dates=[],
                )
            )
        bind.execute(
            task.update()
            .where(task.c.task_id == row["task_id"])
            .values(repeat_series_id=series_id, repeat_occurrence_date=due)
        )
        if row["repeat_generated"] and row["closed_dttm"]:
            reference = max(due, row["closed_dttm"].date())
            if interval == "monthly":
                day = row["repeat_day"] or due.day
                month = reference.replace(day=1)
                next_due = month.replace(day=min(day, monthrange(month.year, month.month)[1]))
                if next_due <= reference:
                    month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
                    next_due = month.replace(day=min(day, monthrange(month.year, month.month)[1]))
            else:
                step = 7 if interval == "weekly" else 1
                next_due = due + timedelta(days=((reference - due).days // step + 1) * step)
            pending.setdefault((identity, next_due), []).append(series_id)


def downgrade() -> None:
    """Удаляет связь с шаблоном, сохраняя физические задачи."""
    op.drop_index("uq_task_repeat_occurrence", table_name="task")
    op.drop_column("task", "repeat_occurrence_date")
    op.drop_column("task", "repeat_series_id")
    op.drop_table("task_repeat_series")
