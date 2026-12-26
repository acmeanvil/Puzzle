"""Project objects: resources, components, studies and transfers.

See ADR 0006 (solver-neutral IR) and ADR 0009 (project model). Objects refer to
each other by UUID only.

Geometry has a scope. Global geometry lives under Global Definitions and is
shared by reference: every component using it sees the same named selections.
Local geometry belongs to one component; copying that component copies the
geometry and its selections with no link back to the original.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Literal, TypeVar
from uuid import UUID, uuid4

import numpy as np
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

if TYPE_CHECKING:
    from puzzle.errors import Problem

SCHEMA_VERSION = 1


class Quantity(BaseModel):
    """A value with a unit. Converted to SI only when an adapter exports it.

    `parameter` (ADR 0071: numbers wired into the model) names a parameter (a parameter
    set's value, or a pre-solve Number, Slider or Expression by its name): the value
    follows it, put in before solving and at every sweep point
    (`operators.with_parameters`); `value` keeps the last one for showing. Left out of
    the dump when unset, so quantities without one hash and save as before."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float
    unit: str = "dimensionless"
    parameter: str | None = None

    @model_serializer(mode="wrap")
    def _without_unset_parameter(self, handler):
        data = handler(self)
        if isinstance(data, dict) and data.get("parameter") is None:
            data.pop("parameter", None)
        return data

    @field_validator("unit")
    @classmethod
    def _known_unit(cls, unit: str) -> str:
        """Refused where it is typed, not later in a solver run."""
        from puzzle.model.units import known

        if not known(unit):
            raise ValueError(f"unknown unit '{unit}' (e.g. mm, MPa, W/(m^2*K), degC)")
        return unit

    def to_si(self) -> float:
        from puzzle.model.units import to_si

        return to_si(self.value, self.unit)


class ProjectObject(BaseModel):
    """Base for every object stored as its own file in a project."""

    model_config = ConfigDict(extra="forbid")

    kind: ClassVar[str]

    id: UUID = Field(default_factory=uuid4)
    name: str
    tags: list[str] = Field(
        default_factory=list, description="words to find and filter it by (ADR 0064A J6); "
        "never change a solve")  # fmt: skip

    def dependencies(self) -> list[UUID]:
        """IDs of the objects this one reads from; used for hashing and staleness."""
        return []


class NamedSelection(BaseModel):
    """A set of topology entities, identified by persistent names (ADR 0004)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    entity: Literal["body", "face", "edge", "vertex"]
    members: list[str] = Field(default_factory=list)
    # Where each member was when selected: [kind, measure, x, y, z] in SI. Re-finds a
    # member whose name is gone, and checks file-order names after a re-import (G3).
    anchors: dict[str, list[str | float]] = Field(default_factory=dict)
    # Members described instead of listed, evaluated at every regeneration:
    # {"plane": {"axis": "x", "at": 0.0}}, {"radius": 0.004}, {"kind": "Cylinder"}.
    rule: dict[str, Any] | None = None


# --- Resources ---------------------------------------------------------------


class ParameterSet(ProjectObject):
    kind: ClassVar[str] = "parameters"

    values: dict[str, Quantity] = Field(default_factory=dict)


class HistoryStep(BaseModel):
    """One operation of a geometry history (ADR 0014).

    Lengths are metres; a string value names a parameter. Faces are named by the step
    that made them ("Plate/+z", "Hole1/wall", "Round/edge-2", "Body/side-3"); bodies by
    the `body` argument ("Body" by default) or an enclosure's name. The operations and
    their arguments are listed in puzzle.geometry.history.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "import",
        "heal",
        "remove",
        "fragment",
        "keep",
        "bolt",
        "nut",
        "washer",
        "weld_bead",
        "weld_cap",
        "box",
        "cylinder",
        "cone",
        "sphere",
        "extrude",
        "revolve",
        "hole",
        "fillet",
        "chamfer",
        "move",
        "rotate",
        "pattern",
        "split",
        "imprint",
        "split_face",
        "enclosure",
        "polyline",
        "frame",  # ADR 0079: a frame's members between named nodes, or a DXF's lines
        "sheet",
        "face",
        "section",
        "curved_sheet",
        "sketch",  # a 2D sketch on a plane or a planar face, for extrude and revolve (ADR 0017)
        # ADR 0048 round 2: 2D shapes and a wall along a line
        "rectangle",
        "circle",
        "annulus",
        "polygon",
        "slot",
        "offset",
        # ADR 0065: curves, sweeps, lofts and the modifiers in geometry/sweeps.py and subd.py
        "spline",
        "sweep",
        "pipe",
        "loft",
        "patch",
        "thicken",
        "subd",
        "mirror",
        "scale",
        "deform",
    ]
    name: str
    args: dict[str, float | str | bool | list[Any] | dict[str, Any]] = Field(default_factory=dict)
    suppressed: bool = Field(default=False, description="skipped when the shape is rebuilt")


class Geometry(ProjectObject):
    """One part's geometry and the named selections defined on it.

    Either a `source` file (STEP, IGES, BREP, or faceted STL/OBJ/3MF; selections name its
    faces "face-N") or a
    `history` that Puzzle regenerates (selections use the history's persistent names).
    """

    kind: ClassVar[str] = "geometry"

    source: str | None = None
    history: list[HistoryStep] = Field(default_factory=list)
    source_unit: str | None = Field(
        default=None, description="STL/OBJ length unit (default mm); 3MF states its own"
    )
    facet_angle: float = Field(
        default=40.0, description="STL/OBJ/3MF: degrees of turn that start a new face"
    )
    scope: Literal["global", "local"] = "global"
    owner: UUID | None = Field(default=None, description="Owning component, for local geometry")
    selections: list[NamedSelection] = Field(default_factory=list)
    hidden: bool = Field(default=False, description="not drawn in the view; still solved")
    hidden_bodies: list[str] = Field(
        default_factory=list, description="its bodies (by name) not drawn; still solved"
    )
    colour: str | None = Field(
        default=None, pattern=r"^#[0-9a-fA-F]{6}$",
        description="how its parts are drawn (#rrggbb); none: the theme's colour",
    )  # fmt: skip
    body_colours: dict[str, str] = Field(
        default_factory=dict, description="a colour (#rrggbb) for some of its bodies, by name"
    )
    share_faces: bool = Field(
        default=True,
        description="touching bodies are meshed joined, with shared faces and nodes; off "
        "meshes each body apart (a STEP file stores every body with its own faces)",
    )
    suppressed: bool = Field(
        default=False,
        description="left out of meshing and solving: the parts made of it, and their loads, "
        "contacts, bolts and materials, are dropped from every study",
    )

    def dependencies(self) -> list[UUID]:
        """The parts this geometry's sections cut (ADR 0048): an edit to one stales it."""
        out = []
        for s in self.history:
            part = str(s.args.get("part", "")) if s.kind == "section" else ""
            if len(part) == 36:  # a geometry's id
                out.append(UUID(part))
        return out

    @field_validator("body_colours")
    @classmethod
    def _body_colours(cls, value: dict[str, str]) -> dict[str, str]:
        import re

        bad = [c for c in value.values() if not re.fullmatch(r"#[0-9a-fA-F]{6}", c)]
        if bad:
            raise ValueError(f"colours are #rrggbb, not {bad[0]!r}")
        return value

    @model_validator(mode="after")
    def _owner_matches_scope(self) -> Geometry:
        if (self.scope == "local") != (self.owner is not None):
            raise ValueError("local geometry needs an owner; global geometry has none")
        if (self.source is None) == (not self.history):
            raise ValueError("a geometry has either a source file or a history")
        return self


class TablePoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    temperature: float = Field(description="Kelvin")
    value: float
    source: int | None = Field(default=None, description="Index into Material.sources")


class PropertyTable(BaseModel):
    """A temperature-dependent material property, in SI units.

    Several sources may give a value at the same temperature; `curve()` merges them
    into the single monotonic table solvers need. `reference_temperature` is set
    for secant (mean) thermal expansion, which is measured from that temperature.
    """

    model_config = ConfigDict(extra="forbid")

    unit: str
    points: list[TablePoint] = Field(min_length=1)
    reference_temperature: float | None = Field(default=None, description="Kelvin")

    def curve(self) -> list[tuple[float, float]]:
        """(temperature, value) pairs sorted by temperature, duplicates averaged."""
        by_t: dict[float, list[float]] = {}
        for p in self.points:
            by_t.setdefault(p.temperature, []).append(p.value)
        return [(t, sum(v) / len(v)) for t, v in sorted(by_t.items())]

    def at(self, temperature: float) -> float:
        """Linear interpolation, held constant beyond the table's ends."""
        curve = self.curve()
        if temperature <= curve[0][0]:
            return curve[0][1]
        for (t0, v0), (t1, v1) in itertools.pairwise(curve):
            if temperature <= t1:
                return v0 + (v1 - v0) * (temperature - t0) / (t1 - t0)
        return curve[-1][1]


class HardeningCurve(BaseModel):
    """True stress against equivalent plastic strain; the first point is the yield
    stress at zero plastic strain."""

    model_config = ConfigDict(extra="forbid")

    temperature: float | None = Field(default=None, description="Kelvin; None: any")
    points: list[tuple[float, float]] = Field(
        min_length=1, description="(equivalent plastic strain, true stress in Pa)"
    )

    @model_validator(mode="after")
    def _a_hardening_curve(self) -> HardeningCurve:
        strains = [e for e, _ in self.points]
        if strains[0] != 0:
            raise ValueError("a hardening curve starts at zero plastic strain (the yield stress)")
        if any(b <= a for a, b in zip(strains, strains[1:], strict=False)):
            raise ValueError("plastic strains in a hardening curve must increase")
        if any(s <= 0 for _, s in self.points):
            raise ValueError("stresses in a hardening curve must be positive")
        return self


class Plasticity(BaseModel):
    """Rate-independent plasticity with a von Mises yield surface."""

    model_config = ConfigDict(extra="forbid")

    hardening: Literal["isotropic"] = "isotropic"
    curves: list[HardeningCurve] = Field(min_length=1)


Axis = tuple[float, float, float]


class JohnsonCook(BaseModel):
    """Johnson–Cook plasticity (ADR 0085), for impact: the flow stress
    (a + b ε_pⁿ)(1 + c ln(ε̇/ε̇₀)), SI (Pa, 1/s); `max_stress` caps it (0: none). The
    temperature term is left out (no heating in an explicit run here)."""

    model_config = ConfigDict(extra="forbid")

    a: float = Field(gt=0, description="the yield stress, Pa")
    b: float = Field(default=0.0, ge=0, description="the hardening modulus, Pa")
    n: float = Field(default=1.0, gt=0, description="the hardening exponent")
    c: float = Field(default=0.0, ge=0, description="the strain-rate coefficient")
    reference_strain_rate: float = Field(default=1.0, gt=0, description="ε̇₀, 1/s")
    max_stress: float = Field(default=0.0, ge=0, description="a cap on the flow stress, Pa")
    rate_cutoff: float = Field(default=0.0, ge=0, description="a low-pass filter on the "
                               "strain rate the law reads, Hz (0: unfiltered); below a part's "
                               "ringing it reads the mean rate")  # fmt: skip


class Failure(BaseModel):
    """Ductile failure and erosion (ADR 0085 step 5), Johnson–Cook's: the strain to
    failure εf = (D1 + D2 exp(D3 σ*))(1 + D4 ln(ε̇/ε̇₀)), σ* the triaxiality (mean
    stress over von Mises); damage adds Δε_p / εf, and an element whose damage reaches 1
    is deleted (eroded). D1 alone is a constant failure strain. It needs plasticity
    (a table or Johnson–Cook); explicit runs only, implicit solvers refuse it."""

    model_config = ConfigDict(extra="forbid")

    strain: float = Field(gt=0, description="D1: the plastic strain to failure")
    d2: float = Field(default=0.0, description="D2: the triaxiality term's factor")
    d3: float = Field(default=0.0, description="D3: the triaxiality term's exponent")
    d4: float = Field(default=0.0, description="D4: the strain-rate term")
    reference_strain_rate: float = Field(default=1.0, gt=0, description="ε̇₀, 1/s")


class OrthotropicElasticity(BaseModel):
    """Nine elastic constants in the material axes (axis 1, axis 2, and 3 = 1 x 2)."""

    model_config = ConfigDict(extra="forbid")

    e1: float
    e2: float
    e3: float
    nu12: float
    nu13: float
    nu23: float
    g12: float
    g13: float
    g23: float
    axis1: Axis = (1.0, 0.0, 0.0)
    axis2: Axis = (0.0, 1.0, 0.0)


class Hyperelasticity(BaseModel):
    """Rubber-like materials, by strain energy (ADR 0111; Abaqus's forms, as CalculiX's):
    Neo-Hookean (C10), Mooney-Rivlin (C10, C01), Yeoh (C10, C20, C30: powers of I1b - 3),
    Ogden (up to three pairs mu_i, alpha_i: sum 2 mu_i / alpha_i^2 (lambda_b^alpha_i
    summed - 3)) and Arruda-Boyce (mu and the locking stretch lambda_m, its five-term
    series). D1 sets compressibility (0: incompressible): (J - 1)^2 / D1, and for
    Arruda-Boyce ((J^2 - 1)/2 - ln J) / D1. Pa, and 1/Pa for D1.

    The constants added after the first two models are left out of the stored file (and
    so of content hashes) at their defaults, so an older rubber keeps its run key."""

    model_config = ConfigDict(extra="forbid")

    model: Literal["neo_hookean", "mooney_rivlin", "yeoh", "ogden", "arruda_boyce"] = "neo_hookean"
    c10: float = 0.0
    c01: float = 0.0
    c20: float = 0.0  # Yeoh
    c30: float = 0.0
    mu1: float = 0.0  # Ogden: (mu_i, alpha_i); a pair with mu_i = 0 is unused
    alpha1: float = 0.0
    mu2: float = 0.0
    alpha2: float = 0.0
    mu3: float = 0.0
    alpha3: float = 0.0
    mu: float = 0.0  # Arruda-Boyce
    lambda_m: float = 0.0
    d1: float = 0.0

    ADDED: ClassVar[tuple[str, ...]] = ("c20", "c30", "mu1", "alpha1", "mu2", "alpha2",
                                        "mu3", "alpha3", "mu", "lambda_m")  # fmt: skip

    @model_serializer(mode="wrap")
    def _without_unused_constants(self, handler):
        data = handler(self)
        if isinstance(data, dict):
            for key in self.ADDED:
                if data.get(key) == 0.0:
                    data.pop(key, None)
        return data

    @model_validator(mode="after")
    def _constants_of_its_model(self) -> Hyperelasticity:
        if self.d1 < 0:
            raise ValueError("D1 must be 0 (incompressible) or positive")
        if self.model in ("neo_hookean", "yeoh") and self.c10 <= 0:
            raise ValueError(f"a {self.label()} material needs C10 > 0")
        if self.model == "mooney_rivlin" and self.c10 + self.c01 <= 0:
            raise ValueError("a Mooney-Rivlin material needs C10 + C01 > 0")
        if self.model == "ogden":
            pairs = self.ogden_terms()
            if not pairs or any(a == 0 for _m, a in pairs):
                raise ValueError("an Ogden material needs mu1 and alpha1 (each alpha nonzero)")
            if sum(m for m, _a in pairs) <= 0:
                raise ValueError("an Ogden material needs mu1 + mu2 + mu3 > 0 (its shear "
                                 "modulus)")  # fmt: skip
        if self.model == "arruda_boyce" and (self.mu <= 0 or self.lambda_m <= 1):
            raise ValueError("an Arruda-Boyce material needs mu > 0 and a locking stretch "
                             "lambda_m > 1")  # fmt: skip
        return self

    def label(self) -> str:
        return {"neo_hookean": "Neo-Hookean", "mooney_rivlin": "Mooney-Rivlin", "yeoh": "Yeoh",
                "ogden": "Ogden", "arruda_boyce": "Arruda-Boyce"}[self.model]  # fmt: skip

    def ogden_terms(self) -> list[tuple[float, float]]:
        """The Ogden pairs (mu_i, alpha_i) in use: up to the last with mu_i nonzero."""
        pairs = [(self.mu1, self.alpha1), (self.mu2, self.alpha2), (self.mu3, self.alpha3)]
        while pairs and pairs[-1][0] == 0:
            pairs.pop()
        return pairs

    def shear_modulus(self) -> float:
        """The initial shear modulus, Pa: what sets a rubber's stiffness at rest."""
        if self.model == "ogden":
            return sum(m for m, _a in self.ogden_terms())  # 2 mu/alpha^2: mu0 = sum mu_i
        if self.model == "arruda_boyce":
            lm2 = self.lambda_m**2
            return self.mu * (1 + 3 / (5 * lm2) + 99 / (175 * lm2**2) + 513 / (875 * lm2**3)
                              + 42039 / (67375 * lm2**4))  # fmt: skip
        c01 = self.c01 if self.model == "mooney_rivlin" else 0.0
        return 2 * (self.c10 + c01)


class AnisotropicConductivity(BaseModel):
    """Thermal conductivity along the material axes, W/(m K)."""

    model_config = ConfigDict(extra="forbid")

    k1: float
    k2: float
    k3: float
    axis1: Axis = (1.0, 0.0, 0.0)
    axis2: Axis = (0.0, 1.0, 0.0)


class MaterialModels(BaseModel):
    """Behaviour beyond single values (ADR 0020). An adapter writes the models its
    capabilities list and refuses the others, never silently dropping one."""

    model_config = ConfigDict(extra="forbid")

    plasticity: Plasticity | None = None
    johnson_cook: JohnsonCook | None = None  # ADR 0085: explicit dynamics
    failure: Failure | None = None  # ADR 0085 step 5: elements deleted at failure
    orthotropic_elasticity: OrthotropicElasticity | None = None
    hyperelasticity: Hyperelasticity | None = None
    anisotropic_conductivity: AnisotropicConductivity | None = None

    def used(self) -> list[str]:
        return [k for k in type(self).model_fields if getattr(self, k) is not None]


class SnCurve(BaseModel):
    """A measured stress-life curve (ADR 0026): stress amplitude against cycles."""

    model_config = ConfigDict(extra="forbid")

    name: str
    basis: str = Field(default="", description="R ratio or mean stress, test conditions")
    points: list[tuple[float, float]] = Field(
        min_length=2, description="(cycles to failure, stress amplitude in Pa)"
    )
    source: str = ""
    reference: str = ""

    @model_validator(mode="after")
    def _an_sn_curve(self) -> SnCurve:
        cycles = [n for n, _ in self.points]
        if any(b <= a for a, b in zip(cycles, cycles[1:], strict=False)):
            raise ValueError("cycles in an S-N curve must increase")
        if any(n <= 0 or s <= 0 for n, s in self.points):
            raise ValueError("cycles and stresses in an S-N curve must be positive")
        return self


class StrainLifeModel(BaseModel):
    """Coffin-Manson-Basquin (εa = σf'/E (2N)^b + εf' (2N)^c, E the material's) or
    Langer (NUREG/CR-6909: ln N = A − B ln(εa% − C))."""

    model_config = ConfigDict(extra="forbid")

    model: Literal["coffin_manson_basquin", "langer"]
    fatigue_strength: float | None = Field(default=None, description="σf' in Pa")
    strength_exponent: float | None = Field(default=None, description="b")
    fatigue_ductility: float | None = Field(default=None, description="εf'")
    ductility_exponent: float | None = Field(default=None, description="c")
    langer_a: float | None = None
    langer_b: float | None = None
    langer_c: float | None = Field(default=None, description="in percent strain")
    source: str = ""
    reference: str = ""

    @model_validator(mode="after")
    def _complete(self) -> StrainLifeModel:
        need = (
            ("langer_a", "langer_b", "langer_c")
            if self.model == "langer"
            else (
                "fatigue_strength",
                "strength_exponent",
                "fatigue_ductility",
                "ductility_exponent",
            )
        )
        missing = [n for n in need if getattr(self, n) is None]
        if missing:
            raise ValueError(f"the {self.model.replace('_', '-')} model needs {', '.join(missing)}")
        return self


class FatigueData(BaseModel):
    """A material's fatigue data (ADR 0026): measured S-N curves and a strain-life model."""

    model_config = ConfigDict(extra="forbid")

    sn_curves: list[SnCurve] = Field(default_factory=list)
    strain_life: StrainLifeModel | None = None

    def empty(self) -> bool:
        return not self.sn_curves and self.strain_life is None


