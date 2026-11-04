import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from .api.endpoints import admin, auth, batches, budgets, claims, dashboard, staff, worklogs
from .core import config
from .db.session import get_db

logging.basicConfig(level=logging.INFO)

# Interactive API docs map every endpoint, so they are off unless ENABLE_API_DOCS=true (e.g. on a developer machine).
_docs = config.ENABLE_API_DOCS
app = FastAPI(title="HRH Digital Work-Log, Payment Claims and Payroll Routing", version="2.0.0",
              docs_url="/docs" if _docs else None, redoc_url="/redoc" if _docs else None, openapi_url="/openapi.json" if _docs else None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)



# Input the database refuses is the caller's mistake, not a server error. The request's session rolls back on close.
@app.exception_handler(DataError)
def value_out_of_range(_: Request, __: DataError):
    return JSONResponse({"detail": "A value is too long or out of range"}, status_code=422)


@app.exception_handler(IntegrityError)
def conflicting_data(_: Request, __: IntegrityError):
    return JSONResponse({"detail": "This conflicts with existing data or refers to something that does not exist"}, status_code=409)


@app.exception_handler(ValueError)
def nul_character(_: Request, exc: ValueError):
    if "NUL (0x00)" in str(exc):  # raised by the database driver for any text containing a NUL
        return JSONResponse({"detail": "Text cannot contain NUL characters"}, status_code=422)
    raise exc


app.include_router(auth.router, prefix="/auth", tags=["Authentication"])
app.include_router(worklogs.router, prefix="/worklogs", tags=["Work logs"])
app.include_router(claims.router, prefix="/claims", tags=["Payment claims"])
app.include_router(batches.router, prefix="/batches", tags=["Payroll batches"])
app.include_router(budgets.router, prefix="/budgets", tags=["Budgets"])
app.include_router(staff.router, prefix="/staff", tags=["Staff registry"])
app.include_router(admin.router, prefix="/admin", tags=["Administration"])
app.include_router(dashboard.router, prefix="/dashboard", tags=["Dashboard"])


@app.get("/")
def read_root():
    return {"message": "HRH backend is running"}


@app.get("/meta")
def meta():
    """Public: version and operational timezone for the sign-in page."""
    return {"version": app.version, "timezone": config.TIMEZONE}


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception:
        logging.getLogger(__name__).exception("Health check: database unavailable")
        return JSONResponse({"status": "unhealthy", "database": "unavailable"}, status_code=503)
