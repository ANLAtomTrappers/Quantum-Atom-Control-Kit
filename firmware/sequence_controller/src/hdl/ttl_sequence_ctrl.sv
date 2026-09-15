`timescale 1ns / 1ps

// Replay a segment of timed TTL states and per-channel internal triggers.
// Table addresses concatenate the segment index and the entry index.
// Marker bits [1:0]: 01 advances, 10 loops, and 00 or 11 stops playback.
// Reset clears the TTL outputs; a stop request takes effect at a loop terminator.
module ttl_sequence_ctrl #(
    parameter int unsigned NTtl    = 32,   // digital output bits
    parameter int unsigned NVd     = 12,   // DAC trigger bits
    parameter int unsigned TimeW   = 28,   // duration field width (clock ticks)
    parameter int unsigned MarkerW = 4,    // end/continue marker width
    parameter int unsigned DataW   = 108,  // table word width (BRAM)
    parameter int unsigned AddrW   = 9,    // per-segment address width (Depth=512)
    parameter int unsigned SegW    = 3     // segment-select width (ceil log2 NSegment)
) (
    input  logic             clk,
    input  logic             rst,             // synchronous reset (safe stop + clear)
    input  logic             stop,            // graceful stop: halt a run, hold outputs
    input  logic             start,
    input  logic [SegW-1:0]  start_segment,

    input  logic [DataW-1:0]      ttl_table_data_wr,
    input  logic [AddrW+SegW-1:0] ttl_table_addr_wr,   // {segment, per_seg_addr}
    input  logic                  ttl_table_wr_en,

    input  logic             ttl_static_en,
    input  logic [NTtl-1:0]  ttl_static_data,

    output logic [NTtl-1:0]  ttl_outputs  = '0,
    output logic [NVd-1:0]   dac_triggers = '0,
    output logic             dac_restart  = 1'b0,   // 1-cycle pulse: re-arm DACs on loop

    output logic             running = 1'b0
);

  // Field offsets within a table word.
  localparam int unsigned TtlLsb    = TimeW;
  localparam int unsigned VdLsb     = TimeW + NTtl;
  localparam int unsigned MarkerLsb = TimeW + NTtl + NVd;
  // From initial DAC trigger to the first TTL output: 144 * 5 ns = 720 ns.
  // This is a fixed offset, not a DAC-completion or analog-settling handshake.
  localparam int unsigned STARTUP_DELAY_CYCLES = 144;

  logic [NTtl-1:0] ttl_output_timed    = '0;
  logic            ttl_output_timed_en = 1'b0;

  always_ff @(posedge clk) begin
    if (rst) begin
      ttl_outputs <= '0;
    end else if (running) begin
      if (ttl_output_timed_en) ttl_outputs <= ttl_output_timed;
    end else begin
      if (ttl_static_en) ttl_outputs <= ttl_static_data;
    end
  end

  logic [AddrW+SegW-1:0] ttl_table_addr;
  logic [AddrW+SegW-1:0] ttl_table_addr_rd = '0;
  logic [DataW-1:0]      ttl_table_data;

  combinational_selector #(.WIDTH(AddrW+SegW)) combinational_selector_0 (
      .A      (ttl_table_addr_wr),
      .B      (ttl_table_addr_rd),
      .control(ttl_table_wr_en),
      .selected(ttl_table_addr)
  );

  ttl_table ttl_table_0 (
      .addra(ttl_table_addr),
      .clka (clk),
      .dina (ttl_table_data_wr),
      .douta(ttl_table_data),
      .wea  (ttl_table_wr_en)
  );

  // Decoded fields of the currently-addressed table word.
  wire [TimeW-1:0]   entry_time   = ttl_table_data[0         +: TimeW];
  wire [NTtl-1:0]    entry_ttl    = ttl_table_data[TtlLsb    +: NTtl];
  wire [NVd-1:0]     entry_vd     = ttl_table_data[VdLsb     +: NVd];
  wire [MarkerW-1:0] entry_marker = ttl_table_data[MarkerLsb +: MarkerW];

  logic [1:0]       state       = 2'd0;
  logic [TimeW-1:0] counter     = '0;
  logic [SegW-1:0]  run_segment = '0;   // latched segment base for loop restart
  logic             stop_pending = 1'b0; // graceful-stop request; acted on at the loop terminator

  always_ff @(posedge clk) begin
    if (rst) begin
      // Synchronous reset: stop and rewind to a safe idle state.
      running             <= 1'b0;
      dac_triggers        <= '0;
      dac_restart         <= 1'b0;
      ttl_output_timed_en <= 1'b0;
      ttl_table_addr_rd   <= '0;
      stop_pending        <= 1'b0;
      state               <= 2'd0;
    end else begin
      dac_restart <= 1'b0;   // default low; pulsed for one cycle only on loop
      // Latch stop until the current iteration reaches its loop terminator.
      // Preserve the outputs when playback stops.
      if (stop) stop_pending <= 1'b1;
      case (state)
        // Wait for start.
        2'd0: begin
          if (start) begin
            run_segment       <= start_segment;
            ttl_table_addr_rd <= {start_segment, {AddrW{1'b0}}};  // segment base
            counter           <= 'd1;
            running           <= 1'b1;
            stop_pending      <= 1'b0;   // a fresh run clears any stale stop request
            state             <= 2'd1;
          end
        end
        // Settle the read address, then fire the first all-DAC trigger.
        2'd1: begin
          if (counter == 0) begin
            // Counter expiration and the output register consume two cycles.
            counter      <= TimeW'(STARTUP_DELAY_CYCLES - 2);
            dac_triggers <= '1;      // first step triggers all DACs
            state        <= 2'd2;
          end else begin
            counter <= counter - 1'b1;
          end
        end
        // Apply the configured startup offset before the first TTL value.
        2'd2: begin
          dac_triggers <= '0;
          if (counter == 0) begin
            counter             <= entry_time - 1'b1;  // load takes 1 cycle
            ttl_output_timed_en <= 1'b1;
            ttl_output_timed    <= entry_ttl;
            state               <= 2'd3;
          end else begin
            counter <= counter - 1'b1;
          end
        end
        // Replay timed steps; at each boundary act on the (preloaded) marker.
        2'd3: begin
          if (counter == 0) begin
            case (entry_marker[1:0])
              2'b01: begin  // continue: normal timed step
                counter             <= entry_time - 1'b1;
                ttl_output_timed_en <= 1'b1;
                ttl_output_timed    <= entry_ttl;
                dac_triggers        <= entry_vd;
              end
              2'b10: begin  // loop terminator: the decision point
                if (stop_pending) begin
                  // Hold the final state instead of starting another iteration.
                  running      <= 1'b0;
                  stop_pending <= 1'b0;
                  state        <= 2'd0;
                end else begin
                  // Rewind to segment base and re-arm the DACs.
                  ttl_table_addr_rd <= {run_segment, {AddrW{1'b0}}};
                  // Allow the registered restart pulse and BRAM read to settle
                  // before issuing the first DAC trigger of the next iteration.
                  counter           <= 'd4;
                  dac_restart       <= 1'b1;
                  state             <= 2'd1;
                end
              end
              default: begin  // 2'b00 stop; 2'b11 reserved branch hook -> stop
                running      <= 1'b0;
                stop_pending <= 1'b0;
                state        <= 2'd0;
              end
            endcase
          end else begin
            ttl_output_timed_en <= 1'b0;
            dac_triggers        <= '0;
            // Preload the next line 3 cycles ahead of the boundary.
            if (counter == 'd3) ttl_table_addr_rd <= ttl_table_addr_rd + 1'b1;
            counter <= counter - 1'b1;
          end
        end
        default: ;
      endcase
    end
  end

endmodule
