from sqlalchemy import and_, delete, exists, or_, select

from sqlalchemy.orm import contains_eager, raiseload

from src.models.model_team import Team, TeamMember
from src.database.database import SessionDep
from src.logger.logger import logger
from src.models.model_jwt import RefreshToken
from src.models.model_tasks import Task
from src.models.model_user import Role, User


class UserRepository:
    def __init__(self, session: SessionDep):
        self.session = session

    async def memberships(self, user_id: int, page):
        stmt = (
            select(TeamMember)
            .join(TeamMember.team)
            .options(raiseload("*"), contains_eager(TeamMember.team).load_only(Team.id, Team.name))
            .where(TeamMember.user_id == user_id)
            .order_by(TeamMember.id)
            .limit(page.limit).offset(page.offset)
        )
        if page.search:
            stmt = stmt.where(Team.name.icontains(page.search, autoescape=True))
        return (await self.session.scalars(stmt)).all()

    async def has_user_tasks(self, user_id: int) -> bool:
        stmt = select(
            exists().where(
                Task.deleted_at.is_(None),
                or_(
                    Task.executor_user_id == user_id,
                    and_(
                        Task.last_executor_user_id == user_id,
                        Task.close_date.is_not(None),
                    ),
                ),
            )
        )

        return bool(await self.session.scalar(stmt))

    async def get(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(
            select(User).where(User.email == email)
        )

    async def get_default_role(self, role_id: int) -> Role:
        return await self.session.scalar(
            select(Role).where(Role.id == role_id)
        )

    async def create(self, user: User) -> User:
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        logger.debug(f"New user created with ID: {user.id}")
        return user

    async def revoke_sessions(self, user_id: int):
        await self.session.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))

    async def update(self, user: User) -> User:
        await self.session.commit()
        await self.session.refresh(user)
        logger.debug(f"Update User success: {user}")
        return user

    async def delete(self, user: User) -> None:
        await self.session.delete(user)
        await self.session.commit()
