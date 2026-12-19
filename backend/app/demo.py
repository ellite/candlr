"""DEMO_MODE: a public instance whose sign-in anyone may use. Routes that would
let one visitor lock out the others, wipe the demo, or use the server to reach
the outside world depend on block_in_demo."""
from fastapi import Depends, HTTPException

from .config import settings

DETAIL = "Not available in demo mode"


def refuse_in_demo() -> None:
    if settings.demo_mode:
        raise HTTPException(status_code=403, detail=DETAIL)


block_in_demo = Depends(refuse_in_demo)
