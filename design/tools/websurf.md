# WebSurf tool

**The user's browser goes through the WebSurf tool** (`prompts/websurf.md`, `websurf`), always
offered: `{"tool": "websurf", "action": "open", "url": "…"}` drives the surf tab of the browser
extension attached to the server, its answer coming back like a query's result, the page info and
DOM fenced as untrusted and a screenshot as an `image/png` part of the next prompt, which the
connection receives with the text — for a model that takes no `image/png`, withheld, the result line
saying so.
