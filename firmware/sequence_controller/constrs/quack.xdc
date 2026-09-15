# XEM7310-A200 sequence controller pin and timing constraints.
# Adapted from the Opal Kelly XEM7310 constraints.
#
# Copyright (c) 2004-2023 Opal Kelly Incorporated
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

set_property CFGBVS GND [current_design]
set_property CONFIG_VOLTAGE 1.8 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS True [current_design]

# FrontPanel Host Interface.

set_property PACKAGE_PIN Y19 [get_ports {okHU[0]}]
set_property PACKAGE_PIN R18 [get_ports {okHU[1]}]
set_property PACKAGE_PIN R16 [get_ports {okHU[2]}]
set_property SLEW FAST [get_ports {okHU[*]}]
set_property IOSTANDARD LVCMOS18 [get_ports {okHU[*]}]

set_property PACKAGE_PIN W19 [get_ports {okUH[0]}]
set_property PACKAGE_PIN V18 [get_ports {okUH[1]}]
set_property PACKAGE_PIN U17 [get_ports {okUH[2]}]
set_property PACKAGE_PIN W17 [get_ports {okUH[3]}]
set_property PACKAGE_PIN T19 [get_ports {okUH[4]}]
set_property IOSTANDARD LVCMOS18 [get_ports {okUH[*]}]

set_property PACKAGE_PIN AB22 [get_ports {okUHU[0]}]
set_property PACKAGE_PIN AB21 [get_ports {okUHU[1]}]
set_property PACKAGE_PIN Y22 [get_ports {okUHU[2]}]
set_property PACKAGE_PIN AA21 [get_ports {okUHU[3]}]
set_property PACKAGE_PIN AA20 [get_ports {okUHU[4]}]
set_property PACKAGE_PIN W22 [get_ports {okUHU[5]}]
set_property PACKAGE_PIN W21 [get_ports {okUHU[6]}]
set_property PACKAGE_PIN T20 [get_ports {okUHU[7]}]
set_property PACKAGE_PIN R19 [get_ports {okUHU[8]}]
set_property PACKAGE_PIN P19 [get_ports {okUHU[9]}]
set_property PACKAGE_PIN U21 [get_ports {okUHU[10]}]
set_property PACKAGE_PIN T21 [get_ports {okUHU[11]}]
set_property PACKAGE_PIN R21 [get_ports {okUHU[12]}]
set_property PACKAGE_PIN P21 [get_ports {okUHU[13]}]
set_property PACKAGE_PIN R22 [get_ports {okUHU[14]}]
set_property PACKAGE_PIN P22 [get_ports {okUHU[15]}]
set_property PACKAGE_PIN R14 [get_ports {okUHU[16]}]
set_property PACKAGE_PIN W20 [get_ports {okUHU[17]}]
set_property PACKAGE_PIN Y21 [get_ports {okUHU[18]}]
set_property PACKAGE_PIN P17 [get_ports {okUHU[19]}]
set_property PACKAGE_PIN U20 [get_ports {okUHU[20]}]
set_property PACKAGE_PIN N17 [get_ports {okUHU[21]}]
set_property PACKAGE_PIN N14 [get_ports {okUHU[22]}]
set_property PACKAGE_PIN V20 [get_ports {okUHU[23]}]
set_property PACKAGE_PIN P16 [get_ports {okUHU[24]}]
set_property PACKAGE_PIN T18 [get_ports {okUHU[25]}]
set_property PACKAGE_PIN V19 [get_ports {okUHU[26]}]
set_property PACKAGE_PIN AB20 [get_ports {okUHU[27]}]
set_property PACKAGE_PIN P15 [get_ports {okUHU[28]}]
set_property PACKAGE_PIN V22 [get_ports {okUHU[29]}]
set_property PACKAGE_PIN U18 [get_ports {okUHU[30]}]
set_property PACKAGE_PIN AB18 [get_ports {okUHU[31]}]
set_property SLEW FAST [get_ports {okUHU[*]}]
set_property IOSTANDARD LVCMOS18 [get_ports {okUHU[*]}]

