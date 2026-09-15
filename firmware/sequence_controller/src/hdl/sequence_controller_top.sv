`timescale 1ns / 1ps

// Top module of a experiment sequencer.
module sequence_controller_top #(
    parameter int unsigned NDigital = 32,   // TTL output channels
    parameter int unsigned NDac     = 12,   // AD5542 analog channels
    parameter int unsigned NSegment = 6     // independent sequence segments
) (
    // FrontPanel host interface.
    input  wire  [4:0]  okUH,
    output wire  [2:0]  okHU,
    inout  wire  [31:0] okUHU,
    inout  wire         okAA,

    input  wire         sys_clkp,
    input  wire         sys_clkn,

    output wire  [7:0]  led,

    output wire [NDigital-1:0] dout,
    output wire [NDac-1:0]     aoutCS,
    output wire [NDac-1:0]     aoutSCLK,
    output wire [NDac-1:0]     aoutDIN
);

  // Protocol widths and table geometry.
  localparam int unsigned TimeW    = 28;
  localparam int unsigned MarkerW  = 4;

  localparam int unsigned TtlDepth = 512;
  localparam int unsigned TtlAddrW = (TtlDepth <= 1) ? 1 : $clog2(TtlDepth);
  localparam int unsigned TtlDataW = 108;                     // ttl_table BRAM width

  localparam int unsigned DacDepth = 1024;
  localparam int unsigned DacAddrW = (DacDepth <= 1) ? 1 : $clog2(DacDepth);
  localparam int unsigned DacCodeW = 16;                      // AD5542 sample width
  localparam int unsigned DacTableW = 32;                     // dac_table BRAM width (immediate/ramp word)

  // Segment select: tables are NSegment deep-stacked; full address = {segment, per_seg_addr}.
  localparam int unsigned SegW         = (NSegment <= 1) ? 1 : $clog2(NSegment);
  localparam int unsigned TtlFullAddrW = TtlAddrW + SegW;
  localparam int unsigned DacFullAddrW = DacAddrW + SegW;

  // TTL timed-entry payload width: { marker, vd, ttl, time }. Must fit TtlDataW.
  localparam int unsigned FieldW = MarkerW + NDac + NDigital + TimeW;

  localparam int unsigned IdxW = (NDac <= 1) ? 1 : $clog2(NDac);

  localparam logic [7:0] OpcStart         = 8'd1;
  localparam logic [7:0] OpcTtlTable      = 8'd2;
  localparam logic [7:0] OpcTtlStatic     = 8'd3;
  localparam logic [7:0] OpcDacTimedBase  = 8'd4;
  localparam logic [7:0] OpcDacStaticBase = 8'(4 + NDac);
  localparam logic [7:0] OpcReset         = 8'(4 + 2*NDac);      // host reset/soft-start (28 @ NDac=12)
  localparam logic [7:0] OpcStop          = 8'(4 + 2*NDac + 1);  // graceful stop of a run (29)

  // System clock.
  wire sys_clk;
  IBUFGDS osc_clk (
      .O (sys_clk),
      .I (sys_clkp),
      .IB(sys_clkn)
  );

  // Hold power-on reset for 1,024 system-clock cycles after configuration.
  // Host reset reaches the sequencers but leaves command decoding active.
  logic [10:0] por_cnt = '0;
  always_ff @(posedge sys_clk) if (!por_cnt[10]) por_cnt <= por_cnt + 1'b1;
  wire  por = ~por_cnt[10];
  logic host_rst = 1'b0;             // pulsed by the OpcReset command
  wire  rst_seq  = por | host_rst;   // to the sequencers (incl. soft-start)
  logic seq_stop = 1'b0;             // pulsed by the OpcStop command (graceful halt)

  // Sequence activity is reported through FrontPanel WireOut 0x20.
  wire  running;

  // FrontPanel host interface and asynchronous command FIFO.
  wire        okClk;
  wire [31:0] pi80_ep_dataout;
  wire        pi80_ep_write;

  frontpanel frontpanel (
      .okHU           (okHU),
      .okUH           (okUH),
      .okUHU          (okUHU),
      .okAA           (okAA),
      .okClk          (okClk),
      .pi80_ep_dataout(pi80_ep_dataout),
      .pi80_ep_write  (pi80_ep_write),
      .wo20_ep_datain ({{31{1'b0}}, running})   // busy status WireOut: bit0 = running
  );

  wire [31:0] pipein_fifo_out;
  wire        pipein_fifo_empty;
  wire        pipein_fifo_rd_en;

  pipein_fifo pipein_fifo (
      .din   (pi80_ep_dataout),
      .wr_en (pi80_ep_write),
      .wr_clk(okClk),
      .dout  (pipein_fifo_out),
      .rd_en (pipein_fifo_rd_en),
      .rd_clk(sys_clk),
      .empty (pipein_fifo_empty)
  );

  // Restore byte order (the pipe is little-endian within each 32-bit word).
  wire [127:0] command;
  wire         command_vd;

  command_buffer command_buffer (
      .data      ({pipein_fifo_out[7:0],  pipein_fifo_out[15:8],
                   pipein_fifo_out[23:16], pipein_fifo_out[31:24]}),
      .clk       (sys_clk),
      .empty     (pipein_fifo_empty),
      .rd_en     (pipein_fifo_rd_en),
      .command   (command),
      .command_vd(command_vd)
  );

  // Command decoder and sequencer interfaces.
  logic                start             = 1'b0;
  logic [SegW-1:0]     start_segment     = '0;

  logic [TtlDataW-1:0]     ttl_table_data_wr = '0;
  logic [TtlFullAddrW-1:0] ttl_table_addr_wr = '0;   // {segment, per_seg_addr}
  logic                    ttl_table_wr_en   = 1'b0;
  logic                    ttl_static_en     = 1'b0;
  logic [NDigital-1:0]     ttl_static_data   = '0;

  wire  [NDigital-1:0] ttl_outputs;
  wire  [NDac-1:0]     dac_triggers;
  wire                 ttl_restart;   // 1-cycle pulse: re-arm DACs on a loop

  ttl_sequence_ctrl #(
      .NTtl   (NDigital),
      .NVd    (NDac),
      .TimeW  (TimeW),
      .MarkerW(MarkerW),
      .DataW  (TtlDataW),
      .AddrW  (TtlAddrW),
      .SegW   (SegW)
  ) ttl_sequence_ctrl_0 (
      .clk              (sys_clk),
      .rst              (rst_seq),
      .stop             (seq_stop),
      .start            (start),
      .start_segment    (start_segment),
      .ttl_table_data_wr(ttl_table_data_wr),
      .ttl_table_addr_wr(ttl_table_addr_wr),
      .ttl_table_wr_en  (ttl_table_wr_en),
      .ttl_static_en    (ttl_static_en),
      .ttl_static_data  (ttl_static_data),
      .ttl_outputs      (ttl_outputs),
      .dac_triggers     (dac_triggers),
      .dac_restart      (ttl_restart),
      .running          (running)
  );

  // DACs (re)start on a command Start or a loop restart from the TTL controller.
  wire dac_start = start | ttl_restart;

  // Per-DAC control buses.
  logic [NDac-1:0][DacTableW-1:0]     dac_table_data_wr = '0;
  logic [NDac-1:0][DacFullAddrW-1:0]  dac_table_addr_wr = '0;   // {segment, per_seg_addr}
  logic [NDac-1:0]                    dac_table_wr_en   = '0;
  logic [NDac-1:0]                    dac_static_en     = '0;
  logic [NDac-1:0][DacCodeW-1:0]      dac_static_data   = '0;

  genvar gi;
  generate
    for (gi = 0; gi < NDac; gi++) begin : dac_chan
      dac_sequence_ctrl #(
          .AddrW (DacAddrW),
          .SegW  (SegW),
          .TableW(DacTableW),
          .CodeW (DacCodeW)
      ) dac (
          .clk              (sys_clk),
          .rst              (rst_seq),
          .start            (dac_start),
          .start_segment    (start_segment),
          .dac_trigger      (dac_triggers[gi]),
          .running          (running),
          .dac_table_data_wr(dac_table_data_wr[gi]),
          .dac_table_addr_wr(dac_table_addr_wr[gi]),
          .dac_table_wr_en  (dac_table_wr_en[gi]),
          .dac_static_en    (dac_static_en[gi]),
          .dac_static_data  (dac_static_data[gi]),
          .sclk             (aoutSCLK[gi]),
          .cs               (aoutCS[gi]),
          .tx               (aoutDIN[gi]),
          .ldac             ()
      );
    end
  endgenerate

  // Status LEDs and outputs.
  logic [6:0] led_cmd = 7'b1111111;
  assign led[7:1] = led_cmd;
  assign led[0]   = ~running;
  assign dout     = ttl_outputs;

  // Command dispatch state machine; opcode is command[127:120].
  wire [7:0] opc = command[127:120];

  wire is_dac_timed  = (opc >= OpcDacTimedBase)  && (32'(opc) < 32'(OpcDacTimedBase) + NDac);
  wire is_dac_static = (opc >= OpcDacStaticBase) && (32'(opc) < 32'(OpcDacStaticBase) + NDac);

  wire [7:0] dac_timed_off  = opc - OpcDacTimedBase;
  wire [7:0] dac_static_off = opc - OpcDacStaticBase;
  wire [IdxW-1:0] dac_timed_idx  = dac_timed_off[IdxW-1:0];
  wire [IdxW-1:0] dac_static_idx = dac_static_off[IdxW-1:0];

  // Detect rising edge of command_vd.
  logic [2:0] cmd_valid_r = 3'd0;
  always_ff @(posedge sys_clk) cmd_valid_r <= {cmd_valid_r[1:0], command_vd};
  wire cmd_valid_rising = (cmd_valid_r[2:1] == 2'b01);

  logic       state   = 1'b0;
  logic [7:0] counter = 8'd0;

  always_ff @(posedge sys_clk) begin
    if (por) begin
      // Initialize the decoder on power-on reset.
      state           <= 1'b0;
      counter         <= 8'd0;
      start           <= 1'b0;
      host_rst        <= 1'b0;
      seq_stop        <= 1'b0;
      ttl_table_wr_en <= 1'b0;
      ttl_static_en   <= 1'b0;
      dac_table_wr_en <= '0;
      dac_static_en   <= '0;
    end else begin
      case (state)
        1'b0: begin
          if (cmd_valid_rising) begin
            counter <= 8'd0;
            state   <= 1'b1;
          end
        end
        1'b1: begin
          if (opc == OpcStart) begin
            if (counter == 8'd1) begin
              counter <= 8'd0;
              start   <= 1'b0;
              state   <= 1'b0;
            end else begin
              start         <= 1'b1;
              start_segment <= command[SegW-1:0];
              counter       <= counter + 1'b1;
            end
          end else if (opc == OpcTtlTable) begin
            if (counter == 8'd4) begin
              counter         <= 8'd0;
              ttl_table_wr_en <= 1'b0;
              state           <= 1'b0;
            end else begin
              ttl_table_data_wr <= {{(TtlDataW-FieldW){1'b0}}, command[FieldW-1:0]};
              ttl_table_addr_wr <= {command[FieldW + TtlAddrW +: SegW],
                                    command[FieldW +: TtlAddrW]};
              ttl_table_wr_en   <= 1'b1;
              counter           <= counter + 1'b1;
            end
          end else if (opc == OpcTtlStatic) begin
            if (counter == 8'd1) begin
              counter       <= 8'd0;
              ttl_static_en <= 1'b0;
              state         <= 1'b0;
            end else begin
              ttl_static_en   <= 1'b1;
              ttl_static_data <= command[NDigital-1:0];
              counter         <= counter + 1'b1;
            end
          end else if (is_dac_timed) begin
            if (counter == 8'd4) begin
              counter                          <= 8'd0;
              dac_table_wr_en[dac_timed_idx]   <= 1'b0;
              state                            <= 1'b0;
            end else begin
              dac_table_data_wr[dac_timed_idx] <= command[DacTableW-1:0];
              dac_table_addr_wr[dac_timed_idx] <= {command[DacTableW + DacAddrW +: SegW],
                                                   command[DacTableW +: DacAddrW]};
              dac_table_wr_en[dac_timed_idx]   <= 1'b1;
              counter                          <= counter + 1'b1;
            end
          end else if (is_dac_static) begin
            if (counter == 8'd1) begin
              counter                        <= 8'd0;
              dac_static_en[dac_static_idx]  <= 1'b0;
              state                          <= 1'b0;
            end else begin
              dac_static_en[dac_static_idx]   <= 1'b1;
              dac_static_data[dac_static_idx] <= command[DacCodeW-1:0];
              counter                         <= counter + 1'b1;
            end
          end else if (opc == OpcReset) begin
            // Reset the sequencers and queue DAC mid-scale updates.
            if (counter == 8'd3) begin
              counter  <= 8'd0;
              host_rst <= 1'b0;
              state    <= 1'b0;
            end else begin
              host_rst <= 1'b1;
              counter  <= counter + 1'b1;
            end
          end else if (opc == OpcStop) begin
            // Request a stop at the end of the current loop iteration.
            if (counter == 8'd3) begin
              counter  <= 8'd0;
              seq_stop <= 1'b0;
              state    <= 1'b0;
            end else begin
              seq_stop <= 1'b1;
              counter  <= counter + 1'b1;
            end
          end else begin
            state <= 1'b0;
          end
        end
        default: state <= 1'b0;
      endcase
    end
  end

endmodule
