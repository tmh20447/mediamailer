"""REST API for Home Assistant and scripts. Authenticate with an API token
(Settings → Integrations) as `Authorization: Bearer <token>` or `X-Api-Key`."""
import hashlib
import hmac
import secrets
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import config, db, mailer, status

router = APIRouter(prefix="/api/v1")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(cfg: dict, name: str) -> str:
    token = "mm_" + secrets.token_urlsafe(32)
    cfg["api"]["tokens"].append({"name": (name or "token")[:60], "hash": hash_token(token),
                                 "created": int(time.time()), "id": secrets.token_hex(4)})
    return token


def _authorized(request: Request) -> bool:
    given = request.headers.get("x-api-key", "")
    auth = request.headers.get("authorization", "")
    if not given and auth.lower().startswith("bearer "):
        given = auth[7:].strip()
    if not given:
        return False
    h = hash_token(given)
    return any(hmac.compare_digest(h, t.get("hash", "")) for t in config.load()["api"]["tokens"])


def _deny():
    return JSONResponse({"error": "missing or invalid API token"}, status_code=401)


@router.get("/status")
def api_status(request: Request):
    if not _authorized(request):
        return _deny()
    return status.summary(config.load())


@router.get("/emails")
def api_emails(request: Request, limit: int = 50):
    if not _authorized(request):
        return _deny()
    rows = db.recent_emails(max(1, min(500, limit)))
    return [{"ts": r["ts"], "kind": r["kind"], "to": r["recipient"], "subject": r["subject"],
             "status": r["status"]} for r in rows]


RUNNABLE = {
    "calendar": lambda cfg: __import__("app.jobs.arr_jobs", fromlist=["x"]).calendar_run(cfg),
    "inactivity": lambda cfg: __import__("app.jobs.inactivity", fromlist=["x"]).run(cfg),
    "report": lambda cfg: __import__("app.jobs.reports", fromlist=["x"]).run(cfg),
    "health": lambda cfg: __import__("app.jobs.health", fromlist=["x"]).run(cfg),
    "welcome": lambda cfg: __import__("app.jobs.welcome", fromlist=["x"]).run(cfg),
    "follows": lambda cfg: __import__("app.jobs.follows", fromlist=["x"]).run(cfg),
    "flush": lambda cfg: {"sent": mailer.flush_outbox(cfg, force=True)},
    "bounces": lambda cfg: {"marked": __import__("app.jobs.bounces", fromlist=["x"]).run(cfg)},
}


@router.post("/run/{job}")
def api_run(job: str, request: Request):
    """job: calendar | inactivity | report | health | welcome | follows | flush | bounces | digest:<id>"""
    if not _authorized(request):
        return _deny()
    cfg = config.load()
    if job.startswith("digest:"):
        from .jobs import digest
        d = next((x for x in cfg["digests"] if x["id"] == job[7:]), None)
        if not d:
            return JSONResponse({"error": "no such digest"}, status_code=404)
        res = digest.run_one(cfg, d, force=True)
    elif job in RUNNABLE:
        res = RUNNABLE[job](cfg)
    else:
        return JSONResponse({"error": "unknown job", "jobs": sorted(RUNNABLE) + ["digest:<id>"]},
                            status_code=404)
    db.applog("info", f"API ran job {job}")
    return {"ok": True, "result": res}
