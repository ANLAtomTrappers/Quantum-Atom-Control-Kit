`timescale 1ns / 1ps

// AD5542 SPI driver for a 200 MHz system clock.
// A 50 MHz state machine generates the 25 MHz serial clock.
module ad5542_driver (
    input  logic        clk,       // 200 MHz system clock
    input  logic [15:0] data,      // TX data
    input  logic        send_en,   // send-enable pulse
    output logic        sclk = 1'b0,
    output logic        cs   = 1'b1,
    output logic        tx   = 1'b0,
    output logic        ldac = 1'b1,
    output logic        busy = 1'b0
);

  // Generate 50 MHz from 200 MHz.
  logic clk_50 = 1'b0;
  logic divider_counter = 1'b0;
  always_ff @(posedge clk) begin
    if (divider_counter == 1'b1) begin
      divider_counter <= 1'b0;
      clk_50          <= ~clk_50;
    end else begin
      divider_counter <= divider_counter + 1'b1;
    end
  end

  // Stretch the send_en pulse so the 50 MHz domain reliably samples it.
  logic [1:0] send_en_r;
  always_ff @(posedge clk) send_en_r <= {send_en_r[0], send_en};
  wire send_en_rising = (send_en_r == 2'b01);

  logic [3:0] enable_counter = 4'd0;
  logic       enable_status  = 1'b0;
  logic       send_en_slow   = 1'b0;
  always_ff @(posedge clk) begin
    case (enable_status)
      1'b0: begin
        if (send_en_rising) begin
          send_en_slow   <= 1'b1;
          enable_status  <= 1'b1;
          enable_counter <= 4'd0;
        end
      end
      1'b1: begin
        if (enable_counter == 4'd8) begin
          send_en_slow   <= 1'b0;
          enable_counter <= 4'd0;
          enable_status  <= 1'b0;
        end else begin
          enable_counter <= enable_counter + 1'b1;
        end
      end
      default: ;
    endcase
  end

  // Synchronize the stretched enable into the 50 MHz domain.
  logic send_en_slow_sync_1 = 1'b0;
  logic send_en_slow_sync_2 = 1'b0;
  always_ff @(posedge clk_50) begin
    send_en_slow_sync_1 <= send_en_slow;
    send_en_slow_sync_2 <= send_en_slow_sync_1;
  end

  logic [4:0] digit_count = 5'd0;
  logic [2:0] status      = 3'd0;

  // AD5542 max SPI clock 25 MHz.
  always_ff @(posedge clk_50) begin
    case (status)
      // Wait for enable.
      3'd0: begin
        if (send_en_slow_sync_2) begin
          sclk        <= 1'b0;
          cs          <= 1'b0;
          tx          <= data[15];   // sampled on the first rising edge
          busy        <= 1'b1;
          digit_count <= 5'd15;
          status      <= 3'd1;
        end
      end

      3'd1: begin
        if (!sclk) begin
          sclk <= 1'b1;
          if (digit_count == 0) begin
            status <= 3'd2;
          end else begin
            digit_count <= digit_count - 1'b1;
          end
        end else begin
          sclk <= 1'b0;
          tx   <= data[4'(digit_count)];
        end
      end

      // Final negative edge.
      3'd2: begin
        sclk   <= 1'b0;
        status <= 3'd3;
      end

      // Pull CS high.
      3'd3: begin
        status <= 3'd4;
        cs     <= 1'b1;
        tx     <= 1'b0;
      end

      // LDAC setup.
      3'd4: status <= 3'd5;

      // Assert LDAC.
      3'd5: begin
        status <= 3'd6;
        ldac   <= 1'b0;
      end

      // LDAC pulse duration.
      3'd6: status <= 3'd7;

      // End of transmission.
      3'd7: begin
        status <= 3'd0;
        ldac   <= 1'b1;
        busy   <= 1'b0;
      end

      default: ;
    endcase
  end

endmodule
