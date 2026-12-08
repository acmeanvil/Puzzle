"""MOOSE's elements (ADR 0111): libMesh's Lagrange elements under its solid mechanics,
heat transfer and electromagnetics modules, of the mesh's own order (`inputfile._order`:
second order when every solid block is). 3D solids only so far."""

from puzzle.elements import Element

REF = "MOOSE documentation"

ELEMENTS = [
    Element(
        "LAGRANGE FIRST",
        "solid_3d",
        ("tet4", "hex8"),
        "full",
        ("static", "modal", "transient", "contact", "plasticity", "large_deflection"),
        "First-order solids: the mesh's order when any block is first order; mortar contact "
        "with dual multipliers (the Hertz and stacked-block benchmarks).",
        "bending through few elements: stiff, as every linear tetrahedron.",
        True,
        REF + ", Physics/SolidMechanics/QuasiStatic",
    ),
    Element(
        "LAGRANGE SECOND",
        "solid_3d",
        ("tet10", "hex20", "hex27"),
        "full",
        ("static", "modal", "transient", "contact", "plasticity", "large_deflection"),
        "Second-order solids, when every block is: bending right on a free mesh; LE1 "
        "within 0.04 %.",
        "contact along a line or at a point (refused: it chattered); use a first-order mesh.",
        True,
        REF + ", Physics/SolidMechanics/QuasiStatic",
    ),
    Element(
        "Lagrangian kernels (new_system, TOTAL)",
        "solid_3d",
        ("tet4", "tet10", "hex8", "hex20", "hex27"),
        "large_rotation",
        ("static", "large_deflection"),
        "The total Lagrangian system, its stress from the deformation gradient: Neo-Hookean "
        "rubber (ADR 0111 step 6).",
        "thermal expansion or plasticity on the same material: refused.",
        True,
        REF + ", Solid mechanics, Lagrangian kernel system",
    ),
    Element(
        "LAGRANGE (2D, planar or axisymmetric)",
        "solid_2d",
        ("tri3", "tri6", "quad4", "quad8", "quad9"),
        "full",
        ("static",),
        "Plane strain, generalised plane strain and axisymmetric (RZ) solids.",
        "not written yet: 2D models are refused.",
        False,
        REF + ", planar_formulation, coord_type RZ",
    ),
    Element(
        "Shell (ADComputeIncrementalShellStrain)",
        "shell",
        ("quad4",),
        "thick_shell",
        ("static", "transient"),
        "Four-node Mindlin shells with rotations as unknowns.",
        "not written yet.",
        False,
        REF + ", Solid mechanics, shell elements",
    ),
    Element(
        "Beam (LineElementAction)",
        "beam",
        ("line2",),
        "timoshenko",
        ("static", "transient"),
        "Two-node Timoshenko beams with rotations as unknowns.",
        "not written yet.",
        False,
        REF + ", Physics/SolidMechanics/LineElement",
    ),
    Element(
        "LAGRANGE (temperature)",
        "thermal",
        ("tet4", "tet10", "hex8", "hex20", "hex27"),
        "lagrange",
        ("heat",),
        "Conduction, alone or with the structure in one Newton solve (HeatConduction).",
        "",
        True,
        REF + ", Heat transfer module, HeatConduction",
        ("heat_transfer",),
    ),
    Element(
        "LAGRANGE (electric potential)",
        "electromagnetic",
        ("tet4", "tet10", "hex8", "hex20", "hex27"),
        "lagrange",
        ("currents",),
        "Direct current by ∇·(σ∇V) = 0 (ADMatDiffusion), and Joule heating with it.",
        "",
        True,
        REF + ", ADMatDiffusion, ADJouleHeatingSource",
        ("electric_currents",),
    ),
]
