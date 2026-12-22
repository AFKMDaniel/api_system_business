from typing import Annotated, List, Literal

from fastapi import APIRouter, Depends

from src.core.context.base_context import (
    BaseContext,
    DateFilter,
    build_context_with_filters,
    build_service,
)
from src.repositories.calendar_repository import CalendarRepository
from src.scheme.schemas_calendar import CalendarDaySchema
from src.services.calendar_service import CalendarService

route_calendar = APIRouter(
    prefix="/calendar",
    tags=["Calendar"],
)


@route_calendar.get("", status_code=200, response_model=List[CalendarDaySchema])
async def get_calendar(
        ctx: Annotated[BaseContext[DateFilter], Depends(build_context_with_filters(DateFilter))],
        event_type: Literal["task", "meeting"] | None = None,
):
    serv_fact = build_service(repository_cls=CalendarRepository, service_cls=CalendarService,
                              session=ctx.session, ctx=ctx)
    return await serv_fact.get_calendar(event_type=event_type)
