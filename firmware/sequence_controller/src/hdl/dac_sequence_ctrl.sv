`timescale 1ns / 1ps

// Replay immediate codes and linear ramps for one AD5542 channel.
// Each trigger consumes an immediate word or a four-word ramp descriptor.
// A ramp leaves the read pointer on its target word to support chained ramps.
// The ramp accumulator is pipelined across the 200-cycle update interval.
module dac_sequence_ctrl #(
    parameter int unsigned AddrW  = 10,   // per-segment table address width
    parameter int unsigned SegW   = 3,    // segment-select width (ceil log2 NSegment)
    parameter int unsigned TableW = 32,   // DAC table word width
    parameter int unsigned CodeW  = 16    // AD5542 sample width
) (
    input  logic              clk,
    input  logic              rst,             // synchronous reset; triggers soft-start
    input  logic              start,
    input  logic [SegW-1:0]   start_segment,
    input  logic              dac_trigger,
    input  logic              running,

    input  logic [TableW-1:0]      dac_table_data_wr,
    input  logic [AddrW+SegW-1:0]  dac_table_addr_wr,   // {segment, per_seg_addr}
    input  logic                   dac_table_wr_en,

    input  logic              dac_static_en,
    input  logic [CodeW-1:0]  dac_static_data,

    output logic              sclk,
    output logic              cs,
    output logic              tx,
    output logic              ldac
);

  // One ramp update every RAMP_STEP_CYCLES system-clock cycles (200 MHz). Must
  // exceed one SPI transaction (~175 cycles) so the DAC is idle at each step; the
  // host must use the same interval when calculating ramp durations.
  localparam int unsigned RAMP_STEP_CYCLES = 200;
  // Cycles to let a freshly-addressed table word settle before sampling; covers
  // a BRAM read latency of 1 or 2.
  localparam int unsigned RD_SETTLE = 2;
  localparam int unsigned StepsW = 28;          // ramp `steps` field width (max ramp ~268 s)
  localparam int unsigned RAMP_FLAG = TableW-1; // bit index of the ramp marker
  localparam logic [CodeW-1:0] MID = (CodeW <= 1) ? '0 : (1 << (CodeW-1)); // AD5542 mid-scale code

  // Table read port; address = {segment, entry index}.
  logic [AddrW+SegW-1:0] dac_table_addr;
  logic [AddrW+SegW-1:0] dac_table_addr_rd = '0;
  logic [TableW-1:0]     dac_table_data;

  combinational_selector #(.WIDTH(AddrW+SegW)) combinational_selector_0 (
      .A       (dac_table_addr_wr),
      .B       (dac_table_addr_rd),
      .control (dac_table_wr_en),
      .selected(dac_table_addr)
  );

  dac_table dac_table_0 (
      .addra(dac_table_addr),
      .clka (clk),
      .dina (dac_table_data_wr),
      .douta(dac_table_data),
      .wea  (dac_table_wr_en)
  );

  // SPI driver.
  logic [CodeW-1:0] data    = '0;
  logic             send_en = 1'b0;
  logic             busy;

  ad5542_driver ad5542_driver_0 (
      .clk    (clk),
      .data   (data),
      .send_en(send_en),
      .sclk   (sclk),
      .cs     (cs),
      .tx     (tx),
      .ldac   (ldac),
      .busy   (busy)
  );

  // Ramp state.
  logic [CodeW-1:0]  ramp_start  = '0;
  logic [CodeW-1:0]  ramp_target = '0;
  logic [StepsW-1:0] ramp_steps  = '0;
  logic [StepsW-1:0] ramp_intervals = '0; // N updates span N-1 intervals
  logic [StepsW-1:0] ramp_left   = '0;   // DAC updates still to send incl. target
  logic [CodeW-1:0]  ramp_slope  = '0;
  logic [CodeW-1:0]  ramp_rem    = '0;

  logic signed [CodeW+1:0] base_step_s;   // +/- slope (per-step base increment)
  logic signed [1:0]       dir1_s;        // +/- 1     (Bresenham carry direction)
  logic                    dir_up   = 1'b0; // precomputed: target >= start
  logic signed [CodeW+1:0] base_neg = '0;   // precomputed: -slope (negate isolated)

  logic [31:0]             acc       = '0; // Bresenham accumulator
  logic [31:0]             acc_sub   = '0; // pipelined: acc - steps (isolated subtract)
  logic                    acc_ge    = 1'b0; // pipelined: acc >= steps
  logic [31:0]             acc_base  = '0; // pipelined: acc, or acc - steps
  logic [31:0]             next_acc  = '0; // pipelined accumulator for next step
  logic signed [CodeW+1:0] next_inc  = '0; // pipelined increment for next step
  logic [CodeW-1:0]        next_data = '0; // pipelined value for next step

  logic [$clog2(RAMP_STEP_CYCLES)-1:0] wait_cnt = '0;
  logic [$clog2(RD_SETTLE+1)-1:0]      rd_wait  = '0;

  logic start_d = 1'b0;   // start rising-edge detect (restart from any state, incl. loop)

  typedef enum logic [3:0] {
    S_IDLE, S_STATIC_WAIT, S_WAITTRIG, S_CHANGEWAIT,
    S_RD_STEPS, S_RD_SLOPE, S_RD_TARGET,
    S_RAMP_INIT, S_RAMP_WAIT, S_RAMP_SEND, S_SOFTSTART
  } state_t;
  state_t state = S_SOFTSTART;   // power-up: soft-start to mid-scale before idle

  always_ff @(posedge clk) begin
    start_d <= start;
    if (rst) begin
      // Cancel the pending send and queue a mid-scale update.
      send_en           <= 1'b0;
      dac_table_addr_rd <= '0;
      state             <= S_SOFTSTART;
    end else if (start & ~start_d) begin
      // A rising start edge re-arms the segment from any sequencer state.
      send_en           <= 1'b0;
      dac_table_addr_rd <= {start_segment, {AddrW{1'b0}}};  // segment base
      state             <= S_WAITTRIG;
    end else begin
      case (state)
        // Soft start: after reset, drive the DAC to mid-scale exactly once.
        S_SOFTSTART: begin
          send_en <= 1'b0;
          if (!busy) begin
            data    <= MID;
            send_en <= 1'b1;
            state   <= S_STATIC_WAIT;
          end
        end

        // Idle: accept a static write (start is handled by the edge override above).
        S_IDLE: begin
          send_en <= 1'b0;
          if (dac_static_en) begin
            send_en <= 1'b1;
            data    <= dac_static_data;
            state   <= S_STATIC_WAIT;
          end
        end

        S_STATIC_WAIT: begin
          send_en <= 1'b0;
          if (!busy) state <= S_IDLE;
        end

        // Wait for a trigger while the sequence runs.
        S_WAITTRIG: begin
          send_en <= 1'b0;
          if (!running) begin
            state <= S_IDLE;
          end else if (dac_trigger) begin
            if (!dac_table_data[RAMP_FLAG]) begin
              // Immediate: send code and advance one word.
              send_en           <= 1'b1;
              data              <= dac_table_data[CodeW-1:0];
              dac_table_addr_rd <= dac_table_addr_rd + 1'b1;
              state             <= S_CHANGEWAIT;
            end else begin
              // Ramp start: latch start, then read the 3 descriptor words.
              ramp_start        <= dac_table_data[CodeW-1:0];
              dac_table_addr_rd <= dac_table_addr_rd + 1'b1;   // -> steps word
              rd_wait           <= RD_SETTLE[$bits(rd_wait)-1:0];
              state             <= S_RD_STEPS;
            end
          end
        end

        S_CHANGEWAIT: begin
          send_en <= 1'b0;
          if (!busy) state <= S_WAITTRIG;
        end

        // Read the remaining descriptor words after the BRAM output settles.
        S_RD_STEPS: begin
          if (rd_wait != 0) begin
            rd_wait <= rd_wait - 1'b1;
          end else begin
            ramp_steps        <= dac_table_data[StepsW-1:0];
            ramp_intervals    <= dac_table_data[StepsW-1:0] - 1'b1;
            dac_table_addr_rd <= dac_table_addr_rd + 1'b1;     // -> {rem,slope}
            rd_wait           <= RD_SETTLE[$bits(rd_wait)-1:0];
            state             <= S_RD_SLOPE;
          end
        end

        S_RD_SLOPE: begin
          if (rd_wait != 0) begin
            rd_wait <= rd_wait - 1'b1;
          end else begin
            ramp_slope        <= dac_table_data[CodeW-1:0];
            ramp_rem          <= dac_table_data[31:16];
            base_neg          <= -$signed({2'b00, dac_table_data[CodeW-1:0]}); // isolate negate
            dac_table_addr_rd <= dac_table_addr_rd + 1'b1;     // -> target word
            rd_wait           <= RD_SETTLE[$bits(rd_wait)-1:0];
            state             <= S_RD_TARGET;
          end
        end

        S_RD_TARGET: begin
          if (rd_wait != 0) begin
            rd_wait <= rd_wait - 1'b1;
          end else begin
            ramp_target <= dac_table_data[CodeW-1:0];
            dir_up      <= (dac_table_data[CodeW-1:0] >= ramp_start); // isolate compare
            // Leave addr_rd on the target word: the next trigger re-reads it.
            state       <= S_RAMP_INIT;
          end
        end

        // Send `start`, seed the accumulator, and set the ramp direction.
        S_RAMP_INIT: begin
          if (!busy) begin
            data      <= ramp_start;
            send_en   <= 1'b1;
            acc       <= {{(32-CodeW){1'b0}}, ramp_rem};
            ramp_left <= (ramp_steps == 0) ? '0 : (ramp_steps - 1'b1);
            // Pure muxes: the compare (dir_up) and negate (base_neg) were done at
            // descriptor-read time, keeping this one-shot init off the timing path.
            base_step_s <= dir_up ?  $signed({2'b00, ramp_slope}) : base_neg;
            dir1_s      <= dir_up ?  2'sd1 : -2'sd1;
            wait_cnt <= $bits(wait_cnt)'(RAMP_STEP_CYCLES - 2);
            state    <= S_RAMP_WAIT;
          end
        end

        // Pipeline the accumulator comparison, carry selection, and next code
        // across three cycles within the ramp update interval.
        S_RAMP_WAIT: begin
          send_en <= 1'b0;
          if (wait_cnt == $bits(wait_cnt)'(RAMP_STEP_CYCLES - 2)) begin            // stage 1
            acc_sub <= acc - {{(32-StepsW){1'b0}}, ramp_intervals};
            acc_ge  <= (acc >= {{(32-StepsW){1'b0}}, ramp_intervals});
          end
          if (wait_cnt == $bits(wait_cnt)'(RAMP_STEP_CYCLES - 3)) begin            // stage 2
            acc_base <= acc_ge ? acc_sub : acc;
            next_inc <= acc_ge ? (base_step_s + (CodeW+2)'(dir1_s)) : base_step_s;
          end
          if (wait_cnt == $bits(wait_cnt)'(RAMP_STEP_CYCLES - 4)) begin            // stage 3
            next_acc  <= acc_base + {{(32-CodeW){1'b0}}, ramp_rem};
            next_data <= CodeW'($signed({2'b00, data}) + next_inc);
          end
          if (wait_cnt == 0) begin
            state <= S_RAMP_SEND;
          end else begin
            wait_cnt <= wait_cnt - 1'b1;
          end
        end

        S_RAMP_SEND: begin
          if (!busy) begin
            if (ramp_left <= 1) begin
              data    <= ramp_target;          // forced exact endpoint
              send_en <= 1'b1;
              state   <= S_CHANGEWAIT;          // addr_rd already on target word
            end else begin
              data      <= next_data;
              acc       <= next_acc;
              ramp_left <= ramp_left - 1'b1;
              send_en   <= 1'b1;
              wait_cnt  <= $bits(wait_cnt)'(RAMP_STEP_CYCLES - 2);
              state     <= S_RAMP_WAIT;
            end
          end
        end

        default: state <= S_IDLE;
      endcase
    end
  end

endmodule
