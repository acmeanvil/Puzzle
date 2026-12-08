"""Palace's elements (ADR 0111): MFEM's spaces of the solver setting `order` (default 2)
on Puzzle's mesh, read back at Puzzle's nodes."""

from puzzle.elements import Element

REF = 'Palace documentation, config["Solver"]["Order"]'

ELEMENTS = [
    Element(
        "ND (Nédélec), order p",
        "electromagnetic",
        ("tet4",),
        "edge",
        ("waves", "magnetics"),
        "Edge elements for E (eigenmodes, driven and transient ports) and for A "
        "(magnetostatics); order 2 by default, about four elements per wavelength then "
        "(`puzzle.waves`).",
        "curved (second-order) meshes and hexahedra: not benchmarked here.",
        True,
        REF,
        ("electromagnetic_waves", "magnetic_fields"),
    ),
    Element(
        "H1 (Lagrange), order p",
        "electromagnetic",
        ("tet4",),
        "lagrange",
        ("electrostatics",),
        "The electric potential for electrostatics, each terminal solved alone and the "
        "capacitance matrix summed from them.",
        "",
        True,
        REF,
        ("electrostatics",),
    ),
]
