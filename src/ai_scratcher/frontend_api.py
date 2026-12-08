# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The backend API's `frontend` component (ASSASSIN-FRONTEND-API, design/ui/ui_api.md): the server's boot id, the page version it serves and
the engine's state as the page's snapshot, the `engine`, `page` and `boot` events that tell the page what changed, and the `reload` and
`stop` commands. Each is a thin translation onto the server's own operations (`engine_state`, `request_restart`, `page_sha`)."""

import os
import signal
import threading
import time

from . import backend_api

# The seconds between two looks at the engine's state and the page version the watch publishes the changes of.
FRONTEND_POLL = 1.0
# The seconds `stop` waits before the process ends, for its answer to leave first.
STOP_DELAY = 0.3


def terminate():
    """End the server process as Ctrl+C does: `serve` then cancels the run, writes the chats out and closes the port."""
    os.kill(os.getpid(), signal.SIGINT)


class frontend:
    """The frontend component of one server: the engine state and the page version last published, and the commands, routes and events
    that carry them. `page_version` is the callable giving the version of the page as it is served now."""

    def __init__(self, hub, page_version):
        self.hub, self.app, self.page_version = hub, hub.app, page_version
        self.engine, self.page = self.app.engine_state(), self.page_version()
        self.lock = threading.Lock()

    def status(self, context, query):
        """The route `status`: the boot id, the page version served and the engine's state."""
        return {"boot": self.app.boot, "page": self.page_version(), "engine": self.app.engine_state()}

    def snapshot(self, context, args):
        """The whole state a subscription needs: what `status` tells."""
        return self.status(context, {})

    def observe(self):
        """Publish an `engine` event when the engine's state is not the one last published and a `page` event when the page version is not."""
        engine, page = self.app.engine_state(), self.page_version()
        with self.lock:
            changed_engine, changed_page = engine != self.engine, page != self.page
            self.engine, self.page = engine, page
            if changed_engine:
                self.hub.publish("frontend", "engine", {"engine": engine})
            if changed_page:
                self.hub.publish("frontend", "page", {"page": page})

    def watch(self, stop=None):
        """Look at the engine and the page every FRONTEND_POLL seconds, publishing what changed, until `stop` (an Event) is set."""
        stop = stop or threading.Event()
        while not stop.is_set():
            time.sleep(FRONTEND_POLL)
            try:
                self.observe()
            except Exception as err:
                print(f"assassin: frontend watch: {type(err).__name__}: {err}", flush=True)

    def reload(self, context, message):
        """The command `reload`: ask for the engine's restart in place -- `now` stopping the running turns and runs first -- -> the engine's state."""
        state = self.app.request_restart(message.get("now") is True)
        self.observe()
        return state

    def stop(self, context, message):
        """The command `stop`: end the server process in STOP_DELAY seconds, once this answer is out -> {}."""
        threading.Timer(STOP_DELAY, lambda: terminate()).start()
        return {}


def plug(hub, page_version):
    """Register the `frontend` component on `hub` -> it; the engine state and the page version it publishes changes of are read now, and the
    boot is its first event, which a page holding the state of another boot hears from its version on."""
    component = frontend(hub, page_version)
    hub.register("frontend", routes={r"status": component.status}, commands={"reload": component.reload, "stop": component.stop},
                 snapshot=component.snapshot)
    hub.publish("frontend", "boot", {"boot": hub.app.boot})
    return component
