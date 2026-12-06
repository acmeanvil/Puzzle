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
[]
[Kernels]
  [conduction]
    type = HeatConduction
    variable = temperature
  []
  [storage]
    type = HeatConductionTimeDerivative
    variable = temperature
  []
[]
[Materials]
  [density1]
    type = GenericConstantMaterial
    block = G1
    prop_names = density
    prop_values = 7850
  []
  [conduction1]
    type = HeatConductionMaterial
    block = G1
    thermal_conductivity = 53.33
    specific_heat = 439.8
  []
[]
[BCs]
  [t1]
    type = DirichletBC
    variable = temperature
    boundary = G2
    value = 373.15
  []
[]
[Executioner]
  type = Transient
  scheme = implicit-euler
  dt = 10
  end_time = 600
  dtmin = 1e-05
  solve_type = NEWTON
  petsc_options_iname = '-pc_type -pc_factor_mat_solver_type'
  petsc_options_value = 'lu mumps'
  nl_rel_tol = 1e-08
  nl_abs_tol = 1e-12
  l_tol = 1e-10
  nl_max_its = 10
[]
[Outputs]
  exodus = true
  csv = true
  print_linear_residuals = false
[]
