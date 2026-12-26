# 0117. Preloaded bolts under temperature: the harder cases

- Status: Accepted (the maintainer asked for it on 2026-11-17, ADR 0091 item 1, and approved building ADR 0091 on 2026-12-25)
- Date: 2026-12-25

## Context

ADR 0090 package 6 built the first step of bolts under temperature (2026-11-17): a beam bolt's free growth from its ends' temperatures, pretension twins at their node's temperature, preload then heat then load, on CalculiX and Code_Aster, beam and modelled bolts, against the two-spring joint (`tests/integration/test_bolt_thermal.py`). Every material there expands by one coefficient: `thermal_expansion`, a mean coefficient from the reference temperature, times T − T_ref.

That is wrong for a cryogenic cool-down. Metals contract nonlinearly below room temperature and stop contracting near 20 K: NIST's fit for 304 stainless gives 0.280 % from 293 K to 77 K and 0.300 % to 4 K, where its room coefficient (17.3e-6/K) says 0.374 % and 0.500 %. Cryogenic data are published as integrated strain, (L − L293)/L293 against T, or as mean coefficients from a reference. The fusion magnets and cryostats the maintainer named are bolted joints of stainless, aluminium and titanium cooled to 4 K, where a joint can lose most of its preload.

ADR 0091 item 1 also held the other hard cases: temperature-dependent stiffness, thermal transients feeding the structural steps, loss of clamp and regain, creep, threads and welds under temperature, what the first step left, and cryogenic reference data (contraction, E, yield) for the common alloys, each with its source. This record takes them up as steps. A step is done when it has a benchmark with a stated tolerance on every solver that claims it, a guide section and the agent's skill.

How each solver takes a table of expansion (read in their sources):

- CalculiX `*EXPANSION, ZERO=Z` with "alpha, T" lines: `materialdata_me.f` interpolates alpha linearly in T (held beyond the ends) and takes the strain as alpha(T1)(T1 − Z) − alpha(T0)(T0 − Z), T0 the initial temperature, which Puzzle writes at the structural physics' reference. alpha is a secant coefficient from Z.
- Code_Aster `ELAS_FO` with `ALPHA` a function of `TEMP` and `TEMP_DEF_ALPHA = Z`: AFFE_MATERIAU turns the function to the reference `VALE_REF` at its abscissae, alpha'(T) = [alpha(T)(T − Z) − alpha(T_ref)(T_ref − Z)]/(T − T_ref), so the strain is the same expression. `ELAS_FO` takes functions only, so E, ν and ρ go in as `DEFI_CONSTANTE`.
- Elmer, FEniCSx and MOOSE are written with one coefficient.

