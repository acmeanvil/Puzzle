"""An irradiation's history and cooling times as a step writes them (ADR 0112 step 5)."""

import pytest

from puzzle import irradiation as irr

DAY, YEAR = 86400.0, 365.25 * 86400.0


def test_times_in_their_units():
    assert irr.duration("2 fpy") == 2 * YEAR and irr.duration("1 y") == irr.duration("1 a")
    assert irr.duration("30 d") == 30 * DAY and irr.duration("90 min") == 5400.0
    assert irr.duration("3600") == 3600.0 and irr.duration(" 1.5e3 s ") == 1500.0
    for bad in ("two days", "3 parsecs", "-1 d"):
        with pytest.raises(irr.HistoryError):
            irr.duration(bad)


def test_a_history_of_pulses_and_dwells():
    h = irr.history("2 fpy at 1; 30 d at 0\n0.5 fpy at 0.8")
    assert [(s.seconds, s.share) for s in h] == [(2 * YEAR, 1.0), (30 * DAY, 0.0),
                                                  (0.5 * YEAR, 0.8)]  # fmt: skip
    assert irr.fluence_share(h) == pytest.approx(2.4 * YEAR)
    with pytest.raises(irr.HistoryError, match="<time> at <share>"):
        irr.history("2 fpy")
    with pytest.raises(irr.HistoryError, match="irradiates nothing"):
        irr.history("30 d at 0")
    with pytest.raises(irr.HistoryError, match="share is negative"):
        irr.history("1 d at -1")


def test_cooling_times_and_openmcs_timesteps():
    h = irr.history("10 d at 1; 1 d at 0.5")
    after = irr.cooling("0, 1 h, 1 d, 7 d")
    steps, shares, at = irr.schedule(h, after)
    # the history, then each interval between cooling times at 0
    assert steps == [10 * DAY, DAY, 3600.0, DAY - 3600.0, 6 * DAY]
    assert shares == [1.0, 0.5, 0.0, 0.0, 0.0]
    assert at == [2, 3, 4, 5]  # 0 after shutdown is index 2, shutdown itself
    with pytest.raises(irr.HistoryError, match="ascending"):
        irr.cooling("1 d, 1 h")
    assert irr.cooling("") == []


def test_the_chain_follows_the_library_and_joins_the_run_key(tmp_path, monkeypatch):
    from conftest_geometry import bar_project, write_bar_step

    from puzzle.model import Physics, SolveStep, Study
    from puzzle.model.schema import NuclearDataChoice
    from puzzle.nuclear_data import choice, store

    monkeypatch.setenv("PUZZLE_NUCLEAR_DATA", str(tmp_path / "nd"))
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"),
                                [Physics(type="radiation_transport")])  # fmt: skip
    study = project.add(Study(name="T", component=comp.id, solver="openmc",
                              steps=[SolveStep(type="stationary")],
                              nuclear_data=NuclearDataChoice(library="fendl-3.2c")))  # fmt: skip
    assert choice.chain(project, study) == ""  # no irradiation, no chain
    assert choice.run_key(project, study) == ["fendl-3.2c:not installed"]
    study.steps = [SolveStep(type="irradiation")]
    assert choice.chain(project, study) == "chain-tendl-2025-fns"
    folder = tmp_path / "chain"
    folder.mkdir()
    store.write_manifest(store.Installed(id="chain-tendl-2025-fns", path=folder,
                                         cross_sections=None, checksum="c", bytes=1, files=1,
                                         temperatures=[], installed="now"))  # fmt: skip
    assert choice.run_key(project, study) == ["fendl-3.2c:not installed",
                                              "chain-tendl-2025-fns:c"]  # fmt: skip
    study.nuclear_data = NuclearDataChoice(library="endf-b-vii.1")
    assert choice.chain(project, study) == "chain-endf-b7.1-pwr"
    study.nuclear_data = NuclearDataChoice(library="endf-b-vii.1", chain="chain-endf-b8.0-pwr")
    assert choice.chain(project, study) == "chain-endf-b8.0-pwr"
