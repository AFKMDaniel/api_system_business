from datetime import UTC, date, datetime

from sqlalchemy import exists, func, select, or_, tuple_, update
from sqlalchemy.orm import joinedload, raiseload

from src.database.database import SessionDep
from src.models.model_tasks import (
    Task,
    TaskCreation,
    TaskStageEvent,
    TaskWorkflowNote,
    TeamStageTransition,
    TeamTaskStage,
)
from src.models.model_team import Team, TeamMember, TeamConfig
from src.exceptions.exceptions import TaskStatusError
from src.utils.task_position import RANK_STEP, rank_between


class TaskRepository:
    def __init__(self, session: SessionDep):
        self.session = session

    async def lock_team(self, team_id: int, *, read: bool = False) -> None:
        # All task/workflow mutations already serialize on this team row. A
        # shared read lock keeps the generation, counts and page boundaries consistent.
        await self.session.execute(select(Team.id).where(Team.id == team_id).with_for_update(read=read))

    @staticmethod
    def _column_conditions(team_id, stage_id):
        return (Task.team_id == team_id, Task.stage_id == stage_id, Task.deleted_at.is_(None))

    @staticmethod
    def _filter_conditions(executor_user_id, start_dt, end_dt, search):
        conditions = []
        if executor_user_id is not None:
            conditions.append(Task.executor_user_id == executor_user_id)
        if start_dt is not None:
            conditions.extend((Task.deadline >= start_dt, Task.deadline < end_dt))
        if search:
            conditions.append(Task.title.icontains(search, autoescape=True))
        return conditions

    async def column_page(self, team_id, stage_id, *, executor_user_id=None,
                          start_dt=None, end_dt=None, search=None, limit=10, boundary=None):
        conditions = [*self._column_conditions(team_id, stage_id),
                      *self._filter_conditions(executor_user_id, start_dt, end_dt, search)]
        total = await self.session.scalar(select(func.count()).select_from(Task).where(*conditions))
        if boundary is not None:
            conditions.append(tuple_(Task.relative_position, Task.id) > tuple_(*boundary))
        stmt = (self._task_query().where(*conditions)
                .order_by(Task.relative_position, Task.id).limit(limit + 1))
        rows = list(await self.session.scalars(stmt))
        return rows[:limit], total, len(rows) > limit

    async def first_pages(self, team_id, stage_ids, *, executor_user_id=None,
                          start_dt=None, end_dt=None, search=None, limit=10):
        """Count filtered rows and fetch only each column's first page in one query."""
        ranked = (select(
            Task.id,
            func.count().over(partition_by=Task.stage_id).label("total"),
            func.row_number().over(partition_by=Task.stage_id,
                order_by=(Task.relative_position, Task.id)).label("row_number"),
        ).where(Task.team_id == team_id, Task.deleted_at.is_(None), Task.stage_id.in_(stage_ids),
                *self._filter_conditions(executor_user_id, start_dt, end_dt, search)).subquery())
        stmt = (self._task_query().join(ranked, ranked.c.id == Task.id)
                .add_columns(ranked.c.total).where(ranked.c.row_number <= limit)
                .order_by(Task.stage_id, Task.relative_position, Task.id))
        pages = {stage_id: ([], 0) for stage_id in stage_ids}
        for task, total in (await self.session.execute(stmt)).all():
            items, _ = pages[task.stage_id]
            items.append(task)
            pages[task.stage_id] = items, total
        return pages

    async def _placement_bounds(self, team_id, stage_id, placement, task_id):
        conditions = list(self._column_conditions(team_id, stage_id))
        if task_id is not None:
            conditions.append(Task.id != task_id)
        key = tuple_(Task.relative_position, Task.id)

        async def neighbor(*extra, descending=False):
            order = (Task.relative_position.desc(), Task.id.desc()) if descending else (Task.relative_position, Task.id)
            return await self.session.scalar(select(Task.relative_position)
                .where(*conditions, *extra).order_by(*order).limit(1))

        before, after = placement.before_task_id, placement.after_task_id
        if before is None and after is None:
            if placement.position == "end":
                return await neighbor(descending=True), None
            return None, await neighbor()

        anchor_id = before if before is not None else after
        anchor = (await self.session.execute(select(Task.relative_position, Task.id)
            .where(*conditions, Task.id == anchor_id))).one_or_none()
        if anchor is None:
            raise TaskStatusError("Placement anchor must be another active task in the destination stage")
        rank, anchor_id = anchor
        if before is not None:
            return await neighbor(key < tuple_(rank, anchor_id), descending=True), rank
        return rank, await neighbor(key > tuple_(rank, anchor_id))

    async def _rebalance(self, team_id, stage_id, task_id):
        conditions = list(self._column_conditions(team_id, stage_id))
        if task_id is not None:
            conditions.append(Task.id != task_id)
        ranked = (select(Task.id, (func.row_number().over(order_by=(Task.relative_position, Task.id))
                  * RANK_STEP).label("rank")).where(*conditions).cte("ranked"))
        # Explicit timestamp assignments suppress the models' onupdate hooks.
        await self.session.execute(update(Task).where(Task.id == ranked.c.id)
            .values(relative_position=ranked.c.rank, change_stage_at=Task.change_stage_at)
            .execution_options(synchronize_session=False))
        await self.session.execute(update(TeamTaskStage).where(
            TeamTaskStage.team_id == team_id, TeamTaskStage.id == stage_id)
            .values(rank_version=TeamTaskStage.rank_version + 1, updated_at=TeamTaskStage.updated_at)
            .execution_options(synchronize_session=False))

    async def allocate_position(self, team_id, stage_id, placement, task_id=None):
        """Caller must hold the exclusive team lock until commit/rollback."""
        rank = rank_between(*await self._placement_bounds(team_id, stage_id, placement, task_id))
        if rank is None:
            await self._rebalance(team_id, stage_id, task_id)
            rank = rank_between(*await self._placement_bounds(team_id, stage_id, placement, task_id))
        if rank is None:
            raise TaskStatusError("Unable to allocate task position")
        return rank

    async def save_position(self, task, rank):
        await self.session.execute(update(Task).where(Task.id == task.id)
            .values(relative_position=rank, change_stage_at=Task.change_stage_at)
            .execution_options(synchronize_session=False))
        return await self._save(task)

    def append_notes(self, task_id, user_id, entries):
        self.session.add_all(
            TaskWorkflowNote(task_id=task_id, user_id=user_id, kind=kind, text=value)
            for kind, value in entries
        )

    async def recent_notes(self, task_id, kind, limit=3, offset=0, search=None):
        stmt = (
            select(TaskWorkflowNote)
            .where(TaskWorkflowNote.task_id == task_id, TaskWorkflowNote.kind == kind)
            .order_by(TaskWorkflowNote.created_at.desc(), TaskWorkflowNote.id.desc())
            .limit(limit).offset(offset)
        )
        if search:
            stmt = stmt.where(TaskWorkflowNote.text.icontains(search, autoescape=True))
        return list(await self.session.scalars(stmt))

    async def active_task_exists(self, team_id, task_id):
        return await self.session.scalar(
            select(
                exists().where(
                    Task.team_id == team_id, Task.id == task_id, Task.deleted_at.is_(None)
                )
            )
        )

    async def get_stage_history(self, task_id: int, limit=None, offset=0, search=None) -> list[dict]:
        stmt = (
            select(TaskStageEvent.payload)
            .where(TaskStageEvent.task_id == task_id)
            .order_by(TaskStageEvent.id).limit(limit).offset(offset)
        )
        if search:
            payload = TaskStageEvent.payload
            stmt = stmt.where(
                payload["from_stage"]["name"].astext.icontains(search, autoescape=True)
                | payload["to_stage"]["name"].astext.icontains(search, autoescape=True)
            )
        result = await self.session.scalars(stmt)
        return list(result)

    async def save_stage_change(self, task: Task, event: dict) -> Task:
        self.session.add(TaskStageEvent(task_id=task.id, payload=event))
        return await self._save(task)

    async def validate_team(
            self,
            user_id: int,
            team_id: int,
    ) -> bool:

        return await self.session.scalar(
            select(exists().where(TeamMember.user_id == user_id, TeamMember.team_id == team_id))
        )

    @staticmethod
    def _task_query():
        # TaskSchema needs neither the conversation nor the executor’s other relations.
        return select(Task).options(
            raiseload("*"),
            joinedload(Task.stage),
            joinedload(Task.executor),
        )

    async def get_task_id(self, task_id: int, team_id: int) -> Task | None:

        return await self.session.scalar(
            self._task_query()
            .execution_options(populate_existing=True)
            .where(
                Task.id == task_id,
                Task.team_id == team_id,
                Task.deleted_at.is_(None),
            )
        )

    async def get_avg_grade(self, team_id: int, user_id: int, start_dt: date, end_dt: date):

        avg_grade = await self.session.scalar(
            select(func.avg(Task.grade)).where(
                Task.team_id == team_id,
                func.coalesce(Task.last_executor_user_id, Task.executor_user_id) == user_id,
                Task.close_date >= start_dt,
                Task.close_date < end_dt,
                Task.deleted_at.is_(None),
            )
        )

        grade = avg_grade or 0.0
        return {"grade": round(grade, 1)}

    async def create(self, task: Task) -> None:
        self.session.add(task)
        await self.session.flush()

    async def update(
        self,
        task: Task,
    ):
        return await self._save(task)

    async def _save(self, task: Task) -> Task:
        await self.session.flush()
        loaded = await self.get_task_id(task_id=task.id, team_id=task.team_id)
        if loaded is None:
            raise RuntimeError("Saved task could not be reloaded")
        await self.session.commit()
        return loaded

    async def delete(self, task: Task) -> None:
        task.deleted_at = datetime.now(UTC)
        await self.session.commit()

    async def get_stage_id_for_task(self, team_id: int, stage_id: int):
        result = await self.session.execute(
            select(TeamTaskStage).where(
                TeamTaskStage.team_id == team_id,
                TeamTaskStage.id == stage_id,
                TeamTaskStage.deleted_at.is_(None),
            )
        )
        return result

    async def get_stages_for_task(self, team_id: int):
        result = await self.session.execute(
            select(TeamTaskStage)
            .where(TeamTaskStage.team_id == team_id, TeamTaskStage.deleted_at.is_(None))
            .order_by(TeamTaskStage.position.asc())
        )
        return result

    async def has_transition(
        self, team_id: int, from_stage_id: int, to_stage_id: int,
        *, is_privileged: bool,
    ) -> bool:
        conditions = [
            TeamStageTransition.team_id == team_id,
            TeamStageTransition.deleted_at.is_(None),
            TeamStageTransition.from_stage_id == from_stage_id,
            TeamStageTransition.to_stage_id == to_stage_id,
        ]
        if not is_privileged:
            conditions.append(TeamStageTransition.requires_privilege.is_(False))
        return bool(await self.session.scalar(select(exists().where(*conditions))))

    async def check_creation_task(self, team_id, author_id, key):
        return await self.session.get(TaskCreation, (team_id, author_id, key))

    def remember_creation(self, task, author_id, key, fingerprint):
        self.session.add(TaskCreation(team_id=task.team_id, author_id=author_id, key=key,
                                      fingerprint=fingerprint, task_id=task.id))

    async def read_flags_task(self, team_id: int, *, lock=False):
        stmt = (
            select(TeamConfig.team_id, TeamConfig.name, TeamConfig.enabled)
            .where(or_(TeamConfig.team_id.is_(None), TeamConfig.team_id == team_id))
            .order_by(TeamConfig.id)
        )
        if lock:
            stmt = stmt.with_for_update(read=True)
        result = await self.session.execute(stmt)
        return result.all()
