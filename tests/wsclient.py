# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The page's end of a backend API component socket for the tests: `backend_api.client` -- the upgrade, masked frames, the hello, commands
awaited by their id and events kept in arrival order -- opened on the `server` fixture's app. `Socket(server, "syngate").hello()` opens
and greets one."""

import backend_api


class Socket(backend_api.client):
    """A socket of `component` on the `server` fixture's (base, app) -- or any (base, holder of the session `token`) --, greeted with the
    app's token; the other arguments are the client's."""

    def __init__(self, server, component, host=None, origin=None, pong=True, rcvbuf=None, timeout=5):
        base, self.app = server
        super().__init__(int(base.rsplit(":", 1)[1]), component, self.app.token, host=host, origin=origin, pong=pong, rcvbuf=rcvbuf, timeout=timeout)