class Composition(BaseModel):
    """What a material is made of (ADR 0112 decision 3), for radiation transport: elements
    ("Fe", with natural abundances) or nuclides ("Fe56", "U235", "Am242_m1"), each with a
    fraction by weight or by atom (normalised where used, so percentages do too);
    `enrichment`: the percent of `enrichment_target` in its element, which is given as the
    element (U-235 in "U" by weight, the default; Li-6 or Li-7 in a breeder's or a molten
    salt's "Li", usually by atom), as OpenMC's add_element takes it; `source`: where the
    numbers come from (a specification's nominal values, a certificate). Density is the
    material's `density` property. `thermal_scattering`: the library's S(alpha, beta)
    tables for bound atoms (ADR 0112 step 6), by OpenMC's names ("c_H_in_H2O" for water's
    hydrogen, "c_Graphite"), without which slow neutrons scatter as off free atoms."""

    model_config = ConfigDict(extra="forbid")

    basis: Literal["weight", "atom"] = "weight"
    fractions: dict[str, float] = Field(min_length=1)
    enrichment: float | None = Field(default=None, gt=0, le=100)
    enrichment_target: str = "U235"
    enrichment_type: Literal["weight", "atom"] = "weight"
    source: str = ""
    thermal_scattering: list[str] = Field(default_factory=list)

    @field_validator("fractions")
    @classmethod
    def _known_and_positive(cls, value: dict[str, float]) -> dict[str, float]:
        from puzzle.model.elements import parse

        for name, fraction in value.items():
            parse(name)
            if not fraction > 0:
                raise ValueError(f"{name}: a fraction must be above zero, not {fraction}")
        return value

    @model_validator(mode="after")
    def _enrichment_of_a_given_element(self) -> Composition:
        if self.enrichment is None:
            return self
        from puzzle.model.elements import parse

        symbol, mass, _ = parse(self.enrichment_target)
        if mass is None:
            raise ValueError(f"enrichment_target '{self.enrichment_target}' must be a nuclide "
                             f"(U235, Li6)")  # fmt: skip
        if symbol not in self.fractions:
            raise ValueError(f"enrichment of {self.enrichment_target} needs {symbol} given as "
                             f"the element")  # fmt: skip
        return self

    def normalised(self) -> dict[str, float]:
        """Each component's share, summing to one, on the composition's basis."""
        total = sum(self.fractions.values())
        return {k: v / total for k, v in self.fractions.items()}


class Material(ProjectObject):
    """A material owned by the project.

    Adding a material from the built-in library copies it in; from then on it is
    static and has no connection to the library (see `puzzle.materials`).
    `properties` hold room-temperature values; `tables` hold temperature-dependent
    data where it exists. `info` carries type, group, specification and notes.
    """

    kind: ClassVar[str] = "material"

    description: str = ""
    info: dict[str, str] = Field(default_factory=dict)
    properties: dict[str, Quantity] = Field(default_factory=dict)
    tables: dict[str, PropertyTable] = Field(default_factory=dict)
    sources: list[str] = Field(default_factory=list)
    models: MaterialModels = Field(default_factory=MaterialModels)
    # Expert pass-through (ADR 0020/0023): solver -> its own material keywords, e.g.
    # {"calculix": "*CREEP, LAW=NORTON ..."}. The adapter places them or refuses.
    solver_keywords: dict[str, str] = Field(default_factory=dict)
    fatigue: FatigueData = Field(default_factory=FatigueData)
    composition: Composition | None = None  # ADR 0112: radiation transport needs it


class SizeControl(BaseModel):
    """An element size on a selection's faces, edges or bodies (and their boundary)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["size"] = "size"
    selection: str = Field(description="Part/Selection")
    size: Quantity

    def describe(self) -> str:
        return f"size {self.size.value:g} {self.size.unit} on {self.selection}"


class RefineNearControl(BaseModel):
    """Finer elements near a selection, growing back to the global size: `size` within
    `near` of it, then linearly up to the global size at `far` (Gmsh Distance +
    Threshold fields)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["refine_near"] = "refine_near"
    selection: str
    size: Quantity
    near: Quantity
    far: Quantity

    def describe(self) -> str:
        return (
            f"refine near {self.selection}: {self.size.value:g} {self.size.unit} within "
            f"{self.near.value:g} {self.near.unit}, back to the global size by "
            f"{self.far.value:g} {self.far.unit}"
        )


class TransfiniteControl(BaseModel):
    """A set number of elements along a selection's edges, evenly or graded."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["transfinite"] = "transfinite"
    selection: str
    count: int = Field(ge=1, description="elements along each edge")
    progression: float = Field(default=1.0, gt=0, description="each element over the one before")

    def describe(self) -> str:
        graded = f", graded {self.progression:g}" if self.progression != 1 else ""
        return f"{self.count} elements along {self.selection}{graded}"


class BoxControl(BaseModel):
    """An element size inside a box (corners in m): along the global axes, or along a
    Cartesian system's (`axes`, ADR 0049: the corners in its axes)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["box"] = "box"
    name: str = "Box"
    low: tuple[float, float, float]
    high: tuple[float, float, float]
    size: Quantity
    axes: UUID | None = None

    def describe(self) -> str:
        return f"size {self.size.value:g} {self.size.unit} in box {self.name}"


class BallControl(BaseModel):
    """An element size inside a ball (centre in m)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["ball"] = "ball"
    name: str = "Ball"
    centre: tuple[float, float, float]
    radius: Quantity
    size: Quantity

    def describe(self) -> str:
        return f"size {self.size.value:g} {self.size.unit} in ball {self.name}"


class BoundaryLayerControl(BaseModel):
    """Thin layers of prisms grown off a selection's faces, for walls in flow and steep
    gradients (first layer height, growth ratio, layers)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["boundary_layer"] = "boundary_layer"
    selection: str
    first_height: Quantity
    growth: float = Field(default=1.2, ge=1.0)
    layers: int = Field(default=5, ge=1)

    def describe(self) -> str:
        return (
            f"boundary layer on {self.selection}: {self.layers} layers from "
            f"{self.first_height.value:g} {self.first_height.unit}, growth {self.growth:g}"
        )


class SizeFieldControl(BaseModel):
    """Sizes from data (ADR 0066 item 3): from an earlier run's error estimate (`run`:
    each element's size for `target`, at most `finer` times finer or `coarser` times
    coarser) or a table operator's x, y, z and size columns (`table`). Gmsh takes it as
    a background field, min-combined with the other controls; Netgen as its size file.
    The run's id is in the recipe's hash, so the mesh is reproducible."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["size_field"] = "size_field"
    run: str | None = None
    table: UUID | None = None
    target: float = Field(default=0.02, gt=0, lt=1)
    field: str | None = Field(
        default=None,
        description="sizes from this nodal field's gradient jumps (relative) instead of "
        "the energy norm",
    )
    finer: float = Field(default=4.0, ge=1)
    coarser: float = Field(default=2.0, ge=1)

    @model_validator(mode="after")
    def _one_source(self) -> SizeFieldControl:
        if (self.run is None) == (self.table is None):
            raise ValueError("sizes from data come from a run or a table, one of them")
        return self

    def describe(self) -> str:
        if self.run:
            return f"sizes from run {self.run[:8]}'s error estimate for {self.target * 100:g} %"
        return "sizes from a table"


MeshControl = Annotated[
    SizeControl
    | RefineNearControl
    | TransfiniteControl
    | BoxControl
    | BallControl
    | BoundaryLayerControl
    | SizeFieldControl,
    Field(discriminator="kind"),
]


class MeshRecipe(ProjectObject):
    """How a component is meshed (ADR 0019): the mesher, element order and shape, a
    global size, controls on named selections (in order, like a geometry history), and
    the mesher's own settings, typed where common and passed through otherwise."""

    kind: ClassVar[str] = "mesh"

    mesher: Literal["gmsh", "netgen"] = "gmsh"
    element_order: Literal[1, 2] = 2
    hexahedron_nodes: Literal[20, 27] = Field(
        default=20, description="second-order hexahedra: 20 nodes (serendipity: CalculiX "
        "C3D20, Code_Aster HEXA20, Elmer 820) or 27 (Lagrange: Code_Aster HEXA27, Elmer "
        "827, FEniCSx Q2); prisms follow, 15 or 18 nodes")  # fmt: skip
    element_shape: Literal["tetrahedra", "hexahedra"] = Field(
        default="tetrahedra",
        description="hexahedra: structured (transfinite) hex mesh of block-like volumes; in a "
        "2D model, quadrilaterals",
    )
    quadrilaterals: Literal["all", "mixed"] = Field(
        default="all",
        description="a 2D model's quadrilaterals: all (every element a quadrilateral: Gmsh "
        "meshes at twice the size and splits each element, so sizes and edge counts hold) "
        "or mixed (recombined where it can, some triangles left)",
    )
    global_size: Quantity | None = None
    controls: list[MeshControl] = Field(default_factory=list)
    curvature_points: int = Field(
        default=12, ge=0, description="elements per 2π of curvature (0: sizes ignore curvature)"
    )
    algorithm_2d: Literal[
        "automatic", "meshadapt", "delaunay", "frontal_delaunay", "frontal_quads", "packing"
    ] = Field(default="frontal_delaunay", description="Gmsh's default: Frontal-Delaunay")
    algorithm_3d: Literal["delaunay", "frontal", "hxt", "mmg"] = "delaunay"
    optimiser: Literal["gmsh", "netgen", "off"] = Field(
        default="gmsh", description="tetrahedra are improved by Gmsh's optimiser, or Netgen's"
    )
    high_order_optimise: Literal["off", "optimise", "elastic_and_optimise", "elastic"] = Field(
        default="elastic_and_optimise",
        description="untangles curved second-order elements",
    )
    smoothing: int = Field(default=1, ge=0, description="smoothing passes of the surface mesh")
    quality_floor: float | None = Field(
        default=None,
        description="smallest element shape quality allowed (1: regular, 0: flat); below it "
        "meshing fails, saying where",
    )
    gmsh_options: dict[str, float | str] = Field(
        default_factory=dict,
        description="any other Gmsh option by its own name (Mesh.AnisoMax); unknown names "
        "are refused",
    )
    netgen_options: dict[str, float | str] = Field(
        default_factory=dict,
        description="Netgen's own settings: grading, curvaturesafety, segmentsperedge, "
        "quad_dominated",
    )
    revolved_bolts: bool = Field(
        default=True,
        description="modelled bolts and nuts (ADR 0077) meshed by revolving their profile: "
        "hexahedra, prisms on the axis; off: tetrahedra like the rest",
    )
    bolt_sectors: int = Field(
        default=24,
        ge=4,
        description="elements round a revolved bolt or nut (a multiple of 4, rounded up)",
    )

    @model_validator(mode="before")
    @classmethod
    def _local_sizes(cls, data):
        """Older recipes kept local sizes as a map; they are size controls now."""
        if isinstance(data, dict) and "local_sizes" in data:
            data = dict(data)
            sizes = data.pop("local_sizes") or {}
            data["controls"] = [
                {"kind": "size", "selection": name, "size": q} for name, q in sizes.items()
            ] + list(data.get("controls", []))
        return data

    def sizes(self) -> list[SizeControl]:
        return [c for c in self.controls if isinstance(c, SizeControl)]


# --- Components: single parts and assemblies ---------------------------------


class PartInstance(BaseModel):
    """One geometry placed in a component. A single-part component has one."""

    model_config = ConfigDict(extra="forbid")

    name: str
    geometry: UUID
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = Field(
        default=(0.0, 0.0, 0.0), description="Euler angles XYZ, degrees"
    )


class Thread(BaseModel):
    """A thread on a contact between two coaxial cylinders (ADR 0076): the faces stay
    smooth and the contact acts along the flanks (`puzzle.threads`). Unset numbers come
    from the form and the size (`threads.spec`)."""

    model_config = ConfigDict(extra="forbid")

    form: Literal["iso", "un", "acme", "stub_acme", "trapezoidal", "buttress",
                  "buttress_din", "square", "npt", "bspt", "custom"] = "iso"  # fmt: skip
    size: str | None = Field(default=None, description="a standard size, e.g. M16 or 1/2-13 UNC")
    pitch: Quantity | None = None
    starts: int = Field(default=1, ge=1)
    hand: Literal["right", "left"] = "right"
    major: Quantity | None = None
    pitch_diameter: Quantity | None = None
    minor: Quantity | None = None
    taper: float | None = Field(default=None, ge=0, description="diameter per length (NPT 1/16)")
    flank_angles: tuple[float, float] | None = Field(
        default=None, description="(load, other) in degrees from the radial plane"
    )
    axis: tuple[float, float, float] | None = Field(
        default=None, description="the axis' direction; empty: fitted to the faces"
    )
    cs: UUID | None = Field(default=None, description="a coordinate system whose z is the axis")
    bearing: Literal["auto", "load", "other"] = "auto"
    compliance: Literal["teeth", "rigid"] | float = Field(
        default="teeth", description="the flanks' give: the teeth's, rigid, or N/m³"
    )
    clearance: Quantity | None = Field(default=None, description="backlash along the flanks")
    engaged_length: Quantity | None = Field(default=None, description="empty: the overlap")

    @model_validator(mode="after")
    def _check(self) -> Thread:
        if self.form == "custom" and (self.size is None and (self.major is None
                                                             or self.pitch is None)):  # fmt: skip
            raise ValueError("a custom thread needs a size, or a major diameter and a pitch")
        if self.form == "custom" and self.flank_angles is None:
            raise ValueError("a custom thread needs its flank angles")
        if self.form != "custom" and self.size is None and (self.major is None
                                                            or self.pitch is None):  # fmt: skip
            raise ValueError("give the thread's size, or its major diameter and pitch")
        return self


class Contact(BaseModel):
    """A contact constraint between two selections, usually on different parts.

    Bonded contacts are meshed conformally by default: the parts are fragmented so
    they share nodes on the interface and no contact constraint is needed. When a
    conformal mesh can't be made, `meshing="nonconformal"` meshes the parts
    separately and the solver ties them (CalculiX *TIE, Elmer mortar tie contact).
    Every other contact type is always nonconformal.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    type: Literal["bonded", "no_separation", "frictionless", "frictional", "rough"]
    source: str
    target: str
    friction: float | None = Field(default=None, ge=0)
    meshing: Literal["conformal", "nonconformal"] | None = None
    stiffness: Literal["accurate", "balanced", "fast"] = Field(
        default="balanced",
        description="a penalty contact's stiffness: accurate (stiff, slow to converge), "
        "balanced (the default), fast (soft: quick, but a through-loaded stack gives way more)",
    )
    search_distance: Quantity | None = Field(
        default=None,
        description="how far apart the faces may start and still count as in reach (Ansys's "
        "pinball); empty: 1 % of the model's size (ADR 0056)",
    )
    interface: Literal["as_is", "adjust", "offset"] = Field(
        default="as_is",
        description="the faces as meshed; adjust: the source nodes within the search "
        "distance moved onto the target (closing a small gap or penetration); offset: "
        "the faces start `offset` apart (+ a clearance, − an interference: a press fit)",
    )
    offset: Quantity | None = Field(
        default=None, description="the initial clearance (+) or interference (−), for offset"
    )
    thread: Thread | None = Field(
        default=None,
        description="a thread between two coaxial cylinders: the contact acts along the "
        "flanks (ADR 0076); always meshed apart",
    )
    conductance: Quantity | None = Field(
        default=None,
        description="heat crossing the interface per kelvin of jump across it, W/(m²·K) "
        "(a thermal contact conductance, h = q/ΔT); empty: a bond conducts perfectly and "
        "other contacts as each solver does (ADR 0111); always meshed apart",
    )
    conductance_per_pressure: Quantity | None = Field(
        default=None,
        description="how much the conductance grows per pascal of contact pressure, "
        "W/(m²·K·Pa): h = conductance + this × p, the pressure only where the faces press "
        "(heat and structure solved together); empty: h does not follow the pressure",
    )
    extensions: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> Contact:
        if self.thread is not None and self.meshing == "conformal":
            raise ValueError("a threaded contact is meshed apart (its flanks need two sides)")
        if self.conductance is not None:
            if self.meshing == "conformal":
                raise ValueError("a contact with a conductance is meshed apart (the jump in "
                                 "temperature needs two sides)")  # fmt: skip
            if self.thread is not None:
                raise ValueError("a threaded contact takes no conductance")
            if self.conductance.to_si() <= 0:
                raise ValueError("a conductance is positive (leave it empty for none)")
        if self.conductance_per_pressure is not None:
            if self.type == "bonded" or self.thread is not None:
                raise ValueError("a conductance following the pressure is for contacts that "
                                 "press and open, not bonded or threaded ones")  # fmt: skip
            if self.conductance_per_pressure.to_si() <= 0:
                raise ValueError("a conductance per pressure is positive (leave it empty "
                                 "for none)")  # fmt: skip
        if (self.interface == "offset") != (self.offset is not None):
            raise ValueError("an offset is given for, and only for, the offset interface")
        if self.interface != "as_is" and self.type in ("bonded", "no_separation"):
            raise ValueError("adjust and offset are for frictionless and frictional contact")
        if (self.type == "frictional") != (self.friction is not None):
            raise ValueError("a friction coefficient is required for, and only for, frictional")
        if self.meshing == "conformal" and self.type != "bonded":
            raise ValueError("only bonded contacts can be meshed conformally")
        return self

    @property
    def effective_meshing(self) -> Literal["conformal", "nonconformal"]:
        if self.meshing:
            return self.meshing
        apart = self.thread is not None or self.conductance is not None
        return "conformal" if self.type == "bonded" and not apart else "nonconformal"

    @property
    def conducts(self) -> bool:
        """Whether heat crosses at a conductance (ADR 0111): a constant, or one following
        the contact pressure."""
        return self.conductance is not None or self.conductance_per_pressure is not None

    @property
    def is_self(self) -> bool:
        """A body's (or a part's bodies') contact with itself: one selection on both
        sides (ADR 0085 step 5), e.g. a tube folding onto itself."""
        return self.source == self.target

    @property
    def capability(self) -> str:
        """The key adapters list in their capability matrix, e.g. "bonded_nonconformal";
        "self_contact" for a contact of a selection with itself, which only explicit
        solvers write (an implicit contact pair of a surface with itself is refused)."""
        if self.is_self:
            return "self_contact"
        return f"bonded_{self.effective_meshing}" if self.type == "bonded" else self.type


class MaterialAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material: UUID
    selection: str
    axes: UUID | None = Field(
        default=None,
        description="the material's directions 1, 2, 3 (ADR 0049): a system's x, y, z, or a "
        "cylindrical one's r, θ, z; empty: the material's own axis1 and axis2",
    )
    # ADR 0044 stage 3: a graded material, a property ("youngs_modulus",
    # "thermal_conductivity") taken from an imported field in place of the material's.
    fields: dict[str, FieldUse] = Field(
        default_factory=dict,
        description="properties taken from imported fields, by property key (ADR 0044)",
    )


class FieldPlacement(BaseModel):
    """Where field points go on the model (ADR 0044): rotated about `about` by `rotation`
    (degrees about x, then y, then z), then moved by `translation` (m); or given in a
    coordinate system's axes (`axes`), before the rotation and move."""

    model_config = ConfigDict(extra="forbid")

    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    about: tuple[float, float, float] = (0.0, 0.0, 0.0)
    axes: UUID | None = None

    def moved(self) -> bool:
        return any(self.translation) or any(self.rotation) or self.axes is not None


class FieldColumn(BaseModel):
    """One column of an imported field's file: a coordinate, a value, or ignored."""

    model_config = ConfigDict(extra="forbid")

    name: str
    role: Literal["x", "y", "z", "value", "time", "frequency", "ignore"] = "value"
    unit: str = Field(default="", description="the value's unit; coordinates use length_unit")


class FieldTime(BaseModel):
    """One time of a field that varies in time (ADR 0044): its own file, or a step of a
    multi-step source (an Exodus or EnSight step, an OpenFOAM time directory)."""

    model_config = ConfigDict(extra="forbid")

    time: float = Field(description="s, or Hz when the field's axis is frequency")
    file: str = Field(default="", description="relative to the project; empty: the field's file")
    file_hash: str = ""
    index: str = Field(default="", description="the source's step: an Exodus or EnSight step "
                       "number from 1, or an OpenFOAM time directory; empty: the last")  # fmt: skip


