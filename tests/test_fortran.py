"""Numbers as Fortran solvers print them (`puzzle.fortran`)."""

import numpy as np
import pytest

from puzzle.adapters.calculix.inp import read_totals
from puzzle.fortran import fortran_float


@pytest.mark.parametrize(
    "text, value",
    [
        ("-4.101371-105", -4.101371e-105),
        (" 1.5+100", 1.5e100),
        ("0.7203766E+00", 0.7203766),
        ("1.0D-03", 1e-3),
        ("12", 12.0),
    ],
)
def test_reads_what_fortran_prints(text, value):
    assert fortran_float(text) == pytest.approx(value, rel=1e-12)


@pytest.mark.parametrize("text", ["", "abc", "1-2", "3-105-2"])
def test_refuses_what_is_no_number(text):
    with pytest.raises(ValueError):
        fortran_float(text)


def test_calculix_totals_with_a_three_digit_exponent():
    dat = (
        "\n                        S T E P       1\n\n"
        " total force (fx,fy,fz) for set PUSHED and time  0.1000000E+00\n\n"
        "       -4.101371-105  3.555780E-03  1.257380-102\n"
    )
    ((step, time, totals),) = read_totals(dat)
    assert (step, time) == (1, 0.1)
    assert np.allclose(totals["PUSHED"], [0.0, 3.55578e-3, 0.0])
