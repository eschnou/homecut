from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from ..pipeline import Studio


def studio(request: Request) -> Studio:
    return request.app.state.studio


StudioDep = Annotated[Studio, Depends(studio)]
