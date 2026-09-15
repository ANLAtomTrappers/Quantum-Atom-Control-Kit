`timescale 1ns / 1ps

// Assemble four FIFO words into a 128-bit command, most significant word first.
// Each read request is followed by one cycle for the FIFO output to settle.
// command_vd pulses for one clock cycle after the fourth word is captured.
module command_buffer (
    input  logic [31:0]  data,
    input  logic         clk,
    input  logic         empty,
    output logic         rd_en      = 1'b0,
    output logic [127:0] command    = 128'd0,
    output logic         command_vd = 1'b0
);

  typedef enum logic [1:0] {
    StIdle  = 2'd0,
    StRdEn  = 2'd1,
    StShift = 2'd2
  } state_t;

  state_t     state = StIdle;
  logic [1:0] group_counter = 2'd0;

  always_ff @(posedge clk) begin
    case (state)
      StIdle: begin
        command_vd <= 1'b0;
        if (!empty) begin
          state <= StRdEn;
          rd_en <= 1'b1;
        end
      end

      StRdEn: begin
        rd_en <= 1'b0;
        state <= StShift;
      end

      // Delay 1 clk for the FIFO read latency, then shift the word in.
      StShift: begin
        command <= {command[95:0], data};
        state   <= StIdle;

        if (group_counter == 2'd3) begin
          command_vd    <= 1'b1;
          group_counter <= 2'd0;
        end else begin
          group_counter <= group_counter + 1;
        end
      end

      default: state <= StIdle;
    endcase
  end

endmodule