class ImportedField(ProjectObject):
    """Values at points from another tool or a test (ADR 0044): a file in the project,
    how to read it, and where its points sit on the model. Mapped onto the target mesh
    each run, never stored mapped."""

    kind: ClassVar[str] = "field"

    file: str = Field(default="", description="the file, relative to the project")
    source: UUID | None = Field(
        default=None, description="a table operator whose rows are the points and values, "
        "in place of a file (ADR 0064 phase 3; format table)")  # fmt: skip
    port: str = Field(default="out", description="the source's output")
    file_hash: str = Field(default="", description="its SHA-256: a changed file stales its users")
    format: Literal["csv", "vtu", "fluent_profile", "exodus", "ensight", "openfoam", "table"] = (
        "csv"
    )
    delimiter: str | None = Field(default=None, description="None: commas, semicolons, tabs "
                                  "or spaces, found from the file")  # fmt: skip
    skip_rows: int = Field(default=0, ge=0, description="rows before the header (or the data)")
    header: bool = True
    columns: list[FieldColumn] = Field(default_factory=list)
    length_unit: str = Field(default="m", description="the points' unit")
    placement: FieldPlacement = Field(default_factory=FieldPlacement)
    region: str = Field(default="", description="a part of the source: an Exodus block or node "
                        "set, an EnSight part, an OpenFOAM patch, a Fluent profile; empty: "
                        "the volume (all of a profile file)")  # fmt: skip
    index: str = Field(default="", description="the step read when the field holds still: as "
                       "FieldTime.index; empty: the last")  # fmt: skip
    times: list[FieldTime] = Field(
        default_factory=list,
        description="a field varying in time: its times, each a file or a source's step; "
        "a study's step takes it at the step's time, linearly between, held outside",
    )

    axis: Literal["time", "frequency"] = Field(
        default="time",
        description="what `times` hold: times (s), or frequencies (Hz) for a field that "
        "varies with frequency, applied per frequency in harmonic steps",
    )

    @model_validator(mode="after")
    def _one_axis(self):
        roles = {c.role for c in self.columns}
        if {"time", "frequency"} <= roles:
            raise ValueError("a field varies in time or with frequency, not both: one "
                             "time or frequency column")  # fmt: skip
        if "time" in roles and self.axis == "frequency":
            raise ValueError("a field with a time column has the axis time")
        return self

    def dependencies(self) -> list[UUID]:
        out = [self.placement.axes] if self.placement.axes is not None else []
        return out + ([self.source] if self.source is not None else [])

    def varies(self) -> bool:
        """Whether the field varies along its axis (time or frequency): listed times or
        frequencies, or a time or frequency column."""
        return bool(self.times) or any(c.role in ("time", "frequency") for c in self.columns)

    def along(self) -> str | None:
        """The axis the field varies along: "time", "frequency", or None (holds still)."""
        if not self.varies():
            return None
        if self.axis == "frequency" or any(c.role == "frequency" for c in self.columns):
            return "frequency"
        return "time"

    def value_columns(self) -> list[str]:
        return [c.name for c in self.columns if c.role == "value"]


class FieldUse(BaseModel):
    """A feature value taken from an imported field (ADR 0044), with its own scaling,
    placement on top of the field's, and mapping onto the feature's selection."""

    model_config = ConfigDict(extra="forbid")

    field: UUID
    column: str
    scale: float = 1.0
    offset: Quantity | None = Field(default=None, description="added after scaling")
    placement: FieldPlacement = Field(default_factory=FieldPlacement)
    mapping: Literal["linear", "nearest", "inverse_distance", "conservative"] = Field(
        default="linear",
        description="conservative: linear, then corrected so the target's total equals "
        "the source's (force-type values; needs `weight`)",
    )
    beyond: Literal["nearest", "zero", "refuse"] = Field(
        default="nearest", description="past max_distance from any point"
    )
    max_distance: Quantity | None = None
    weight: str | None = Field(
        default=None,
        description="conservative mapping: the column holding each point's area (a face "
        "load) or volume (a body load); no unit means the points' length unit squared or "
        "cubed",
    )


class Feature(BaseModel):
    """A boundary condition, load or initial value applied to a named selection."""

    model_config = ConfigDict(extra="forbid")

    type: str
    selection: str
    values: dict[str, Quantity] = Field(default_factory=dict)
    when: str | None = Field(
        default=None, description="a parameter (a Toggle): the feature applies while it "
        "is not 0, and is left out of the solve while it is (ADR 0064A A3)")  # fmt: skip
    extensions: dict[str, dict[str, Any]] = Field(
        default_factory=dict, description="Per-solver settings with no neutral equivalent"
    )
    amplitude: UUID | None = Field(
        default=None, description="an Amplitude its values follow over time (ADR 0037)"
    )
    axes: UUID | None = Field(
        default=None,
        description="a CoordinateSystem its x, y, z values are in (cylindrical: r, θ, z)",
    )
    steps: list[int] = Field(
        default_factory=list,
        description="the solve steps (1, 2, ...) it applies in; empty: every step (ADR 0037)",
    )
    case: str | None = Field(
        default=None, description="the load case a load belongs to (ADR 0079 step 2): D, "
        "L, Lr, S, R, W, E or a name of your own; a study's combinations factor its "
        "cases")  # fmt: skip
    fields: dict[str, FieldUse] = Field(
        default_factory=dict,
        description="values taken from imported fields in place of `values` (ADR 0044)",
    )

    def active(self, index: int | None) -> bool:
        """Whether it applies in solve step `index` (1-based; None: any step)."""
        return index is None or not self.steps or index in self.steps


class CoordinateSystem(ProjectObject):
    """A coordinate system (ADR 0037, 0049) that inputs and results can be given in.

    Its orientation (local x, y, z in global terms) comes from, in order:
    - `angles`: rotations in degrees about x, then the turned y, then the twice-turned z
      (Ansys's rotate X/Y/Z), from the global axes;
    - `points`: three points: the origin, one on x, one in the xy plane;
    - `x_axis` and `xy_direction` (Cartesian), or `axis` with `x_axis` where θ or φ
      starts (cylindrical, spherical).

    A feature's or result's x, y, z then mean x, y, z (Cartesian); r, θ, z (cylindrical:
    θ anticlockwise about z); r, θ, φ (spherical: θ the polar angle from z, φ the
    azimuth about it)."""

    kind: ClassVar[str] = "axes"

    type: Literal["cartesian", "cylindrical", "spherical"] = "cartesian"
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    x_axis: tuple[float, float, float] = (1.0, 0.0, 0.0)
    xy_direction: tuple[float, float, float] = (0.0, 1.0, 0.0)
    axis: tuple[float, float, float] = Field(
        default=(0.0, 0.0, 1.0), description="cylindrical, spherical: the axis (local z)"
    )
    angles: tuple[float, float, float] | None = Field(
        default=None, description="rotations about x, y, z in turn (degrees), from global"
    )
    points: list[tuple[float, float, float]] | None = Field(
        default=None, description="three points: the origin, one on x, one in the xy plane"
    )
    # ADR 0049 step 3: systems that follow something else. `puzzle.axes.absolute`
    # resolves them (the stored object keeps how it was made, so it re-derives).
    relative_to: UUID | None = Field(
        default=None, description="another system: this one's origin and axes are in its axes"
    )
    component: UUID | None = Field(default=None, description="with `part`: the component")
    part: str | None = Field(
        default=None, description="a part instance it is attached to: it follows its placement"
    )
    geometry: UUID | None = Field(
        default=None, description="the geometry `entity_name` is on (implied by `part`)"
    )
    entity: Literal["face", "edge"] | None = Field(
        default=None,
        description="from a face (planar: centroid and normal as z; cylindrical or conical: "
        "its axis; spherical: its centre) or an edge (x along its tangent at `along`)",
    )
    entity_name: str | None = None
    along: float = Field(default=0.5, ge=0.0, le=1.0, description="where on the edge (0 to 1)")

    @model_validator(mode="after")
    def _shape(self) -> CoordinateSystem:
        if self.points is not None and len(self.points) != 3:
            raise ValueError("a coordinate system by points takes three: origin, x, xy plane")
        if (self.entity is None) != (self.entity_name is None):
            raise ValueError("a system from geometry names its entity kind and name")
        if (self.part is None) != (self.component is None):
            raise ValueError("an attached system names its component and part")
        return self

    def dependencies(self) -> list[UUID]:
        return [r for r in (self.relative_to, self.component, self.geometry) if r is not None]

    def derived(self) -> bool:
        """Whether it follows another system, a part or geometry (see puzzle.axes)."""
        return self.relative_to is not None or self.part is not None or self.entity is not None

    def centre(self) -> np.ndarray:
        """The origin (the first of three points, when given by points)."""
        return np.asarray(self.points[0] if self.points else self.origin, float)

    def orientation(self) -> np.ndarray:
        """The 3x3 matrix whose columns are the local x, y, z in global terms."""
        if self.angles is not None:
            a, b, c = np.radians(self.angles)
            rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
            ry = np.array([[np.cos(b), 0, np.sin(b)], [0, 1, 0], [-np.sin(b), 0, np.cos(b)]])
            rz = np.array([[np.cos(c), -np.sin(c), 0], [np.sin(c), np.cos(c), 0], [0, 0, 1]])
            return rx @ ry @ rz  # about x, then the turned y, then the turned z
        if self.points is not None:
            o, px, pxy = (np.asarray(v, float) for v in self.points)
            return _orthonormal(px - o, pxy - o, self.name)
        if self.type == "cartesian":
            return _orthonormal(np.asarray(self.x_axis, float),
                                np.asarray(self.xy_direction, float), self.name)  # fmt: skip
        z = np.asarray(self.axis, float)
        z = z / np.linalg.norm(z)
        x = np.asarray(self.x_axis, float)
        x = x - (x @ z) * z
        if np.linalg.norm(x) < 1e-9:  # x along the axis: any direction across it
            x = np.eye(3)[int(np.argmin(np.abs(z)))]
            x = x - (x @ z) * z
        x = x / np.linalg.norm(x)
        return np.column_stack([x, np.cross(z, x), z])

    def rotation(self) -> np.ndarray:
        """The orientation (kept for ADR 0037's callers)."""
        return self.orientation()

    def frames(self, xyz) -> np.ndarray:
        """Local axes at points (n, 3, 3; columns the axes): the same rotation everywhere
        for a Cartesian system; radial, tangential (θ), axial for a cylindrical one; r, θ
        (polar), φ (azimuthal) for a spherical one. On the axis (or at the centre) the
        system's own x, y, z stand in."""
        xyz = np.atleast_2d(np.asarray(xyz, float))
        n = len(xyz)
        r0 = self.orientation()
        if self.type == "cartesian":
            return np.repeat(r0[None], n, axis=0)
        z = r0[:, 2]
        d = xyz - self.centre()
        if self.type == "cylindrical":
            r = d - np.outer(d @ z, z)
            length = np.linalg.norm(r, axis=1, keepdims=True)
            r = np.where(length > 1e-12, r / np.maximum(length, 1e-300), r0[:, 0])
            t = np.cross(z, r)
            return np.stack([r, t, np.repeat(z[None], n, axis=0)], axis=2)
        length = np.linalg.norm(d, axis=1, keepdims=True)
        r = np.where(length > 1e-12, d / np.maximum(length, 1e-300), z)
        phi = np.cross(z, r)
        across = np.linalg.norm(phi, axis=1, keepdims=True)
        phi = np.where(across > 1e-12, phi / np.maximum(across, 1e-300), r0[:, 1])
        theta = np.cross(phi, r)
        return np.stack([r, theta, phi], axis=2)

    def to_global(self, local, xyz) -> np.ndarray:
        """Vectors given in these axes, at points, in global components (n, 3)."""
        return np.einsum("nij,j->ni", self.frames(xyz), np.asarray(local, float))

    def to_local(self, vectors, xyz) -> np.ndarray:
        """Global vectors (n, 3) at points, in these axes."""
        return np.einsum("nji,nj->ni", self.frames(xyz), np.asarray(vectors, float))


def _orthonormal(x: np.ndarray, xy: np.ndarray, name: str) -> np.ndarray:
    """Columns x, y, z from a direction and a second one in the xy plane."""
    x = x / np.linalg.norm(x)
    z = np.cross(x, xy)
    if not np.linalg.norm(z):
        raise ValueError(f"axes '{name}': x and the xy direction are parallel")
    z /= np.linalg.norm(z)
    return np.column_stack([x, np.cross(z, x), z])


class Amplitude(ProjectObject):
    """A load's factor against time (ADR 0037), shared by the features that name it:
    linear between its points, the end values held outside them. Transient steps read it
    at each time."""

    kind: ClassVar[str] = "amplitude"

    points: list[tuple[float, float]] = Field(
        min_length=2, description="(time in s, factor on the feature's values)"
    )

    @model_validator(mode="after")
    def _increasing(self) -> Amplitude:
        times = [t for t, _ in self.points]
        if any(b <= a for a, b in zip(times, times[1:], strict=False)):
            raise ValueError("an amplitude's times must increase")
        return self

    def at(self, t: float) -> float:
        times, factors = zip(*self.points, strict=True)
        return float(np.interp(t, times, factors))


class Unknown(BaseModel):
    """A field solved for in a custom PDE, with its finite element space."""

    model_config = ConfigDict(extra="forbid")

    name: str
    family: Literal["Lagrange", "N1curl", "RT", "DG"] = "Lagrange"
    degree: int = Field(default=1, ge=0)
    shape: Literal["scalar", "vector"] = "scalar"


class CustomEquation(BaseModel):
    """A user-written PDE in weak form, for code-generation solvers (FEniCSx).

    `weak_form` is a UFL expression for the residual F, solved as F == 0. It may
    use the unknowns, their test functions (`v_<name>`), and the coefficients.
    """

    model_config = ConfigDict(extra="forbid")

    unknowns: list[Unknown] = Field(min_length=1)
    weak_form: str
    coefficients: dict[str, Quantity] = Field(default_factory=dict)


class Physics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "solid_mechanics",
        "heat_transfer",
        "electrostatics",
        "electric_currents",
        "magnetic_fields",
        "electromagnetic_waves",
        "fluid_flow",
        "custom_pde",
        "radiation_transport",
        "porous_flow",
        "phase_field",
        "level_set",
    ]
    features: list[Feature] = Field(default_factory=list)
    settings: dict[str, Quantity | bool | int | float | str] = Field(
        default_factory=dict, description="Physics-wide options, e.g. turbulence_model"
    )
    equation: CustomEquation | None = None

    @model_validator(mode="after")
    def _equation_only_for_custom_pde(self) -> Physics:
        if (self.type == "custom_pde") != (self.equation is not None):
            raise ValueError("an equation is required for, and only for, custom_pde physics")
        return self


Coupling = Literal[
    "thermal_expansion", "temperature_dependent_elasticity", "joule_heating",
    "electromagnetic_force", "non_isothermal_flow", "poroelasticity",
    "fluid_structure_interaction", "neutronics_feedback",
]  # fmt: skip
# The two physics each coupling joins: a coupling is refused on a component without both
COUPLED_PHYSICS = {
    "thermal_expansion": ("heat_transfer", "solid_mechanics"),
    # E and nu from the material's temperature tables at the temperature solved beside
    # the structure (ADR 0111)
    "temperature_dependent_elasticity": ("heat_transfer", "solid_mechanics"),
    "joule_heating": ("electric_currents", "heat_transfer"),
    "electromagnetic_force": ("magnetic_fields", "solid_mechanics"),
    "non_isothermal_flow": ("fluid_flow", "heat_transfer"),
    # Biot: the pore pressure on the skeleton, its straining on the fluid (ADR 0111)
    "poroelasticity": ("porous_flow", "solid_mechanics"),
    # the flow's traction on the structure, the structure's motion moving the fluid's
    # boundary: each on its own bodies (ADR 0111)
    "fluid_structure_interaction": ("fluid_flow", "solid_mechanics"),
    # the transport's heating heats the bodies, their temperature (and the cross sections'
    # Doppler broadening) goes back into the transport (ADR 0112 step 6, Cardinal)
    "neutronics_feedback": ("radiation_transport", "heat_transfer"),
}


class ShellSection(BaseModel):
    """A sheet body's thickness (ADR 0027 shells): on the part, or a selection of its
    faces. `offset` moves the shell's mid-surface off the sheet, in thicknesses: 0 is
    centred, +0.5 puts the sheet on the shell's bottom face (the side against the
    face's normal)."""

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(description="the part, or Part/Selection of its faces")
    thickness: Quantity
    offset: float = Field(default=0.0, ge=-0.5, le=0.5, description="in thicknesses")
    # ADR 0044 stage 3: a thickness varying over the sheet, from an imported field.
    fields: dict[str, FieldUse] = Field(
        default_factory=dict,
        description="'thickness' taken from an imported field in place of `thickness`",
    )

    def describe(self) -> str:
        """`10 mm thick`, as typed (the outline and the tree)."""
        t = self.thickness
        where = f", offset {self.offset:+g} t" if self.offset else ""
        return f"{t.value:g} {t.unit} thick{where}"


class MemberRelease(BaseModel):
    """A frame member's end freed (ADR 0079): the members of `selection` (a member, a
    group or a line part) where they meet the node `at` (a point selection) carry no
    force along the released dofs (in each member's axes: x along it, y the section's
    first axis), or only a spring's (`springs`, N/m or N·m/rad). A pin: rz and ry."""

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(description="the members: Part/Member, Part/Group or the part")
    at: str = Field(description="the node: Part/Node (a point selection)")
    released: list[Literal["ux", "uy", "uz", "rx", "ry", "rz"]] = Field(
        default_factory=lambda: ["ry", "rz"], description="dofs freed (default: a pin)"
    )
    springs: dict[str, Quantity] = Field(
        default_factory=dict, description="partial fixity: a released dof held by a spring"
    )


class MemberDesign(BaseModel):
    """How the members of `selection` (a member, a group, a line part, or "" for every
    member) are checked (ADR 0079 steps 3, 5): the code (`auto` by the material's group:
    AISC 360 for carbon and low-alloy steel, AISC 370 stainless, ADM aluminium), LRFD or
    ASD, and the lengths a check needs. Each length left unset is the member's own;
    `unbraced_length` is the laterally unbraced length for lateral-torsional buckling
    (and the default for y and z), `k_*` the effective length factors (1 under Direct
    Analysis, C3). `cb` overrides the moment-gradient factor computed from the moment
    diagram (F1-1). The most specific entry for a member wins: a member's over its
    group's over its part's over "". Never changes a solve, so it is left out of
    hashes."""

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(default="", description="Part/Member, Part/Group, the part, or "
                           "'' for every member")  # fmt: skip
    code: Literal["auto", "aisc360", "aisc370", "adm"] = Field(default="auto", description="design "
                                                         "code")  # fmt: skip
    method: Literal["LRFD", "ASD"] = Field(default="LRFD", description="load and resistance "
                                           "factors, or allowable strength")  # fmt: skip
    length_x: Quantity | None = Field(default=None, description="unbraced length for "
                                      "buckling about the strong axis")  # fmt: skip
    length_y: Quantity | None = Field(default=None, description="unbraced length for "
                                      "buckling about the weak axis")  # fmt: skip
    length_z: Quantity | None = Field(default=None, description="unbraced length for "
                                      "torsional buckling")  # fmt: skip
    unbraced_length: Quantity | None = Field(default=None, description="laterally unbraced "
                                             "length of the compression flange (L_b)")  # fmt: skip
    k_x: float = Field(default=1.0, gt=0, description="effective length factor, strong axis")
    k_y: float = Field(default=1.0, gt=0, description="effective length factor, weak axis")
    k_z: float = Field(default=1.0, gt=0, description="effective length factor, torsion")
    cb: float | None = Field(default=None, gt=0, description="lateral-torsional buckling "
                             "modification factor; unset: from the moment diagram")  # fmt: skip
    net_area_ratio: float = Field(default=1.0, gt=0, le=1, description="A_e / A_g for "
                                  "tensile rupture (D2b): net area and shear lag")  # fmt: skip
    deflection_limit: float | None = Field(default=None, gt=0, description="L / δ allowed "
                                           "(360 for L/360); unset: not checked")  # fmt: skip


class MemberOffset(BaseModel):
    """A rigid length at a member's end (ADR 0079): a joint's panel zone. The members of
    `selection` are rigid for `length` from the node `at`."""

    model_config = ConfigDict(extra="forbid")

    selection: str
    at: str
    length: Quantity


