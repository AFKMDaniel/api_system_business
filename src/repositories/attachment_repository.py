from sqlalchemy import select
from sqlalchemy.orm import undefer

from src.models.model_tasks import TaskAttachment


class AttachmentRepository:
    def __init__(self, session):
        self.session = session

    async def recent(self, task_id, limit, offset, search=None):
        stmt = select(TaskAttachment).where(TaskAttachment.task_id == task_id)
        if search:
            stmt = stmt.where(TaskAttachment.name.icontains(search, autoescape=True))
        return (
            await self.session.scalars(stmt.order_by(TaskAttachment.id.desc()).limit(limit).offset(offset))
        ).all()

    async def get(self, task_id, attachment_id, *, include_content=True):
        stmt = select(TaskAttachment).where(
            TaskAttachment.task_id == task_id, TaskAttachment.id == attachment_id
        )
        if include_content:
            stmt = stmt.options(undefer(TaskAttachment.content))
        return await self.session.scalar(stmt)

    async def save(self, item, receipt=None):
        self.session.add(item)
        if receipt is not None:
            await self.session.flush()
            receipt.resource_id = item.id
        await self.session.commit()
        return item
