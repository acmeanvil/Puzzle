[Mesh]
  [file]
    type = FileMeshGenerator
    file = mesh.msh
  []
[]
[GlobalParams]
  displacements = 'disp_x disp_y disp_z'
[]
[Variables]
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
        material_output_family = LAGRANGE
        material_output_order = SECOND
      []
    []
  []
[]
[Materials]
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
[]
[BCs]
  [bc1_x]
    type = DirichletBC
    variable = disp_x
    boundary = G2
    value = 0
  []
  [bc1_y]
    type = DirichletBC
    variable = disp_y
    boundary = G2
    value = 0
  []
  [bc1_z]
    type = DirichletBC
    variable = disp_z
    boundary = G2
    value = 0
  []
  [bc2_y]
    type = NeumannBC
    variable = disp_y
    boundary = G3
    value = -1000000
  []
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
[Outputs]
  exodus = true
  csv = true
  print_linear_residuals = false
[]
