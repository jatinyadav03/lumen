from typing import Annotated

from fastapi import Depends, Request

from .context import AppContext


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


CtxDep = Annotated[AppContext, Depends(get_ctx)]
