[Mesh]
  [file]
    type = FileMeshGenerator
    file = mesh.msh
  []
[]
[Variables]
  [temperature]
    order = SECOND
    family = LAGRANGE
    initial_condition = 293.15
  []
  [disp_x]
    order = SECOND
    family = LAGRANGE
  []
  [disp_y]
    order = SECOND
    family = LAGRANGE
  []
  [disp_z]
    order = SECOND
    family = LAGRANGE
  []
[]
[Kernels]
  [conduction]
    type = HeatConduction
    variable = temperature
    use_displaced_mesh = false
  []
[]
[Materials]
  [conduction1]
    type = HeatConductionMaterial
    block = G1
    thermal_conductivity = 53.33
  []
  [elasticity1]
    type = ComputeIsotropicElasticityTensor
    block = G1
    youngs_modulus = 210000000000
    poissons_ratio = 0.3
  []
  [stress1]
    type = ComputeLinearElasticStress
    block = G1
  []
  [expansion1]
    type = ComputeThermalExpansionEigenstrain
    block = G1
    temperature = temperature
    thermal_expansion_coeff = 1.216e-05
    stress_free_temperature = 293.15
    eigenstrain_name = thermal_eigenstrain
  []
[]
[BCs]
  [t1]
    type = DirichletBC
    variable = temperature
    boundary = G2
    value = 393.15
  []
  [t2]
    type = DirichletBC
    variable = temperature
    boundary = G3
    value = 293.15
  []
  [bc1_x]
    type = DirichletBC
    variable = disp_x
    boundary = G4
    value = 0
  []
  [bc1_y]
    type = DirichletBC
    variable = disp_y
    boundary = G4
    value = 0
  []
  [bc1_z]
    type = DirichletBC
    variable = disp_z
    boundary = G4
    value = 0
  []
[]
[GlobalParams]
  displacements = 'disp_x disp_y disp_z'
[]
[AuxVariables]
  [force_x]
    order = SECOND
    family = LAGRANGE
  []
  [force_y]
    order = SECOND
    family = LAGRANGE
  []
  [force_z]
    order = SECOND
    family = LAGRANGE
  []
[]
[Physics]
  [SolidMechanics]
    [QuasiStatic]
      [all]
        block = 'G1'
        strain = SMALL
        add_variables = false
        save_in = 'force_x force_y force_z'
        generate_output = 'stress_xx stress_yy stress_zz stress_xy stress_yz stress_xz'
        material_output_family = MONOMIAL
        material_output_order = SECOND
        eigenstrain_names = thermal_eigenstrain
      []
    []
  []
[]
[Outputs]
  [stresses]
    type = Exodus
    discontinuous = true
    file_base = job_stress
    show = 'stress_xx stress_yy stress_zz stress_xy stress_yz stress_xz'
  []
  exodus = true
  csv = true
  print_linear_residuals = false
[]
[Executioner]
  type = Steady
  solve_type = NEWTON
  petsc_options_iname = '-pc_type -pc_factor_mat_solver_type'
  petsc_options_value = 'lu mumps'
  nl_rel_tol = 1e-08
  nl_abs_tol = 1e-12
  l_tol = 1e-10
  nl_max_its = 10
[]
[Debug]
  show_var_residual_norms = true
[]
