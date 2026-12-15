# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""First setup (ORCHESTRATOR-SETUP): the `assassin-setup` command serving the preset `local` -- its GPU variant where an NVIDIA card
answers, else the CPU one -- whose models the built-in `local` connection reaches with no settings, and writing an `orchestrator` section into
the server settings, which it never overwrites. The orchestrator resolves routes from inventory on demand."""

import argparse
import json
import os
import sys
from pathlib import Path

from . import local_models, services, syngatelib

SETTINGS_FILE = "assassin_settings.json"
SECTION = "orchestrator"


def read_settings(file):
    """The server settings of `file`: {} while it is missing; one that is no JSON object is a setup error, never overwritten."""
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8")) if Path(file).exists() else {}
    except (OSError, ValueError) as error:
        raise local_models.setup_error(f"{file} is unreadable: {error}") from None
    if not isinstance(data, dict):
        raise local_models.setup_error(f"{file} is not a JSON object — fix it by hand, setup does not overwrite it")
    return data


def write_settings(file, data):
    """The settings written to `file` as the server writes them: a draft beside it, then replacing it whole."""
    draft = Path(file).with_suffix(".json.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, file)


def entries(value, here):
    """The dotted paths a value added at `here` is reported by: a container of entries -- a dict of dicts -- by those of its entries."""
    if isinstance(value, dict) and value and all(isinstance(entry, dict) for entry in value.values()):
        return [path for key, entry in value.items() for path in entries(entry, f"{here}.{key}")]
    return [here]


def fill(held, wanted, path=""):
    """(`held` with every key of `wanted` it lacks added -- a dict held beside a dict wanted filled the same way, any other value held kept --
    and the dotted paths added)."""
    merged, added = dict(held), []
    for key, value in wanted.items():
        here = f"{path}.{key}" if path else key
        if key not in held:
            merged[key] = value
            added += entries(value, here)
        elif isinstance(held[key], dict) and isinstance(value, dict):
            merged[key], more = fill(held[key], value, here)
            added += more
    return merged, added


def run(root, say=print, sh=local_models.sh, fetch=local_models.fetch, wait=local_models.WAIT, shipped=local_models.SHIPPED):
    """Serves the preset `local` of the project at `root` -- the GPU variant where an NVIDIA card answers, else the CPU one -- and writes an
    empty `orchestrator` section into its server settings where none is held, every step reported to `say`. -> {wrote: the dotted paths
    added, unserved: [(role, why)] of the embed and rerank roles left with no model, `preset` the variant served}; an unreadable settings
    file raises `local_models.setup_error`."""
    file = Path(root) / SETTINGS_FILE
    settings, wrote, unserved, served = read_settings(file), [], [], None
    found = local_models.presets(root, shipped)
    try:
        if local_models.LOCAL not in found:
            raise local_models.setup_error(f"no preset {local_models.LOCAL} is at hand")
        gpu = local_models.gpu_wanted(found[local_models.LOCAL], sh)
        say(f"models: serving the preset {local_models.LOCAL} on {'the NVIDIA card and the CPU' if gpu else 'the CPU alone'}")
        preset = local_models.read_preset(found[local_models.LOCAL], gpu)
        local_models.up(preset, sh=sh, fetch=fetch, wait=wait, say=say)
        served = "gpu" if gpu else "cpu"
    except local_models.setup_error as error:
        unserved = [(role, str(error)) for role in services.MODEL_ROLES]
        say(f"models: {error}")
    merged, added = fill(settings, {SECTION: {}})
    if added:
        write_settings(file, merged)
        wrote.extend(added)
    return {"wrote": wrote, "unserved": unserved, "preset": served}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="assassin-setup", description=__doc__)
    parser.add_argument("--root", help="managed project root whose server settings are written (default: as the assassin command finds it)")
    parser.add_argument("--wait", type=int, default=local_models.WAIT, help="seconds to wait for the models to become healthy")
    args = parser.parse_args(argv)
    try:
        root = syngatelib.find_root(args.root)
    except FileNotFoundError:
        root = Path.cwd()
    try:
        report = run(root, wait=args.wait)
    except local_models.setup_error as error:
        print(f"assassin-setup: {error}", file=sys.stderr)
        return 1
    print(f"wrote: {', '.join(report['wrote'])}" if report["wrote"] else "wrote: nothing, the settings hold what setup would write")
    for role, why in report["unserved"]:
        print(f"unserved {role}: {' '.join(why.split())}")
    return 1 if report["unserved"] else 0


if __name__ == "__main__":
    sys.exit(main())