class BeamSection(BaseModel):
    """A line body's cross-section (ADR 0027 beams): on a selection of its edges (or the
    whole part), a shape and its sizes. The section's first axis is `orientation`
    (made square to the beam): a rectangle's width lies along it and its height across.
    """

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(description="the part, or Part/Selection of its edges")
    shape: Literal["rectangle", "circle", "tube", "box", "library"] = "rectangle"
    standard: Literal["aisc", "en", "aa"] | None = Field(
        default=None, description="library: the section table (ADR 0055)"
    )
    designation: str | None = Field(default=None, description="library: W12X26, IPE 300, ...")
    width: Quantity | None = Field(default=None, description="rectangle, box: along the first axis")
    height: Quantity | None = Field(default=None, description="rectangle, box: across it")
    diameter: Quantity | None = Field(default=None, description="circle, tube: outside")
    thickness: Quantity | None = Field(default=None, description="tube, box: the wall")
    orientation: tuple[float, float, float] = (0.0, 1.0, 0.0)
    # How the first axis is found (ADR 0055): a vector (`orientation`), a coordinate
    # system's axis, toward a point, along a face's normal or an edge; then made square
    # to each member and turned by `roll` degrees about it.
    orient: Literal["vector", "axes", "toward", "normal", "edge"] = "vector"
    axes: UUID | None = Field(default=None, description="axes: the coordinate system")
    axes_axis: Literal["x", "y", "z"] = Field(default="y", description="axes: which axis")
    toward: str | None = Field(default=None, description="toward: a point selection")
    toward_point: tuple[float, float, float] | None = Field(
        default=None, description="toward: a point (m), if no selection"
    )
    reference: str | None = Field(
        default=None, description="normal: a face selection; edge: an edge selection"
    )
    roll: float = Field(default=0.0, description="degrees about the member, after orienting")
    mirror: bool = Field(
        default=False, description="single angles: the other leg on the other side"
    )
    # Set by `beams.with_orientations` only: `orientation` is already an angle's
    # principal axis, so it isn't turned again.
    principal: bool = False

    @model_validator(mode="after")
    def _sizes(self) -> BeamSection:
        if self.shape == "library":
            from puzzle import sections

            if self.standard is None or not self.designation:
                raise ValueError("a library section needs its standard and designation")
            try:
                found = sections.get(self.standard, self.designation)
            except KeyError as exc:
                raise ValueError(exc.args[0]) from None
            if found.shape not in sections.SUPPORTED:
                raise ValueError(f"{self.designation}: beams don't take this shape")
            return self
        need = {
            "rectangle": ("width", "height"),
            "circle": ("diameter",),
            "tube": ("diameter", "thickness"),
            "box": ("width", "height", "thickness"),
        }[self.shape]
        missing = [k for k in need if getattr(self, k) is None]
        if missing:
            raise ValueError(f"a {self.shape} section needs {', '.join(missing)}")
        return self

    def describe(self) -> str:
        """`rectangle 20 × 40 mm`, as typed (the outline and the tree)."""
        if self.shape == "library":
            return f"{self.designation} ({'AISC' if self.standard == 'aisc' else 'EN'})"
        sizes = {
            "rectangle": ("width", "height"),
            "circle": ("diameter",),
            "tube": ("diameter", "thickness"),
            "box": ("width", "height", "thickness"),
        }[self.shape]
        values = [getattr(self, k) for k in sizes]
        units = {v.unit for v in values}
        if len(units) == 1:
            text = " × ".join(f"{v.value:g}" for v in values) + f" {units.pop()}"
        else:
            text = " × ".join(f"{v.value:g} {v.unit}" for v in values)
        return f"{self.shape} {text}"

    def properties(self) -> dict[str, float]:
        """Area, second moments about the first and second axes, torsion constant (SI)."""
        import math

        if self.shape == "library":
            from puzzle import sections

            sec = sections.get(self.standard, self.designation)
            return {"area": sec.A, "i1": sec.I1, "i2": sec.I2, "j": sec.J}

        if self.shape in ("circle", "tube"):
            d = self.diameter.to_si()
            t = self.thickness.to_si() if self.shape == "tube" else d / 2
            di = d - 2 * t
            area = math.pi * (d**2 - di**2) / 4
            second = math.pi * (d**4 - di**4) / 64
            return {"area": area, "i1": second, "i2": second, "j": 2 * second}
        b, h = self.width.to_si(), self.height.to_si()
        if self.shape == "rectangle":
            short, long_ = min(b, h), max(b, h)
            j = short**3 * long_ * (1 / 3 - 0.21 * short / long_ * (1 - short**4 / (12 * long_**4)))
            return {"area": b * h, "i1": b * h**3 / 12, "i2": h * b**3 / 12, "j": j}
        t = self.thickness.to_si()
        bi, hi = b - 2 * t, h - 2 * t
        j = 2 * t * (b - t) ** 2 * (h - t) ** 2 / (b + h - 2 * t)  # thin-walled box (Bredt)
        return {
            "area": b * h - bi * hi,
            "i1": (b * h**3 - bi * hi**3) / 12,
            "i2": (h * b**3 - hi * bi**3) / 12,
            "j": j,
        }


class ElementChoice(BaseModel):
    """The element a body is written with (ADR 0082 step 3), in neutral words: each solver
    maps the formulation to its own type for the body's cells (`puzzle.element_choice`,
    from the element library) or refuses it with the alternatives it has."""

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(description="a body selection ('Part/Name') or a part's name")
    formulation: Literal["full", "reduced", "incompatible_modes", "mixed_up", "thin_shell",
                         "thick_shell", "euler_bernoulli", "timoshenko", "lumped",
                         "higher_order"] = Field(
        description="full or reduced integration, incompatible modes (bending without "
        "locking), mixed u-p (nearly incompressible), thin or thick shell, Euler-Bernoulli "
        "or Timoshenko beam, lumped heat capacity, higher order on the same mesh "
        "(p-elements; solver_types {'elmer': 'p:3'} for another degree)")  # fmt: skip
    solver_types: dict[str, str] = Field(
        default_factory=dict, description="an expert's own type per solver: "
        "{'calculix': 'C3D20R'}")  # fmt: skip


class LoadCombination(BaseModel):
    """Load cases factored and added (ADR 0079 step 2): {"D": 1.2, "L": 1.6}. ASCE 7's
    LRFD and ASD combinations come from `frames.combinations.asce7`."""

    model_config = ConfigDict(extra="forbid")

    name: str
    factors: dict[str, float] = Field(description="load case -> factor")


class CyclicSymmetry(BaseModel):
    """One sector of `sectors` identical ones about an axis (ADR 0081 step 3): the
    `target` face is the `source` face turned 360/`sectors` degrees about the axis
    (right-handed), meshed to match, and each target node moves as its source node,
    turned (u_t = R u_s; temperatures equal). Loads and supports are the sector's: the
    whole model carries `sectors` times them."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(description="the sector's first cut face (a face selection)")
    target: str = Field(description="its other cut face: the source turned about the axis")
    sectors: int = Field(ge=2, description="how many sectors make the whole")
    origin: tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0),
                                               description="a point on the axis (m)")  # fmt: skip
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)

    def rotation(self):
        """The 3 x 3 rotation taking the source to the target."""
        import numpy as np

        k = np.asarray(self.axis, float)
        k = k / np.linalg.norm(k)
        t = 2 * np.pi / self.sectors
        kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        return np.eye(3) + np.sin(t) * kx + (1 - np.cos(t)) * kx @ kx

    def shift(self):
        """The translation that follows the rotation: x_t = R x_s + shift."""
        import numpy as np

        o = np.asarray(self.origin, float)
        return o - self.rotation() @ o


class LinearPeriodicity(BaseModel):
    """A slice of a whole that repeats along a line (ADR 0081 step 4): the `target` face
    is the `source` face moved by `translation`, meshed to match, and each target node
    moves as its source node (u_t = u_s; temperatures equal): no mean strain along it."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(description="the slice's first cut face (a face selection)")
    target: str = Field(description="its other cut face: the source moved by `translation`")
    translation: tuple[float, float, float] = Field(description="from source to target (m)")

    def rotation(self):
        import numpy as np

        return np.eye(3)

    def shift(self):
        import numpy as np

        return np.asarray(self.translation, float)


class Weld(BaseModel):
    """A weld between two parts along a path (ADR 0078): its AWS A2.4 type and size,
    the edge it runs along and the two faces its legs lie on, continuous or
    intermittent; a light weld (`line`: springs across the joint, the line force read
    at stations) unless modelled."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: Literal["fillet", "groove"] = "fillet"
    groove: Literal["cjp", "pjp"] | None = Field(
        default=None, description="a groove weld's penetration: complete or partial joint"
    )
    sides: Literal["arrow", "other", "both"] = Field(
        default="arrow", description="AWS A2.4's arrow side, other side, or both"
    )
    leg: Quantity = Field(description="a fillet's leg on the path's part (or both legs); "
                          "a groove's depth of groove")  # fmt: skip
    leg2: Quantity | None = Field(
        default=None, description="an unequal fillet's leg on the other part"
    )
    path: str = Field(description="the edge selection it runs along, Part/Name, on the "
                      "joint between the two parts")  # fmt: skip
    faces: list[str] = Field(
        min_length=2,
        max_length=2,
        description="the faces its legs lie on: the path's part's, then the other part's",
    )
    pattern: Literal["continuous", "intermittent"] = "continuous"
    segment: Quantity | None = Field(default=None, description="intermittent: each length")
    pitch: Quantity | None = Field(
        default=None, description="intermittent: start to start of the segments"
    )
    filler: UUID | None = Field(
        default=None, description="the filler metal; empty: the base metal's matching one"
    )
    formulation: Literal["line", "modelled"] = Field(
        default="line", description="line: springs across the joint, no bead meshed (the "
        "default); modelled: the bead as a solid (ADR 0078 step 4)")  # fmt: skip
    reinforcement: Quantity | None = Field(
        default=None, description="a groove weld's cap: its height over the plates, drawn "
        "as a solid when the weld is modelled (empty: flush)")  # fmt: skip
    reinforcement_width: Quantity | None = Field(
        default=None, description="the cap's width across the joint (empty: the groove's "
        "depth plus twice the height)")  # fmt: skip
    cap_faces: list[str] | None = Field(
        default=None, min_length=2, max_length=2, description="the faces the cap lies on, "
        "the path's part's then the other's (empty: the face selections at the path)")  # fmt: skip

    @model_validator(mode="after")
    def _pattern(self) -> Weld:
        if self.pattern == "intermittent" and (self.segment is None or self.pitch is None):
            raise ValueError(f"weld '{self.name}': an intermittent weld needs its segment "
                             "length and pitch")  # fmt: skip
        if self.type == "groove" and self.groove is None:
            raise ValueError(f"weld '{self.name}': a groove weld is CJP or PJP")
        if self.type != "groove" and (self.reinforcement or self.cap_faces):
            raise ValueError(f"weld '{self.name}': only a groove weld has a cap")
        return self


class Crack(BaseModel):
    """A planar crack in a part (ADR 0111): a rectangle or an ellipse placed by its
    centre, its normal and an axis in its plane. The piece inside the part is meshed as
    two faces with nodes of their own (the lower lip, and the upper one the normal points
    into); its fronts are its edges inside the body, which must be smooth and open (an
    edge, a through, an inclined or a surface crack, or one cut by a symmetry plane).
    Code_Aster gives G and K_I, K_II, K_III along each front (`post.crack_fields`)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    part: str = Field(description="the part instance it lies in")
    shape: Literal["rectangle", "ellipse"] = "rectangle"
    centre: tuple[float, float, float] = Field(description="its centre, global (m)")
    normal: tuple[float, float, float] = Field(
        description="normal to its plane, pointing into the upper lip"
    )
    axis: tuple[float, float, float] = Field(
        description="the direction of its length, in its plane (its component along the "
        "normal is dropped)"
    )
    length: Quantity = Field(description="along the axis: a rectangle's side, an ellipse's "
                             "diameter; the part outside the body is dropped")  # fmt: skip
    width: Quantity = Field(description="across the axis, in its plane")
    front_size: Quantity | None = Field(
        default=None, description="the elements' size at the fronts (empty: a tenth of the "
        "crack's depth, its area inside the part over the fronts' length)")  # fmt: skip

    @model_validator(mode="after")
    def _directions(self) -> Crack:
        import numpy as np

        n, a = np.asarray(self.normal, float), np.asarray(self.axis, float)
        if np.linalg.norm(n) == 0:
            raise ValueError(f"crack '{self.name}': its normal is zero")
        if np.linalg.norm(np.cross(n, a)) < 1e-9 * max(np.linalg.norm(a), 1e-300):
            raise ValueError(f"crack '{self.name}': its axis must lie in its plane, not "
                             "along its normal")  # fmt: skip
        return self

    def frame(self):
        """(centre, e1 along the axis, e2 = n × e1, n), unit vectors, global."""
        import numpy as np

        n = np.asarray(self.normal, float)
        n = n / np.linalg.norm(n)
        a = np.asarray(self.axis, float)
        e1 = a - (a @ n) * n
        e1 = e1 / np.linalg.norm(e1)
        return np.asarray(self.centre, float), e1, np.cross(n, e1), n

    def group(self, which: str) -> str:
        """Its mesh groups: `lower`/`upper` (the lips) and `front1`, `front2`... (edges)."""
        return f"{self.part}/{self.name}~{which}"


class BeamFastener(BaseModel):
    """A bolt, pin or rivet as a beam between two selections, with no geometry (ADR 0027).

    The beam runs between the centres of its two ends (a hole face's centre is on its
    axis), with a round section, of a project material. Each end is joined to its
    selection's nodes by a spider: rigid (RBE2, Ansys rigid: it stiffens the hole) or
    distributing (RBE3, Ansys deformable: it spreads the load without stiffening)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["beam_fastener"] = "beam_fastener"
    name: str
    source: str = Field(description="Part/Selection at one end (a hole face, usually)")
    target: str | None = Field(
        default=None, description="Part/Selection at the other end; none for a bolt to ground"
    )
    ground: bool = Field(
        default=False,
        description="the other end is fixed in space (an anchor into a foundation not "
        "modelled), `ground_length` along the hole's axis toward `ground_direction`",
    )
    ground_length: Quantity | None = Field(default=None, description="default 2 d")
    ground_direction: tuple[float, float, float] = (0.0, 0.0, -1.0)
    type: UUID | None = Field(
        default=None,
        description="a bolt type (ADR 0050); its values fill what the bolt leaves unset",
    )
    diameter: Quantity | None = None
    material: UUID | None = None
    ends: Literal["rigid", "distributing"] | None = None
    elements: int = Field(default=1, ge=1, description="beam elements along it")
    pretension: Quantity | None = Field(
        default=None, description="a force applied in the first step, then locked"
    )
    formulation: Literal["beam", "solid", "modelled"] | None = Field(
        default=None,
        description="beam: a two-node Timoshenko beam between the ends, no mesh (Nastran "
        "CBAR with RBE2/RBE3 spiders); solid: a small meshed bar with spiders; modelled: "
        "the standard bolt drawn from the fastener tables as parts of its own, joined by "
        "contacts and its thread (ADR 0077)",
    )
    head: Literal["hex", "socket"] | None = Field(
        default=None, description="a modelled bolt's head (ADR 0077); empty: its type's"
    )
    washers: Literal["none", "head", "nut", "both"] | None = Field(
        default=None, description="a modelled bolt's plain washers; empty: its type's"
    )
    thread_kf: float | None = Field(
        default=None, ge=1.0,
        description="a modelled bolt's thread-root fatigue notch factor; empty: its type's",
    )  # fmt: skip
    parts: list[str] = Field(
        default_factory=list,
        description="the parts a modelled bolt was drawn as (its bolt, nut, washers)",
    )
    group: str | None = Field(default=None, description="a group the bolt is listed under")
    rule: str | None = Field(default=None, description="the bolt rule that made it (ADR 0050)")
    thread: Thread | None = Field(
        default=None,
        description="its tapped end's thread (ADR 0076), over its type's thread form",
    )
    through: list[str] = Field(
        default_factory=list,
        description="the holes of a stack's middle plates it passes (clearance holes: they "
        "are clamped by contact, not joined to it)",
    )
    bearing: list[str | None] = Field(
        default_factory=list,
        description="each end's bearing ring, a face selection (an imprint's annulus) "
        "the head or nut bears on; unset: the mesh's faces out to the bearing diameter",
    )
    joint: Literal["hole_walls", "through_nut", "tapped", "stud_nuts", "stud_tapped"] | None = (
        Field(default=None, description="what its ends bear on; its type's if unset")
    )

    @model_validator(mode="after")
    def _filled(self) -> BeamFastener:
        """Without a type a bolt carries its own values, and the defaults hold; with one,
        what it leaves unset comes from the type (`puzzle.bolts.resolve`)."""
        if self.target is None and not self.ground:
            raise ValueError(f"fastener '{self.name}' needs its other end, or to be grounded")
        if self.ground and self.formulation == "solid":
            raise ValueError(f"fastener '{self.name}': a bolt to ground is a beam bolt")
        if self.type is None:
            if self.diameter is None or self.material is None:
                raise ValueError(f"fastener '{self.name}' needs a diameter and a material, "
                                 "or a bolt type")  # fmt: skip
            if self.ends is None:
                self.ends = "rigid"
            if self.formulation is None:
                self.formulation = "beam"
            if self.joint is None:
                self.joint = "hole_walls"
        return self


def _named_diameter(size: str | None) -> float | None:
    """The nominal diameter (m) a size's name gives: M10 → 0.010, 1/2-13 UNC → 0.0127."""
    from puzzle import bolts

    if not size:
        return None
    hit = next((s for s in bolts.SIZES if s.name == size), None)
    return hit.diameter if hit is not None else None


class BoltRule(BaseModel):
    """Which of a component's holes get bolts (ADR 0050), kept so the rule can be run
    again when the geometry changes. Holes are the parts' cylindrical faces; a bolt
    joins two holes of different parts on one axis. Each filter left unset passes all."""

    model_config = ConfigDict(extra="forbid")

    name: str
    min_diameter: Quantity | None = Field(default=None, description="the hole's, at least")
    max_diameter: Quantity | None = Field(default=None, description="the hole's, at most")
    parts: list[str] = Field(default_factory=list, description="only holes of these parts")
    axis: tuple[float, float, float] | None = Field(default=None, description="holes along it")
    axis_tolerance: float = Field(default=5.0, gt=0, le=90, description="degrees")
    coaxial_tolerance: Quantity | None = Field(
        default=None, description="axes this close are one line (default 0.1 % of the model)"
    )
    min_length: Quantity | None = Field(default=None, description="between the holes' centres")
    max_length: Quantity | None = None
    type: UUID | None = Field(
        default=None, description="the bolt type to give; none: matched by hole diameter"
    )
    names: str = Field(default="Bolt {n}", description="{n} counts up; {rule} is this name")
    group: str | None = Field(default=None, description="the group the bolts are listed under")
    same_part: bool = Field(
        default=False, description="also join two holes of one body (a split clamp)"
    )
    ground_unpaired: bool = Field(
        default=False, description="a hole with no partner gets a bolt to ground (an anchor)"
    )
    ground_direction: tuple[float, float, float] = (0.0, 0.0, -1.0)
    ground_length: Quantity | None = Field(default=None, description="default 2 d")
    bearing_faces: bool = Field(
        default=False,
        description="imprint each head's and nut's bearing ring in the parts' geometry, "
        "so the bolts bear on exact faces (ADR 0050)",
    )


class BoltType(ProjectObject):
    """A kind of bolt, given once for every bolt of that kind (ADR 0050): its size,
    grade, preload, formulation and ends. A bolt names it (`BeamFastener.type`) and
    may set any of these itself instead.

    The size is a standard one (`standard` and `size`, from `puzzle.bolts.SIZES`) or
    `custom`; the stress area is computed from the pitch unless given. The preload is
    none, a force, a share of the yield load (70 % by default) or a torque with a nut
    factor (F = T / (K d))."""

    kind: ClassVar[str] = "bolt_type"

    standard: Literal["iso_coarse", "iso_fine", "unc", "unf", "custom"] = "iso_coarse"
    size: str | None = Field(default=None, description="the standard's name, e.g. M10")
    diameter: Quantity | None = Field(default=None, description="from the size, or given")
    pitch: Quantity | None = None
    stress_area: Quantity | None = Field(
        default=None, description="computed from the pitch if unset"
    )
    bearing_diameter: Quantity | None = Field(
        default=None, description="the face under the head or nut (joint styles)"
    )
    material: UUID = Field(description="the grade, a material with yield and proof strengths")
    preload: Literal["none", "force", "yield_percent", "torque"] = "yield_percent"
    preload_percent: float = Field(default=70.0, gt=0, le=100, description="of the yield load")
    preload_force: Quantity | None = None
    torque: Quantity | None = None
    nut_factor: float = Field(default=0.2, gt=0, description="K in F = T / (K d)")
    formulation: Literal["beam", "solid", "modelled"] = "beam"
    head: Literal["hex", "socket"] = Field(default="hex", description="a modelled bolt's head")
    washers: Literal["none", "head", "nut", "both"] = Field(
        default="none",
        description="a modelled bolt's plain washers: under the head, the nut, or both",
    )
    washer: Literal["normal", "small", "large", "extra_large", "structural"] = Field(
        default="normal",
        description="the washers' series: ISO 7089/7092/7093/7094 or ASME B18.21.1 "
        "(structural: ASTM F436, inch sizes)",
    )
    thread_kf: float = Field(
        default=3.0, ge=1.0,
        description="the thread root's fatigue notch factor on a modelled bolt's basic "
        "stresses (ADR 0077; 3 to 4 is usual)",
    )  # fmt: skip
    head_friction: float = Field(
        default=0.15, ge=0.0, description="μ under a modelled bolt's head and nut"
    )
    ends: Literal["rigid", "distributing"] = "distributing"
    joint: Literal["hole_walls", "through_nut", "tapped", "stud_nuts", "stud_tapped"] = Field(
        default="hole_walls",
        description="what each end bears on: hole walls; a bolt and nut (head and nut "
        "annuli); a cap screw in a tapped hole (head annulus, thread); a stud with two nuts; "
        "a stud in a tapped hole with a nut (thread, nut annulus)",
    )
    engagement: Quantity | None = Field(
        default=None, description="a tapped hole's engaged thread length (default 1.5 d)"
    )
    thread_form: Literal["iso", "un", "none"] | None = Field(
        default=None,
        description="a tapped end's thread (ADR 0076): iso, un, or none (the engaged wall "
        "follows the bolt on average); empty: iso for ISO sizes, un for UNC/UNF",
    )

    def dependencies(self) -> list[UUID]:
        return [self.material]

    @model_validator(mode="after")
    def _from_the_standard(self) -> BoltType:
        """A standard size sets the diameter, pitch and bearing diameter (so they always
        agree with it); a size not of the standard becomes the standard's nearest."""
        from puzzle import bolts

        if self.standard == "custom":
            if self.diameter is None:
                raise ValueError(f"bolt type '{self.name}': a custom size needs its diameter")
            return self
        found = bolts.size(self.standard, self.size) if self.size else None
        if found is None:
            options = bolts.sizes(self.standard)
            if self.size is None and self.diameter is None:
                raise ValueError(f"bolt type '{self.name}': choose a size")
            given = self.diameter
            want = given.to_si() if given is not None else _named_diameter(self.size)
            found = min(options, key=lambda o: abs(o.diameter - (want or 0.0)))
        inch = self.standard in ("unc", "unf")
        unit, per = ("in", 0.0254) if inch else ("mm", 1e-3)
        self.size = found.name
        self.diameter = Quantity(value=round(found.diameter / per, 6), unit=unit)
        self.pitch = Quantity(value=round(found.pitch / per, 6), unit=unit)
        self.bearing_diameter = Quantity(value=round(found.bearing / per, 6), unit=unit)
        self.stress_area = None  # from the pitch, by the standard's formula
        return self

    @model_validator(mode="after")
    def _preload_given(self) -> BoltType:
        if self.preload == "force" and self.preload_force is None:
            raise ValueError(f"bolt type '{self.name}': a force preload needs its force")
        if self.preload == "torque" and self.torque is None:
            raise ValueError(f"bolt type '{self.name}': a torque preload needs its torque")
        return self


