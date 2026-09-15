# Project setup for the Sequence Controller (parameterized SystemVerilog).
# The Opal Kelly FrontPanel IP and pipe-in FIFO are instantiated inline in the
# top module (no block design / wrapper).

# Project name
set _xil_proj_name "sequence_controller"

# Reference directory for relative source paths (script directory by default)
set origin_dir [file normalize [file dirname [info script]]]

# Project output directory
set orig_proj_dir "[file normalize "$origin_dir/build/$_xil_proj_name"]"

# Register the project-local board definitions in this Vivado session
set_param board.repoPaths [list [file normalize "$origin_dir/boards"]]

# Create the project
create_project ${_xil_proj_name} $orig_proj_dir -part xc7a200tfbg484-1

set proj_dir [get_property directory [current_project]]

# Board part
set_property -name "board_part_repo_paths" -value [list [file normalize "$origin_dir/boards"]] -objects [current_project]
set_property -name "board_part" -value "opalkelly.com:xem7310-a200:part0:1.0" -objects [current_project]

# --- HDL source files (SystemVerilog / Verilog) ---
set hdl_dir [file normalize "$origin_dir/src/hdl"]
set source_files [lsort -dictionary [concat \
        [glob -nocomplain -directory $hdl_dir *.sv] \
        [glob -nocomplain -directory $hdl_dir *.v] \
    ]]
foreach f $source_files {
    import_files -fileset sources_1 [list $f]
}

# --- Opal Kelly FrontPanel IP repository (must precede the .xci import) ---
set obj [get_filesets sources_1]
if { $obj != {} } {
    set_property "ip_repo_paths" [list [file normalize "$origin_dir/ip_repo/opal_kelly"]] $obj
    update_ip_catalog -rebuild
}

# --- IP cores: inline FrontPanel + pipe-in FIFO, plus the BRAM tables ---
set ip_dir [file normalize "$origin_dir/src/ip"]
set ip_files [lsort -dictionary [concat \
        [glob -nocomplain -directory $ip_dir *.xci] \
    ]]
foreach f $ip_files {
    import_files -fileset sources_1 [list $f]
}

# --- Constraints ---
set constr_files [list \
    "$origin_dir/constrs/quack.xdc" \
]
foreach f $constr_files {
    import_files -fileset constrs_1 [list $f]
}

# Top module
set_property top sequence_controller_top [get_filesets sources_1]
update_compile_order -fileset sources_1

puts "INFO: Project setup complete and ready for synthesis and implementation."
