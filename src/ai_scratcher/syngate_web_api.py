# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The backend API's `syngate` component (SYNGATE-WEB-API, design/ui/ui_api.md): the tree model as the page's snapshot, git in it as flags
alone; the documents an item links in its statement or lists in `sources`, read and saved under that item; the `tree` and `document` events
a watch publishes after any change; an item's content, as the Syngate content call selects it; and the `edit`, `create`, `move`, `delete`, `rename`, `save` and `run` commands. Each is a thin
translation onto the server's own operations (`build_model`, `read_file`, `save_file`, `save_item`, `create_item`, `move_item`,
`delete_item`, `start_run`, the rename of syngatelib the CLI makes, `fingerprint`) adding addressing, versioning and delivery alone.

A subscription without arguments hears the `tree` events; one of `{uid, path}` hears the `document` events of that file under that item."""

import collections
import threading

from . import backend_api
from . import syngatelib
from . import synthetic

ApiError = backend_api.ApiError
COMPONENT = "syngate"
# The seconds between two looks of the watch at the tree's fingerprint and the subscribed documents; a command wakes it at once.
WATCH_INTERVAL = 1.0
# The documents the watch keeps the last state of: those read over REST and not subscribed yet go first once there are more.
WATCHED_FILES = 256
# The fields of a command message that address it rather than carry what it changes.
ENVELOPE = ("op", "id", "uid")


def tree_view(model):
    """The model `build_model` gives, with git as flags: `uncommitted` whether any change is uncommitted, and per item whether its review
    waits on uncommitted changes -- never the files."""
    items = {uid: {**entry, "uncommitted": bool(entry.get("uncommitted"))} for uid, entry in model["items"].items()}
    return {**model, "items": items, "uncommitted": bool(model.get("uncommitted"))}


def linkable(items, uid, path):
    """Refuse `path` unless item `uid` links it in its statement (a root-relative markdown link carrying no scheme) or lists it in `sources`."""
    if uid not in items:
        raise ApiError(404, f"unknown item '{uid}'")
    item = items[uid]
    if path not in {target.lstrip("/") for target in syngatelib.linked_files(item.description)} | set(item.sources):
        raise ApiError(403, f"{path} is neither linked nor listed by {uid}")


def _addressed(message, *names):
    """The string values of `names` in `message`, refused when one is missing."""
    values = [message.get(name) for name in names]
    if not all(isinstance(value, str) and value for value in values):
        raise ApiError(400, f"{', '.join(repr(name) for name in names)} must be given")
    return values


class syngate:
    """The syngate component of one server: the tree's key and the documents' states last published, and the routes, commands and events
    that carry them. `watch` runs the look that publishes the changes."""

    def __init__(self, hub):
        self.hub, self.app = hub, hub.app
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.forced = False
        # The (fingerprint, running job) of the tree last published or served, None before any; and by (uid, path) the (stat, sha) of each
        # document last published or served.
        self.key = None
        self.documents = collections.OrderedDict()

    # -- snapshots ----------------------------------------------------------

    def _tree(self):
        """The tree's API view and its key."""
        model = self.app.build_model()
        return tree_view(model), (model["fingerprint"], model["job"])

    def _key(self):
        job = self.app.jobs.current
        return self.app.fingerprint(), job.id if job and job.returncode is None else None

    def _stat(self, path):
        try:
            meta = (self.app.root / path).stat()
        except (OSError, ValueError):
            return None
        return meta.st_mtime_ns, meta.st_size

    def document(self, uid, path, items=None):
        """The file `path` under item `uid` as `read_file` gives it, refused unless the item links or lists it."""
        linkable(self.app._load() if items is None else items, uid, path)
        return {"uid": uid, **self.app.read_file(path)}

    def tree(self, context, query):
        """The route `tree`: the tree's API view; its key is taken as the one the page holds when the watch had none."""
        view, key = self._tree()
        with self.lock:
            if self.key is None:
                self.key = key
        return view

    def file(self, context, query):
        """The route `file?uid=…&path=…`: the document with its sha, its state kept for the watch when it had none."""
        uid, path = ((query.get(name) or [""])[0] for name in ("uid", "path"))
        if not uid or not path:
            raise ApiError(400, "'uid' and 'path' must be given")
        stat = self._stat(path)
        served = self.document(uid, path)
        with self.lock:
            self.documents.setdefault((uid, path), (stat, served["sha"]))
        return served

    def content(self, context, query):
        """The route `content?uid=…&depth=…`: the item and its descendants down to `depth` levels below it -- all of them without one -- as
        `synthetic.content_items` selects them, each as its query view with its `level` below the item."""
        uid, depth = ((query.get(name) or [""])[0] for name in ("uid", "depth"))
        if not uid:
            raise ApiError(400, "'uid' must be given")
        if depth and not (depth.isascii() and depth.isdigit()):
            raise ApiError(400, "'depth' must be a whole number of levels, 0 or more")
        items = self.app._load()
        if uid not in items:
            raise ApiError(404, f"unknown item '{uid}'")
        depth, children = int(depth) if depth else None, syngatelib.children_map(items)
        return {"uid": uid, "depth": depth, "items": [{**synthetic.item_view(items, node, children=children), "level": level}
                                                     for node, level in synthetic.content_items(items, uid, depth)]}

    def file_media(self, query):
        """The bytes route has the same item and project-path checks as the JSON document route."""
        uid, path = _addressed({key: (query.get(key) or [""])[0] for key in ("uid", "path")}, "uid", "path")
        linkable(self.app._load(), uid, path)
        return self.app.file_media(path)

    def snapshot(self, context, args):
        """The whole state a subscription needs: the document it names, else the tree."""
        if "uid" in args or "path" in args:
            try:
                return self.document(str(args.get("uid") or ""), str(args.get("path") or ""))
            except ApiError as err:
                return {"sha": None, "error": str(err), "status": err.status}
        return self._tree()[0]

    @staticmethod
    def match(args, kind, keys):
        """A subscription of `{uid, path}` hears the `document` events of that file under that item, one of no arguments the `tree` events."""
        if "uid" in args or "path" in args:
            return kind == "document" and keys.get("uid") == args.get("uid") and keys.get("path") == args.get("path")
        return kind == "tree"

    # -- the watch ----------------------------------------------------------

    def _subscribed(self):
        """(whether a socket subscribes the tree, the (uid, path) of the documents subscribed)."""
        with self.hub.lock:
            sockets = list(self.hub.components[COMPONENT].sockets)
        tree, documents = False, set()
        for socket in sockets:
            with socket.cond:
                for subscription in socket.subscriptions.values():
                    args = subscription.args
                    if "uid" in args or "path" in args:
                        documents.add((str(args.get("uid") or ""), str(args.get("path") or "")))
                    else:
                        tree = True
        return tree, documents

    def observe(self, force=False):
        """Publish a `tree` event when the tree's key is not the one last published or served (`force` publishing it anyway), and a `document`
        event for each subscribed document whose file changed; nothing is looked at while nothing is subscribed."""
        tree, documents = self._subscribed()
        with self.lock:
            if tree:
                key = self._key()
                if force or key != self.key:
                    view, self.key = self._tree()
                    self.hub.publish(COMPONENT, "tree", view)
            changed, items = [], None
            for address in documents:
                stat = self._stat(address[1])
                if address not in self.documents:
                    self.documents[address] = (stat, None)
                elif self.documents[address][0] != stat:
                    changed.append((address, stat))
            for (uid, path), stat in changed:
                try:
                    items = self.app._load() if items is None else items
                    state = self.document(uid, path, items)
                except ApiError as err:
                    state = {"sha": None, "error": str(err), "status": err.status}
                if state["sha"] != self.documents[uid, path][1] or state["sha"] is None:
                    self.hub.publish(COMPONENT, "document", {key: value for key, value in state.items() if key != "uid"}, uid=uid, path=path)
                self.documents[uid, path] = (stat, state["sha"])
            for address in [address for address in self.documents if address not in documents][:max(0, len(self.documents) - WATCHED_FILES)]:
                del self.documents[address]

    def poke(self):
        """Have the watch look at once, publishing the tree even when its key did not move."""
        self.forced = True
        self.wake.set()

    def watch(self, stop=None):
        """Look at the tree and the subscribed documents every WATCH_INTERVAL seconds, or at once when poked, until `stop` (an Event) is set."""
        stop = stop or threading.Event()
        while not stop.is_set():
            self.wake.wait(WATCH_INTERVAL)
            self.wake.clear()
            force, self.forced = self.forced, False
            try:
                self.observe(force)
            except Exception as err:
                print(f"assassin: syngate watch: {type(err).__name__}: {err}", flush=True)

    # -- commands -----------------------------------------------------------

    def _changed(self, result):
        self.poke()
        return result

    def edit(self, context, message):
        """The command `edit {uid, <fields>…, base}`: the fields changed through `save_item`, refused with the stored values (409 `current`)
        when one the `base` names changed meanwhile."""
        uid, = _addressed(message, "uid")
        return self._changed(self.app.save_item(uid, {name: value for name, value in message.items() if name not in ENVELOPE}))

    def create(self, context, message):
        """The command `create {uid, parents, description, tests, dir, order, sources}`: the item file added through `create_item`."""
        return self._changed(self.app.create_item({name: value for name, value in message.items() if name not in ("op", "id")}))

    def move(self, context, message):
        """The command `move {uid, from, to, before, link}`: the parent link re-pointed, added or dropped and the item placed through `move_item`."""
        uid, = _addressed(message, "uid")
        return self._changed(self.app.move_item(uid, message))

    def delete(self, context, message):
        """The command `delete {uid}`: the childless item removed through `delete_item`."""
        uid, = _addressed(message, "uid")
        return self._changed(self.app.delete_item(uid))

    def rename(self, context, message):
        """The command `rename {uid, new_uid}`: the item renamed as the CLI does, its children's parent links following it; as every edit of
        the page, it passes `clear`."""
        from .assassin_ui import _call  # the core tree call's refusals mapped as for every other edit; imported late, the server importing this
        uid, new_uid = _addressed(message, "uid", "new_uid")
        return self._changed({"ok": True, "written": _call(lambda: syngatelib.rename_item(self.app._load(), uid, new_uid, clear=True))})

    def save(self, context, message):
        """The command `save {uid, path, text, base}` or `save {uid, path, handle}`: a document of the item written through `save_file`, from
        the text given with the sha it had -- refused with the file's text and sha (409 `current`) once it changed meanwhile -- or from an
        upload's handle; refused for a path the item neither links nor lists."""
        uid, path = _addressed(message, "uid", "path")
        linkable(self.app._load(), uid, path)
        if message.get("handle") is not None:
            try:
                text = self.hub.take_upload(message["handle"]).decode("utf-8")
            except UnicodeDecodeError:
                raise ApiError(415, f"the upload for {path} is not UTF-8 text") from None
        else:
            text, base = message.get("text"), message.get("base")
            if not isinstance(text, str) or not isinstance(base, str):
                raise ApiError(400, "a save carries the 'text' with the 'base' sha it was edited from, or an upload's 'handle'")
            current = self.app.read_file(path)
            if not current["writable"]:
                raise ApiError(403, f"{path}: only markdown is written from the page")
            if current["sha"] != base and current["text"] != text:
                raise ApiError(409, f"{path} changed on disk since the page loaded it", current={"file": current["text"], "sha": current["sha"]})
        saved = self.app.save_file({"path": path, "text": text})
        return self._changed({"uid": uid, "path": path, "sha": saved["sha"]})

    def run(self, context, message):
        """The command `run {action, uids}`: the `test`, `review` or `clear` run started through `start_run` -> {job}, the id of the runtime job
        running it. A review its footprint's uncommitted changes hold back is refused without naming the files: git reaches the page as flags."""
        try:
            return self._changed(self.app.start_run({name: value for name, value in message.items() if name not in ("op", "id")}))
        except ApiError as err:
            if "files" not in err.extra:
                raise
            raise ApiError(err.status, "commit first: the review waits on uncommitted changes") from None


def plug(hub):
    """Register the `syngate` component on `hub` -> it; its `watch` is run by the server."""
    component = syngate(hub)
    hub.register(COMPONENT, routes={r"tree": component.tree, r"file": component.file, r"content": component.content},
                 commands={op: getattr(component, op) for op in ("edit", "create", "move", "delete", "rename", "save", "run")},
                 snapshot=component.snapshot, match=component.match)
    return component
