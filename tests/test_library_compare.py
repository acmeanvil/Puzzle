"""Two libraries' runs compared (ADR 0112 step 4): a difference is significant only
beyond three times the runs' combined uncertainty."""

import numpy as np
import pytest

from puzzle.post.library_compare import compare, difference
from puzzle.results.model import Field


def _g(name, comps, values):
    return Field(name, "global", comps, np.array([0]), np.array([values], float))


def _run(tbr, tbr_sd, heat, heat_rel, element, element_rel):
    ids = np.array([3, 1, 2])
    return {
        "tritium_breeding_ratio": _g("tritium_breeding_ratio", [""], [tbr]),
        "tritium_breeding_ratio_std_dev": _g("tritium_breeding_ratio_std_dev", [""], [tbr_sd]),
        "body_nuclear_heating": _g("body_nuclear_heating", ["Wall", "Breeder"], heat),
        "body_nuclear_heating_rel_error": _g("body_nuclear_heating_rel_error",
                                             ["Wall", "Breeder"], heat_rel),  # fmt: skip
        "k_eff": _g("k_eff", [""], [1.0]),  # no error beside it: not compared
        "nuclear_heating": Field("nuclear_heating", "element", [""], ids,
                                 np.array(element, float).reshape(-1, 1)),  # fmt: skip
        "nuclear_heating_rel_error": Field("nuclear_heating_rel_error", "element", [""],
                                           ids, np.array(element_rel, float).reshape(-1, 1)),
    }


def test_differences_against_the_combined_uncertainty():
    a = _run(1.10, 0.003, [100.0, 50.0], [0.01, 0.02], [1.0, 2.0, 3.0], [0.1, 0.1, 0.1])
    b = _run(1.12, 0.004, [101.0, 50.5], [0.01, 0.02], [1.5, 2.0, 3.0], [0.1, 0.1, 0.1])
    rows = {(r.field, r.component): r for r in compare(a, b)}
    assert set(rows) == {("tritium_breeding_ratio", ""), ("body_nuclear_heating", "Wall"),
                         ("body_nuclear_heating", "Breeder")}  # fmt: skip
    tbr = rows[("tritium_breeding_ratio", "")]
    # 0.02 against sqrt(0.003^2 + 0.004^2) = 0.005: four sigma
    assert tbr.difference == pytest.approx(0.02 / 1.10) and tbr.sigma == pytest.approx(0.005 / 1.1)
    assert tbr.significant and "significant" in tbr.words()
    wall = rows[("body_nuclear_heating", "Wall")]
    # 1 W against sqrt(1^2 + 1.01^2) = 1.42 W
    assert not wall.significant and "within the statistics" in wall.words()


def test_an_element_field_difference_on_the_shared_elements():
    a = _run(1, 0.1, [1, 1], [0, 0], [1.0, 2.0, 3.0], [0.1, 0.1, 0.1])
    b = _run(1, 0.1, [1, 1], [0, 0], [1.5, 2.0, 3.0], [0.2, 0.1, 0.1])
    ids, delta, sd = difference(a, b, "nuclear_heating")
    assert ids.tolist() == [1, 2, 3]
    assert delta.tolist() == pytest.approx([0.0, 0.0, 0.5])
    assert sd[2] == pytest.approx(np.hypot(0.1, 0.3))
