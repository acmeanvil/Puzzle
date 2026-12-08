"""MCP `couplings` and `ports` (ADR 0111 decision 5): an agent lists and changes a
component's couplings and electromagnetic ports, each change one edit."""

from __future__ import annotations

import asyncio

import pytest

from puzzle.commands import Session
from puzzle.model.schema import Component
from puzzle.project import load_project, save_project


def _call(root, name, args):
    from puzzle.agent.mcp import build_server

    result = asyncio.run(build_server(root, "test").call_tool(name, args))
    assert not result.is_error, result
    return result.structured_content


def _comp(root) -> Component:
    return load_project(root).of_type(Component)[0]


@pytest.fixture
def root(bracket, tmp_path):
    root = tmp_path / "p"
    save_project(bracket, root)
    Session(root).submit({"command": "set_autonomy", "level": "act_in_budget"})
    return root


def test_an_agent_lists_adds_and_removes_couplings(root):
    name = _comp(root).name
    listed = {c["name"]: c for c in _call(root, "couplings", {"component": name})["couplings"]}
    soft = listed["temperature_dependent_elasticity"]
    assert soft["solvers"] == ["moose"] and not soft["chosen"]
    assert soft["joins"] == ["heat_transfer", "solid_mechanics"]

    out = _call(root, "couplings", {"component": name, "add": [
        "temperature_dependent_elasticity", "thermal_expansion"]})  # fmt: skip
    assert _comp(root).couplings == ["thermal_expansion", "temperature_dependent_elasticity"]
    assert {c["name"] for c in out["couplings"] if c["chosen"]} == set(_comp(root).couplings)

    _call(root, "couplings", {"component": name, "add": ["joule_heating"],
                              "remove": ["thermal_expansion"]})  # fmt: skip
    comp = _comp(root)
    assert comp.couplings == ["temperature_dependent_elasticity", "joule_heating"]
    assert "electric_currents" in {p.type for p in comp.physics}  # added in the same edit
    Session(root).undo()
    assert _comp(root).couplings == ["thermal_expansion", "temperature_dependent_elasticity"]


def test_an_unknown_coupling_is_refused(root):
    from mcp.server.mcpserver.exceptions import ToolError

    from puzzle.agent.mcp import build_server

    args = {"component": _comp(root).name, "add": ["warp_drive"]}
    with pytest.raises(ToolError, match="warp_drive"):
        asyncio.run(build_server(root, "test").call_tool("couplings", args))


def test_an_agent_numbers_adds_and_removes_ports(root):
    name = _comp(root).name
    assert _call(root, "ports", {"component": name})["ports"] == []
    out = _call(root, "ports", {"component": name, "add": [
        {"type": "lumped_port", "selection": "Bracket/A", "values": {"excited": True}},
        {"type": "wave_port", "selection": "Bracket/B",
         "values": {"mode": 2, "offset": {"value": 3, "unit": "mm"}}},
    ]})  # fmt: skip
    ports = out["ports"]
    assert [(p["number"], p["type"], p["excited"]) for p in ports] == [
        (1, "lumped_port", True), (2, "wave_port", False)]  # fmt: skip
    assert ports[0]["values"]["R"] == {"value": 50.0, "unit": "ohm"}  # the default kept
    assert ports[1]["values"]["offset"] == {"value": 3.0, "unit": "mm"}
    waves = [p for p in _comp(root).physics if p.type == "electromagnetic_waves"]
    assert len(waves) == 1  # the physics added once, for both

    out = _call(root, "ports", {"component": name, "remove": [1]})
    assert [(p["number"], p["type"]) for p in out["ports"]] == [(1, "wave_port")]


def test_ports_refuse_unknown_values_and_numbers(root):
    from mcp.server.mcpserver.exceptions import ToolError

    from puzzle.agent.mcp import build_server

    server = build_server(root, "test")
    name = _comp(root).name
    for args, word in (
        ({"component": name, "add": [{"type": "lumped_port", "selection": "B/A",
                                       "values": {"Z": 75}}]}, "no value Z"),
        ({"component": name, "remove": [3]}, "not 3"),
        ({"component": name, "add": [{"type": "dipole", "selection": "B/A"}]}, "dipole"),
    ):  # fmt: skip
        with pytest.raises(ToolError, match=word):
            asyncio.run(server.call_tool("ports", args))