class Component(ProjectObject):
    """A single part or an assembly, with its mesh, materials, contacts and physics.

    Part selections are addressed as "<part instance>/<selection>". Selections that
    span parts are defined on the component and addressed by bare name. Couplings
    join physics solved together in one study (multiphysics).
    """

    kind: ClassVar[str] = "component"

    dimension: Literal["3d", "2d_planar", "2d_axisymmetric"] = Field(
        default="3d",
        description="2D models lie in the XY plane at z = 0; axisymmetric ones turn about Y, "
        "X being the radius (ADR 0048)",
    )
    planar_model: Literal["plane_stress", "plane_strain"] = Field(
        default="plane_stress",
        description="a planar structure: plane stress (a thin plate, its thickness from the "
        "part's thickness section) or plane strain (a long section, per metre of depth)",
    )
    parts: list[PartInstance] = Field(min_length=1)
    mesh: UUID
    selections: list[NamedSelection] = Field(default_factory=list)
    materials: list[MaterialAssignment] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    physics: list[Physics] = Field(default_factory=list)
    couplings: list[Coupling] = Field(default_factory=list)
    beam_sections: list[BeamSection] = Field(
        default_factory=list, description="line bodies' cross-sections (ADR 0027 beams)"
    )
    shell_sections: list[ShellSection] = Field(
        default_factory=list, description="sheet bodies' thicknesses (ADR 0027 shells)"
    )
    connectors: list[BeamFastener] = Field(
        default_factory=list, description="fasteners between parts, without geometry (ADR 0027)"
    )
    welds: list[Weld] = Field(
        default_factory=list, description="welds between parts along paths (ADR 0078)"
    )
    cracks: list[Crack] = Field(
        default_factory=list, description="planar cracks in parts, meshed with their lips "
        "apart (ADR 0111)")  # fmt: skip
    bolt_rules: list[BoltRule] = Field(
        default_factory=list, description="which holes get bolts, to run again (ADR 0050)"
    )
    member_releases: list[MemberRelease] = Field(
        default_factory=list, description="frame members' ends freed or sprung (ADR 0079)"
    )
    member_offsets: list[MemberOffset] = Field(
        default_factory=list, description="rigid lengths at frame members' ends (ADR 0079)"
    )
    member_design: list[MemberDesign] = Field(
        default_factory=list, description="how frame members are checked: code, method, "
        "unbraced lengths (ADR 0079 step 3)")  # fmt: skip
    cyclic: CyclicSymmetry | None = Field(
        default=None, description="one sector of a cyclically symmetric whole (ADR 0081)"
    )
    elements: list[ElementChoice] = Field(
        default_factory=list, description="element formulations per body (ADR 0082); "
        "none: each solver's own default")  # fmt: skip
    periodic: LinearPeriodicity | list[LinearPeriodicity] | None = Field(
        default=None, description="one slice of a whole repeating along a line (ADR 0081), "
        "or a unit cell's pairs of faces, one per lattice direction (ADR 0111: Floquet "
        "ports on Palace)")  # fmt: skip

    def periodic_pairs(self) -> list[LinearPeriodicity]:
        """Its periodic pairs: none, one (a slice) or one per lattice direction."""
        if self.periodic is None:
            return []
        return list(self.periodic) if isinstance(self.periodic, list) else [self.periodic]

    def repeats(self) -> list:
        """Its cyclic symmetry and linear periodicity, those it has (ADR 0081)."""
        return [r for r in (self.cyclic,) if r is not None] + self.periodic_pairs()

    def dependencies(self) -> list[UUID]:
        amplitudes = [
            ref
            for p in self.physics
            for f in p.features
            for ref in (f.amplitude, f.axes)
            if ref is not None
        ]
        amplitudes += [  # imported fields (ADR 0044) and their placements' axes
            ref
            for p in self.physics
            for f in p.features
            for use in f.fields.values()
            for ref in (use.field, use.placement.axes)
            if ref is not None
        ]
        amplitudes += [  # ADR 0044 stage 3: graded materials and shell thicknesses
            ref
            for owner in (*self.materials, *self.shell_sections)
            for use in owner.fields.values()
            for ref in (use.field, use.placement.axes)
            if ref is not None
        ]
        return [
            *(p.geometry for p in self.parts),
            self.mesh,
            *(m.material for m in self.materials),
            *amplitudes,
            *(c.material for c in self.connectors if c.material is not None),
            *(c.type for c in self.connectors if c.type is not None),
            *(r.type for r in self.bolt_rules if r.type is not None),
            *(b.axes for b in self.beam_sections if b.axes is not None),
            *(m.axes for m in self.materials if m.axes is not None),
        ]

    def used_selections(self) -> list[str]:
        used = [a.selection for a in self.materials]
        used += [s for c in self.contacts for s in (c.source, c.target)]
        used += [f.selection for p in self.physics for f in p.features]
        used += [s for c in self.connectors for s in (c.source, c.target) if s is not None]
        used += [b.selection for b in self.beam_sections]
        used += [s.selection for s in self.shell_sections]
        return used


# --- Studies, sweeps and transfers -------------------------------------------


class SolveStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "stationary",
        "transient",
        "frequency_domain",
        "modal",
        "buckling",
        "explicit",
        "eigenvalue",
        "irradiation",
    ]
    physics: list[str] = Field(
        default_factory=list, description="Physics solved in this step; empty means all"
    )
    settings: dict[str, Quantity | bool | int | float | str] = Field(
        default_factory=dict,
        description="e.g. time_step, end_time, time_scheme (backward_euler, crank_nicolson, "
        "bdf2, theta) and theta; modes; buckling (ADR 0028): modes, shift, and preload "
        "(true: the static step before it is held fixed, its loads not scaled)",
    )

    def solves(self, physics: str) -> bool:
        return not self.physics or physics in self.physics


class SweepParameter(BaseModel):
    """A parameter's values, or a material choice (ADR 0018): at `location` (a material
    assignment's selection in the study's component), each of `materials` in turn."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="A parameter defined in a parameter set, or a choice's label")
    values: list[Quantity] = Field(default_factory=list)
    location: str | None = Field(
        default=None, description="A material assignment's selection: this is a material choice"
    )
    materials: list[UUID] = Field(default_factory=list)
    source: UUID | None = Field(
        default=None, description="an operator whose list gives the values (ADR 0062), in "
        "place of listing them")  # fmt: skip
    port: str = Field(default="out", description="the operator's output it reads")

    @model_validator(mode="after")
    def _values_or_materials(self) -> SweepParameter:
        if self.location is not None:
            if not self.materials or self.values or self.source:
                raise ValueError("a material choice lists materials (and no values)")
        elif self.source is not None:
            if self.materials:
                raise ValueError("a swept parameter takes its values from its operator")
        elif not self.values or self.materials:
            raise ValueError("a swept parameter lists values (and no materials)")
        return self

    @property
    def key(self) -> str:
        """How a point names it: the parameter, or "material:<location>"."""
        return f"material:{self.location}" if self.location is not None else self.name

    def choices(self) -> list:
        return [str(m) for m in self.materials] if self.location is not None else self.values


class SweepStep(BaseModel):
    """Repeats every solve step after it once per parameter combination.

    `grid` runs every combination of the listed values; `paired` runs the i-th value
    of each parameter together and needs equal-length lists. Several sweep steps
    nest, outermost first.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["parametric_sweep"] = "parametric_sweep"
    parameters: list[SweepParameter] = Field(min_length=1)
    combination: Literal["grid", "paired"] = "grid"

    @model_validator(mode="after")
    def _paired_choice_lengths_match(self) -> SweepStep:
        unresolved = any(p.source is not None and not p.values for p in self.parameters)
        lengths = {len(p.choices()) for p in self.parameters}
        if self.combination == "paired" and not unresolved and len(lengths) > 1:
            raise ValueError("paired sweep parameters need the same number of values")
        return self

    def points(self) -> list[dict[str, Quantity | str]]:
        """Each run's values: parameter name -> Quantity, "material:<location>" -> id."""
        names = [p.key for p in self.parameters]
        columns = [p.choices() for p in self.parameters]
        rows = (
            itertools.product(*columns)
            if self.combination == "grid"
            else zip(*columns, strict=True)
        )
        return [dict(zip(names, row, strict=True)) for row in rows]


Step = Annotated[SolveStep | SweepStep, Field(discriminator="type")]


class ComparisonMetric(BaseModel):
    """How a shoot-out compares one quantity between solvers."""

    model_config = ConfigDict(extra="forbid")

    quantity: str = Field(description="A result field, or 'eigenfrequencies' for modal steps")
    norm: Literal["max_abs_difference", "relative_l2", "relative_value"]
    tolerance: float = Field(gt=0)


class RemoteRun(BaseModel):
    """Where a study runs when not here (ADR 0021): a host from the user's hosts.toml
    and what to ask it for. Out of the content hashes: a result is the same wherever
    it was computed."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(description="a host's name from your hosts (Project → Remote hosts…)")
    processes: int = Field(default=1, ge=1, description="MPI processes, where the solver splits")
    threads: int = Field(default=0, ge=0, description="threads per process; 0 shares the "
                         "host's cores out")  # fmt: skip
    memory_gb: float = Field(default=0.0, ge=0, description="memory to ask for, GB; 0 is "
                             "the host's default")  # fmt: skip
    walltime: str = Field(default="", description="the scheduler's time limit, HH:MM:SS; "
                          "empty is the host's")  # fmt: skip
    partition: str = Field(default="", description="the scheduler's partition or queue")
    account: str = Field(default="", description="the scheduler's account")

    @field_validator("walltime", "partition", "account")
    @classmethod
    def _fits_a_job_script(cls, v: str, info) -> str:
        """Refused where it is typed: these go into #SBATCH/#PBS lines as they are."""
        from puzzle.hosts import queue_value_problem

        said = queue_value_problem(info.field_name, v)
        if said is not None:
            raise ValueError(said)
        return v

    def resources(self):
        from puzzle.jobs.remote import Resources

        return Resources(processes=self.processes, threads=self.threads,
                         memory_gb=self.memory_gb, walltime=self.walltime,
                         partition=self.partition, account=self.account)  # fmt: skip


class Shootout(BaseModel):
    """Runs the same study on further solvers and compares their results (ADR 0011).

    The primary solver's results stay the study's results; transfers always read
    them. Shoot-out runs only feed the comparison report.
    """

    model_config = ConfigDict(extra="forbid")

    solvers: list[str] = Field(min_length=1)
    metrics: list[ComparisonMetric] = Field(default_factory=list)


class Convergence(BaseModel):
    """A mesh convergence check (ADR 0066): the study on `levels` meshes, each finer by
    `ratio` (sizes divided), its `quantities` (operators or result tools; none: the
    maximum of its first result) judged by the GCI against `target`."""

    model_config = ConfigDict(extra="forbid")

    levels: int = Field(default=3, ge=2, le=8)
    ratio: float = Field(default=1.5, gt=1, le=4, description="each mesh's sizes over the next")
    target: float = Field(default=0.02, gt=0, lt=1, description="the GCI that counts as "
                          "converged (0.02 = 2 %)")  # fmt: skip
    quantities: list[DesignOutput] = Field(default_factory=list)


class Adapt(BaseModel):
    """Adaptive refinement (ADR 0066 item 4): solve, estimate, mesh again from the
    estimate, until `criterion` holds at `target` (`energy`: the energy-norm error;
    `quantity`: each of `quantities` changing by at most it between passes), or the
    budget (`passes`, `max_elements`). `keep_passes` False deletes the earlier passes'
    runs when it finishes (their table is kept)."""

    model_config = ConfigDict(extra="forbid")

    target: float = Field(default=0.02, gt=0, lt=1)
    criterion: Literal["energy", "quantity"] = "energy"
    quantities: list[DesignOutput] = Field(default_factory=list)
    passes: int = Field(default=5, ge=2, le=12)
    max_elements: int | None = Field(default=None, ge=1)
    keep_passes: bool = True
    field: str | None = None
    finer: float = Field(default=4.0, ge=1)
    coarser: float = Field(default=2.0, ge=1)
    # ADR 0066 phase 4: "anisotropic" remeshes with MMG along the Hessian of `field`
    # (default the physics' own: displacement magnitude, temperature, velocity
    # magnitude), elements at most `stretch` times longer than wide
    method: Literal["isotropic", "anisotropic"] = "isotropic"
    stretch: float = Field(default=50.0, ge=1)

    @model_validator(mode="after")
    def _quantities(self) -> Adapt:
        if self.criterion == "quantity" and not self.quantities:
            raise ValueError("the quantity criterion needs a quantity to watch")
        return self


class MorphHandle(BaseModel):
    """A face selection whose nodes a morph moves (ADR 0065 phase 2): `distance` (m,
    or a parameter's name, so an optimisation's variable drives it) along `direction`,
    or along the face's outward normal."""

    model_config = ConfigDict(extra="forbid")

    selection: str = Field(description="Part/Selection: a face selection")
    distance: float | str = Field(description="how far (m), or a parameter's name")
    direction: tuple[float, float, float] | None = Field(
        default=None, description="the way it moves; none: the face's outward normal"
    )


class Morph(BaseModel):
    """A mesh morph (ADR 0065 phase 2): its handles, the selections held still (default:
    the supports), and the least element quality it may leave."""

    model_config = ConfigDict(extra="forbid")

    handles: list[MorphHandle] = Field(default_factory=list)
    fixed: list[str] = Field(default_factory=list, description="selections held still")
    quality_floor: float = Field(
        default=0.05, gt=0, lt=1, description="the least tet shape quality allowed (1 regular)"
    )


class SeismicDesign(BaseModel):
    """ASCE 7-16 seismic parameters for a frame study (ADR 0079 step 4): the design
    spectrum's S_DS, S_D1 (g) and T_L (s), S1 (g) for 12.8-6, the system's R, C_d and the
    importance factor I_e, the structure type for T_a (Table 12.8-2) and for the drift
    limit (Table 12.12-1) with the risk category. `mass_cases` is the seismic weight W
    beyond the members' own (cases' gravity loads, factored: D at 1, a storage live load
    at 0.25). The ELF procedure writes story forces as loads (case Ex or Ey); a modal step
    with `response_spectrum` adds the CQC-combined response, scaled to `scale_to_elf` of
    the ELF base shear (12.9.1.4: 1.0 in 7-16), to each combination with Ex or Ey."""

    model_config = ConfigDict(extra="forbid")

    sds: float = Field(gt=0, description="S_DS, design short-period acceleration (g)")
    sd1: float = Field(gt=0, description="S_D1, design 1 s acceleration (g)")
    s1: float = Field(default=0.0, ge=0, description="S_1, mapped MCE_R 1 s acceleration (g)")
    tl: float = Field(default=8.0, gt=0, description="T_L, long-period transition (s)")
    r: float = Field(gt=0, description="response modification coefficient R (Table 12.2-1)")
    cd: float = Field(gt=0, description="deflection amplification factor C_d")
    ie: float = Field(default=1.0, gt=0, description="importance factor I_e (Table 1.5-2)")
    risk_category: Literal["I", "II", "III", "IV"] = "II"
    structure: Literal["steel_moment_frame", "concrete_moment_frame",
                       "steel_eccentrically_braced", "steel_buckling_restrained",
                       "other"] = Field(default="other", description="for C_t and x")  # fmt: skip
    drift_structure: Literal["low_rise_with_partitions", "masonry_cantilever_shear_wall",
                             "other_masonry_shear_wall", "other"] = Field(
        default="other", description="the row of Table 12.12-1")  # fmt: skip
    period: float | None = Field(default=None, gt=0, description="the fundamental period "
                                 "(s) to use; unset: the modal one, else T_a")  # fmt: skip
    mass_cases: dict[str, float] = Field(default_factory=lambda: {"D": 1.0},
                                         description="load cases in W, with factors")  # fmt: skip
    scale_to_elf: float = Field(default=1.0, gt=0, description="modal base shear scaled up to "
                                "this share of the ELF one (12.9.1.4.1)")  # fmt: skip
    damping: float = Field(default=0.05, gt=0, lt=1, description="modal damping for CQC")


class NuclearDataChoice(BaseModel):
    """The nuclear data a radiation transport study reads (ADR 0112 decision 2): a library
    by name, never a path (`puzzle.nuclear_data`), and optionally a fill that supplies only
    the nuclides the library lacks. Its checksum is part of the run's key."""

    model_config = ConfigDict(extra="forbid")

    library: str = Field(description="fendl-3.2c, endf-b-vii.1, endf-b-viii.0, tendl-2025")
    fill: str = Field(default="", description="a library for nuclides the first lacks "
                      "(tendl-2025); empty: none")  # fmt: skip
    chain: str = Field(default="", description="the depletion chain an irradiation step "
                       "reads (chain-tendl-2025-fns, chain-endf-b7.1-pwr); empty: by "
                       "use")  # fmt: skip


class Study(ProjectObject):
    kind: ClassVar[str] = "study"

    component: UUID
    solver: str
    steps: list[Step] = Field(default_factory=list)
    shootout: Shootout | None = None
    convergence: Convergence | None = Field(
        default=None, description="a mesh convergence check of this study (ADR 0066); "
        "never changes its solve")  # fmt: skip
    adapt: Adapt | None = Field(
        default=None, description="adaptive refinement (ADR 0066): passes until the "
        "error estimate is at a target; each pass its own run")  # fmt: skip
    morph: Morph | None = Field(
        default=None, description="the mesh morphed after meshing (ADR 0065 phase 2): "
        "handles moved, the rest following; shape optimisation without remeshing")  # fmt: skip
    remote: RemoteRun | None = Field(
        default=None, description="run on a remote host (ADR 0021); none runs here. "
        "Never changes the result or its run key")  # fmt: skip
    # ADR 0023: each solver's own settings ({solver: {key: value}}, from its adapter's
    # settings_schema) and expert pass-through ({solver: {path: value}}).
    solver_settings: dict[str, dict[str, float | int | str | bool]] = Field(default_factory=dict)
    expert_settings: dict[str, dict[str, str]] = Field(default_factory=dict)
    combinations: list[LoadCombination] = Field(
        default_factory=list, description="load combinations solved, one result step each "
        "(ADR 0079 step 2; PyNite); empty: every load at its value")  # fmt: skip
    seismic: SeismicDesign | None = Field(
        default=None, description="ASCE 7 seismic parameters: ELF loads, the response "
        "spectrum, drift (ADR 0079 step 4)")  # fmt: skip
    weak_springs: Literal["auto", "always", "never"] = Field(
        default="auto", description="small springs to ground on bodies held only by sliding "
        "contact (ADR 0080): auto those, always bodies held by nothing too, never")  # fmt: skip
    weak_spring_factor: float = Field(
        default=1e-6, gt=0, description="each weak spring's stiffness: this times E times the "
        "body's size")  # fmt: skip
    weak_spring_limit: float = Field(
        default=1e-3, gt=0, description="the share of the load the springs may carry before "
        "the run warns that the body never seated")  # fmt: skip
    nuclear_data: NuclearDataChoice | None = Field(
        default=None,
        description="radiation transport's nuclear data (ADR 0112): none takes the default "
        "by use: FENDL-3.2c with a fusion (D-T, D-D) source, else ENDF/B-VII.1",
    )
    preload_step: Literal["auto", "always", "never"] = Field(
        default="auto", description="tighten the bolts in a step of their own before the "
        "loads (puzzle.preload): auto when bolts are tightened and the first static step "
        "also loads, on CalculiX and Code_Aster; always; never (with the loads)")  # fmt: skip

    def all_solvers(self) -> list[str]:
        return [self.solver, *(self.shootout.solvers if self.shootout else [])]

    def dependencies(self) -> list[UUID]:
        wired = [p.source for s in self.sweeps() for p in s.parameters if p.source]
        return [self.component, *dict.fromkeys(wired)]

    def sweeps(self) -> list[SweepStep]:
        return [s for s in self.steps if isinstance(s, SweepStep)]

    def solve_steps(self) -> list[SolveStep]:
        return [s for s in self.steps if isinstance(s, SolveStep)]

    def swept_parameters(self) -> set[str]:
        """The project parameters the study's sweeps vary (material choices aside)."""
        return {p.name for sweep in self.sweeps() for p in sweep.parameters if p.location is None}

    def material_choices(self) -> list[SweepParameter]:
        return [p for sweep in self.sweeps() for p in sweep.parameters if p.location is not None]

    def sweep_points(self) -> list[dict[str, Quantity | str]]:
        """Every run this study makes: one empty point if it has no sweep."""
        points: list[dict[str, Quantity | str]] = [{}]
        for sweep in self.sweeps():
            points = [outer | inner for outer in points for inner in sweep.points()]
        return points


