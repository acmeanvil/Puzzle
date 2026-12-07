"""MOOSE's expert pass-through (ADR 0111 decision 3, ADR 0023): overrides by block path,
placed in the written input or refused, never dropped. Solved with them:
tests/integration/test_moose.py `test_settings_and_pass_through_are_written_and_solve`."""

import pytest

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import MooseAdapter
from puzzle.adapters.moose.expert import apply

INPUT = """[Mesh]
  [file]
    type = FileMeshGenerator
  []
[]
[Executioner]
  type = Steady
  nl_rel_tol = 1e-08
  [TimeStepper]
    nl_rel_tol = 3
  []
[]
"""


def test_a_parameter_is_replaced_in_its_own_block_or_added_at_its_end():
    out = apply(INPUT, {"Executioner/nl_rel_tol": "1e-10", "Executioner/nl_max_its": "30"})
    lines = out.split("\n")
    assert "  nl_rel_tol = 1e-10" in lines and "  nl_rel_tol = 1e-08" not in lines
    assert "    nl_rel_tol = 3" in lines  # the sub-block's own is left alone
    assert lines.index("  nl_max_its = 30") > lines.index("  [TimeStepper]")
    assert out.count("[Executioner]") == 1


def test_a_missing_block_is_made_under_the_deepest_one_there():
    out = apply(INPUT, {"Preconditioning/smp/type": "SMP", "Preconditioning/smp/full": "true",
                        "Mesh/file/extra/deep": "1"})  # fmt: skip
    assert "[Preconditioning]\n  [smp]\n    type = SMP\n    full = true\n  []\n[]" in out
    assert "    type = FileMeshGenerator\n    [extra]\n      deep = 1\n    []\n  []" in out
    assert out.endswith("\n")


@pytest.mark.parametrize(
    ("path", "value"),
    [("nl_rel_tol", "1"), ("Executioner/", "1"), ("Executioner/nl rel", "1"),
     ("Executioner/x", ""), ("Executioner/x", "[a]"), ("Executioner/x", "'a b"),
     ("Executioner/x", "1\n2")],
)  # fmt: skip
def test_malformed_entries_are_refused(path, value):
    with pytest.raises(InputError):
        apply(INPUT, {path: value})
    assert MooseAdapter().check_expert({path: value})


def test_own_settings_are_checked():
    from puzzle.model.schema import Study

    adapter = MooseAdapter()
    keys = {s.key for s in adapter.settings_schema()}
    assert keys == {"linear_tolerance", "automatic_scaling"}
    assert adapter.expert_help()
    study = Study(name="s", component="00000000-0000-0000-0000-000000000000", solver="moose",
                  solver_settings={"moose": {"linear_tol": 1e-9}})  # fmt: skip
    with pytest.raises(InputError, match="unknown solver settings"):
        adapter.solver_settings(study)
