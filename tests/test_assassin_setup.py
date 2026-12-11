# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ORCHESTRATOR-SETUP: the `assassin-setup` command serving the local models a project starts with and writing its orchestrator section --
the card, docker and the servers scripted, none of them run."""

import json
from pathlib import Path

import pytest

from ai_scratcher import assassin_setup, assassin_ui, local_models


class Machine:
    """A scripted workstation: the card's memory (None for no card), how `compose up` ends, the calls made."""

    def __init__(self, memory=4096, up=(0, "")):
        self.memory, self.up_result, self.calls, self.said = memory, up, [], []

    def sh(self, argv):
        self.calls.append(argv)
        if argv[0] == "nvidia-smi":
            return (0, str(self.memory)) if self.memory else (127, "nvidia-smi: command not found")
        words = argv[argv.index("compose"):] if "compose" in argv else argv
        if "version" in words:
            return 0, "29.0"
        if "up" in words:
            return self.up_result
        if "logs" in words:
            return 0, "embed-1  | error: model file is corrupt"
        raise AssertionError(argv)

    def fetch(self, url, body=None, timeout=5):
        return {"data": [{"embedding": [0.1]}], "results": [{"index": 0}], "choices": [{}]}

    def served(self):
        return [argv for argv in self.calls if "compose" in argv and "up" in argv]

    def run(self, root, **given):
        return assassin_setup.run(root, say=self.said.append, sh=self.sh, fetch=self.fetch, **given)


def settings_of(root, held=None):
    """The server settings file of `root`, written with `held` first when one is given; its content as read."""
    file = Path(root) / assassin_setup.SETTINGS_FILE
    if held is not None:
        file.write_text(json.dumps(held))
    return json.loads(file.read_text())


def folder(root, name):
    """A new empty project folder `name` under `root`."""
    (root / name).mkdir()
    return root / name


@pytest.mark.syngate("ORCHESTRATOR-SETUP-HARDWARE")
def test_the_local_preset_is_served_in_its_gpu_variant_where_a_card_answers_else_on_the_cpu_and_no_connection_is_written(tmp_path):
    machine = Machine(memory=4096)
    report = machine.run(tmp_path)
    assert len(machine.served()) == 1 and "assassin-local" in machine.served()[0] and any(word.endswith("compose.gpu.yaml") for word in machine.served()[0])
    assert report["preset"] == "gpu" and report["unserved"] == [] and settings_of(tmp_path) == {"orchestrator": {}}  # no connection written
    assert any("bge-m3" in line for line in machine.said) and any("embeddinggemma-300m" in line for line in machine.said)

    bare, machine = folder(tmp_path, "bare"), Machine(memory=None)  # no card: the CPU variant, which needs none
    report = machine.run(bare)
    assert report["preset"] == "cpu" and len(machine.served()) == 1 and not any(word.endswith("compose.gpu.yaml") for word in machine.served()[0])
    assert not any("bge-m3" in line for line in machine.said)

    broken = folder(tmp_path, "broken")
    report = Machine(up=(1, "container assassin-local-router-1 is unhealthy")).run(broken)
    assert report["preset"] is None and [role for role, _ in report["unserved"]] == ["embed", "rerank"] and "did not come up" in report["unserved"][0][1]
    assert settings_of(broken) == {"orchestrator": {}}  # the section is written all the same: the server does not run setup again


@pytest.mark.syngate("ORCHESTRATOR-SETUP-KEEP")
def test_held_settings_are_never_overwritten_and_unserved_roles_are_reported(tmp_path, monkeypatch, capsys):
    held = {"theme": "dark", "connections": {"mine": {"base_url": "http://mine/v1", "models": ["m"]}}, "orchestrator": {"budget": 1}}
    settings_of(tmp_path, held)
    machine = Machine(memory=None)
    report = machine.run(tmp_path)
    assert settings_of(tmp_path) == held and report["wrote"] == []

    nothing = folder(tmp_path, "nothing")
    hand = nothing / assassin_setup.SETTINGS_FILE  # a file that is no JSON object is left as the user wrote it
    hand.write_text("[1, 2]")
    with pytest.raises(local_models.setup_error, match="not a JSON object"):
        Machine().run(nothing)
    assert hand.read_text() == "[1, 2]"

    # the command itself: its entry point, the settings file the server reads, and the report of what it wrote and could not serve
    assert 'assassin-setup = "ai_scratcher.assassin_setup:main"' in (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert assassin_setup.SETTINGS_FILE == assassin_ui.SETTINGS_FILE
    fresh, real, broken = folder(tmp_path, "fresh"), assassin_setup.run, Machine(up=(1, "unhealthy"))
    monkeypatch.setattr(assassin_setup, "run", lambda root, **given: real(root, say=broken.said.append, sh=broken.sh, fetch=broken.fetch, **given))
    assert assassin_setup.main(["--root", str(fresh)]) == 1
    out = capsys.readouterr().out
    assert "wrote: orchestrator" in out and "unserved embed: " in out and "unserved rerank: " in out