class Transfer(ProjectObject):
    """Passes a result field from one study into another: the only schematic edge.

    When the source study is swept over parameters the target doesn't sweep,
    `source_point` picks which run to take the field from.
    """

    kind: ClassVar[str] = "transfer"

    source: UUID
    field: str
    source_step: int = -1
    source_point: dict[str, Quantity] = Field(default_factory=dict)
    target: UUID
    target_step: int = 0
    role: Literal["load", "initial_condition", "prestress"]
    target_selection: str | None = None
    mapping: Literal["nearest", "interpolate", "conservative"] = "interpolate"

    def dependencies(self) -> list[UUID]:
        return [self.source]


EXCHANGED = ("temperature", "heat_flux", "body_temperature", "contact_pressure")


class Exchange(BaseModel):
    """What one study of a coupled study hands another at each iteration (ADR 0111,
    MultiApps): a field on a face (or body) of the source's component, applied on one of
    the target's. `temperature` holds the target face at the source's temperature there;
    `heat_flux` puts the heat leaving the source through its face into the target's;
    `body_temperature` gives a structure study a heat study's temperature through a body
    (its thermal expansion); `contact_pressure` gives a heat study a structure study's
    pressure on a contact's source face (its conductance per pressure)."""

    model_config = ConfigDict(extra="forbid")

    source: UUID
    target: UUID
    field: Literal["temperature", "heat_flux", "body_temperature", "contact_pressure"]
    selection: str = Field(description="the face or body on the source's component, Part/Name")
    target_selection: str = Field(description="the face or body on the target's component, "
                                  "Part/Name")  # fmt: skip


class CoupledStudy(ProjectObject):
    """Two studies, each on its own component and mesh, solved together (ADR 0111,
    MultiApps): fields cross between them each iteration until both agree, then each
    study keeps its own results. Where one component's physics can be solved in one
    input, a coupling (`Component.couplings`) is simpler; this is for what one input can't
    hold: separate components or meshes affecting each other both ways."""

    kind: ClassVar[str] = "coupled_study"

    studies: list[UUID] = Field(min_length=2, max_length=2, description="the studies solved "
                                "together; the first leads (MOOSE's main application)")  # fmt: skip
    exchanges: list[Exchange] = Field(default_factory=list)
    iterations: int = Field(default=30, ge=1, description="the most passes between the studies "
                            "in each solve (each time step)")  # fmt: skip
    tolerance: float = Field(default=1e-8, gt=0, description="relative change between passes "
                             "at which they agree")  # fmt: skip
    # 0.5: a pass then shrinks the mismatch whenever the side taking the temperature holds
    # the joint less than three times as stiffly as the other; at 1 the steady test bar
    # with a cooled side (1.4 times) diverged, at 0.5 it took 11 passes
    relaxation: float = Field(default=0.5, gt=0, le=2, description="each pass's share of the "
                              "lead study's new temperature: below 1 damps a coupling that "
                              "swings")  # fmt: skip

    def dependencies(self) -> list[UUID]:
        return list(self.studies)


class ResultCase(BaseModel):
    """One input of a derived result: a study's latest run (or one sweep point's), one of
    its result steps, scaled by a coefficient."""

    model_config = ConfigDict(extra="forbid")

    study: UUID
    point: str | None = Field(
        default=None, description='a swept study\'s point, as the results list it ("Copper")'
    )
    step: int = Field(default=-1, description="index into the run's result steps; -1 = last")
    coefficient: float = 1.0


class FatigueBlock(BaseModel):
    """One kind of cycle in a fatigue duty (ADR 0026), and how many of it per duty.

    `range`: between the two cases of a range combination (`combination`); amplitude =
    half the range, mean = the combination's mean. `fully_reversed`: `case` and its
    reverse (mean zero). `zero_based`: `case` and nothing (amplitude = mean = half)."""

    model_config = ConfigDict(extra="forbid")

    loading: Literal["range", "fully_reversed", "zero_based"] = "fully_reversed"
    combination: UUID | None = None
    case: ResultCase | None = None
    scale: float = 1.0
    cycles: float = Field(default=1.0, gt=0, description="cycles of this kind per duty")

    @model_validator(mode="after")
    def _source(self) -> FatigueBlock:
        if self.loading == "range" and self.combination is None:
            raise ValueError("a range loading names its range combination")
        if self.loading != "range" and self.case is None:
            raise ValueError(f"a {self.loading.replace('_', '-')} loading names its load case")
        return self


class FatigueSettings(BaseModel):
    """The fatigue tool's settings: Shigley's stress life (ch. 6) or strain life."""

    model_config = ConfigDict(extra="forbid")

    blocks: list[FatigueBlock] = Field(min_length=1)
    stress: Literal["signed_von_mises", "max_principal", "xx", "yy", "zz", "xy", "yz", "zx"] = (
        "signed_von_mises"
    )
    mean_stress: Literal[
        "goodman", "gerber", "asme_elliptic", "soderberg", "smith_dolan", "none"
    ] = "goodman"
    life_model: Literal["shigley", "sn_curve", "strain_life"] = "shigley"
    sn_curve: str | None = Field(default=None, description="the material's curve; None: its first")
    design_life: float = Field(default=1e6, gt=0, description="repetitions of the duty")
    # Shigley's Marin factors for the part (Eq. 6-18).
    surface: Literal["polished", "ground", "machined", "hot_rolled", "forged"] = "machined"
    size: Literal["rotating_round", "non_rotating_round", "rectangle", "axial", "none"] = "none"
    diameter: float | None = Field(default=None, description="m, for a round's size factor")
    height: float | None = Field(default=None, description="m, for a rectangle's")
    width: float | None = Field(default=None, description="m, for a rectangle's")
    temperature: float = Field(default=20.0, description="°C, for the temperature factor")
    reliability: float = Field(default=50.0, gt=0, lt=100, description="%")
    misc_factor: float = Field(default=1.0, gt=0, description="kf: plating, corrosion, ...")
    endurance_limit: float | None = Field(
        default=None, description="measured S'e in Pa; None: 0.5 Sut (steels)"
    )
    # The fatigue stress-concentration factor Kf (Shigley Sec. 6-10), for a stress raiser
    # the mesh doesn't resolve: 1 where it does (its stresses already carry Kt).
    notch_from: Literal["direct", "neuber"] = "direct"
    notch_factor: float = Field(default=1.0, ge=1.0, description="Kf, given directly")
    notch_kt: float | None = Field(default=None, ge=1.0, description="Kt, for Neuber")
    notch_radius: float | None = Field(default=None, gt=0, description="m, for Neuber")
    notch_shear: bool = Field(default=False, description="Neuber's shear (torsion) constant")
    notch_on_mean: bool = Field(
        default=False, description="Kf on the mean stress too (Shigley: alternating only)"
    )

    @model_validator(mode="after")
    def _notch(self) -> FatigueSettings:
        if self.notch_from == "neuber" and (self.notch_kt is None or self.notch_radius is None):
            raise ValueError("Neuber's notch sensitivity needs Kt and the notch radius")
        return self


