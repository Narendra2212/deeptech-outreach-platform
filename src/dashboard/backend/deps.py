"""Dependencies shared by the company-operations routers."""

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.identity import Principal, get_principal


async def open_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """One transaction per request, committed by the endpoint when it succeeds."""
    async with request.app.state.session_maker() as session:
        yield session


Session = Annotated[AsyncSession, Depends(open_session)]
Caller = Annotated[Principal, Depends(get_principal)]
