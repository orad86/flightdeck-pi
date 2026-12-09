"""FastAPI routers, one per web-API domain (each strictly off the data path).

Each module exposes a ``build_*_router(ctx)`` factory that returns an
``APIRouter`` closed over the shared :class:`~flightdeck_pi.web.context.AppContext`.
The app factory (:func:`flightdeck_pi.web.app.create_app`) builds the context
once and includes every router. Splitting the endpoints this way keeps each file
small and single-responsibility so a junior can find "where is endpoint X" fast.
"""

from __future__ import annotations

from flightdeck_pi.web.routers.flightplan import build_flightplan_router
from flightdeck_pi.web.routers.logging_files import build_logging_files_router
from flightdeck_pi.web.routers.map_assets import build_map_assets_router
from flightdeck_pi.web.routers.modes import build_modes_router
from flightdeck_pi.web.routers.plan_library import build_plan_library_router
from flightdeck_pi.web.routers.status import build_status_router

__all__ = [
    "build_flightplan_router",
    "build_logging_files_router",
    "build_map_assets_router",
    "build_modes_router",
    "build_plan_library_router",
    "build_status_router",
]
