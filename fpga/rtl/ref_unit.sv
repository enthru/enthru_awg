// 10 MHz reference: sigma-delta DAC to the oscillator Vc input and a reference meter.
//
// DAC: first-order sigma-delta, 24 bits, at the 122.88 MHz clock -> pin vc_o
// (J5.12) -> RC filter 2x(1 kOhm, 10 uF) -> Vc of the CVHD-950. Voltage =
// dac_i/2^24 * 3.3 V. vc_oe_o = 0 - pin in Z (nothing connected to Vc).
//
// Meter (the loop is in software): the reference (J4.15) is synchronized by two
// flip-flops, its edges are divided by 250 (40 kHz). A local clock counter
// modulo 3072 (122.88 MHz / 3072 = 40 kHz). At every reference tick the
// phase e = counter - 1536 is taken (-1536...1535 clocks, 1 clock = 8.14 ns).
// Every gate_i reference ticks (default 4000 = 0.1 s) the following are latched:
//   nclk_o  - clocks from the start to the end of the window (exactly 3072*gate when matched),
//   phsum_o - sum of e over the window (average phase = phsum/gate, resolution better than a clock:
//             the reference edges are asynchronous to the clock),
//   seq_o   - window number (+1 for each).
// ref_ok_o - reference present: edges arrived within the last ~1.6 us (16 periods).
module ref_unit (
    input  logic        clk,
    input  logic        rstn,
    input  logic [23:0] dac_i,
    input  logic [15:0] gate_i,       // 40 kHz ticks per window (0 - same as 1)
    input  logic        ref_i,        // pin, asynchronous
    output logic        vc_o,
    output logic [31:0] nclk_o,
    output logic signed [31:0] phsum_o,
    output logic [15:0] seq_o,
    output logic        ref_ok_o
);

    // --- ΣΔ ------------------------------------------------------------------
    logic [24:0] acc = '0;
    always_ff @(posedge clk) begin
        acc  <= {1'b0, acc[23:0]} + {1'b0, dac_i};
        vc_o <= acc[24];                              // carry = 1
    end

    // --- reference -------------------------------------------------------------
    (* ASYNC_REG = "TRUE" *) logic [1:0] rs = '0;
    logic r_q = 1'b0, redge;
    always_ff @(posedge clk) begin
        rs  <= {rs[0], ref_i};
        r_q <= rs[1];
    end
    assign redge = rs[1] && !r_q;

    logic [7:0]  rdiv = '0;           // /250
    logic        tick;
    logic [11:0] lcnt = '0;           // local /3072
    logic [7:0]  quiet = '0;          // clocks without a reference edge
    assign tick = redge && (rdiv == 8'd249);

    logic [15:0] gcnt = '0;
    logic [31:0] ncnt = '0;
    logic signed [31:0] psum = '0;
    logic signed [12:0] e;
    assign e = $signed({1'b0, lcnt}) - 13'sd1536;

    always_ff @(posedge clk) begin
        lcnt <= (lcnt == 12'd3071) ? 12'd0 : lcnt + 12'd1;
        if (redge) rdiv <= (rdiv == 8'd249) ? 8'd0 : rdiv + 8'd1;
        quiet    <= redge ? 8'd0 : (quiet == 8'hFF ? quiet : quiet + 8'd1);
        ref_ok_o <= (quiet < 8'd200);
        ncnt <= ncnt + 32'd1;
        if (!rstn) begin
            gcnt <= '0;  psum <= '0;  seq_o <= '0;  ncnt <= '0;
            nclk_o <= '0;  phsum_o <= '0;
        end else if (tick) begin
            if (gcnt + 16'd1 >= gate_i) begin        // end of the window
                nclk_o  <= ncnt + 32'd1;             // this clock is the last in the window
                phsum_o <= psum + 32'(e);
                seq_o   <= seq_o + 16'd1;
                ncnt    <= '0;
                psum    <= '0;
                gcnt    <= '0;
            end else begin
                psum <= psum + 32'(e);
                gcnt <= gcnt + 16'd1;
            end
        end
    end

endmodule
