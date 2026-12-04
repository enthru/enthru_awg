// DAC clock with a phase shift: MMCM with dynamic fine phase shift.
//
// clk (122.88) -> MMCM (VCO 983.04 MHz) -> clk_dac_o (122.88, shifted)
// Shift step = 1/56 of the VCO period = 18.16 ps, a full turn = STEPS steps.
// target_i sets the desired position 0..STEPS-1, the controller steps
// forward (wrapping) until it matches. Position 0 - right after lock.
module dac_clk_phase #(
    parameter int STEPS = 448            // 8 (divider) * 56
) (
    input  logic       clk,
    input  logic [8:0] target_i,
    output logic       clk_dac_o,
    output logic [8:0] pos_o,
    output logic       locked_o
);

    logic clkfb, clkfb_buf, clk_ps;
    logic psen = 1'b0, psdone, locked;

    MMCME2_ADV #(
        .BANDWIDTH           ("OPTIMIZED"),
        .CLKIN1_PERIOD       (8.138),
        .DIVCLK_DIVIDE       (1),
        .CLKFBOUT_MULT_F     (8.000),
        .CLKOUT0_DIVIDE_F    (8.000),
        .CLKOUT0_USE_FINE_PS ("TRUE"),
        .COMPENSATION        ("ZHOLD")
    ) u_mmcm (
        .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1),
        .CLKFBIN(clkfb_buf), .CLKFBOUT(clkfb), .CLKFBOUTB(),
        .CLKOUT0(clk_ps), .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(),
        .CLKOUT2(), .CLKOUT2B(), .CLKOUT3(), .CLKOUT3B(),
        .CLKOUT4(), .CLKOUT5(), .CLKOUT6(),
        .LOCKED(locked), .CLKINSTOPPED(), .CLKFBSTOPPED(),
        .PWRDWN(1'b0), .RST(1'b0),
        .PSCLK(clk), .PSEN(psen), .PSINCDEC(1'b1), .PSDONE(psdone),
        .DADDR(7'd0), .DCLK(1'b0), .DEN(1'b0), .DI(16'd0), .DWE(1'b0),
        .DO(), .DRDY()
    );

    BUFG u_fb  (.I(clkfb),  .O(clkfb_buf));
    BUFG u_out (.I(clk_ps), .O(clk_dac_o));

    // --- controller ------------------------------------------------------------
    logic [8:0] pos  = '0;
    logic       busy = 1'b0;
    logic [8:0] tgt;
    always_ff @(posedge clk) begin
        tgt  <= (target_i >= 9'(STEPS)) ? 9'(STEPS - 1) : target_i;
        psen <= 1'b0;
        if (!locked) begin
            pos  <= '0;
            busy <= 1'b0;
        end else if (busy) begin
            if (psdone) begin
                busy <= 1'b0;
                pos  <= (pos == 9'(STEPS - 1)) ? 9'd0 : pos + 9'd1;
            end
        end else if (pos != tgt) begin
            psen <= 1'b1;
            busy <= 1'b1;
        end
    end

    assign pos_o    = pos;
    assign locked_o = locked;

endmodule
