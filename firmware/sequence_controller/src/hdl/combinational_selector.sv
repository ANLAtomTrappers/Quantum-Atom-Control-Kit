`timescale 1ns / 1ps

// Select A when control is high; otherwise select B.
module combinational_selector #(
    parameter int unsigned WIDTH = 8
) (
    input  logic [WIDTH-1:0] A,
    input  logic [WIDTH-1:0] B,
    input  logic             control,
    output logic [WIDTH-1:0] selected
);

  assign selected = control ? A : B;

endmodule
