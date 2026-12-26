"""To be built."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..web.render import page

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def board(request: Request):
    return page(request, "desk/board.html")
