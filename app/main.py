import socket

from fastapi import FastAPI, Request

from app.api import auth, health, reservations, scooters
from app.core.config import get_settings
from app.core.errors import register_error_handlers

INSTANCE = socket.gethostname()

app = FastAPI(
    title=get_settings().app_name,
    version="0.1.0",
    description="Distributed backend for scooter / e-scooter rental: reservations, rides, tariffs, geo-zones, telemetry.",
)
register_error_handlers(app)


@app.middleware("http")
async def add_instance_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Instance"] = INSTANCE  # shows which replica served the request (load balancing demo)
    return response


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(scooters.router)
app.include_router(reservations.router)

# TODO(teammates): register your routers here
#   app.include_router(rides.router)       # rides + tariffication module
#   app.include_router(zones.router)       # geo-zones module
#   app.include_router(telemetry.router)   # telemetry + admin stats module
