[Mesh]
  [file]
    type = FileMeshGenerator
    file = mesh.msh
  []
  [scaled]
    type = TransformGenerator
    input = file
    transform = SCALE
    vector_value = '1000.0 1000.0 1000.0'
  []
[]
[Variables]
  [temperature]
    order = FIRST
    family = LAGRANGE
    initial_condition = 293.15
    block = 'G1 G2'
  []
  [disp_x]
    order = FIRST
    family = LAGRANGE
  []
  [disp_y]
    order = FIRST
    family = LAGRANGE
  []
  [disp_z]
    order = FIRST
    family = LAGRANGE
  []
  [gap1_flux]
    order = FIRST
    family = LAGRANGE
    block = c1_secondary_subdomain
  []
[]
[Kernels]
  [conduction]
    type = HeatConduction
    variable = temperature
    block = 'G1 G2'
    use_displaced_mesh = false
  []
[]
[Materials]
  [conduction1]
    type = HeatConductionMaterial
    block = G1
    thermal_conductivity = 53.33
  []
  [conduction2]
    type = HeatConductionMaterial
    block = G2
    thermal_conductivity = 167
  []
  [elasticity1]
    type = ComputeIsotropicElasticityTensor
    block = G1
    youngs_modulus = 210000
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
    thermal_expansion_coeff = 0
    stress_free_temperature = 293.15
    eigenstrain_name = thermal_eigenstrain
  []
  [elasticity2]
    type = ComputeIsotropicElasticityTensor
    block = G2
    youngs_modulus = 68900
    poissons_ratio = 0.33
  []
  [stress2]
    type = ComputeLinearElasticStress
    block = G2
  []
  [expansion2]
    type = ComputeThermalExpansionEigenstrain
    block = G2
    temperature = temperature
    thermal_expansion_coeff = 0
    stress_free_temperature = 293.15
    eigenstrain_name = thermal_eigenstrain
  []
[]
[BCs]
  [t1]
    type = DirichletBC
    variable = temperature
    boundary = G8
    value = 373.15
  []
  [t2]
    type = DirichletBC
    variable = temperature
    boundary = G7
    value = 293.15
  []
  [bc1_x]
    type = DirichletBC
    variable = disp_x
    boundary = G3
    value = 0
  []
  [bc2_y]
    type = DirichletBC
    variable = disp_y
    boundary = G4
    value = 0
  []
  [bc3_x]
    type = DirichletBC
    variable = disp_x
    boundary = G5
    value = 0
  []
  [bc4_y]
    type = DirichletBC
    variable = disp_y
    boundary = G6
    value = 0
  []
  [bc5_z]
    type = DirichletBC
    variable = disp_z
    boundary = G7
    value = 0
  []
  [Pressure]
    [p6]
      boundary = G8
      factor = 20
      use_displaced_mesh = false
    []
  []
[]
[GlobalParams]
  displacements = 'disp_x disp_y disp_z'
[]
[AuxVariables]
  [force_x]
    order = FIRST
    family = LAGRANGE
  []
  [force_y]
    order = FIRST
    family = LAGRANGE
  []
  [force_z]
    order = FIRST
    family = LAGRANGE
  []
  [gap1_closed]
    order = FIRST
    family = LAGRANGE
    block = c1_secondary_subdomain
  []
[]
[Physics]
  [SolidMechanics]
    [QuasiStatic]
      [all]
        block = 'G1 G2'
        strain = SMALL
        add_variables = false
        save_in = 'force_x force_y force_z'
        generate_output = 'stress_xx stress_yy stress_zz stress_xy stress_yz stress_xz'
        material_output_family = LAGRANGE
        material_output_order = FIRST
        eigenstrain_names = thermal_eigenstrain
      []
    []
  []
[]
[Contact]
  [c1]
    primary = G10
    secondary = G9
    formulation = mortar
    model = coulomb
    c_normal = 139022.72577
    use_dual = true
    friction_coefficient = 0.3
    c_tangential = 139022.72577
  []
[]
[AuxKernels]
  [gap1_closed]
    type = ParsedAux
    variable = gap1_closed
    coupled_variables = c1_normal_lm
    expression = 'if(c1_normal_lm>0.00021,1,0)'
    execute_on = 'linear nonlinear timestep_end'
  []
[]
[UserObjects]
  [gap1_touching]
    type = GapFluxModelPressureDependentConduction
    contact_pressure = gap1_closed
    scaling_coefficient = 2
    temperature = temperature
    primary_conductivity = 1
    secondary_conductivity = 1
    primary_hardness = 1
    secondary_hardness = 1
    boundary = G10
    use_displaced_mesh = false
  []
  [gap1_pressed]
    type = GapFluxModelPressureDependentConduction
    contact_pressure = c1_normal_lm
    scaling_coefficient = 0.15
    temperature = temperature
    primary_conductivity = 1
    secondary_conductivity = 1
    primary_hardness = 1
    secondary_hardness = 1
    boundary = G10
    use_displaced_mesh = false
  []
[]
[Constraints]
  [gap1]
    type = ModularGapConductanceConstraint
    variable = gap1_flux
    secondary_variable = temperature
    gap_flux_models = 'gap1_touching gap1_pressed'
    primary_boundary = G10
    primary_subdomain = c1_primary_subdomain
    secondary_boundary = G9
    secondary_subdomain = c1_secondary_subdomain
    use_displaced_mesh = false
  []
[]
[Problem]
  kernel_coverage_check = false
  material_coverage_check = false
[]
[Executioner]
  type = Transient
  scheme = implicit-euler
  dt = 1
  end_time = 1
  num_steps = 1
  dtmin = 0.25
  solve_type = NEWTON
  petsc_options_iname = '-pc_type -pc_factor_mat_solver_type'
  petsc_options_value = 'lu mumps'
  nl_rel_tol = 1e-08
  nl_abs_tol = 1e-12
  l_tol = 1e-10
  nl_max_its = 50
  line_search = none
[]
[Outputs]
  exodus = true
  csv = true
  print_linear_residuals = false
[]
