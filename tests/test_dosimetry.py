"""IRDFF-II dosimetry cross sections (ADR 0112 step 4): reading ENDF TAB1 records without
openmc.data, the shipped reaction list, and the table as OpenMC's filter takes it."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from puzzle.nuclear_data import dosimetry


def _line(fields: list, mat: int, mf: int, mt: int, n: int) -> str:
    cells = "".join(f"{v:>11}" if isinstance(v, int) else f"{v:11.5e}"[-11:].rjust(11)
                    for v in fields)  # fmt: skip
    return f"{cells:<66}{mat:4d}{mf:2d}{mt:3d}{n:5d}\n"


def tab1(mat, mf, mt, head, c, x, y, laws=((None, 2),)) -> list[str]:
    """An ENDF section: HEAD, one or more TAB1 records (c: (C1, C2, L1, L2)), as written."""
    rows = [_line(list(head), mat, mf, mt, 1)]
    for (c1, c2, l1, l2), xs, ys, law in zip(c, x, y, laws, strict=True):
        n = len(xs)
        rows.append(_line([c1, c2, l1, l2, 1, n], mat, mf, mt, len(rows) + 1))
        rows.append(_line([n, law[1]], mat, mf, mt, len(rows) + 1))
        flat = [v for pair in zip(xs, ys, strict=True) for v in pair]
        for i in range(0, len(flat), 6):
            rows.append(_line(flat[i : i + 6], mat, mf, mt, len(rows) + 1))
    return rows


def endf_file(path: Path) -> Path:
    """Ni-58(n,p) (MAT 2825 MF3 MT103) with a step, and an MF10 section of two states."""
    lines = ["IRDFF-II stand-in" + " " * 49 + "   1 0  0    0\n"]
    lines += tab1(2825, 3, 103, [28058.0, 57.4, 0, 0, 0, 0], [(0.0, 4.0e5, 0, 0)],
                  [[1e6, 2e6, 2e6, 2e7]], [[0.0, 0.1, 0.2, 0.5]])  # fmt: skip
    lines += tab1(4931, 10, 4, [49115.0, 113.9, 0, 0, 2, 0],
                  [(3.4e5, 3.4e5, 49115, 0), (3.4e5, 3.4e5, 49115, 1)],
                  [[1e5, 2e7], [4e5, 1e6, 2e7]], [[0.0, 0.1], [0.0, 0.3, 0.2]],
                  laws=[(None, 2), (None, 2)])  # fmt: skip
    path.write_text("".join(lines), encoding="ascii")
    return path


def test_endf_numbers_in_all_their_spellings():
    assert dosimetry._number(" 1.234567+6") == 1.234567e6
    assert dosimetry._number("-2.5-11") == -2.5e-11
    assert dosimetry._number(" 1.30270+ 4") == 13027.0  # a space after the sign
    assert dosimetry._number(" 1.0E+06") == 1e6
    assert dosimetry._number("           ") == 0.0


def test_a_reaction_is_read_and_its_step_kept_for_the_filter(tmp_path):
    path = endf_file(tmp_path / "irdff.endf")
    reaction = {"mat": 2825, "mf": 3, "mt": 103, "sub": 0, "label": "Ni-58(n,p)"}
    t = dosimetry.table(path, reaction)
    assert t.energy.tolist() == [1e6, 2e6, 2e6, 2e7] and t.laws == (2,)
    assert t(1.5e6)[0] == pytest.approx(0.05) and t(1.1e7)[0] == pytest.approx(0.35)
    assert t(5e5)[0] == 0.0 and t(3e7)[0] == 0.0  # outside the table
    x, y, law = t.for_filter()
    # OpenMC crashes on a repeated energy: the second moved up 1e-9, the step kept
    assert x[2] == pytest.approx(2e6 * (1 + 1e-9), rel=1e-15) and x[2] > x[1]
    assert y == [0.0, 0.1, 0.2, 0.5] and law == "linear-linear"


def test_product_states_and_labels_come_from_mf10(tmp_path):
    found = dosimetry.index(endf_file(tmp_path / "irdff.endf"))
    assert [r["label"] for r in found] == ["Ni-58(n,p)", "In-115(n,n')In-115",
                                           "In-115(n,n')In-115m"]  # fmt: skip
    second = found[2]
    t = dosimetry.table(tmp_path / "irdff.endf", second)
    assert t.energy.tolist() == [4e5, 1e6, 2e7] and t(1e6)[0] == pytest.approx(0.3)


def test_the_interpolation_laws():
    x, y = np.array([1.0, 10.0]), np.array([1.0, 100.0])
    for law, at, want in ((1, 5.0, 1.0), (2, 5.5, 50.5), (5, np.sqrt(10), 10.0),
                          (3, np.sqrt(10), 50.5), (4, 5.5, 10.0)):  # fmt: skip
        t = dosimetry.Table(x, y, (2,), (law,))
        assert t(at)[0] == pytest.approx(want), law


def test_the_shipped_list():
    rows = dosimetry.reactions()
    assert len(rows) == 132 and [r["n"] for r in rows] == list(range(1, 133))
    labels = [r["label"] for r in rows]
    assert len(set(labels)) == len(labels)
    assert dosimetry.by_number(69)["label"] == "Ni-58(n,p)"
    assert {"Au-197(n,γ)", "Al-27(n,α)", "In-115(n,n')In-115m", "Nb-93(n,2n)Nb-92m"} <= set(labels)
    with pytest.raises(dosimetry.DosimetryError, match="no IRDFF-II reaction number 500"):
        dosimetry.by_number(500)
    from puzzle.model.catalog import VALUE_CHOICES

    assert VALUE_CHOICES[("dosimetry_reaction", "reaction")][68] == ("Ni-58(n,p)", 69.0)


INSTALLED = Path(os.environ.get("APPDATA", "")) / "Puzzle" / "nuclear-data" / "irdff-ii"


@pytest.mark.skipif(not (INSTALLED / "IRDFF-II.endf").is_file(), reason="IRDFF-II not here")
def test_the_installed_library_against_step_0():
    """Ni-58(n,p): 133 points, 7 steps, 364.0 mb at 14 MeV, as openmc.data read it in
    step 0; and the shipped list is what this file gives."""
    path = INSTALLED / "IRDFF-II.endf"
    t = dosimetry.table(path, dosimetry.by_number(69))
    assert len(t.energy) == 133 and int((np.diff(t.energy) == 0).sum()) == 7
    assert t(14e6)[0] * 1e3 == pytest.approx(364.0, abs=0.05)
    shipped = [{k: r[k] for k in r if k != "n"} for r in dosimetry.reactions()]
    assert dosimetry.index(path) == shipped
