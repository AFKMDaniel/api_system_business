from collections import defaultdict

from src.scheme.schemas_calendar import CalendarDaySchema
from src.utils.utils import make_date_range, normalize_date_range


class CalendarService:
    """
     Author: NeroGeer
     GitHub: https://github.com/NeroGeer
     License: MIT
     Retrieves calendar events (meetings and tasks) for a user within a date range.

     This function aggregates:
         - Meetings from user's teams
         - Tasks from user's teams
         - Groups them by day for calendar view
     Returns:
         list[CalendarDaySchema]: List of days with associated events.
     """
    def __init__(self, repo, context=None):
        self.repo = repo
        self.ctx = context

    async def get_calendar(self, event_type=None):
        filters = self.ctx.filters
        first, last = await normalize_date_range(filters.start_date, filters.end_date)
        start, end = await make_date_range(first, last)
        page = self.ctx.pagination
        events = await self.repo.events(
            user_id=self.ctx.current_user.id,
            start=start,
            end=end,
            limit=page.limit, offset=page.offset,
            search=page.search,
            event_type=event_type,
        )
        days = defaultdict(list)
        for event in events:
            days[event["start"].date()].append(event)
        return [CalendarDaySchema(date=day, events=items) for day, items in days.items()]