class EquationInput(BaseModel):
    """A value an equation reads by name from elsewhere in the project: the number an
    operator or result tool gives on its output `port` (the equation's case is its
    source, A; these are B, C... or names of their own)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="B", description="the name the expression uses")
    source: UUID = Field(description="an operator, a result tool or a parameter set")
    port: str = Field(default="out", description="its output")

    @field_validator("name")
    @classmethod
    def _identifier(cls, name: str) -> str:
        if not name.isidentifier():
            raise ValueError(f"'{name}' is not a name an equation can use (letters, digits, _)")
        return name


class ResultDefinition(ProjectObject):
    """A derived result (ADR 0025), evaluated from stored runs when shown, never stored.

    Combinations (`linear`, `srss`, `envelope`, `range`) take `cases`. `envelope` keeps
    the largest (or smallest) of `quantity` (a listed result's key, "stress:von_mises")
    over them; `range` gives each field's range and mean. An `equation` evaluates
    `expression` over the results of `source` (a study, or another derived result),
    with `unit` the kind of unit its value has (model.units.DIMENSIONS), if any.
    """

    kind: ClassVar[str] = "result"

    method: Literal["linear", "srss", "envelope", "range", "equation", "fatigue",
                    "error_estimate"]  # fmt: skip
    cases: list[ResultCase] = Field(default_factory=list)
    quantity: str | None = None
    extreme: Literal["max", "min"] = "max"
    source: UUID | None = None
    source_point: str | None = None
    source_step: int = -1
    expression: str | None = None
    unit: str | None = None
    # An equation's values from elsewhere in the project (the maintainer, 2026-11-08): each
    # an operator's or result tool's single number, by the name the expression uses (B).
    inputs: list[EquationInput] = Field(default_factory=list)
    fatigue: FatigueSettings | None = None
    # ADR 0066 phase 2: the target error the refinement ratio is for (0.02 = 2 %)
    error_target: float = Field(default=0.02, gt=0, lt=1)

    @model_validator(mode="after")
    def _complete(self) -> ResultDefinition:
        if self.method == "error_estimate":
            if self.source is None:
                raise ValueError("an error estimate needs the study it reads")
        elif self.method == "fatigue":
            if self.fatigue is None:
                raise ValueError("a fatigue result needs its settings")
        elif self.method == "equation":
            if self.source is None or not (self.expression or "").strip():
                raise ValueError("an equation needs a source and an expression")
        elif not self.cases:
            raise ValueError(f"a {self.method} combination needs at least one case")
        elif self.method == "envelope" and not self.quantity:
            raise ValueError("an envelope needs the quantity to compare")
        return self

    def dependencies(self) -> list[UUID]:
        own = [self.source] if self.source is not None else []
        if self.fatigue is not None:
            for b in self.fatigue.blocks:
                own += [b.combination] if b.combination else [b.case.study]
        return own + [c.study for c in self.cases] + [i.source for i in self.inputs]


class ConstructionGeometry(ProjectObject):
    """A path or a plane placed in the model for result tools only (ADR 0046), as
    Ansys's Construction Geometry: it is never meshed and never changes a solve.

    - `path`: the straight line from `start` to `end` (metres), for the Path and
      Linearized stress tools;
    - `plane`: through `origin` with `normal`, or one of a coordinate system's planes
      (`axes` and `plane`, offset by `offset` along its normal), for a result over the
      plane and the force and moment carried across it.
    """

    kind: ClassVar[str] = "construction"

    type: Literal["path", "plane"] = "path"
    start: tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0), description="path: from")
    end: tuple[float, float, float] = Field(default=(1.0, 0.0, 0.0), description="path: to")
    origin: tuple[float, float, float] = Field(
        default=(0.0, 0.0, 0.0), description="plane: a point on it"
    )
    normal: tuple[float, float, float] = Field(
        default=(1.0, 0.0, 0.0), description="plane: the direction it faces"
    )
    axes: UUID | None = Field(
        default=None, description="plane: a coordinate system whose plane it is"
    )
    plane: Literal["xy", "yz", "zx"] = Field(
        default="yz", description="plane, with axes: which of the system's planes"
    )
    offset: float = Field(default=0.0, description="plane, with axes: along its normal (m)")
    made_from: str | None = Field(
        default=None,
        description='what it was placed on, in words ("face Tip (Bar)"), shown only: the '
        "numbers above are what it is",
    )
    drives: dict[str, str] = Field(
        default_factory=dict,
        description="values a parameter sets (ADR 0062 phase 3, row D6): offset, or "
        "origin.0, origin.1, origin.2, start.k, end.k, normal.k, by the parameter's name "
        "(a Slider, a Number), so a slider moves the plane",
    )

    @model_validator(mode="after")
    def _shape(self) -> ConstructionGeometry:
        if self.type == "path" and np.allclose(self.start, self.end):
            raise ValueError("a path's two ends are the same point")
        if self.type == "plane" and self.axes is None and not np.linalg.norm(self.normal):
            raise ValueError("a plane's normal has no length")
        return self

    def driven(self, project: Project | None) -> ConstructionGeometry:
        """This construction with its driven values put in from the parameters."""
        if not self.drives or project is None:
            return self
        from puzzle.operators import parameter_values

        values = parameter_values(project)
        data = self.model_dump()
        for path, name in self.drives.items():
            if name not in values:
                raise ValueError(f"'{self.name}': no parameter '{name}' for its {path}")
            field, _, index = path.partition(".")
            if index:
                vec = list(data[field])
                vec[int(index)] = values[name]
                data[field] = tuple(vec)
            else:
                data[field] = values[name]
        return type(self).model_validate(data | {"drives": {}})

    def frame(self, project: Project | None = None) -> tuple[np.ndarray, np.ndarray]:
        """A plane's (origin, unit normal) in global axes; a path's (start, end), with
        any driven values (`drives`) from the project's parameters."""
        if self.drives and project is not None:
            return self.driven(project).frame(project)
        if self.type == "path":
            return np.asarray(self.start, float), np.asarray(self.end, float)
        if self.axes is not None and project is not None:
            axes = project.objects.get(self.axes)
            if isinstance(axes, CoordinateSystem):  # any type: its own x, y, z axes
                columns = axes.rotation()
                n = columns[:, {"yz": 0, "zx": 1, "xy": 2}[self.plane]]
                return axes.centre() + self.offset * n, n
        n = np.asarray(self.normal, float)
        return np.asarray(self.origin, float), n / np.linalg.norm(n)

    def dependencies(self) -> list[UUID]:
        return [self.axes] if self.axes else []


class ResultProbe(ProjectObject):
    """A result tool (ADR 0032, 0042), evaluated for the current run of its source (a
    study, or a derived result) whenever it is shown; values are never stored.

    - `point`: the result at `point` (undeformed geometry, metres);
    - `selection`: the result over a selection, reduced by `reduction`;
    - `reaction`: the force (and moment about `about`, else the nodes' centroid) a
      selection's nodes take: the sum of the solver's nodal reaction forces;
    - `path`: the result at `samples` points from `point` to `end`;
    - `linearized`: the stress from `point` to `end` (through a wall, surface to
      surface) split into membrane, bending and peak parts (ASME VIII-2 Annex 5-A),
      with `equivalent` (von Mises or Tresca stress intensity) at both ends;
    - `plane`: the result over a construction plane's cut, reduced by `reduction`;
    - `section`: the force and moment carried across a construction plane.

    A path or linearization may take its line from a construction path (ADR 0046)
    instead of `point` and `end`.
    """

    kind: ClassVar[str] = "probe"

    source: UUID = Field(description="a study, or a derived result")
    type: Literal["point", "selection", "reaction", "path", "linearized", "plane", "section"] = (
        "point"
    )
    quantity: str = Field(
        default="reaction_force:total",
        description='a listed result\'s key, e.g. "stress:von_mises"',
    )
    point: tuple[float, float, float] | None = Field(
        default=None, description="point: where; path: the start"
    )
    selection: str | None = Field(default=None, description="Part/Selection, or a part")
    reduction: Literal["max", "min", "mean", "integral", "sum", "median", "first", "last",
                       "count"] = "max"  # fmt: skip
    about: tuple[float, float, float] | None = Field(
        default=None, description="reaction: the moment's point; none: the nodes' centroid"
    )
    end: tuple[float, float, float] | None = Field(default=None, description="path: the end")
    samples: int = Field(default=50, ge=2, le=10000, description="path: points along it")
    equivalent: Literal["von_mises", "tresca"] = Field(
        default="von_mises", description="linearized: von Mises, or Tresca stress intensity"
    )
    components: Literal["global", "line"] = Field(
        default="global",
        description="linearized: components in the global axes, or the line's own (through "
        "the wall, meridional, hoop)",
    )
    hoop_direction: tuple[float, float, float] | None = Field(
        default=None, description="linearized, line axes: the hoop direction; none: automatic"
    )
    bending: Literal["all", "normal"] = Field(
        default="all",
        description="linearized: bending for every component, or (ASME VIII-2 5-A.4.1.2, "
        "line axes) for the meridional and hoop normal stresses only",
    )
    allowable: float | None = Field(
        default=None, description="linearized: the allowable stress S (Pa) for the checks"
    )
    membrane: Literal["general", "local"] = Field(
        default="general",
        description="linearized: the membrane is general (Pm ≤ S) or local (PL ≤ 1.5 S) primary",
    )
    step: int = Field(default=-1, description="index into the result steps; -1 = last")
    construction: UUID | None = Field(
        default=None, description="path, linearized: a construction path; plane, section: a plane"
    )
    track: bool = Field(
        default=False,
        description="follow it while its study solves (ADR 0054): a point, selection or "
        "reaction probe of displacement, temperature or reaction force, plotted in the "
        "Solution panel",
    )

    @model_validator(mode="after")
    def _needs(self) -> ResultProbe:
        need = {
            "point": ("point",),
            "selection": ("selection",),
            "reaction": ("selection",),
            "path": () if self.construction else ("point", "end"),
            "linearized": () if self.construction else ("point", "end"),
            "plane": ("construction",),
            "section": ("construction",),
        }[self.type]
        missing = [k for k in need if getattr(self, k) is None]
        if missing:
            raise ValueError(f"a {self.type} probe needs {', '.join(missing)}")
        if self.type == "reaction":
            self.quantity = "reaction_force:total"
        if self.type in ("linearized", "section"):
            self.quantity = "stress:von_mises"  # the stress tensor is what's read
        if self.type == "linearized" and "samples" not in self.model_fields_set:
            self.samples = 47  # through the wall, as Ansys (ADR 0042); a path takes 50
        return self

    def dependencies(self) -> list[UUID]:
        return [self.source] + ([self.construction] if self.construction else [])


class OperatorInput(BaseModel):
    """One input port of an operator (ADR 0062): a wire from another object's output
    (`source` and its `port`), or a value typed in (`value`) when nothing is wired."""

    model_config = ConfigDict(extra="forbid")

    source: UUID | None = Field(
        default=None, description="the study, derived result, result tool, parameter set or "
        "operator wired in")  # fmt: skip
    port: str = Field(
        default="out", description="which of its outputs: a parameter's name, a result's "
        "field, or an operator's output")  # fmt: skip
    value: Quantity | float | str | None = Field(
        default=None, description="typed in, when nothing is wired: 200 MPa"
    )
    # ADR 0090 decision 4: which of a study's runs a wire from it reads. None of them set:
    # the study's own run for its set-up now (else its newest, marked stale). Written
    # only when set, so files without them read as before.
    point: str | None = Field(
        default=None, description="a study wired in: the sweep point, mesh-convergence "
        "level or adaptive pass read, by its title (\"load = 300 N\", \"mesh = level 2: "
        "4 mm\")")  # fmt: skip
    solver: str | None = Field(
        default=None, description="a study wired in: the shoot-out solver whose run is "
        "read; none: the study's primary solver")  # fmt: skip
    run: str | None = Field(
        default=None, description="a study wired in: one stored run, held whatever "
        "changes later (its id; shown by its name)")  # fmt: skip

    def chosen(self) -> bool:
        """Whether a particular run is asked for (ADR 0090 decision 4)."""
        return bool(self.point or self.solver or self.run)


class Operator(ProjectObject):
    """A node that computes (ADR 0062), as Grasshopper's: typed input ports, each a wire
    from another object's output or a value typed in, and typed outputs. Post-solve
    operators (phase 1) read results and are evaluated on demand, never stored:

    - `reduce`: a result over the model or a `selection` as one number (`reduction`);
    - `filter`: a result kept on a `selection` and/or above or below a limit (`keep`);
    - `check`: a number (or a field's extreme) against a limit, a verdict with its margin;
    - `panel`: shows any output's value;
    - `plot`: a number against the steps or a sweep's points, as a table;
    - `export`: any output to a file in the project (`file`; CSV, or a result format).

    Data operators (phase 2) compute before a solve, and those that read no results act
    as parameters by their name (`operators.parameter_values`): `number`, `slider`
    (`low`, `high`, `increment`), `series` and `range` (lists), `expression` (units
    checked), `table` (its rows as CSV `text`), `list` (`operation`) and `pairs`
    (zip or cross two lists into a table), `random` (seeded samples about a mean:
    `distribution`, `seed`; Monte Carlo through a sweep).

    Tables (ADR 0064, polars underneath, a quantity kind per column): `result_table`
    (a run's results per node or element, `quantities`, `steps`, `layout`),
    `points_table` (a sweep's or optimisation's points), `file` (CSV, Parquet, Excel;
    a pattern stacks several), and the table operators `columns` (`pick`, `drop`),
    `filter_rows` (`condition`, `syntax`), `sort` (`by`, `descending`), `top_n`
    (`column`, `largest`, per `by`), `new_column` (`new_name`, `expression`, `syntax`),
    `convert_units` (`column`, `unit`), `round` (`decimals`, `significant`), `group`
    (`by`, `aggregations`) and `to_number` (`column`, `reduction`).

    Curves (ADR 0071 decision 3, `operators.series`): arithmetic, utilisation, safety
    factor and margin on curves or numbers, `normalise`, `curve_formula`,
    `curve_from_table`, `over_steps`, `at_step` and `compare_steps` (`step`,
    `comparison`), `envelope`, `match_x`, `area_under`, `slope`, `limit_line`,
    `annotate` (`reduction`, `note`); `s_parameters` (ADR 0111: a sweep's S against
    frequency, `show`, `pairs`).

    Which inputs and settings each type takes is `puzzle.operators.TYPES`.
    """

    kind: ClassVar[str] = "operator"

    type: Literal["reduce", "filter", "check", "panel", "plot", "export", "report", "number",
                  "slider",
                  "series", "range", "expression", "table", "list", "pairs",
                  "random", "result_table", "points_table", "file", "columns",
                  "filter_rows", "sort", "top_n", "new_column", "convert_units", "round",
                  "group", "to_number", "lookup", "measure", "join", "stack", "pivot",
                  "unpivot", "distinct", "fill_missing", "rolling", "mesh_table",
                  "project_table", "run_history", "history_table", "mode_table",
                  "contact_table", "bolt_table", "nearest", "section", "divide",
                  "clearance", "text", "preview", "toggle", "choice", "slider2d",
                  "merge_points", "thin_points", "intersection", "points", "grid",
                  "profile", "script", "model_value",
                  # ADR 0071 decision 3: curves (operators.series)
                  "divide_by", "subtract", "multiply", "add", "utilisation",
                  "safety_factor", "margin", "normalise", "curve_formula", "field_formula",
                  "slice", "clip", "stream", "glyph",
                  "contour",
                  "curve_from_table", "over_steps", "at_step", "compare_steps",
                  "envelope", "match_x", "area_under", "slope", "limit_line",
                  "annotate", "s_parameters"]  # fmt: skip
    inputs: dict[str, OperatorInput] = Field(default_factory=dict)
    # ADR 0111: S-parameters as curves (operators.series.s_parameter_curves)
    show: Literal["magnitude_db", "magnitude", "phase", "vswr", "impedance"] = Field(
        default="magnitude_db", description="s_parameters: |S| in dB or as a ratio, the "
        "phase (degrees), the VSWR at a port (its S_jj), or the input impedance an excited "
        "port sees (resistance and reactance, ohm)")  # fmt: skip
    pairs: str = Field(default="", description="s_parameters: which, as \"21, 11\" or "
                       "\"2-1\" (port answering, port excited), or ports \"1, 2\" for the "
                       "VSWR and impedance; none: every one")  # fmt: skip
    comparison: Literal["difference", "ratio"] = Field(
        default="difference", description="compare with step: each step less the "
        "reference step's, or divided by it")  # fmt: skip
    note: str = Field(default="", description="annotate: the label at the marked point; "
                      "none: its value")  # fmt: skip
    # ADR 0071 step 3: Model value reads `property` (a dotted path, operators.model_values)
    # from the object `target` names: a material's yield strength, a load's value ...
    property: str = Field(default="", description="model_value: the value read from "
                          "`target`, a dotted path such as properties.yield_strength")  # fmt: skip
    # ADR 0062 phase 4: a Python script, run apart in a trusted project
    code: str = Field(default="out = a", description="script: Python; inputs a, b, c, d "
                      "by name, it sets out")  # fmt: skip
    returns: Literal["number", "list", "table", "points", "text"] = Field(
        default="number", description="script: what its out is"
    )
    timeout_s: float = Field(default=30.0, gt=0, le=3600, description="script: its time "
                             "limit (s), stopped past it")  # fmt: skip
    # ADR 0062 phase 3: geometry from data
    axes: UUID | None = Field(
        default=None,
        description="points: the coordinate system "
        "its x, y, z are in (cylindrical: r, θ in degrees, z)",
    )
    region: Literal["plane", "box"] = Field(default="plane", description="grid: on a "
                                            "plane or in a box")  # fmt: skip
    plane: Literal["xy", "yz", "zx"] = Field(
        default="xy", description="grid: the axis plane at its origin (no construction plane)"
    )
    shape: Literal["polyline", "circle", "rectangle", "polygon"] = Field(
        default="polyline", description="profile: its outline"
    )
    centred: bool = Field(default=True, description="profile: a rectangle centred on x, y "
                          "(else from its corner)")  # fmt: skip
    quantity: str | None = Field(
        default=None, description='reduce, filter: a listed result\'s key, e.g. '
        '"stress:von_mises"; none: the wired field\'s first')  # fmt: skip
    selection: str | None = Field(
        default=None, description="reduce: over this selection (Part/Selection, or a part); "
        "filter: keep it; none: the whole model")  # fmt: skip
    reduction: Literal["max", "min", "mean", "integral"] = "max"
    step: int = Field(default=-1, description="index into the result steps; -1 = last")
    keep: Literal["all", "above", "below"] = Field(
        default="all", description="filter: keep values above or below its limit input"
    )
    compare: Literal["at_most", "at_least"] = Field(
        default="at_most", description="check: passes when the value is at most (or at "
        "least) the limit")  # fmt: skip
    chart: Literal["line", "bar", "scatter"] = Field(
        default="line", description="plot: drawn as a line, bars or points"
    )
    against: Literal["step", "sweep"] = Field(
        default="step", description="plot: against the steps (time, frequency, increment) "
        "or a sweep's points")  # fmt: skip
    file: str = Field(default="", description="export: the file, inside the project folder")
    format: str = Field(
        default="csv", description="export: csv, or a result export format (ADR 0043)"
    )
    # Data operators (phase 2)
    low: Quantity | None = Field(default=None, description="slider: its lowest value")
    high: Quantity | None = Field(default=None, description="slider: its highest value")
    increment: Quantity | None = Field(
        default=None, description="slider: the step it moves in; none: smooth"
    )
    expression: str = Field(
        default="", description="expression: over x, y, z and the project's parameters, "
        "units checked, e.g. 2 * x + 5 mm")  # fmt: skip
    text: str = Field(
        default="", description="table: its rows typed as CSV (a header of names with units "
        "in brackets: t [mm], load [kN]), when it reads no file")  # fmt: skip
    operation: Literal["item", "slice", "sort", "reverse", "length", "column", "sum", "min",
                       "max", "mean", "median", "std", "percentile", "product",
                       "weighted_mean", "index_of", "shift", "chunk", "insert", "replace",
                       "repeat", "every_nth", "at_indexes", "unique", "union",
                       "intersection", "difference", "remap", "bin", "differences",
                       "cumulative_sum", "moving_average"] = Field(
        default="item", description="list: what it does (percentile: the index input is "
        "the percent; weighted mean: the weights input)")  # fmt: skip
    column: str = Field(default="", description="list, column: the table column it takes")
    distribution: Literal["normal", "uniform", "lognormal"] = Field(
        default="normal", description="random: normal or log-normal (spread = standard "
        "deviation), or uniform (spread = half-width)")  # fmt: skip
    seed: int = Field(default=0, description="random: the same samples each time")
    # Tables (ADR 0064)
    quantities: list[str] = Field(
        default_factory=list, description='result table: the results, by key ("stress:'
        'von_mises"), "*" for all of the field; none: the first')  # fmt: skip
    steps: Literal["one", "all"] = Field(
        default="one", description="result table: the step `step`, or every step"
    )
    # ADR 0024, ADR 0090 (ADR-E-7): the layout is the operator's own, never a preference
    # read when it is worked out. A new one takes Settings > Results > Table layout when
    # it is made (commands.session); "setting", which older files hold, reads as long
    # and becomes long when the operator is next edited.
    layout: Literal["setting", "long", "wide"] = Field(
        default="long", description="result table: a row per item per step (long) or a "
        "column per step (wide); a new one starts as Settings > Results > Table layout "
        "says")  # fmt: skip
    pick: list[str] = Field(
        default_factory=list, description='columns, round: these columns, in order; '
        '"von_mises as vm" renames')  # fmt: skip
    drop: list[str] = Field(default_factory=list, description="columns: left out")
    by: list[str] = Field(
        default_factory=list, description="sort: by these; group, top N: per these; to "
        "number: the row where this one is largest")  # fmt: skip
    descending: bool = Field(default=False, description="sort: largest first")
    largest: bool = Field(default=True, description="top N: the largest, else smallest")
    condition: str = Field(
        default="", description='filter rows: kept where this holds, e.g. von_mises > '
        '200 MPa')  # fmt: skip
    syntax: Literal["puzzle", "polars"] = Field(
        default="puzzle", description="filter rows, new column: Puzzle's expressions "
        "(units checked) or polars' (pl.col(...), SI)")  # fmt: skip
    new_name: str = Field(default="", description="new column: its name")
    unit: str = Field(
        default="", description="convert units: the column's unit; new column (polars): "
        "its result's unit; round: the unit the columns of its kind are rounded in "
        "(others in the unit Convert units gave them, else SI)")  # fmt: skip
    decimals: int = Field(default=3, ge=0, le=15, description="round: places or figures")
    significant: bool = Field(default=False, description="round: significant figures")
    how: Literal["inner", "left", "full"] = Field(
        default="inner", description="join: the rows in both, every row of the first, or "
        "every row of either")  # fmt: skip
    suffix: str = Field(default="", description="join: after a column in both (default: "
                        "the second table's name)")  # fmt: skip
    fill: Literal["forward", "backward", "mean", "zero", "value", "drop"] = Field(
        default="forward", description="fill missing: from the row before or after, the "
        "mean, zero, the value input, or drop the row")  # fmt: skip
    window: int = Field(
        default=0,
        ge=0,
        le=100000,
        description="rolling: rows in the window; 0 is running (cumulative)",
    )
    objects: Literal["parts", "bolts", "materials", "selections", "studies", "features",
                     "contacts"] = Field(default="parts",
                                         description="project table: which objects")  # fmt: skip
    other: str = Field(default="", description="clearance: the second part or selection")
    options: list[Quantity] = Field(
        default_factory=list, description="choice: the presets (M8, M10, M12 as 8 mm, ...)"
    )
    labels: list[str] = Field(default_factory=list, description="choice: their names")
    low2: Quantity | None = Field(default=None, description="2D slider: y's lowest")
    high2: Quantity | None = Field(default=None, description="2D slider: y's highest")
    spacing: Quantity | None = Field(
        default=None, description="merge points: closer than this are one; thin points: "
        "one kept per cell this size")  # fmt: skip
    template: str = Field(
        default="", description='text: with {x}, {y}, {z} for the inputs ("σ max = {x} at '
        '{y}"); {x:.1f} for places')  # fmt: skip
    interpolation: Literal["linear", "step", "nearest"] = Field(
        default="linear", description="lookup: between the table's rows"
    )
    target: UUID | None = Field(
        default=None, description="measure: the component (its parts placed) or geometry"
    )
    measurement: Literal["length", "area", "volume", "mass", "radius", "centroid_x",
                         "centroid_y", "centroid_z", "size_x", "size_y", "size_z",
                         "least_radius", "sharp_edges"] = Field(
        default="volume", description="measure: what of the part or selection")  # fmt: skip
    aggregations: list[str] = Field(
        default_factory=list, description='group: e.g. "max(von_mises)", "count()", '
        '"mean(stress_xx) as avg", "quantile(von_mises, 0.95)"')  # fmt: skip
    combination: Literal["zip", "cross"] = Field(
        default="zip", description="pairs: item by item (Grasshopper's longest list), or "
        "every combination (cross reference)")  # fmt: skip

    @model_validator(mode="after")
    def _ports(self) -> Operator:
        from puzzle.operators import TYPES

        t = TYPES[self.type]
        known = {p.key for p in t.inputs}
        unknown = sorted(k for k in set(self.inputs) - known if t.input(k) is None)
        if unknown:
            raise ValueError(
                f"a {self.type} operator has no input {', '.join(unknown)}; "
                f"its inputs are {', '.join(sorted(known))}"
            )
        return self

    def dependencies(self) -> list[UUID]:
        out = [i.source for i in self.inputs.values() if i.source]
        if self.target is not None:
            out.append(self.target)
        return list(dict.fromkeys(out))


class Scatter(BaseModel):
    """How a value scatters about its own (ADR 0063 item 11): normal or log-normal with a
    standard deviation, or uniform within plus or minus a half-width. The spread is a
    quantity (`spread`: 0.1 mm, 5 MPa) or a share of the value (`cv`: 0.05 is 5 %)."""

    model_config = ConfigDict(extra="forbid")

    distribution: Literal["normal", "uniform", "lognormal"] = "normal"
    spread: Quantity | None = Field(
        default=None, description="normal, log-normal: the standard deviation; uniform: "
        "the half-width (a tolerance's plus or minus)")  # fmt: skip
    cv: float | None = Field(default=None, gt=0, lt=1,
                             description="the spread as a share of the value instead")  # fmt: skip

    @model_validator(mode="after")
    def _one(self) -> Scatter:
        if (self.spread is None) == (self.cv is None):
            raise ValueError("a scatter gives its spread or its cv (a share), one of them")
        return self

    def deviation(self, value: float) -> float:
        """The standard deviation (normal, log-normal) or half-width (uniform), SI."""
        return self.spread.to_si() if self.spread is not None else self.cv * abs(value)


class DesignVariable(BaseModel):
    """One variable an optimisation changes (ADR 0063 item 2): a parameter, by name (a
    parameter set's value, or a Number or Slider operator), between `low` and `high`,
    or one of `choices`. It starts from its current value.

    Robust design (item 11): a `random` variable isn't chosen; it stays at its current
    value with its `scatter` (a load, a modulus, a gap). A chosen variable may scatter
    too, about the value chosen (a manufacturing tolerance)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="a parameter: a parameter set's value, a Number or Slider")
    kind: Literal["continuous", "integer", "choice", "random"] = "continuous"
    low: Quantity | None = None
    high: Quantity | None = None
    choices: list[Quantity] = Field(default_factory=list, description="choice: its values")
    resolution: Quantity | None = Field(
        default=None, description="the local and evolutionary methods round a continuous "
        "variable to this (default a round thousandth of its range), so a point's run is "
        "found again")  # fmt: skip
    scatter: Scatter | None = Field(
        default=None, description="robust design: how it scatters about its value"
    )

    @model_validator(mode="after")
    def _bounded(self) -> DesignVariable:
        if self.kind == "random":
            if self.scatter is None:
                raise ValueError(f"random variable '{self.name}' needs its scatter")
        elif self.kind == "choice":
            if not self.choices:
                raise ValueError(f"design variable '{self.name}' lists its choices")
        elif self.low is None or self.high is None:
            raise ValueError(f"design variable '{self.name}' needs its low and high")
        elif self.low.to_si() >= self.high.to_si():
            raise ValueError(f"design variable '{self.name}': low must be below high")
        return self

    def values(self) -> list[float]:
        """A choice's values (SI)."""
        return [c.to_si() for c in self.choices]


class DesignOutput(BaseModel):
    """An objective or a constraint (ADR 0063 item 3): an output an operator, a result
    tool or a derived result gives (post-solve, ADR 0062), with its limits."""

    model_config = ConfigDict(extra="forbid")

    source: UUID = Field(description="an operator or a result tool")
    port: str = Field(default="out", description="its output")
    sense: Literal["minimise", "maximise"] = Field(
        default="minimise", description="objective: which way is better"
    )
    lower: Quantity | None = Field(default=None, description="constraint: at least this")
    upper: Quantity | None = Field(default=None, description="constraint: at most this")
    statistic: Literal["nominal", "mean", "mean_plus_sd"] = Field(
        default="nominal", description="robust design's objective: at the variables' own "
        "values, the mean over their scatter, or the mean plus `sigmas` standard "
        "deviations (smaller is safer)")  # fmt: skip
    sigmas: float = Field(default=3.0, gt=0, description="mean_plus_sd: how many")
    probability: float | None = Field(
        default=None, gt=0, lt=1, description="robust design's constraint: it holds with "
        "at least this probability over the scatter (0.999); none: at the own values")  # fmt: skip


class Optimisation(ProjectObject):
    """A study run once per point the optimisation chooses (ADR 0063), as a sweep runs
    one per listed point: its runs are the study's own, stored with their points and
    cached by their run keys, so a stopped one resumes and a later one reuses them.

    `method` is a design of experiments, full_factorial (`levels` per variable),
    latin_hypercube or sobol (`samples` points, `seed`), or an optimiser choosing each
    point from the last: cobyla or nelder_mead (local, from the variables' current
    values) or differential_evolution (global; `population` per generation for
    `generations`), or bayesian (a Gaussian process of each output, the next point by
    expected improvement) or response_surface (a surface fitted to the points, its best
    point solved to check it), both starting from `samples` Latin hypercube points, or
    robust (design under scatter: a surface over the chosen and random variables, Monte
    Carlo on it, the chosen design and the extremes that decide each probability solved
    to check it). The
    objective (minimised or maximised) and the constraints read post-solve outputs at
    each point. A shoot-out study runs every solver per point
    (`reads` the primary's outputs, or the worst).
    """

    kind: ClassVar[str] = "optimisation"

    study: UUID
    variables: list[DesignVariable] = Field(min_length=1)
    objective: DesignOutput | None = None
    constraints: list[DesignOutput] = Field(default_factory=list)
    method: Literal[
        "full_factorial",
        "latin_hypercube",
        "sobol",
        "cobyla",
        "nelder_mead",
        "differential_evolution",
        "bayesian",
        "response_surface",
        "robust",
    ] = "latin_hypercube"
    monte_carlo: int = Field(
        default=20000,
        ge=100,
        le=1_000_000,
        description="robust design: samples drawn on the surface",
    )
    surface: Literal["rbf", "quadratic"] = Field(
        default="rbf", description="response surface: radial basis functions through "
        "every point, or a quadratic by least squares")  # fmt: skip
    samples: int = Field(
        default=10,
        ge=1,
        le=10000,
        description="points of a sampled DOE, or the "
        "Latin hypercube a Bayesian or response surface run starts from",
    )
    levels: int = Field(default=3, ge=2, le=50, description="full factorial: per variable")
    seed: int = Field(default=0, description="the sampler's seed: the same points each run")
    max_solves: int | None = Field(default=None, ge=1, description="the most points run")
    max_minutes: float | None = Field(default=None, gt=0, description="the most wall time")
    tolerance: float = Field(
        default=1e-3,
        gt=0,
        lt=1,
        description="optimisers: stop when the points or the objective change less than this share",
    )
    population: int = Field(
        default=10, ge=4, le=1000, description="differential evolution: points per generation"
    )
    generations: int = Field(
        default=10, ge=1, le=1000, description="differential evolution: the most generations"
    )
    reads: Literal["primary", "worst"] = Field(
        default="primary", description="a shoot-out study: the primary solver's outputs, "
        "or the worst of the solvers (a constraint held on every one)")  # fmt: skip

    def dependencies(self) -> list[UUID]:
        outs = [o.source for o in ([self.objective] if self.objective else [])]
        outs += [c.source for c in self.constraints]
        return [self.study, *dict.fromkeys(outs)]


class MeshStudy(ProjectObject):
    """A mesh convergence study as its own object (ADR 0066 item 1): a study, its levels,
    ratio, target and quantities, for several checks of one study or full control."""

    kind: ClassVar[str] = "mesh_study"

    study: UUID
    levels: int = Field(default=3, ge=2, le=8)
    ratio: float = Field(default=1.5, gt=1, le=4)
    target: float = Field(default=0.02, gt=0, lt=1)
    quantities: list[DesignOutput] = Field(default_factory=list)

    def dependencies(self) -> list[UUID]:
        return [self.study, *dict.fromkeys(q.source for q in self.quantities)]

    def check(self) -> Convergence:
        return Convergence(levels=self.levels, ratio=self.ratio, target=self.target,
                           quantities=self.quantities)  # fmt: skip


class TreeGroup(ProjectObject):
    """A folder in the model tree, under one section's heading ("Studies", "Results",
    ...): only how the tree is organised, never an input to a solve. `members` are the
    keys of what it holds: object ids, "run:<run id>", "sweep:<study id>", or other
    groups' ids (a group inside a group). A group may also sit inside an object: then
    `section` is a geometry's or component's id, or "<component id>/<physics type>", and
    its members are "selection:<name>", "part:<name>", "contact:<name>",
    "connector:<name>", "assignment:<selection>", "beam:<selection>",
    "shell:<selection>" or "feature:<type>:<selection>"."""

    kind: ClassVar[str] = "group"

    section: str = Field(
        description="the tree section's heading it sits under, or the object (an id, or "
        "'<component id>/<physics type>') whose items it holds"
    )
    members: list[str] = Field(default_factory=list)
    folder: str | None = Field(
        default=None,
        description="inside an object: the default folder it was made in (a component's "
        "geometry, materials or fasteners; a physics' contacts or loads; a geometry's bodies "
        "or selections). Unset: the folder its members are in.",
    )


def group_cycle(project: Project) -> list[TreeGroup]:
    """Groups that hold themselves, through groups inside them (GUI-21): a tree folder
    can't be inside itself. The groups of the first loop found, else []."""
    groups = {str(g.id): g for g in project.of_type(TreeGroup)}
    done: set[str] = set()
    for start in groups:
        path: list[str] = []
        on: set[str] = set()
        stack = [(start, iter(groups[start].members))]
        path.append(start)
        on.add(start)
        while stack:
            here, members = stack[-1]
            nxt = next((m for m in members if m in groups and m not in done), None)
            if nxt is None:
                stack.pop()
                path.pop()
                on.discard(here)
                done.add(here)
                continue
            if nxt in on:
                loop = path[path.index(nxt) :]
                return [groups[g] for g in loop]
            stack.append((nxt, iter(groups[nxt].members)))
            path.append(nxt)
            on.add(nxt)
    return []


class TreeLabels(ProjectObject):
    """The names given in the tree to things that aren't project objects: stored runs
    (`runs`: run id -> name) and a swept study's group of runs (`sweeps`: study id ->
    name). The runs are a cache; their names belong to the project."""

    kind: ClassVar[str] = "labels"

    runs: dict[str, str] = Field(default_factory=dict)
    sweeps: dict[str, str] = Field(default_factory=dict)


class ProjectUnits(ProjectObject):
    """The project's own display units (ADR 0030). With `use` on, everyone who opens the
    project sees them, over their own preference; off, each user's preference applies.
    Display only: values stay as typed, and solvers get SI (ADR 0024)."""

    kind: ClassVar[str] = "units"

    name: str = "Units"
    use: bool = Field(default=True, description="the project's units override the user's")
    system: str = Field(default="engineering", description="a model.units.SYSTEMS key")

    @field_validator("system")
    @classmethod
    def _known_system(cls, v: str) -> str:
        from puzzle.model.units import SYSTEMS

        if v not in SYSTEMS:
            raise ValueError(f"no unit system '{v}'; one of {', '.join(SYSTEMS)}")
        return v


class SectionCut(ProjectObject):
    """A section cut saved to recall (ADR 0038): the plane the view cut along, kept in
    the project and listed in the Sections panel. It never changes a solve.

    `plane` says how it is placed: across `x`, `y` or `z` at `fraction` of the model's
    extent; along a face `selection` ("Part/Name"); along a `construction` plane; or
    `fixed` at `origin` facing `normal` (a face picked on a result: mesh faces aren't
    kept, so its plane is). The placed ones move `offset` metres along their normal.
    """

    kind: ClassVar[str] = "cut"

    plane: Literal["x", "y", "z", "selection", "construction", "fixed"] = "x"
    fraction: float = Field(default=0.5, ge=0.0, le=1.0, description="across x, y or z: where")
    selection: str | None = Field(default=None, description="a face selection, Part/Name")
    construction: UUID | None = Field(default=None, description="a construction plane")
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    normal: tuple[float, float, float] = (1.0, 0.0, 0.0)
    offset: float = Field(default=0.0, description="along the plane's normal (m)")
    flip: bool = Field(default=False, description="keep the other side")
    ghost: bool = Field(default=True, description="show the cut-away side faintly")


class SettingsPreset(ProjectObject):
    """Solver settings saved to apply to any study (ADR 0023): "robust contact", "fast
    transient". The shared settings go on each solve step; each solver's own block and
    pass-through replace the study's for that solver."""

    kind: ClassVar[str] = "preset"

    shared: dict[str, float | int | str] = Field(default_factory=dict)
    solver_settings: dict[str, dict[str, float | int | str | bool]] = Field(default_factory=dict)
    expert_settings: dict[str, dict[str, str]] = Field(default_factory=dict)


OBJECT_TYPES: tuple[type[ProjectObject], ...] = (
    ParameterSet,
    Geometry,
    Material,
    MeshRecipe,
    Component,
    Study,
    Transfer,
    CoupledStudy,
    ImportedField,
    ResultDefinition,
    ProjectUnits,
    ResultProbe,
    Operator,
    Optimisation,
    MeshStudy,
    Amplitude,
    CoordinateSystem,
    ConstructionGeometry,
    SectionCut,
    BoltType,
    SettingsPreset,
    TreeGroup,
    TreeLabels,
)


T = TypeVar("T", bound=ProjectObject)


class Budget(BaseModel):
    """What an agent at "act_in_budget" may spend before it must ask (ADR 0015)."""

    model_config = ConfigDict(extra="forbid")

    runs: int = Field(default=5, ge=0, description="fresh solver runs")
    solver_seconds: float = Field(default=600.0, ge=0, description="total solver wall time")
    core_hours: float = Field(default=2.0, ge=0, description="cores × hours on remote hosts "
                              "(ADR 0021)")  # fmt: skip


class AgentSettings(BaseModel):
    """How much an AI agent may do in this project, and who may connect (ADR 0015).

    Changed only through the set_autonomy command; agents can never change it.
    """

    model_config = ConfigDict(extra="forbid")

    level: Literal["advise", "propose", "act_in_budget", "act"] = "propose"
    budget: Budget = Field(default_factory=Budget)
    mcp: Literal["off", "local", "network"] = Field(
        default="local", description="who may drive the project over MCP"
    )


@dataclass
class Project:
    """All objects in a project, keyed by ID. The model tree and schematic are views of this."""

    name: str
    schema_version: int = SCHEMA_VERSION
    objects: dict[UUID, ProjectObject] = field(default_factory=dict)
    agent: AgentSettings = field(default_factory=AgentSettings)
    # ADR 0062 phase 4: whether its code (scripts, equations) may run; never saved. A
    # project built here is; one loaded from disk is if its folder is trusted.
    trusted: bool = field(default=True, compare=False)
    # The folder it was loaded from, never saved: relative file names (a geometry's
    # source, a field's file) resolve against it, so their contents reach the hashes.
    root: Any = field(default=None, compare=False, repr=False)
    # The schema version its files were read at, when older than this build's (they
    # were migrated on loading, project/migrations.py); never saved. The session keeps
    # a version of the old files, then writes every object at the new version.
    migrated_from: int | None = field(default=None, compare=False, repr=False)

    def add(self, obj: T) -> T:
        if obj.id in self.objects:
            raise ValueError(f"duplicate object id {obj.id}")
        self.objects[obj.id] = obj
        return obj

    def of_type(self, cls: type[T]) -> list[T]:
        return [o for o in self.objects.values() if isinstance(o, cls)]

    def get(self, obj_id: UUID, cls: type[T]) -> T:
        obj = self.objects.get(obj_id)
        if not isinstance(obj, cls):
            raise KeyError(f"no {cls.kind} with id {obj_id}")
        return obj

    def units(self) -> ProjectUnits | None:
        """The project's own unit system, when it has one switched on (ADR 0030)."""
        found = [u for u in self.of_type(ProjectUnits) if u.use]
        return found[0] if found else None

    def transfers_into(self, study_id: UUID) -> list[Transfer]:
        return [t for t in self.of_type(Transfer) if t.target == study_id]

    def coupled_with(self, study_id: UUID) -> list[CoupledStudy]:
        """The coupled studies a study is solved in (ADR 0111, MultiApps)."""
        return [c for c in self.of_type(CoupledStudy) if study_id in c.studies]

    def parameter_names(self) -> set[str]:
        """The parameter sets' values, and the Numbers and Sliders (ADR 0062) by name."""
        own = {name for ps in self.of_type(ParameterSet) for name in ps.values}
        return own | {o.name for o in self.of_type(Operator) if o.type in ("number", "slider")}

    def selection_names(self, comp: Component) -> set[str]:
        names = {s.name for s in comp.selections}
        names |= {part.name for part in comp.parts}  # a part's own group (a line body's)
        for part in comp.parts:
            geo = self.objects.get(part.geometry)
            if isinstance(geo, Geometry):
                names |= {f"{part.name}/{s.name}" for s in geo.selections}
        return names

    def copy_component(self, comp_id: UUID, name: str) -> Component:
        """Copy a component for use in another study.

        Local geometry is copied, selections included, with no link to the original.
        Global geometry, materials and the mesh recipe stay shared by reference.
        """
        original = self.get(comp_id, Component)
        copy = original.model_copy(deep=True, update={"id": uuid4(), "name": name})
        for part in copy.parts:
            geo = self.get(part.geometry, Geometry)
            if geo.scope == "local":
                local = geo.model_copy(deep=True, update={"id": uuid4(), "owner": copy.id})
                part.geometry = self.add(local).id
        return self.add(copy)

    def copy_study(self, study_id: UUID, name: str, component: UUID | None = None) -> Study:
        """Duplicate a study: its steps, settings, sweeps and solver, under a new name,
        on the same component or on `component` (a duplicated component's studies). Its
        runs are not copied: they belong to the original's run key."""
        original = self.get(study_id, Study)
        update = {"id": uuid4(), "name": name}
        if component is not None:
            update["component"] = component
        return self.add(original.model_copy(deep=True, update=update))

    def unique_name(self, wanted: str) -> str:
        """`wanted`, or `wanted 2`, `wanted 3`... when an object already has the name."""
        taken = {o.name for o in self.objects.values()}
        if wanted not in taken:
            return wanted
        n = 2
        while f"{wanted} {n}" in taken:
            n += 1
        return f"{wanted} {n}"

    def validate(self) -> list[str]:
        """Return human-readable problems; an empty list means the project is consistent
        (warnings, `errors.WARNINGS`, left out: they don't make it inconsistent)."""
        from puzzle.errors import WARNINGS

        return [p.message for p in self.problems() if p.code not in WARNINGS]

    def _suppressed(self, study: Study) -> list:
        """A study whose component has every part suppressed has nothing to solve."""
        from puzzle.errors import Problem
        from puzzle.suppress import suppressed_parts

        comp = self.objects.get(study.component)
        if not isinstance(comp, Component) or not comp.parts:
            return []
        if len(suppressed_parts(self, comp)) < len(comp.parts):
            return []
        return [
            Problem(
                "suppressed",
                study.name,
                f"study '{study.name}': every part of '{comp.name}' is suppressed, so there is "
                "nothing to solve (unsuppress one under Geometry)",
                {"component": comp.name},
            )
        ]

    def _unconstrained(self, study: Study) -> list:
        """A static or transient structural solve with nothing holding the body: the
        stiffness is singular, and CalculiX still returns a "result" (kilometres of
        rigid-body drift). Free modal analysis is fine, so modal steps are not flagged."""
        from puzzle.errors import Problem

        comp = self.objects.get(study.component)
        if not isinstance(comp, Component):
            return []
        solid = [p for p in comp.physics if p.type == "solid_mechanics"]
        holding = (
            "fixed",
            "displacement",
            "remote_displacement",
            "elastic_support",
            "compression_only_support",
            "node_spring",  # a frame's spring support (ADR 0079)
            "symmetry",  # ADR 0081: holds the plane's normal
            "antisymmetry",
        )
        held = any(f.type in holding for p in solid for f in p.features)
        held = held or any(c.ground for c in comp.connectors)  # bolts to ground (ADR 0050)
        steps = [
            s
            for s in study.solve_steps()
            if s.type in ("stationary", "transient")
            and (not s.physics or "solid_mechanics" in s.physics)
        ]
        if not solid or held or not steps:
            return []
        return [
            Problem(
                "unconstrained",
                study.name,
                f"study '{study.name}' solves solid mechanics on '{comp.name}', which has no "
                "fixed or displacement condition: the body is free to move as a rigid body. "
                "Add a fixed support or a displacement",
                {"component": comp.name},
            )
        ]

    def _unassigned_parts(self, study, comp) -> list[Problem]:
        """Parts no material assignment covers (its name, or a selection of it), said
        before a run as `incomplete_material` is; suppressed parts and components that
        solve only custom equations are left alone."""
        from puzzle.errors import Problem
        from puzzle.suppress import suppressed_parts

        if not comp.physics or all(ph.type == "custom_pde" for ph in comp.physics):
            return []
        gone = suppressed_parts(self, comp)
        own = {s.name: s for s in comp.selections}  # the component's: "*" is every body
        covered: set[str] = set()
        for a in comp.materials:
            sel = own.get(a.selection)
            if sel is not None:
                members = [str(m) for m in sel.members]
                if "*" in members:
                    covered |= {p.name for p in comp.parts}
                else:
                    covered |= {m.split("/", 1)[0] for m in members}
            else:
                covered.add(a.selection.split("/", 1)[0])
        bare = [p.name for p in comp.parts if p.name not in gone and p.name not in covered]
        return [
            Problem(
                "no_material",
                study.name,
                f"study '{study.name}': part '{name}' of '{comp.name}' has no material assigned",
                {"component": comp.name, "part": name},
            )
            for name in bare
        ]

    def _incomplete_materials(self, study, comp) -> list[Problem]:
        """Materials lacking a property the study needs (ADR 0020), said before a run."""
        from puzzle.errors import Problem
        from puzzle.materials.expansion import tables_on
        from puzzle.materials.registry import applies, label, missing, needs

        wanted = needs(comp, study, self.transfers_into(study.id))
        tables = tables_on(comp)
        out = []
        for assignment in comp.materials:
            material = self.objects.get(assignment.material)
            if not isinstance(material, Material):
                continue
            for physics, keys in wanted.items():
                # ADR 0111: under fluid–structure interaction each physics its own bodies
                lacking = (
                    missing(material, keys, tables) if applies(physics, material, comp) else []
                )
                if lacking:
                    words = ", ".join(label(k).lower() for k in lacking)
                    out.append(
                        Problem(
                            "incomplete_material",
                            study.name,
                            f"study '{study.name}': material '{material.name}' has no {words}, "
                            f"needed for {physics.replace('_', ' ')}",
                            {"material": material.name, "missing": lacking, "physics": physics},
                        )
                    )
        return out

    def problems(self) -> list[Problem]:
        """Consistency problems, each with a code (see puzzle.errors.Problem)."""
        from puzzle.errors import Problem

        out: list[Problem] = []
        if not self.trusted:  # ADR 0062 phase 4: its code is held back until trusted
            from puzzle.trust import holds_code

            held = holds_code(self)
            if held:
                out.append(Problem("untrusted", held[0], "this project is not trusted, so "
                                   f"its code does not run ({', '.join(held)}): trust it "
                                   "if you know where it came from"))  # fmt: skip
        for obj in self.objects.values():
            out += [
                Problem(
                    "missing_reference",
                    obj.name,
                    f"{obj.kind} '{obj.name}' refers to missing object {dep}",
                    {"id": str(dep)},
                )
                for dep in obj.dependencies()
                if dep not in self.objects
            ]
        if self.root is not None:  # BE-1: a file it reads, gone (its hash is a stand-in)
            from puzzle.project.files import missing

            for obj in self.objects.values():
                out += [Problem("missing_file", obj.name, f"{obj.kind} '{obj.name}' reads "
                                f"{name}, which isn't in the project folder", {"file": name})
                        for name in missing(obj, self.root)]  # fmt: skip
            from puzzle.project.history import damage

            bad = damage(self.root)
            if bad:  # BE-5: lines of history.jsonl that don't read, skipped
                lines = ", ".join(str(n) for n in bad[:5]) + (" …" if len(bad) > 5 else "")
                out.append(Problem("damaged_history", "history.jsonl", f"{len(bad)} line(s) "
                                   f"of history.jsonl don't read (line {lines}); they are "
                                   "skipped, and undo can't reach the changes they held",
                                   {"lines": bad}))  # fmt: skip
        if len(self.of_type(TreeGroup)) > 1:  # GUI-21: a folder inside itself
            loop = group_cycle(self)
            if loop:
                names = [g.name for g in loop]
                out.append(Problem("group_cycle", names[0], "tree groups hold each other ("
                                   + " → ".join([*names, names[0]]) + "): the tree shows "
                                   "them side by side; move one out of the other",
                                   {"groups": names}))  # fmt: skip

        for comp in self.of_type(Component):
            names = self.selection_names(comp)
            out += [
                Problem(
                    "unknown_selection",
                    comp.name,
                    f"component '{comp.name}' uses unknown selection '{s}'",
                    {"selection": s},
                )
                for s in comp.used_selections()
                if s not in names
            ]
            for part in comp.parts:
                geo = self.objects.get(part.geometry)
                if isinstance(geo, Geometry) and geo.scope == "local" and geo.owner != comp.id:
                    out.append(
                        Problem(
                            "foreign_local_geometry",
                            comp.name,
                            f"component '{comp.name}' uses geometry '{geo.name}', "
                            "which is local to another component",
                        )
                    )

        known = self.parameter_names()
        for study in self.of_type(Study):
            out += self._unconstrained(study)
            out += self._suppressed(study)
            seen_solve = False
            for step in study.steps:
                if isinstance(step, SolveStep):
                    seen_solve = True
                elif seen_solve:
                    out.append(
                        Problem(
                            "sweep_order",
                            study.name,
                            f"study '{study.name}': sweep steps must come first",
                        )
                    )
            out += [
                Problem(
                    "unknown_parameter",
                    study.name,
                    f"study '{study.name}' sweeps unknown parameter '{p}'",
                    {"parameter": p},
                )
                for p in sorted(study.swept_parameters() - known)
            ]
            comp = self.objects.get(study.component)
            if isinstance(comp, Component):
                present = {ph.type for ph in comp.physics}
                out += [
                    Problem(
                        "missing_physics",
                        study.name,
                        f"study '{study.name}' solves {ph}, which component '{comp.name}' lacks",
                        {"physics": ph},
                    )
                    for step in study.solve_steps()
                    for ph in step.physics
                    if ph not in present
                ]
                out += self._unassigned_parts(study, comp)
                out += self._incomplete_materials(study, comp)
            solvers = study.all_solvers()
            if len(set(solvers)) != len(solvers):
                out.append(
                    Problem(
                        "duplicate_solver",
                        study.name,
                        f"study '{study.name}': shoot-out solvers must differ",
                    )
                )

        for t in self.of_type(Transfer):
            source = self.objects.get(t.source)
            target = self.objects.get(t.target)
            if not isinstance(target, Study):
                out.append(
                    Problem(
                        "missing_reference",
                        t.name,
                        f"transfer '{t.name}' targets missing study {t.target}",
                        {"id": str(t.target)},
                    )
                )
                continue
            if isinstance(source, Study):
                unpinned = (
                    source.swept_parameters() - target.swept_parameters() - set(t.source_point)
                )
                out += [
                    Problem(
                        "unpinned_transfer",
                        t.name,
                        f"transfer '{t.name}' needs source_point for swept parameter '{p}'",
                        {"parameter": p},
                    )
                    for p in sorted(unpinned)
                ]
        out += self._coupled_problems()
        from puzzle.materials.groups import problems as group_problems

        out += group_problems(self)  # warnings (errors.WARNINGS): runs go ahead
        from puzzle.operators import problems as operator_problems

        out += operator_problems(self)
        return out

    def _coupled_problems(self) -> list[Problem]:
        """A coupled study's studies and exchanges (ADR 0111, MultiApps): each study there,
        in no other coupled study, its exchanges between its own studies on faces their
        components have, each target face taking one."""
        from puzzle.errors import Problem

        out: list[Problem] = []
        seen: dict[UUID, str] = {}
        for c in self.of_type(CoupledStudy):

            def problem(words: str, c=c) -> None:
                out.append(Problem("coupled_study", c.name, f"coupled study '{c.name}': {words}"))

            studies = [self.objects.get(s) for s in c.studies]
            if not all(isinstance(s, Study) for s in studies):
                problem("a study it couples is missing")
                continue
            if len(set(c.studies)) != len(c.studies):
                problem("it couples a study with itself")
            for s in studies:
                if s.id in seen:
                    problem(f"study '{s.name}' is in '{seen[s.id]}' already")
                seen[s.id] = c.name
            if not c.exchanges:
                problem("nothing crosses between its studies: add an exchange")
            taken: set[tuple[UUID, str]] = set()
            for e in c.exchanges:
                if e.source not in c.studies or e.target not in c.studies or e.source == e.target:
                    problem("an exchange goes between studies it doesn't couple")
                    continue
                for sid, sel in ((e.source, e.selection), (e.target, e.target_selection)):
                    study = self.objects[sid]
                    comp = self.objects.get(study.component)
                    if isinstance(comp, Component) and sel not in self.selection_names(comp):
                        problem(f"study '{study.name}' has no face '{sel}'")
                if (e.target, e.target_selection) in taken:
                    problem(f"face '{e.target_selection}' takes two exchanges")
                taken.add((e.target, e.target_selection))
        return out
