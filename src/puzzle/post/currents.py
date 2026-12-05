"""Current density and terminal currents from a solved electric potential (ADR 0111).

A direct-current solve gives the potential V at the nodes; Puzzle works out the rest, so
every solver that gives V gives the same fields:

- `current_density` (A/m², nodal): J = −σ ∇V in each element at its nodes, averaged
  over the elements around a node by volume. Across a change of conductivity the
  normal part of J is continuous and the tangential part is not, so a node on such an
  interface shows the mean of the two sides.
- `terminal_current` (A, global, one component per electric potential or ground face):
  the current into the conductor through it, Σ (K V)_i over its nodes, K the
  conductance matrix ∫ σ ∇Nᵢ·∇Nⱼ. That is the conservative value (a reaction force's
  counterpart), exact for the discrete solution, never a face integral of averaged J.
"""

from __future__ import annotations

import numpy as np

from puzzle.post.estimates import CORNERS, GAUSS4, NODES10, W4, _gradients, shape
from puzzle.results.model import Field

ELECTRIC = ("electric_potential", "ground")
VOLUMES = ("tet4", "tet10")


def _conductivity(project, comp, mesh):
    """Each block's σ (S/m) from the component's assignments; None when a material
    has none (then nothing is computed)."""
    from puzzle.model.schema import Material

    by_entity: dict[tuple, float] = {}
    first = None
    for a in comp.materials:
        m = project.get(a.material, Material)
        q = m.properties.get("electrical_conductivity")
        if q is None:
            return None
        sigma = float(q.to_si())
        first = sigma if first is None else first
        group = mesh.groups.get(a.selection)
        for ent in group.entities if group is not None else []:
            by_entity[tuple(ent)] = sigma
    if first is None:
        return None
    return lambda block: by_entity.get(tuple(block.entity), first)


def fields(mesh, potential: Field, conductivity, terminals: dict[str, np.ndarray]):
    """J at the nodes and each terminal's current from a nodal potential;
    `conductivity(block)` σ per block, `terminals` name → its node ids."""
    pos = {int(n): i for i, n in enumerate(mesh.node_ids)}
    total = np.zeros((len(mesh.node_ids), 3))
    weight = np.zeros(len(mesh.node_ids))
    kv = np.zeros(len(mesh.node_ids))  # (K V)_i: the current into the body at node i
    for b in mesh.blocks:
        if b.dim != 3 or b.element not in VOLUMES:
            continue
        sigma = float(conductivity(b))
        conn = np.vectorize(pos.__getitem__)(b.connectivity)
        x = mesh.coords[conn]
        v = potential.at(b.connectivity.reshape(-1)).reshape(conn.shape)
        _, dn_nodes = shape(b.element, CORNERS if b.element == "tet4" else NODES10)
        g_nodes, _ = _gradients(x, dn_nodes)
        j_nodes = -sigma * np.einsum("en,eqnj->eqj", v, g_nodes)  # (e, nodes, 3)
        _, dn_q = shape(b.element, GAUSS4)  # exact for ∇N·∇N on tet4 and tet10
        g_q, det = _gradients(x, dn_q)
        dw = det * W4  # (e, q)
        vol = dw.sum(axis=1)
        j_q = -sigma * np.einsum("en,eqnj->eqj", v, g_q)
        # (K V)_i = ∫ σ ∇Nᵢ · ∇V = −∫ ∇Nᵢ · J
        kv_e = -np.einsum("eqnj,eqj,eq->en", g_q, j_q, dw)
        for k in range(conn.shape[1]):
            np.add.at(total, conn[:, k], j_nodes[:, k] * vol[:, None])
            np.add.at(weight, conn[:, k], vol)
            np.add.at(kv, conn[:, k], kv_e[:, k])
    keep = weight > 0
    out = {"current_density": Field("current_density", "node", ["x", "y", "z"],
                                    mesh.node_ids[keep],
                                    total[keep] / weight[keep, None])}  # fmt: skip
    if terminals:
        names = list(terminals)
        values = [float(kv[[pos[int(n)] for n in terminals[name] if int(n) in pos]].sum())
                  for name in names]  # fmt: skip
        out["terminal_current"] = Field("terminal_current", "global",
                                        [n.replace(",", " ") for n in names],
                                        np.array([0]), np.array([values]))  # fmt: skip
    return out


def finish(results, project, comp, mesh) -> None:
    """Add `current_density` and `terminal_current` to each step with an electric
    potential, for a component solving electric currents. Results are extras: a run
    never fails on them."""
    physics = [ph for ph in getattr(comp, "physics", []) if ph.type == "electric_currents"]
    if not physics:
        return
    try:
        sigma = _conductivity(project, comp, mesh)
        if sigma is None:
            return
        terminals = {}
        for f in (f for ph in physics for f in ph.features if f.type in ELECTRIC):
            group = mesh.groups.get(f.selection)
            if group is not None:
                terminals[f.selection] = np.asarray(group.node_ids)
        for step in results.steps:
            v = step.fields.get("electric_potential")
            wanted = {"current_density", "terminal_current"} - set(step.fields)
            if v is None or v.location != "node" or not wanted:
                continue
            made = fields(mesh, v, sigma, terminals)
            step.fields.update(
                {k: f for k, f in made.items() if k in wanted}
            )  # a solver's own J stays
    except Exception:  # noqa: BLE001 - results are extras
        return
