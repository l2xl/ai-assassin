# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The backend API's `runtime` component (ASSASSIN-RUNTIME-API, design/ui/ui_api.md): a job's snapshot, its console and its end as `output`
and `end` events a subscription of the job gets from an offset on, and the `cancel` command. A job is started by the component whose
operation it runs; this one only shows and stops it, through the runner's own `get`, `stream` and `cancel_job`.

An event carries its job and the `offset` of the console after its lines -- the first line's offset is `offset - len(lines)` --, so a page
drops the lines it holds already; a subscription to a job already ended gets its end as the `returncode` of its snapshot."""

from . import backend_api


def job_of(app, ident):
    """The live or kept job `ident` names; a refusal when it is no job number or no longer kept."""
    if type(ident) is not int:
        raise backend_api.ApiError(400, "'job' is the number of a job")
    if (job := app.jobs.get(ident)) is None:
        raise backend_api.ApiError(404, f"no such job {ident}")
    return job


def state(job, since=0):
    """A job's state: its command, its console from offset `since` on and the offset after it, whether it runs and its return code."""
    snapshot = job.snapshot()
    return {"job": job.id, "command": snapshot["argv"], "lines": snapshot["lines"][since:], "offset": len(snapshot["lines"]),
            "running": snapshot["running"], "returncode": snapshot["returncode"]}


def offset_of(value):
    """The offset a subscription or a query starts at: a whole number, 0 when none is given."""
    try:
        offset = int(value or 0)
    except (TypeError, ValueError):
        raise backend_api.ApiError(400, "'since_offset' is a line offset, a whole number") from None
    if offset < 0:
        raise backend_api.ApiError(400, "'since_offset' is a line offset, a whole number")
    return offset


def job_route(context, query, ident):
    """The route `job/<id>`: the job's state, its console from the `since_offset` of the query on."""
    return state(job_of(context.app, int(ident)), offset_of((query.get("since_offset") or [0])[0]))


def snapshot(context, args):
    """The whole state a subscription of a job needs: its state from the `since_offset` of the subscription on."""
    return state(job_of(context.app, args.get("job")), offset_of(args.get("since_offset")))


def match(args, kind, keys):
    """Whether a subscription of `args` gets an event of `kind` published with `keys`: its job's end and the output past its offset."""
    since = args.get("since_offset")
    return args.get("job") == keys.get("job") and (kind == "end" or keys.get("offset", 0) > (since if type(since) is int else 0))


def cancel(context, message):
    """The command `cancel`: stop the job `job` names with every process it started -> {"ok": True}."""
    return context.app.cancel_job(job_of(context.app, message.get("job")).id)


def plug(hub):
    """Register the `runtime` component on `hub` and have the app's job runner publish every line of a console and every end to it."""
    hub.register("runtime", routes={r"job/(\d+)": job_route}, commands={"cancel": cancel}, snapshot=snapshot, match=match)
    hub.app.jobs.observe = lambda kind, job, lines, offset: hub.publish(
        "runtime", kind, {"returncode": job.returncode} if kind == "end" else {"lines": lines}, job=job.id, offset=offset)
