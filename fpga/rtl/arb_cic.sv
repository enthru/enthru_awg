// Arb sample rate conversion for the z010 profile (no DSPs for the polyphase
// arb_resamp): 5th-order CIC interpolator with factor R = 2^k,
// k = 1...16, multiplier-free.
//
// Input - samples at fs/R, output - fs. Interface as in arb_resamp:
// STEP = 2^32/R (= Fin/fs*2^32, the software writes powers of two only;
// R is taken from the most significant set bit of STEP), strobe adv_o - take
// the next sample, the sample arrives on the next clock.
//
// Hogenauer: 5 combs (M = 1) at the input rate -> zero insertion ->
// 5 integrators at fs. Gain R^4 = 2^(4k) - an exact shift. Arithmetic
// modulo 2^W, W = 16 + 4*16 = 80: the result is exact (integrator
// overflows cancel out) as long as the state is cleared on a k change.
// Response relative to the input rate: [sin(pi*nu)/(R*sin(pi*nu/R))]^5 - the passband droop
// is compensated by the software when resampling the file (cicresamp.py), images
// with a x4 frequency margin (passband <= 0.1 of the input rate) are below -95 dB.
//
// Two channels (I, Q). bypass_i: adv_o = 1, y = x (one clock later).
// hold_i (the player waits for a trigger) and a k change: the state is cleared,
// the first adv comes in the first clock after release.
module arb_cic #(
    parameter int N     = 5,
    parameter int K_MAX = 16
) (
    input  logic               clk,
    input  logic               bypass_i,
    input  logic               hold_i,
    input  logic [31:0]        step_i,
    output logic               adv_o,
    input  logic signed [15:0] xi_i,          // sample one clock after adv_o
    input  logic signed [15:0] xq_i,
    output logic signed [15:0] yi_o,
    output logic signed [15:0] yq_o
);

    localparam int W  = 16 + (N - 1) * K_MAX;   // integrators
    localparam int CW = 16 + N;                  // combs

    // --- k from the most significant bit of STEP ---------------------------------
    // STEP = 2^(32-k): bit 31 -> k = 1, bit 16 -> k = 16; lower - k = K_MAX.
    // STEP is registered; the mask R-1 and k come from the register (short paths):
    // mask[j] = 1 if STEP[31:32-j] has no set bits (j < k).
    logic [31:0] step_q = 32'h8000_0000;
    logic [4:0]  k_new, k = 5'd1;
    logic [15:0] mask_new;
    logic        chg;                                // STEP changed - reset
    always_comb begin
        k_new = 5'(K_MAX);
        for (int b = 32 - K_MAX; b < 32; b++)
            if (step_q[b]) k_new = 5'(32 - b);
        mask_new[0] = 1'b1;
        for (int j = 1; j < 16; j++)
            mask_new[j] = (step_q[31 -: 16] >> (16 - j)) == 16'd0;
    end
    assign chg = (step_i != step_q);

    // clr (one clock later) clears the combs and integrators; the counter after
    // hold / a STEP change = all ones: adv in the very first clock
    logic clr = 1'b1;
    logic [15:0] mask = 16'd1, cnt = '1;
    logic        adv = 1'b0;
    always_ff @(posedge clk) begin
        step_q <= step_i;
        k      <= k_new;
        mask   <= mask_new;
        clr    <= bypass_i || hold_i || chg;
        if (bypass_i) begin
            adv <= 1'b1;  cnt <= '0;
        end else if (hold_i || chg) begin
            adv <= 1'b0;  cnt <= '1;
        end else begin
            cnt <= (cnt + 16'd1) & mask;
            adv <= ((cnt + 16'd1) & mask) == 16'd0;
        end
    end
    assign adv_o = adv;

    // --- combs: one stage per clock, the sample arrives one clock after adv ----
    logic              v [N+1];                  // v[i]: stage i has a sample at its input
    logic signed [CW-1:0] ci [N+1], cq [N+1];
    logic              adv1 = 1'b0;
    always_ff @(posedge clk) adv1 <= adv && !bypass_i;
    assign v[0]  = adv1;
    assign ci[0] = CW'(xi_i);
    assign cq[0] = CW'(xq_i);

    for (genvar s = 0; s < N; s++) begin : g_comb
        logic vr = 1'b0;
        logic signed [CW-1:0] ri = '0, rq = '0, di = '0, dq = '0;   // output, delay
        always_ff @(posedge clk) begin
            if (clr) begin
                vr <= 1'b0;  ri <= '0;  rq <= '0;  di <= '0;  dq <= '0;
            end else begin
                vr <= v[s];
                if (v[s]) begin
                    ri <= ci[s] - di;  di <= ci[s];
                    rq <= cq[s] - dq;  dq <= cq[s];
                end
            end
        end
        assign v[s+1]  = vr;
        assign ci[s+1] = ri;
        assign cq[s+1] = rq;
    end

    // --- zero insertion and integrators at fs ----------------------------------
    logic signed [W-1:0] ii [N+1], iq [N+1];
    assign ii[0] = v[N] ? W'(ci[N]) : '0;
    assign iq[0] = v[N] ? W'(cq[N]) : '0;
    for (genvar s = 0; s < N; s++) begin : g_int
        logic signed [W-1:0] ai = '0, aq = '0;
        always_ff @(posedge clk)
            if (clr) begin
                ai <= '0;  aq <= '0;
            end else begin
                ai <= ai + ii[s];
                aq <= aq + iq[s];
            end
        assign ii[s+1] = ai;
        assign iq[s+1] = aq;
    end

    // --- division by 2^(4k): a two-clock shift (by 16*k[4:2], then 4*k[1:0]) ----
    logic signed [W-1:0] si1, sq1;
    logic signed [W-1:0] si2, sq2;
    logic [1:0]          klo;
    always_ff @(posedge clk) begin
        si1 <= ii[N] >>> (16 * k[4:2]);
        sq1 <= iq[N] >>> (16 * k[4:2]);
        klo <= k[1:0];
        si2 <= si1 >>> (4 * klo);
        sq2 <= sq1 >>> (4 * klo);
        yi_o <= bypass_i ? xi_i : si2[15:0];
        yq_o <= bypass_i ? xq_i : sq2[15:0];
    end

endmodule
