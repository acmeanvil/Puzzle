"""Agent skills (ADR 0057): each finished feature's how-to for agents, listed in the
built-in agent's prompt and read through MCP. The files must parse, name a real ADR,
and name only tools the MCP server has."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from puzzle.agent import skills

ADRS = Path(__file__).resolve().parents[1] / "docs" / "adr"
# ADRs whose finished work an agent uses: each must have a skill (ADR 0057's rule).
WITH_SKILLS = {
    "0117",  # bolts under temperature, the harder cases: cryogenic-expansion (step 1)
    "0115",  # coding-agent CLIs as engines: cli-agents
    "0111",  # MOOSE and Palace: rf-electromagnetics so far
    "0112",  # radiation transport: nuclear-data (step 1), radiation-transport (step 2)
    "0090",  # package 11: New analysis (UX-3)
    "0114",  # solvers chosen at install: installed-solvers
    "0083",
    "0085",
    "0084",
    "0082",
    "0080",
    "0081",
    "0078",
    "0079",
    "0077",
    "0022",
    "0067",
    "0018",
    "0019",
    "0020",
    "0023",
    "0025",
    "0026",
    "0037",
    "0039",
    "0041",
    "0042",
    "0048",
    "0049",
    "0061",
    "0021",
    "0043",
    "0047",
    "0044",
    "0050",
    "0054",
    "0055",
    "0056",
    "0058",
    "0059",
    "0062",
    "0063",
    "0064",
    "0065",
    "0066",
    "0076",
    "0016",  # package 16: CFD on Code_Saturne and OpenFOAM (skill cfd)
    "0012",  # package 16: custom PDEs on FEniCSx (skill custom-pde)
    "0027",  # package 16: shells (skill shells; beams and bolts have their own)
}


def _tools(tmp_path) -> set[str]:
    pytest.importorskip("mcp")
    from puzzle.agent.mcp import build_server
    from puzzle.model.schema import Project
    from puzzle.project import save_project

    save_project(Project(name="p"), tmp_path / "p")
    server = build_server(tmp_path / "p", "test")
    return {t.name for t in asyncio.run(server.list_tools())}


def test_every_skill_parses_and_names_its_adr():
    found = skills.skills()
    assert found, "no skills"
    for s in found.values():
        assert re.fullmatch(r"[a-z][a-z0-9-]*", s.name), s.name
        assert len(s.description) < 200 and s.body.strip()
        assert list(ADRS.glob(f"{s.adr}-*.md")), f"{s.name}: no ADR {s.adr}"
    assert {s.adr for s in found.values()} >= WITH_SKILLS


def test_skills_name_only_real_tools(tmp_path):
    tools = _tools(tmp_path)
    for s in skills.skills().values():
        names = "|".join(sorted(tools))
        called = set(re.findall(r"`([a-z_]+)\(", s.body)) | set(re.findall(rf"`({names})`", s.body))
        unknown = {t for t in re.findall(r"`([a-z]+_[a-z_]+)\(", s.body)} - tools
        assert not unknown, f"{s.name} names tools that don't exist: {unknown}"
        assert called <= tools | {"outline"}, f"{s.name}: {called - tools}"


def test_the_agent_lists_them_and_mcp_reads_them(tmp_path):
    pytest.importorskip("mcp")
    from puzzle.agent.agent import SYSTEM
    from puzzle.agent.mcp import build_server
    from puzzle.model.schema import Project
    from puzzle.project import save_project

    for s in skills.skills().values():
        assert f"- {s.name}: {s.description}" in SYSTEM
    save_project(Project(name="p"), tmp_path / "p")
    server = build_server(tmp_path / "p", "test")

    def call(tool, **arguments):
        result = asyncio.run(server.call_tool(tool, arguments))
        return result.structured_content.get("result", result.structured_content)

    listed = call("skills_list")["skills"]
    assert {"bolts", "beam-sections"} <= {s["name"] for s in listed}
    assert call("skill_read", name="bolts")["skill"].startswith("# bolts (ADR 0050)")
    found = call("sections_find", standard="aisc", family="W", contains="W12X2")
    assert {"W12X26", "W12X22"} <= {s["designation"] for s in found["sections"]}
