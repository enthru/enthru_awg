// DAC904 interface: output registers in the IOB + clock forwarding through an ODDR.
//
// The DAC clock is driven INVERTED (ODDR D1=0, D2=1): data changes
// on the clk rising edge inside the FPGA, and the DAC latches it on its own rising edge, which
// falls on the clk falling edge. This gives about half a period (4.07 ns) for
// setup (tS = 1.0 ns) and hold (tH = 1.5 ns) including wire skew.
//
// The DAC904 takes straight binary, so the two's complement input
// is converted by inverting the MSB.
//
// CLK_OUT = 0 - data only (the second DAC is clocked from the same clock pin).
module dac904_if #(
    parameter bit CLK_OUT = 1
) (
    input  logic               clk,        // data clock
    input  logic               clk_dac,    // clock for the ODDR (may be shifted)
    input  logic signed [13:0] sample_i,   // two's complement
    output logic [13:0]        dac_dat_o,  // straight binary -> pins
    output logic               dac_clk_o
);

    (* IOB = "TRUE" *) logic [13:0] dat_q = 14'h2000;

    always_ff @(posedge clk)
        dat_q <= {~sample_i[13], sample_i[12:0]};

    assign dac_dat_o = dat_q;

    if (CLK_OUT) begin : g_clk
    ODDR #(
        .DDR_CLK_EDGE("OPPOSITE_EDGE"),
        .INIT        (1'b0),
        .SRTYPE      ("SYNC")
    ) u_clk_fwd (
        .Q (dac_clk_o),
        .C (clk_dac),
        .CE(1'b1),
        .D1(1'b0),   // on the clk rising edge -> low level
        .D2(1'b1),   // on the clk falling edge -> high: the DAC clock rising edge
        .R (1'b0),
        .S (1'b0)
    );
    end else begin : g_noclk
        assign dac_clk_o = 1'b0;
    end

endmodule