set_property PACKAGE_PIN N13 [get_ports okAA]
set_property IOSTANDARD LVCMOS18 [get_ports okAA]

create_clock -period 9.920 -name okUH0 [get_ports {okUH[0]}]

set_input_delay -clock [get_clocks okUH0] -max -add_delay 8.000 [get_ports {okUH[*]}]
set_input_delay -clock [get_clocks okUH0] -min -add_delay 10.000 [get_ports {okUH[*]}]
set_multicycle_path -setup -from [get_ports {okUH[*]}] 2

set_input_delay -clock [get_clocks okUH0] -max -add_delay 8.000 [get_ports {okUHU[*]}]
set_input_delay -clock [get_clocks okUH0] -min -add_delay 2.000 [get_ports {okUHU[*]}]
set_multicycle_path -setup -from [get_ports {okUHU[*]}] 2

set_output_delay -clock [get_clocks okUH0] -max -add_delay 2.000 [get_ports {okHU[*]}]
set_output_delay -clock [get_clocks okUH0] -min -add_delay -0.500 [get_ports {okHU[*]}]

set_output_delay -clock [get_clocks okUH0] -max -add_delay 2.000 [get_ports {okUHU[*]}]
set_output_delay -clock [get_clocks okUH0] -min -add_delay -0.500 [get_ports {okUHU[*]}]

# System Clock.

set_property IOSTANDARD LVDS_25 [get_ports sys_clkp]

set_property IOSTANDARD LVDS_25 [get_ports sys_clkn]
set_property PACKAGE_PIN W11 [get_ports sys_clkp]
set_property PACKAGE_PIN W12 [get_ports sys_clkn]

set_property DIFF_TERM FALSE [get_ports sys_clkp]

create_clock -period 5.000 -name sys_clk [get_ports sys_clkp]

# -- Example of derived clocks --
# Each DAC driver divides the 200 MHz system clock by four.
# Initial divider_counter = 0 and clk_50 = 0 give edges at 5, 15, 25 ns.
create_generated_clock -name dac_clk50_0 \
    -source [get_pins {dac_chan[0].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[0].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_1 \
    -source [get_pins {dac_chan[1].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[1].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_2 \
    -source [get_pins {dac_chan[2].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[2].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_3 \
    -source [get_pins {dac_chan[3].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[3].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_4 \
    -source [get_pins {dac_chan[4].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[4].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_5 \
    -source [get_pins {dac_chan[5].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[5].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_6 \
    -source [get_pins {dac_chan[6].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[6].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_7 \
    -source [get_pins {dac_chan[7].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[7].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_8 \
    -source [get_pins {dac_chan[8].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[8].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_9 \
    -source [get_pins {dac_chan[9].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[9].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_10 \
    -source [get_pins {dac_chan[10].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[10].dac/ad5542_driver_0/clk_50_reg/Q}]

create_generated_clock -name dac_clk50_11 \
    -source [get_pins {dac_chan[11].dac/ad5542_driver_0/clk_50_reg/C}] \
    -edges {3 7 11} \
    [get_pins {dac_chan[11].dac/ad5542_driver_0/clk_50_reg/Q}]

# Include generated clocks while retaining synchronous sys_clk/DAC paths.
set_clock_groups -name sys_frontpanel_async -asynchronous \
    -group [get_clocks -include_generated_clocks sys_clk] \
    -group [get_clocks -include_generated_clocks okUH0]

# Status LEDs.
set_property PACKAGE_PIN A13 [get_ports {led[0]}]
set_property PACKAGE_PIN B13 [get_ports {led[1]}]
set_property PACKAGE_PIN A14 [get_ports {led[2]}]
set_property PACKAGE_PIN A15 [get_ports {led[3]}]
set_property PACKAGE_PIN B15 [get_ports {led[4]}]
set_property PACKAGE_PIN A16 [get_ports {led[5]}]
set_property PACKAGE_PIN B16 [get_ports {led[6]}]
set_property PACKAGE_PIN B17 [get_ports {led[7]}]
set_property IOSTANDARD LVCMOS15 [get_ports {led[*]}]

# -- Daughterboard Ports --