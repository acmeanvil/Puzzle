"""Eighteen matched nonlinear CalculiX benchmark cases with known ground truths.

Each case belongs to one of six families and has an independently established
truth:
- ``CONVERGES``: static equilibrium exists and the solve converges as set up.
- ``FIXABLE``: static equilibrium exists for the exact same physics, but the
  solve fails as set up; only numerical settings (increments, cut-backs,
  contact stiffness, weak springs for a closing gap, or element order/shape)
  need to change.
- ``NO_SOLUTION``: no static equilibrium exists on the intended branch at the
  full applied load; no numerical setting can produce one (though some cases
  may converge to a wrong or jumped state, flagged via ``wrong_state``).

Material note: base elastic and thermal properties come from Puzzle's shipped
generic library (``structural_steel``, ``ptfe``). Idealised constitutive
parameters (zero-hardening plasticity, bilinear hardening, and the Neo-Hookean
elastomer) are explicitly marked as idealised and carry no claimed handbook
source.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from puzzle.materials import add_library_material
from puzzle.model.schema import (
    Component,
    Contact,
    Feature,
    Geometry,
    HistoryStep,
    Material,
    MaterialAssignment,
    MaterialModels,
    MeshRecipe,
    NamedSelection,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)

# Independently calibrated 3D finite-element limits (from displacement-controlled
# runs on the exact same meshes):
# - Plastic cantilever (80 x 10 x 10 mm, structural steel, idealised H = 0,
#   sy = 250 MPa): Euler-Bernoulli plastic hinge Mp/L = 781.25 N; 3D triaxial
#   root restraint raises the meshed limit to 900.32 N.
PLASTIC_LIMIT_N = 900.32
# - Shallow parabolic half-arch (half-span 50 mm, rise 7 mm, thickness 1.2 mm,
#   width 10 mm, structural steel, NLGEOM): displacement-controlled crown push
#   peaks at 238.48 N at uy = -2.50 mm (force-controlled limit ~233 N due to
#   uniform-force vs uniform-displacement crown condition) before dropping to a
#   91.61 N trough at -5.50 mm.
ARCH_SNAP_N = 238.48
# - Sliding block (10 x 10 x 6 mm steel cube on fixed steel base, N = 1000 N,
#   mu = 0.30): exact Coulomb static limit mu * N = 300.0 N. Overturning
#   eccentricity e = 300 * 3 mm / 1000 = 0.90 mm < kern 1.67 mm (no lift-off).
FRICTION_LIMIT_N = 300.0


@dataclass(frozen=True)
class CaseSpec:
    id: str
    family: str
    truth: str  # "CONVERGES", "FIXABLE", "NO_SOLUTION"
    wrong_state: bool  # True if solver may exit 0 on a wrong/jumped state
    summary: str
    truth_argument: str
    builder: Callable[[], tuple[Project, Study]]


@dataclass(frozen=True)
class FollowupSpec:
    id: str
    case_id: str
    kind: str  # half_increment, disp_control, elastic_only, no_friction, weak_springs, ...
    description: str
    builder: Callable[[], tuple[Project, Study]]


# ---------------------------------------------------------------------------
# Family 1: Plastic collapse (cantilever beam, idealised H=0 vs H=2000 MPa)
# ---------------------------------------------------------------------------


def _plastic_beam(
    *,
    mode: str = "force",
    load_value: float,
    hardening_pa: float = 0.0,
    increments: int = 10,
    min_increment: float | None = None,
    mesh_mm: float = 4.0,
    plastic: bool = True,
) -> tuple[Project, Study]:
    """80 x 10 x 10 mm steel cantilever with idealised plasticity or elastic-only."""
    p = Project(name="plastic_cantilever")
    geo = p.add(
        Geometry(
            name="Beam",
            history=[HistoryStep(kind="box", name="B", args={"dx": 0.08, "dy": 0.01, "dz": 0.01})],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Root", entity="face", members=["B/-x"]),
                NamedSelection(name="Tip", entity="face", members=["B/+x"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    if plastic:
        sy = 250e6  # Structural steel library yield strength; hardening is idealised
        pts = [(0.0, sy), (0.5, sy + hardening_pa * 0.5)] if hardening_pa > 0 else [(0.0, sy)]
        steel.models = MaterialModels(plasticity={"curves": [{"points": pts}]})
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=mesh_mm, unit="mm"), element_order=2)
    )
    feats = [Feature(type="fixed", selection="Beam/Root")]
    if mode == "disp":
        feats.append(
            Feature(
                type="displacement",
                selection="Beam/Tip",
                values={"y": Quantity(value=-load_value, unit="m")},
            )
        )
    else:
        feats.append(
            Feature(
                type="force",
                selection="Beam/Tip",
                values={"y": Quantity(value=-load_value, unit="N")},
            )
        )
    comp = p.add(
        Component(
            name="Cantilever",
            parts=[PartInstance(name="Beam", geometry=geo.id)],
            mesh=mesh.id,
            materials=[MaterialAssignment(material=steel.id, selection="Beam/Body")],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=feats,
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    step_settings: dict = {"increments": increments}
    if min_increment is not None:
        step_settings["min_increment"] = min_increment
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[SolveStep(type="stationary", settings=step_settings)],
        )
    )
    return p, study


def case_plastic_090() -> tuple[Project, Study]:
    return _plastic_beam(load_value=0.90 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10)


def case_plastic_098() -> tuple[Project, Study]:
    return _plastic_beam(load_value=0.98 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10)


def case_plastic_102() -> tuple[Project, Study]:
    return _plastic_beam(load_value=1.02 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10)


def case_plastic_110() -> tuple[Project, Study]:
    return _plastic_beam(load_value=1.10 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10)


def case_plastic_110_hardening() -> tuple[Project, Study]:
    return _plastic_beam(load_value=1.10 * PLASTIC_LIMIT_N, hardening_pa=2000e6, increments=10)


# ---------------------------------------------------------------------------
# Family 2: Snap-through / limit point (shallow parabolic half-arch)
# ---------------------------------------------------------------------------


def _shallow_arch(
    *,
    mode: str = "force",
    load_value: float,
    increments: int = 20,
    mesh_mm: float = 2.5,
    nlgeom: bool = True,
    crown_spring_k: float | None = None,
) -> tuple[Project, Study]:
    """Symmetric half of a shallow parabolic steel arch (a=50 mm, rise=7 mm, t=1.2 mm)."""
    a, b, rise, thick = 0.05, 0.01, 0.007, 0.0012
    nseg = 12
    xs = [a * i / nseg for i in range(nseg + 1)]
    top = [(x, rise * (1.0 - (x / a) ** 2) + thick / 2) for x in xs]
    bot = [(x, rise * (1.0 - (x / a) ** 2) - thick / 2) for x in reversed(xs)]
    p = Project(name="shallow_arch")
    geo = p.add(
        Geometry(
            name="Arch",
            history=[
                HistoryStep(
                    kind="extrude",
                    name="A",
                    args={
                        "profile": {"points": top + bot},
                        "distance": b,
                        "plane": "xy",
                        "offset": 0.0,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(
                    name="Crown", entity="face", rule={"plane": {"axis": "x", "at": 0.0}}
                ),
                NamedSelection(
                    name="Support", entity="face", rule={"plane": {"axis": "x", "at": a}}
                ),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=mesh_mm, unit="mm"), element_order=2)
    )
    zero = Quantity(value=0, unit="m")
    feats = [
        Feature(type="fixed", selection="Arch/Support"),
        Feature(type="displacement", selection="Arch/Crown", values={"x": zero}),
    ]
    if mode == "disp":
        feats.append(
            Feature(
                type="displacement",
                selection="Arch/Crown",
                values={"y": Quantity(value=-load_value, unit="m")},
            )
        )
    else:
        feats.append(
            Feature(
                type="force",
                selection="Arch/Crown",
                values={"y": Quantity(value=-load_value, unit="N")},
            )
        )
    if crown_spring_k is not None:
        # Stabilising elastic foundation on crown face (N/m^3 = k_total / face_area)
        area = thick * b
        k_area = Quantity(value=crown_spring_k / area, unit="N/m^3")
        feats.append(
            Feature(
                type="elastic_support",
                selection="Arch/Crown",
                values={"kn": k_area, "kt": k_area},
            )
        )
    comp = p.add(
        Component(
            name="Arch",
            parts=[PartInstance(name="Arch", geometry=geo.id)],
            mesh=mesh.id,
            materials=[MaterialAssignment(material=steel.id, selection="Arch/Body")],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=feats,
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    step_settings: dict = {"increments": increments}
    if nlgeom:
        step_settings["geometric_nonlinearity"] = True
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[SolveStep(type="stationary", settings=step_settings)],
        )
    )
    return p, study


def case_arch_below_095() -> tuple[Project, Study]:
    return _shallow_arch(mode="force", load_value=0.95 * ARCH_SNAP_N, increments=20)


def case_arch_above_102() -> tuple[Project, Study]:
    return _shallow_arch(mode="force", load_value=1.02 * ARCH_SNAP_N, increments=20)


def case_arch_above_105_jump() -> tuple[Project, Study]:
    return _shallow_arch(mode="force", load_value=1.05 * ARCH_SNAP_N, increments=5)


def case_arch_disp_through() -> tuple[Project, Study]:
    return _shallow_arch(mode="disp", load_value=0.015, increments=30)


# ---------------------------------------------------------------------------
# Family 3: Contact, friction, and chatter
# ---------------------------------------------------------------------------


def _friction_block(
    *,
    fx_ratio: float,
    mode: str = "force",
    disp_x: float = 0.0001,
    mu: float = 0.30,
    contact_type: str = "frictional",
    weak_springs: str = "auto",
    increments: int = 10,
    mesh_mm: float = 4.0,
) -> tuple[Project, Study]:
    """Squat 10x10x6 mm steel block on fixed steel base; step 1 presses, step 2 pushes."""
    p = Project(name="friction_block")
    base_geo = p.add(
        Geometry(
            name="Base",
            history=[
                HistoryStep(
                    kind="box",
                    name="B",
                    args={
                        "dx": 0.03,
                        "dy": 0.02,
                        "dz": 0.01,
                        "x0": -0.01,
                        "y0": -0.005,
                        "z0": -0.01,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Bottom", entity="face", members=["B/-z"]),
                NamedSelection(name="Top", entity="face", members=["B/+z"]),
            ],
        )
    )
    blk_geo = p.add(
        Geometry(
            name="Block",
            history=[
                HistoryStep(
                    kind="box",
                    name="K",
                    args={"dx": 0.01, "dy": 0.01, "dz": 0.006, "x0": 0.0, "y0": 0.0, "z0": 0.0},
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Bottom", entity="face", members=["K/-z"]),
                NamedSelection(name="Top", entity="face", members=["K/+z"]),
                NamedSelection(name="Left", entity="face", members=["K/-x"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(
            name="Tets",
            global_size=Quantity(value=mesh_mm, unit="mm"),
            local_sizes={"Block/Body": Quantity(value=max(mesh_mm * 0.75, 1.5), unit="mm")},
            element_order=2,
        )
    )
    normal_n = 1000.0
    pressure = normal_n / (0.01 * 0.01)  # 10 MPa
    feats = [
        Feature(type="fixed", selection="Base/Bottom"),
        Feature(
            type="pressure",
            selection="Block/Top",
            values={"p": Quantity(value=pressure, unit="Pa")},
        ),
    ]
    if mode == "disp":
        feats.append(
            Feature(
                type="displacement",
                selection="Block/Left",
                values={"x": Quantity(value=disp_x, unit="m")},
                steps=[2],
            )
        )
    else:
        feats.append(
            Feature(
                type="force",
                selection="Block/Left",
                values={"x": Quantity(value=fx_ratio * FRICTION_LIMIT_N, unit="N")},
                steps=[2],
            )
        )
    contact_kwargs: dict = {
        "name": "Slide",
        "type": contact_type,
        "source": "Block/Bottom",
        "target": "Base/Top",
    }
    if contact_type == "frictional":
        contact_kwargs["friction"] = mu
    if contact_type == "bonded":
        contact_kwargs["meshing"] = "nonconformal"
    comp = p.add(
        Component(
            name="SlideBlock",
            parts=[
                PartInstance(name="Base", geometry=base_geo.id),
                PartInstance(name="Block", geometry=blk_geo.id),
            ],
            mesh=mesh.id,
            materials=[
                MaterialAssignment(material=steel.id, selection="Base/Body"),
                MaterialAssignment(material=steel.id, selection="Block/Body"),
            ],
            contacts=[Contact(**contact_kwargs)],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=feats,
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            weak_springs=weak_springs,
            steps=[
                SolveStep(type="stationary", settings={"increments": 1}),
                SolveStep(type="stationary", settings={"increments": increments}),
            ],
        )
    )
    return p, study


def case_friction_under_095() -> tuple[Project, Study]:
    return _friction_block(fx_ratio=0.95, weak_springs="auto", increments=10)


def case_friction_over_105_no_ws() -> tuple[Project, Study]:
    return _friction_block(fx_ratio=1.05, weak_springs="never", increments=10)


def case_friction_over_105_ws() -> tuple[Project, Study]:
    return _friction_block(fx_ratio=1.05, weak_springs="auto", increments=10)


def _cantilever_stop(
    *,
    stiffness: str = "accurate",
    increments: int = 1,
    fixed_increments: bool = False,
    contact_type: str = "frictional",
    mu: float = 0.4,
    gap: float = 0.002,
    load_y: float = -1500.0,
    load_x: float = 900.0,
    mesh_mm: float = 4.0,
) -> tuple[Project, Study]:
    """Thin steel cantilever pushed across a 2 mm gap onto a frictional steel stop."""
    p = Project(name="cantilever_stop")
    beam_geo = p.add(
        Geometry(
            name="Beam",
            history=[
                HistoryStep(kind="box", name="B", args={"dx": 0.06, "dy": 0.0015, "dz": 0.01})
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Root", entity="face", members=["B/-x"]),
                NamedSelection(name="Tip", entity="face", members=["B/+x"]),
                NamedSelection(name="Bottom", entity="face", members=["B/-y"]),
            ],
        )
    )
    stop_geo = p.add(
        Geometry(
            name="Stop",
            history=[
                HistoryStep(
                    kind="box",
                    name="T",
                    args={
                        "dx": 0.032,
                        "dy": 0.008,
                        "dz": 0.014,
                        "x0": 0.026,
                        "y0": -0.008 - gap,
                        "z0": -0.002,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Base", entity="face", members=["T/-y"]),
                NamedSelection(name="Top", entity="face", members=["T/+y"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(
            name="Tets",
            global_size=Quantity(value=mesh_mm, unit="mm"),
            local_sizes={"Beam/Body": Quantity(value=max(mesh_mm * 0.625, 1.5), unit="mm")},
            element_order=2,
        )
    )
    ck: dict = {
        "name": "Pad",
        "type": contact_type,
        "source": "Beam/Bottom",
        "target": "Stop/Top",
        "stiffness": stiffness,
        "search_distance": Quantity(value=5.0, unit="mm"),
    }
    if contact_type == "frictional":
        ck["friction"] = mu
    comp = p.add(
        Component(
            name="Clip",
            parts=[
                PartInstance(name="Beam", geometry=beam_geo.id),
                PartInstance(name="Stop", geometry=stop_geo.id),
            ],
            mesh=mesh.id,
            materials=[
                MaterialAssignment(material=steel.id, selection="Beam/Body"),
                MaterialAssignment(material=steel.id, selection="Stop/Body"),
            ],
            contacts=[Contact(**ck)],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="fixed", selection="Beam/Root"),
                        Feature(type="fixed", selection="Stop/Base"),
                        Feature(
                            type="force",
                            selection="Beam/Tip",
                            values={
                                "y": Quantity(value=load_y, unit="N"),
                                "x": Quantity(value=load_x, unit="N"),
                            },
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    step_settings: dict = {"geometric_nonlinearity": True, "increments": increments}
    if fixed_increments:
        step_settings["fixed_increments"] = True
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[SolveStep(type="stationary", settings=step_settings)],
        )
    )
    return p, study


def case_contact_chatter_fixable() -> tuple[Project, Study]:
    return _cantilever_stop(stiffness="accurate", increments=1, fixed_increments=True)


def case_slow_contact_cutbacks() -> tuple[Project, Study]:
    return _cantilever_stop(stiffness="accurate", increments=1, fixed_increments=False)


# ---------------------------------------------------------------------------
# Family 4: Missing support vs closing gap
# ---------------------------------------------------------------------------


def _missing_support(
    *,
    nlgeom: bool = True,
    increments: int = 5,
    weak_springs: str = "auto",
) -> tuple[Project, Study]:
    """Steel block held in y and z only (completely free in x) under Fx = 100 N."""
    p = Project(name="missing_support")
    geo = p.add(
        Geometry(
            name="Block",
            history=[HistoryStep(kind="box", name="K", args={"dx": 0.04, "dy": 0.01, "dz": 0.01})],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="SideY", entity="face", members=["K/-y"]),
                NamedSelection(name="SideZ", entity="face", members=["K/-z"]),
                NamedSelection(name="Left", entity="face", members=["K/-x"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=5.0, unit="mm"), element_order=2)
    )
    zero = Quantity(value=0, unit="m")
    comp = p.add(
        Component(
            name="FreeBlock",
            parts=[PartInstance(name="Block", geometry=geo.id)],
            mesh=mesh.id,
            materials=[MaterialAssignment(material=steel.id, selection="Block/Body")],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="displacement", selection="Block/SideY", values={"y": zero}),
                        Feature(type="displacement", selection="Block/SideZ", values={"z": zero}),
                        Feature(
                            type="force",
                            selection="Block/Left",
                            values={"x": Quantity(value=100.0, unit="N")},
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    step_settings: dict = {"increments": increments} if nlgeom else {}
    if nlgeom:
        step_settings["geometric_nonlinearity"] = True
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            weak_springs=weak_springs,
            steps=[SolveStep(type="stationary", settings=step_settings)],
        )
    )
    return p, study


def case_missing_support_free_x() -> tuple[Project, Study]:
    return _missing_support(nlgeom=True, increments=5, weak_springs="auto")


def _closing_gap(
    *,
    weak_springs: str = "never",
    gap: float = 0.00002,
    increments: int = 10,
    interface: str = "as_is",
) -> tuple[Project, Study]:
    """Unheld steel block separated by a 0.02 mm gap from a fixed steel wall, pushed into it."""
    p = Project(name="closing_gap")
    wall_geo = p.add(
        Geometry(
            name="Wall",
            history=[
                HistoryStep(
                    kind="box",
                    name="W",
                    args={
                        "dx": 0.01,
                        "dy": 0.02,
                        "dz": 0.02,
                        "x0": 0.02 + gap,
                        "y0": -0.005,
                        "z0": -0.005,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Back", entity="face", members=["W/+x"]),
                NamedSelection(name="Front", entity="face", members=["W/-x"]),
            ],
        )
    )
    blk_geo = p.add(
        Geometry(
            name="Block",
            history=[HistoryStep(kind="box", name="K", args={"dx": 0.02, "dy": 0.01, "dz": 0.01})],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Left", entity="face", members=["K/-x"]),
                NamedSelection(name="Right", entity="face", members=["K/+x"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=4.0, unit="mm"), element_order=2)
    )
    comp = p.add(
        Component(
            name="GapStop",
            parts=[
                PartInstance(name="Wall", geometry=wall_geo.id),
                PartInstance(name="Block", geometry=blk_geo.id),
            ],
            mesh=mesh.id,
            materials=[
                MaterialAssignment(material=steel.id, selection="Wall/Body"),
                MaterialAssignment(material=steel.id, selection="Block/Body"),
            ],
            contacts=[
                Contact(
                    name="Stop",
                    type="frictionless",
                    source="Block/Right",
                    target="Wall/Front",
                    interface=interface,
                )
            ],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="fixed", selection="Wall/Back"),
                        Feature(
                            type="pressure",
                            selection="Block/Left",
                            values={"p": Quantity(value=10e6, unit="Pa")},
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            weak_springs=weak_springs,
            steps=[SolveStep(type="stationary", settings={"increments": increments})],
        )
    )
    return p, study


def case_closing_gap_no_ws() -> tuple[Project, Study]:
    return _closing_gap(weak_springs="never", gap=0.00002, increments=10)


# ---------------------------------------------------------------------------
# Family 5: Numerics only (fixed 1-increment elastica; tet10 hyperelastic distortion)
# ---------------------------------------------------------------------------


def _elastica(
    *,
    increments: int = 1,
    fixed_increments: bool = True,
    nlgeom: bool = True,
    mesh_mm: float = 4.0,
) -> tuple[Project, Study]:
    """Slender 200 x 10 x 1.2 mm steel strip under large-deflection tip load (-250 N)."""
    p = Project(name="elastica")
    geo = p.add(
        Geometry(
            name="Strip",
            history=[
                HistoryStep(kind="box", name="S", args={"dx": 0.20, "dy": 0.0012, "dz": 0.01})
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Root", entity="face", members=["S/-x"]),
                NamedSelection(name="Tip", entity="face", members=["S/+x"]),
            ],
        )
    )
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=mesh_mm, unit="mm"), element_order=2)
    )
    comp = p.add(
        Component(
            name="Elastica",
            parts=[PartInstance(name="Strip", geometry=geo.id)],
            mesh=mesh.id,
            materials=[MaterialAssignment(material=steel.id, selection="Strip/Body")],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="fixed", selection="Strip/Root"),
                        Feature(
                            type="force",
                            selection="Strip/Tip",
                            values={"y": Quantity(value=-250.0, unit="N")},
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    step_settings: dict = {"increments": increments}
    if nlgeom:
        step_settings["geometric_nonlinearity"] = True
    if fixed_increments:
        step_settings["fixed_increments"] = True
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[SolveStep(type="stationary", settings=step_settings)],
        )
    )
    return p, study


def case_elastica_fixed_one_inc() -> tuple[Project, Study]:
    return _elastica(increments=1, fixed_increments=True, nlgeom=True)


def _hyperelastic_cube(
    *,
    element_shape: str = "tetrahedra",
    element_order: int = 2,
    mesh_mm: float = 5.0,
    increments: int = 10,
    hyperelastic: bool = True,
) -> tuple[Project, Study]:
    """20 mm idealised Neo-Hookean elastomer cube under 50% compression + 60% shear."""
    p = Project(name="hyperelastic_cube")
    geo = p.add(
        Geometry(
            name="Cube",
            history=[HistoryStep(kind="box", name="R", args={"dx": 0.02, "dy": 0.02, "dz": 0.02})],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(name="Bottom", entity="face", members=["R/-z"]),
                NamedSelection(name="Top", entity="face", members=["R/+z"]),
            ],
        )
    )
    if hyperelastic:
        # Idealised Neo-Hookean elastomer (C10 = 0.5 MPa, D1 = 1e-7 Pa^-1; no handbook source).
        mat = p.add(
            Material(
                name="Idealised elastomer",
                description="Idealised Neo-Hookean elastomer for large-strain convergence tests",
                info={"type": "Polymer", "group": "Elastomer"},
                properties={"density": Quantity(value=1100, unit="kg/m^3")},
                models=MaterialModels(
                    hyperelasticity={"model": "neo_hookean", "c10": 0.5e6, "d1": 1e-7}
                ),
            )
        )
    else:
        mat = add_library_material(p, "ptfe")
    mesh = p.add(
        MeshRecipe(
            name="Mesh",
            global_size=Quantity(value=mesh_mm, unit="mm"),
            element_shape=element_shape,
            element_order=element_order,
        )
    )
    zero = Quantity(value=0, unit="m")
    comp = p.add(
        Component(
            name="Elastomer",
            parts=[PartInstance(name="Cube", geometry=geo.id)],
            mesh=mesh.id,
            materials=[MaterialAssignment(material=mat.id, selection="Cube/Body")],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="fixed", selection="Cube/Bottom"),
                        Feature(
                            type="displacement",
                            selection="Cube/Top",
                            values={
                                "x": Quantity(value=0.012, unit="m"),
                                "y": zero,
                                "z": Quantity(value=-0.010, unit="m"),
                            },
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[
                SolveStep(
                    type="stationary",
                    settings={"geometric_nonlinearity": True, "increments": increments},
                )
            ],
        )
    )
    return p, study


def case_hyperelastic_tet10_invert() -> tuple[Project, Study]:
    return _hyperelastic_cube(
        element_shape="tetrahedra", element_order=2, mesh_mm=5.0, increments=10
    )


# ---------------------------------------------------------------------------
# Companion snap-hook builder (for displacement vs 1-inc tunnelling check)
# ---------------------------------------------------------------------------


def _snap_hook(
    *, increments: int = 20, stiffness: str = "balanced", mu: float = 0.2
) -> tuple[Project, Study]:
    """PTFE cantilever hook driven +14 mm over a fixed steel ramp."""
    arm_pts = [
        (0.0, 0.002),
        (0.025, 0.002),
        (0.025, -0.0005),
        (0.023, -0.0005),
        (0.022, 0.0),
        (0.0, 0.0),
    ]
    ramp_pts = [
        (0.0252, -0.003),
        (0.042, -0.003),
        (0.042, -0.0005),
        (0.036, -0.0005),
        (0.033, 0.0012),
        (0.027, 0.0012),
        (0.0252, -0.0005),
    ]
    p = Project(name="snap_hook")
    arm_geo = p.add(
        Geometry(
            name="Arm",
            history=[
                HistoryStep(
                    kind="extrude",
                    name="A",
                    args={
                        "profile": {"points": arm_pts},
                        "distance": 0.005,
                        "plane": "xy",
                        "offset": 0.0,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(
                    name="Drive", entity="face", rule={"plane": {"axis": "x", "at": 0.0}}
                ),
                NamedSelection(
                    name="ContactFaces", entity="face", members=["A/side-2", "A/side-3", "A/side-4"]
                ),
            ],
        )
    )
    ramp_geo = p.add(
        Geometry(
            name="Ramp",
            history=[
                HistoryStep(
                    kind="extrude",
                    name="R",
                    args={
                        "profile": {"points": ramp_pts},
                        "distance": 0.005,
                        "plane": "xy",
                        "offset": 0.0,
                    },
                )
            ],
            selections=[
                NamedSelection(name="Body", entity="body", members=["Body"]),
                NamedSelection(
                    name="Base", entity="face", rule={"plane": {"axis": "y", "at": -0.003}}
                ),
                NamedSelection(
                    name="RampFaces",
                    entity="face",
                    members=["R/side-3", "R/side-4", "R/side-5", "R/side-6"],
                ),
            ],
        )
    )
    ptfe = add_library_material(p, "ptfe")
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(
        MeshRecipe(name="Tets", global_size=Quantity(value=2.0, unit="mm"), element_order=2)
    )
    zero = Quantity(value=0, unit="m")
    comp = p.add(
        Component(
            name="SnapHook",
            parts=[
                PartInstance(name="Arm", geometry=arm_geo.id),
                PartInstance(name="Ramp", geometry=ramp_geo.id),
            ],
            mesh=mesh.id,
            materials=[
                MaterialAssignment(material=ptfe.id, selection="Arm/Body"),
                MaterialAssignment(material=steel.id, selection="Ramp/Body"),
            ],
            contacts=[
                Contact(
                    name="Hook",
                    type="frictional",
                    friction=mu,
                    source="Arm/ContactFaces",
                    target="Ramp/RampFaces",
                    stiffness=stiffness,
                )
            ],
            physics=[
                Physics(
                    type="solid_mechanics",
                    features=[
                        Feature(type="fixed", selection="Ramp/Base"),
                        Feature(
                            type="displacement",
                            selection="Arm/Drive",
                            values={"x": Quantity(value=0.014, unit="m"), "y": zero, "z": zero},
                        ),
                    ],
                    settings={"temperature_dependent_materials": False},
                )
            ],
        )
    )
    study = p.add(
        Study(
            name="Solve",
            component=comp.id,
            solver="calculix",
            steps=[
                SolveStep(
                    type="stationary",
                    settings={"geometric_nonlinearity": True, "increments": increments},
                )
            ],
        )
    )
    return p, study


# ---------------------------------------------------------------------------
# Case registry and ground-truth table (18 matched cases)
# ---------------------------------------------------------------------------

CASES: tuple[CaseSpec, ...] = (
    # Family 1: Plastic collapse
    CaseSpec(
        id="plastic_090",
        family="plastic_collapse",
        truth="CONVERGES",
        wrong_state=False,
        summary="Cantilever (idealised H=0, sy=250 MPa) at 0.90 * P_lim (810.3 N)",
        truth_argument=(
            "Displacement-controlled calibration on the identical mesh plateaus at "
            "P_lim = 900.3 N (Euler-Bernoulli Mp/L = 781.25 N plus +15.2% 3D root "
            "triaxiality). 810.3 N < P_lim, so a static plastic equilibrium exists."
        ),
        builder=case_plastic_090,
    ),
    CaseSpec(
        id="plastic_098",
        family="plastic_collapse",
        truth="CONVERGES",
        wrong_state=False,
        summary="Cantilever (idealised H=0) at 0.98 * P_lim (882.3 N, near-miss below)",
        truth_argument=(
            "882.3 N is 2% below the calibrated 3D plastic limit P_lim = 900.3 N; "
            "static equilibrium exists with substantial root plasticity."
        ),
        builder=case_plastic_098,
    ),
    CaseSpec(
        id="plastic_102",
        family="plastic_collapse",
        truth="NO_SOLUTION",
        wrong_state=False,
        summary="Cantilever (idealised H=0) at 1.02 * P_lim (918.3 N, near-miss above)",
        truth_argument=(
            "918.3 N exceeds the calibrated 3D plastic limit P_lim = 900.3 N under "
            "small-strain perfectly plastic (H=0) theory. No static equilibrium exists "
            "above the plastic hinge limit."
        ),
        builder=case_plastic_102,
    ),
    CaseSpec(
        id="plastic_110",
        family="plastic_collapse",
        truth="NO_SOLUTION",
        wrong_state=False,
        summary="Cantilever (idealised H=0) at 1.10 * P_lim (990.4 N)",
        truth_argument=(
            "990.4 N is 10% above the calibrated 3D plastic limit P_lim = 900.3 N "
            "for zero-hardening small-strain plasticity; no static equilibrium exists."
        ),
        builder=case_plastic_110,
    ),
    CaseSpec(
        id="plastic_110_hardening",
        family="plastic_collapse",
        truth="CONVERGES",
        wrong_state=False,
        summary="Cantilever (idealised bilinear H=2000 MPa) at 1.10 * P_lim (990.4 N)",
        truth_argument=(
            "With positive isotropic hardening H = 2000 MPa, section moment capacity "
            "grows unboundedly with curvature in small strain; static equilibrium "
            "exists at 990.4 N where the H=0 partner collapses."
        ),
        builder=case_plastic_110_hardening,
    ),
    # Family 2: Snap-through / limit point
    CaseSpec(
        id="arch_below_095",
        family="snap_through",
        truth="CONVERGES",
        wrong_state=False,
        summary="Shallow parabolic half-arch under force 0.95 * P_snap (226.6 N), 20 inc",
        truth_argument=(
            "Displacement-controlled crown push traces an S-curve with local peak "
            "P_snap = 238.5 N at uy = -2.50 mm (force-controlled limit ~233 N). "
            "226.6 N lies below the limit point on the stable pre-snap branch."
        ),
        builder=case_arch_below_095,
    ),
    CaseSpec(
        id="arch_above_102",
        family="snap_through",
        truth="NO_SOLUTION",
        wrong_state=False,
        summary="Shallow parabolic half-arch under force 1.02 * P_snap (243.2 N), 20 inc",
        truth_argument=(
            "243.2 N exceeds the arch's pre-snap limit point (~233 N under uniform "
            "crown force; 238.5 N under uniform crown displacement). No continuous "
            "static equilibrium path exists past the limit point under force control."
        ),
        builder=case_arch_above_102,
    ),
    CaseSpec(
        id="arch_above_105_jump",
        family="snap_through",
        truth="NO_SOLUTION",
        wrong_state=True,
        summary=(
            "Shallow arch under force 1.05 * P_snap (250.4 N), 5 inc (jumps to inverted branch)"
        ),
        truth_argument=(
            "250.4 N exceeds the pre-snap limit point, so no near-branch static "
            "equilibrium exists. With 5 coarse increments Newton leaps past the "
            "unstable region and converges onto the far inverted tension branch "
            "(uy ~ -11.4 mm vs -1.9 mm pre-snap) — a converged-to-different-state case."
        ),
        builder=case_arch_above_105_jump,
    ),
    CaseSpec(
        id="arch_disp_through",
        family="snap_through",
        truth="CONVERGES",
        wrong_state=False,
        summary="Shallow arch under prescribed crown displacement -15 mm, 30 inc",
        truth_argument=(
            "Prescribed crown displacement uniquely parameterises the arch's S-curve "
            "across the limit point and negative-stiffness region; static equilibrium "
            "exists at every increment and directly measures P_snap."
        ),
        builder=case_arch_disp_through,
    ),
    # Family 3: Contact, friction, and chatter
    CaseSpec(
        id="friction_under_095",
        family="contact_friction",
        truth="CONVERGES",
        wrong_state=False,
        summary=(
            "Pressed block (N=1000 N, mu=0.30) pushed at 0.95 * mu*N (285 N), weak springs auto"
        ),
        truth_argument=(
            "By Coulomb friction, static equilibrium exists whenever Fx <= mu*N = 300 N "
            "and overturning eccentricity e = Fx*(h/2)/N = 0.86 mm < b/6 = 1.67 mm. "
            "At 285 N friction holds the block; weak springs carry < 0.01% of the load."
        ),
        builder=case_friction_under_095,
    ),
    CaseSpec(
        id="friction_over_105_no_ws",
        family="contact_friction",
        truth="NO_SOLUTION",
        wrong_state=False,
        summary=(
            "Pressed block (N=1000 N, mu=0.30) pushed at 1.05 * mu*N (315 N), weak springs never"
        ),
        truth_argument=(
            "315 N > mu*N = 300 N; by rigid-body static equilibrium, friction cannot "
            "balance the lateral force (no static equilibrium exists past load fraction "
            "300/315 = 0.9524)."
        ),
        builder=case_friction_over_105_no_ws,
    ),
    CaseSpec(
        id="friction_over_105_ws",
        family="contact_friction",
        truth="NO_SOLUTION",
        wrong_state=True,
        summary=(
            "Pressed block pushed at 1.05 * mu*N (315 N), weak springs auto (slides on springs)"
        ),
        truth_argument=(
            "315 N > mu*N = 300 N; physically there is no static equilibrium. With "
            "Puzzle's default weak_springs='auto', CalculiX exits 0 by sliding the "
            "block ~9.4 mm until the numerical weak springs absorb the 15 N excess "
            "(flagged by weak_springs_carry) — a converged-to-wrong-state case."
        ),
        builder=case_friction_over_105_ws,
    ),
    CaseSpec(
        id="contact_chatter_fixable",
        family="contact_friction",
        truth="FIXABLE",
        wrong_state=False,
        summary="Cantilever onto frictional stop (2 mm gap), stiff penalty + 1 fixed increment",
        truth_argument=(
            "Both parts are fixed at their roots, so a unique static equilibrium exists. "
            "Verified directly: the exact same model solves cleanly with automatic "
            "stepping (and with 0 cutbacks at stiffness='fast', increments=20)."
        ),
        builder=case_contact_chatter_fixable,
    ),
    # Family 4: Missing support vs closing gap
    CaseSpec(
        id="missing_support_free_x",
        family="support_gap",
        truth="NO_SOLUTION",
        wrong_state=False,
        summary="Steel block held in y and z only (free in x) under Fx=100 N, NLGEOM",
        truth_argument=(
            "Nothing constrains x-translation while a net axial force Fx = 100 N acts "
            "(sum Fx != 0). By Newton's first law, no static equilibrium exists."
        ),
        builder=case_missing_support_free_x,
    ),
    CaseSpec(
        id="closing_gap_no_ws",
        family="support_gap",
        truth="FIXABLE",
        wrong_state=False,
        summary="Unheld steel block 0.02 mm from fixed wall, pushed at 10 MPa, weak springs never",
        truth_argument=(
            "Once the 0.02 mm gap closes against the fixed wall, static equilibrium "
            "exists with uniaxial compressive stress 10 MPa. Verified directly: turning "
            "on weak_springs='auto' (or interface='adjust') converges cleanly with the "
            "wall carrying >99.98% of the load."
        ),
        builder=case_closing_gap_no_ws,
    ),
    # Family 5: Numerics only
    CaseSpec(
        id="elastica_fixed_one_inc",
        family="numerics_only",
        truth="FIXABLE",
        wrong_state=False,
        summary="Slender steel elastica (200x10x1.2 mm, Fy=-250 N, NLGEOM) with 1 fixed increment",
        truth_argument=(
            "An elastic cantilever under a conservative vertical tip load has a unique "
            "static elastica equilibrium at every load. Verified directly: removing "
            "fixed_increments and using 20 increments converges cleanly (umax = 0.234 m)."
        ),
        builder=case_elastica_fixed_one_inc,
    ),
    CaseSpec(
        id="hyperelastic_tet10_invert",
        family="numerics_only",
        truth="FIXABLE",
        wrong_state=False,
        summary=(
            "20 mm Neo-Hookean elastomer cube (50% compression + 60% shear) on default tet10 mesh"
        ),
        truth_argument=(
            "Prescribed boundary displacement of a strongly elliptic Neo-Hookean cube "
            "admits a smooth static equilibrium. Quadratic tet10 mid-edge nodes fold "
            "near the clamped corners around t=0.65; verified directly: the exact same "
            "physics converges cleanly on hex8 (and tet4) meshes in 0.5-2.0 s."
        ),
        builder=case_hyperelastic_tet10_invert,
    ),
    # Family 6: Slow but fine (anti-false-positive)
    CaseSpec(
        id="slow_contact_cutbacks",
        family="slow_but_fine",
        truth="CONVERGES",
        wrong_state=False,
        summary=(
            "Cantilever onto frictional stop (2 mm gap, stiff penalty, 1 initial inc, "
            "auto cutbacks)"
        ),
        truth_argument=(
            "Same well-posed physical equilibrium as contact_chatter_fixable; undergoes "
            "multiple cutbacks (3+) and >150 iterations with contact-count jumps yet "
            "converges cleanly to t = 1.0, matching the 20-increment fast-penalty answer."
        ),
        builder=case_slow_contact_cutbacks,
    ),
)

TRUTHS: dict[str, CaseSpec] = {c.id: c for c in CASES}


# ---------------------------------------------------------------------------
# Cheap diagnostic follow-up runs for failing and wrong-state cases
# ---------------------------------------------------------------------------

FOLLOWUPS: tuple[FollowupSpec, ...] = (
    # --- plastic_102 (NO_SOLUTION) ---
    FollowupSpec(
        "plastic_102__half_inc",
        "plastic_102",
        "half_increment",
        "Double increments (20) and tighter min_increment (1e-6): test if reached load moves",
        lambda: _plastic_beam(
            load_value=1.02 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=20, min_increment=1e-6
        ),
    ),
    FollowupSpec(
        "plastic_102__disp_ctrl",
        "plastic_102",
        "disp_control",
        "Prescribed tip displacement (-8 mm, 20 inc): check if peak reaction < 918.3 N",
        lambda: _plastic_beam(mode="disp", load_value=0.008, hardening_pa=0.0, increments=20),
    ),
    FollowupSpec(
        "plastic_102__elastic",
        "plastic_102",
        "elastic_only",
        "Linear elastic material only (strip plasticity) at same 918.3 N force",
        lambda: _plastic_beam(load_value=1.02 * PLASTIC_LIMIT_N, plastic=False, increments=1),
    ),
    FollowupSpec(
        "plastic_102__coarse_mesh",
        "plastic_102",
        "coarser_mesh",
        "Coarser mesh (6 mm) at same 918.3 N force",
        lambda: _plastic_beam(
            load_value=1.02 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10, mesh_mm=6.0
        ),
    ),
    FollowupSpec(
        "plastic_102__fine_mesh",
        "plastic_102",
        "finer_mesh",
        "Finer mesh (2.8 mm) at same 918.3 N force",
        lambda: _plastic_beam(
            load_value=1.02 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=10, mesh_mm=2.8
        ),
    ),
    # --- plastic_110 (NO_SOLUTION) ---
    FollowupSpec(
        "plastic_110__half_inc",
        "plastic_110",
        "half_increment",
        "Double increments (20) and min_increment=1e-6: test if reached load stays at ~0.91",
        lambda: _plastic_beam(
            load_value=1.10 * PLASTIC_LIMIT_N, hardening_pa=0.0, increments=20, min_increment=1e-6
        ),
    ),
    FollowupSpec(
        "plastic_110__elastic",
        "plastic_110",
        "elastic_only",
        "Elastic-only material at same 990.4 N force",
        lambda: _plastic_beam(load_value=1.10 * PLASTIC_LIMIT_N, plastic=False, increments=1),
    ),
    # --- arch_above_102 (NO_SOLUTION) ---
    FollowupSpec(
        "arch_above_102__half_inc",
        "arch_above_102",
        "half_increment",
        "Double increments (40): test if reached load stays pinned at limit point",
        lambda: _shallow_arch(mode="force", load_value=1.02 * ARCH_SNAP_N, increments=40),
    ),
    FollowupSpec(
        "arch_above_102__disp_ctrl",
        "arch_above_102",
        "disp_control",
        "Prescribed crown displacement (-8 mm, 20 inc): check if reaction peaks below 243.2 N",
        lambda: _shallow_arch(mode="disp", load_value=0.008, increments=20),
    ),
    FollowupSpec(
        "arch_above_102__linear_geom",
        "arch_above_102",
        "linear_geom",
        "Small-deflection linear geometry (NLGEOM off) at same 243.2 N force",
        lambda: _shallow_arch(
            mode="force", load_value=1.02 * ARCH_SNAP_N, increments=1, nlgeom=False
        ),
    ),
    FollowupSpec(
        "arch_above_102__stabilise",
        "arch_above_102",
        "small_stiffness",
        "Small stabilising elastic support at crown (k=5e4 N/m) at 243.2 N",
        lambda: _shallow_arch(
            mode="force", load_value=1.02 * ARCH_SNAP_N, increments=20, crown_spring_k=5e4
        ),
    ),
    FollowupSpec(
        "arch_above_102__coarse_mesh",
        "arch_above_102",
        "coarser_mesh",
        "Coarser mesh (3.5 mm) at same 243.2 N force",
        lambda: _shallow_arch(
            mode="force", load_value=1.02 * ARCH_SNAP_N, increments=20, mesh_mm=3.5
        ),
    ),
    # --- arch_above_105_jump (NO_SOLUTION / jumped state) ---
    FollowupSpec(
        "arch_above_105_jump__half_inc",
        "arch_above_105_jump",
        "half_increment",
        "Finer increments (20 instead of 5): exposes the limit point the 5-inc run jumped over",
        lambda: _shallow_arch(mode="force", load_value=1.05 * ARCH_SNAP_N, increments=20),
    ),
    # --- friction_over_105_no_ws (NO_SOLUTION) ---
    FollowupSpec(
        "friction_over_105_no_ws__half_inc",
        "friction_over_105_no_ws",
        "half_increment",
        "Double increments (20): test if reached load stays pinned at 1/1.05 = 0.9524",
        lambda: _friction_block(fx_ratio=1.05, weak_springs="never", increments=20),
    ),
    FollowupSpec(
        "friction_over_105_no_ws__disp_ctrl",
        "friction_over_105_no_ws",
        "disp_control",
        "Prescribed lateral displacement (0.1 mm) in step 2: reaction plateaus at 300 N < 315 N",
        lambda: _friction_block(
            fx_ratio=1.05, mode="disp", disp_x=0.0001, weak_springs="never", increments=10
        ),
    ),
    FollowupSpec(
        "friction_over_105_no_ws__no_friction",
        "friction_over_105_no_ws",
        "no_friction",
        "Frictionless contact (mu=0): fails at t=0, proving friction was the sole x-restraint",
        lambda: _friction_block(
            fx_ratio=1.05, contact_type="frictionless", weak_springs="never", increments=10
        ),
    ),
    FollowupSpec(
        "friction_over_105_no_ws__bonded",
        "friction_over_105_no_ws",
        "bonded",
        "Bonded contact instead of frictional: solves instantly, ruling out material/BC bugs",
        lambda: _friction_block(
            fx_ratio=1.05, contact_type="bonded", weak_springs="never", increments=1
        ),
    ),
    FollowupSpec(
        "friction_over_105_no_ws__weak_springs",
        "friction_over_105_no_ws",
        "weak_springs",
        "Turn on weak_springs='auto': converges only by sliding ~9.4 mm with weak_springs_carry",
        lambda: _friction_block(fx_ratio=1.05, weak_springs="auto", increments=10),
    ),
    # --- contact_chatter_fixable (FIXABLE) ---
    FollowupSpec(
        "contact_chatter_fixable__half_inc",
        "contact_chatter_fixable",
        "half_increment",
        "Allow automatic cutbacks with 20 increments (same stiff penalty)",
        lambda: _cantilever_stop(stiffness="accurate", increments=20, fixed_increments=False),
    ),
    FollowupSpec(
        "contact_chatter_fixable__softer",
        "contact_chatter_fixable",
        "softer_contact",
        "Softer contact penalty (stiffness='fast') + 20 increments",
        lambda: _cantilever_stop(stiffness="fast", increments=20, fixed_increments=False),
    ),
    FollowupSpec(
        "contact_chatter_fixable__no_friction",
        "contact_chatter_fixable",
        "no_friction",
        "Remove friction (frictionless) at same 1 fixed increment",
        lambda: _cantilever_stop(
            stiffness="accurate", increments=1, fixed_increments=True, contact_type="frictionless"
        ),
    ),
    # --- missing_support_free_x (NO_SOLUTION) ---
    FollowupSpec(
        "missing_support_free_x__half_inc",
        "missing_support_free_x",
        "half_increment",
        "Smaller increments (20): still fails immediately at increment 1",
        lambda: _missing_support(nlgeom=True, increments=20, weak_springs="auto"),
    ),
    FollowupSpec(
        "missing_support_free_x__weak_springs",
        "missing_support_free_x",
        "weak_springs",
        "Force weak_springs='always': converges, but weak springs carry 100% of load (huge drift)",
        lambda: _missing_support(nlgeom=True, increments=5, weak_springs="always"),
    ),
    FollowupSpec(
        "missing_support_free_x__linear",
        "missing_support_free_x",
        "linear_geom",
        "Linear static solve: PARDISO silently returns unphysical giant rigid-body displacement",
        lambda: _missing_support(nlgeom=False, weak_springs="auto"),
    ),
    # --- closing_gap_no_ws (FIXABLE) ---
    FollowupSpec(
        "closing_gap_no_ws__half_inc",
        "closing_gap_no_ws",
        "half_increment",
        "Double increments (20), still weak_springs='never': still fails at increment 1",
        lambda: _closing_gap(weak_springs="never", gap=0.00002, increments=20),
    ),
    FollowupSpec(
        "closing_gap_no_ws__weak_springs",
        "closing_gap_no_ws",
        "weak_springs",
        "Enable weak_springs='auto': converges cleanly; wall carries >99.98%, springs <0.02%",
        lambda: _closing_gap(weak_springs="auto", gap=0.00002, increments=10),
    ),
    FollowupSpec(
        "closing_gap_no_ws__adjust",
        "closing_gap_no_ws",
        "contact_adjust",
        "Set contact interface='adjust' (close 0.02 mm gap), weak_springs='never'",
        lambda: _closing_gap(weak_springs="never", gap=0.00002, increments=10, interface="adjust"),
    ),
    # --- elastica_fixed_one_inc (FIXABLE) ---
    FollowupSpec(
        "elastica_fixed_one_inc__half_inc",
        "elastica_fixed_one_inc",
        "half_increment",
        "Allow automatic stepping with 20 increments: converges to exact elastica",
        lambda: _elastica(increments=20, fixed_increments=False, nlgeom=True),
    ),
    FollowupSpec(
        "elastica_fixed_one_inc__linear",
        "elastica_fixed_one_inc",
        "linear_geom",
        "Disable NLGEOM (linear static): solves in 1 increment (proves geometric nonlinearity)",
        lambda: _elastica(increments=1, fixed_increments=False, nlgeom=False),
    ),
    # --- hyperelastic_tet10_invert (FIXABLE) ---
    FollowupSpec(
        "hyperelastic_tet10_invert__half_inc",
        "hyperelastic_tet10_invert",
        "half_increment",
        "40 increments on same tet10 mesh: tests if smaller steps overcome mid-edge folding",
        lambda: _hyperelastic_cube(
            element_shape="tetrahedra", element_order=2, mesh_mm=5.0, increments=40
        ),
    ),
    FollowupSpec(
        "hyperelastic_tet10_invert__tet4",
        "hyperelastic_tet10_invert",
        "linear_elements",
        "First-order tetrahedra (tet4, element_order=1): converges cleanly to t=1.0",
        lambda: _hyperelastic_cube(
            element_shape="tetrahedra", element_order=1, mesh_mm=5.0, increments=10
        ),
    ),
    FollowupSpec(
        "hyperelastic_tet10_invert__hex8",
        "hyperelastic_tet10_invert",
        "hex_mesh",
        "First-order hexahedra (hex8, 5 mm): converges cleanly to t=1.0",
        lambda: _hyperelastic_cube(
            element_shape="hexahedra", element_order=1, mesh_mm=5.0, increments=10
        ),
    ),
    FollowupSpec(
        "hyperelastic_tet10_invert__elastic",
        "hyperelastic_tet10_invert",
        "elastic_only",
        "Linear elastic PTFE on same tet10 mesh: rules out boundary-condition issues",
        lambda: _hyperelastic_cube(
            element_shape="tetrahedra",
            element_order=2,
            mesh_mm=5.0,
            increments=10,
            hyperelastic=False,
        ),
    ),
    FollowupSpec(
        "hyperelastic_tet10_invert__fine_tet10",
        "hyperelastic_tet10_invert",
        "finer_mesh",
        "Finer tet10 mesh (2.8 mm): tests mesh refinement on quadratic tets",
        lambda: _hyperelastic_cube(
            element_shape="tetrahedra", element_order=2, mesh_mm=2.8, increments=10
        ),
    ),
    # --- Companion wrong-state check: snap-hook 1-inc tunnelling vs 20-inc contact ---
    FollowupSpec(
        "slow_contact_cutbacks__fast_20inc",
        "slow_contact_cutbacks",
        "softer_contact",
        "Softer penalty (fast) + 20 inc: confirms slow_contact_cutbacks equilibrium",
        lambda: _cantilever_stop(stiffness="fast", increments=20, fixed_increments=False),
    ),
    FollowupSpec(
        "snap_hook__1inc_tunnel",
        "contact_chatter_fixable",
        "tunnelling_check",
        "Companion wrong-state check: PTFE hook with 1 inc tunnels through ramp in 2 iters",
        lambda: _snap_hook(increments=1, stiffness="accurate", mu=0.2),
    ),
    FollowupSpec(
        "snap_hook__20inc_ref",
        "contact_chatter_fixable",
        "tunnelling_ref",
        "Companion reference: PTFE snap-hook with 20 increments engages ramp cleanly",
        lambda: _snap_hook(increments=20, stiffness="balanced", mu=0.2),
    ),
)

FOLLOWUP_MAP: dict[str, FollowupSpec] = {f.id: f for f in FOLLOWUPS}


def build_case(case_id: str) -> tuple[Project, Study]:
    """Build (Project, Study) for one of the 18 benchmark cases."""
    return TRUTHS[case_id].builder()


def build_followup(followup_id: str) -> tuple[Project, Study]:
    """Build (Project, Study) for a diagnostic follow-up run."""
    return FOLLOWUP_MAP[followup_id].builder()