Both forms agree at every table temperature; between points each interpolates its own way (CalculiX alpha, Code_Aster alpha').

## Decision

### Step 1: cryogenic cool-down (built 2026-12-25)

1. **Expansion as a table on the material.** A `thermal_strain` table (new property, dimensionless, table only: (L − L0)/L0 against T, its zero anywhere) or the existing `thermal_expansion` table of mean coefficients from its `reference_temperature` (293.15 K when unset). With both, the strain table is used. `materials.registry.missing` counts a strain table as the coefficient.
2. **Used when the structural physics says so.** The solid mechanics physics' setting `temperature_dependent_expansion` (off by default): on, a material's table is written; off, its single coefficient, as before, so no table already in a material (the generic structural steel's EN 1993-1-2 mean coefficients) moves a result it gave. A study with a temperature load on materials that carry a cryogenic table (a strain table, or mean coefficients reaching below 200 K: `expansion.cryogenic`) while the setting is off gets the run warning `expansion_table_unused`; the structural steel's EN table above room temperature stays quiet. Off, a material with a table and no single coefficient is an incomplete material before the run (`registry.missing(..., expansion_tables=)`). Measured on elastic solids and beam bolts only, a table in use beside plasticity or on shells is refused (`common.check_expansion_scope`, code `unsupported`) until benchmarked.
3. **One secant form for both solvers.** `materials/expansion.py` `secant` gives (Z, [(T, alpha)]): a mean table as given; a strain table with Z its point of least strain (293.15 K for NIST's data), alpha_i = (eps_i − eps_Z)/(T_i − Z), and at Z the slope there (it multiplies zero). CalculiX writes it as `*EXPANSION, ZERO=Z` with "alpha, T" lines, Code_Aster as `ELAS_FO` (`comm._material(form=)`), the beam bolt's material too. `strain` and `mean_strain` give what the solvers compute: exact at table points; `common.bolt_growth` takes a beam bolt's growth on CalculiX from them (the strain averaged exactly along the linear temperature, Simpson's rule between table points, where it is quadratic).
4. **Refused where not written.** Elmer, FEniCSx and MOOSE refuse a table in use (`common.refuse_expansion_tables`, code `unsupported`); `Capabilities.expansion_tables` says which adapters write it (CalculiX, Code_Aster). Orthotropic elasticity with a table is refused on Code_Aster (ELAS_ORTH_FO is not written).
5. **Reference data with their sources.** The generic 304 stainless, 6061-T6 aluminium and Ti-6Al-4V carry `thermal_strain` tables sampled from NIST's cryogenic fits (Cryogenic Technologies Group, trc.nist.gov/cryogenics/materials: (L − L293)/L293 × 1e5 = a + bT + cT² + dT³ + eT⁴ over 4–300 K, held at f below T_low), 4 K to 300 K, each table's points crediting the source that names the coefficients, the fit's error against its data, and the data's own references where NIST gives them (NBS Monograph 29 and Mann's LNG Materials and Fluids for 304; Touloukian et al., TPRC vol. 12, for Ti-6Al-4V; none named for 6061). A table's `source` in `generic.toml` indexes the entry's sources. Invar 36 has a NIST fit too, but Puzzle has no generic Invar to carry it (its room properties would need sources of their own), so it is left out.
6. **Benchmarks** (`tests/integration/test_cryogenic_bolts.py`, natively on Windows): the joint of `test_bolt_thermal.py`, a 304 bolt on a 40 mm sleeve, cooled from 293.15 K to 77 K and to 4 K after a preload, against F0 + (eps_c − eps_b) L / C from the tables' strains:
   - beam bolt, 20 kN on 6061-T6 aluminium and on Ti-6Al-4V: the change within 1.7e-5 on CalculiX, 2.7e-4 and 1.1e-4 on Code_Aster (its weak springs 1e-4 of E/L, see Consequences); tolerance 5e-4. On aluminium the bolt keeps 9992 N of 20 kN at 77 K and 9387 N at 4 K; one room coefficient each would have said 7478 N and 3249 N (the change 25 % and 58 % too large). On titanium it gains 12.8 kN, which room coefficients make 20.5 kN (60 %);
   - the same joints with mean-coefficient tables in place of strain tables: the same forces to every digit printed, on both;
   - a modelled bolt with frictionless heads on titanium (CalculiX; C from an adjustment run): 4e-5 at 77 K, 3.5e-4 at 4 K, tolerance 1e-3;
   - the modelled bolt with tied heads, CalculiX against Code_Aster: 9e-6 apart (tolerance 5e-5); a joint of one material on the same tables keeps its preload to 2e-6 (1e-5);
   - Elmer and FEniCSx refuse the table (`unsupported`).
   Unit tests in `tests/test_expansion_tables.py` (the conversions exact at the points, the library's tables equal to NIST's fits, the written cards).

### Step 2: temperature-dependent modulus and expansion in bolts and clamped parts

E(T) from the materials' `youngs_modulus` tables (and ν where given) in the bolt and the clamped parts, under the same physics setting or one beside it: CalculiX `*ELASTIC` with temperature lines, Code_Aster `ELAS_FO` with E a function. The preload change then comes from the differential strain and the stiffness change together: checked against the two-spring joint with E(T) at the end state, and the cryogenic E fits NIST gives (304: 199.5 GPa at 293 K, 214.4 GPa at 77 K, 210.2 GPa at 5 K) added to the reference data with their sources, and the yield strengths at 77 K and 4 K where a sourced figure exists (the bolt's check at the cold preload).

### Step 3: thermal transients feeding the structural steps

A transient heat study transferred per output time into a multi-step structural study that keeps the preload locked, so the bolt force is followed through a heat-up or a cool-down while the bolt lags the flange. Checked against a lumped two-body model (each body's mean temperature from its own time constant, the force from the two-spring joint at each time).

### Step 4: loss of clamp and regain

A joint that opens during a transient and closes again, with the contact's state and the bolt force followed through it: the force falls to the bolt's share alone while open and returns to the two-spring line once closed. Frictionless contact on CalculiX first (Code_Aster's frictionless modelled joint fails, step 6).

### Step 5: threaded contacts, tapped thread ends and line welds under temperature

Refused today (`common.check_thermal_helpers`): their helper nodes and springs don't expand. Each gets its helpers' thermal growth or stays refused, claimed with a benchmark against the plain joint it replaces.

### Step 6: what the first step left

A beam bolt hotter or colder than the faces it bears on (it takes their temperature; only modelled bolts cover it); rigid ends and the solid formulation under temperature (refused: +13.6 % and −7.4 % measured); a benchmark of its own for `through` stacks; Code_Aster's frictionless modelled joint ("matrice non inversible" even unheated); Code_Aster's separating-load share 2.2 % off through its RBE3 weights.

### Step 7: creep and relaxation of preload at temperature

Deferred until a creep material model exists in Puzzle; then a preloaded joint held hot, its force relaxing against the model's closed form.

## Consequences

- A cool-down on CalculiX or Code_Aster follows the material's own contraction curve when the setting is on, and the run warns when a table is there but unused. The default keeps every earlier result.
- A table ends where its data end: below or above, the last secant coefficient holds (both solvers). The generic structural steel's EN 1993-1-2 table starts at 20 °C, so a cool-down on it is the room coefficient; its guide says so.
- Elmer, FEniCSx and MOOSE refuse a table in use; writing one there is new work for each.
- Found while measuring: natively on Windows, Code_Aster calls the beam joint's preload step singular with `test_bolt_thermal.py`'s weak springs at 1e-6 of E/L, so that file's three Code_Aster beam tests fail here (on HEAD before this record too); the cryogenic tests hold the sleeve with 1e-4 on Code_Aster, which solves, the springs costing it about 2e-4 of the change. CI's Linux run is the one to tell whether it is Windows' MUMPS alone.

## Alternatives considered

- **Use a material's table whenever it has one:** the generic structural steel already carries a mean-coefficient table that was never written; using it would move earlier results silently.
- **Write instantaneous coefficients:** neither solver takes them for a total strain; integrating them is the conversion Puzzle makes anyway, and published cryogenic data are integrated strain.
- **Convert to one coefficient per study, from the temperatures the study reaches:** exact for a uniform temperature only, and wrong for a gradient or a transfer.
