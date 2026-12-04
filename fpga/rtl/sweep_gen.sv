// Frequency sweep: linear and logarithmic.
//
// An 80-bit accumulator x runs from START to STOP (both 48-bit codes,
// extended with 32 fractional bits in the accumulator) by STEP per clock,
// then dwells HOLD_STOP clocks, returns to START (by RSTEP or
// in a jump if RSTEP = 0), dwells HOLD_START clocks and repeats
// (continuous mode) or stops at START (single).
//
//   linear:            code = FTW,              ftw = x[79:32]
//   logarithmic:       code = log2(FTW) * 2^42,  ftw = 2^(x[79:32] / 2^42)
//
// Direction (up/down) - from START <= STOP. Changing any sweep
// parameter (after APPLY) or trig_i restarts the sweep from START; in single
// mode a parameter change only parks at START and waits for trig_i.
//
// Marker: 1 from the start of a sweep until the frequency crosses MARK
// (ftw[47:16]); sync_o - a pulse at the start of each sweep.
module sweep_gen #(
    parameter string TABLE_FILE = "exp2_table_1024.mem"
) (
    input  logic        clk,
    input  logic [1:0]  mode_i,        // 0 off, 1 lin., 2 log.
    input  logic        single_i,      // 1 - one sweep per trig_i
    input  logic [47:0] start_i,
    input  logic [47:0] stop_i,
    input  logic [63:0] step_i,        // forward step magnitude, 2^-32 code per clock
    input  logic [63:0] rstep_i,       // return step magnitude, 0 - jump
    input  logic [31:0] hold_stop_i,   // clocks at STOP
    input  logic [31:0] hold_start_i,  // clocks at START
    input  logic [31:0] mark_i,        // marker threshold, ftw[47:16]
    input  logic        trig_i,        // pulse: start / restart
    input  logic [47:0] ftw_i,         // frequency without sweep
    output logic [47:0] ftw_o,
    output logic        running_o,     // sweep running (not waiting for a trigger)
    output logic        marker_o,
    output logic        sync_o
);

    localparam logic [1:0] M_OFF = 2'd0, M_LIN = 2'd1, M_LOG = 2'd2;

    // ---- restart on a parameter change --------------------------------------
    logic [295:0] cfg, cfg_q = '0;
    assign cfg = {mode_i, single_i, 5'd0, start_i, stop_i, step_i, rstep_i,
                  hold_stop_i, hold_start_i};
    // chg delayed by a clock: span/d0 have time to compute (2 clocks from the inputs)
    logic chg0 = 1'b0, chg = 1'b0, trig_q = 1'b0;
    always_ff @(posedge clk) begin
        cfg_q  <= cfg;
        chg0   <= (cfg != cfg_q);
        chg    <= chg0;
        trig_q <= trig_i;
    end

    // ---- state machine ------------------------------------------------------
    // End of a segment without a comparison in the loop: d = (remaining to target) - step - 1,
    // every clock d -= step, x +/- step; d < 0 <=> x + step reached the target.
    typedef enum logic [2:0] {S_IDLE, S_RUN, S_HOLD_E, S_BACK, S_HOLD_S} state_t;
    state_t st = S_IDLE;

    logic [79:0] x = '0;
    logic [79:0] xs, xe;
    assign xs = {start_i, 32'd0};
    assign xe = {stop_i, 32'd0};
    logic up = 1'b1;
    logic [31:0] cnt = '0;

    logic [79:0]        span = '0;                  // |xe − xs|
    logic signed [81:0] d0_f = '0, d0_b = '0;       // span - step - 1
    logic [80:0]        sf = '0, sb = '0;           // +/-step (two's complement, 81 bits)
    logic signed [81:0] d = '0;
    always_ff @(posedge clk) begin
        up   <= (stop_i >= start_i);
        span <= (stop_i >= start_i) ? xe - xs : xs - xe;
        d0_f <= signed'({2'b0, span}) - signed'({18'd0, step_i}) - 82'sd1;
        d0_b <= signed'({2'b0, span}) - signed'({18'd0, rstep_i}) - 82'sd1;
        sf   <= up ? {17'd0, step_i}  : -{17'd0, step_i};
        sb   <= up ? -{17'd0, rstep_i} : {17'd0, rstep_i};
    end

    logic sync_r = 1'b0;
    always_ff @(posedge clk) begin
        sync_r <= 1'b0;
        if (mode_i == M_OFF) begin
            st <= S_IDLE;
            x  <= xs;
        end else if (chg || trig_q) begin
            x   <= xs;
            d   <= d0_f;
            cnt <= '0;
            if (single_i && !trig_q) st <= S_IDLE;
            else begin st <= S_RUN; sync_r <= 1'b1; end
        end else begin
            unique case (st)
                S_IDLE: x <= xs;
                S_RUN:
                    if (d[81]) begin x <= xe; cnt <= '0; st <= S_HOLD_E; end
                    else begin
                        x <= 80'({1'b0, x} + sf);
                        d <= d - signed'({18'd0, step_i});
                    end
                S_HOLD_E: begin
                    cnt <= cnt + 32'd1;
                    d   <= d0_b;
                    if (cnt >= hold_stop_i) begin
                        cnt <= '0;
                        if (rstep_i == '0) begin x <= xs; st <= S_HOLD_S; end
                        else                     st <= S_BACK;
                    end
                end
                S_BACK:
                    if (d[81]) begin x <= xs; cnt <= '0; st <= S_HOLD_S; end
                    else begin
                        x <= 80'({1'b0, x} + sb);
                        d <= d - signed'({18'd0, rstep_i});
                    end
                S_HOLD_S: begin
                    cnt <= cnt + 32'd1;
                    d   <= d0_f;
                    if (cnt >= hold_start_i) begin
                        cnt <= '0;
                        if (single_i) st <= S_IDLE;
                        else begin st <= S_RUN; sync_r <= 1'b1; end
                    end
                end
                default: st <= S_IDLE;
            endcase
        end
    end

    // ---- exp2: 2^(L / 2^42), L = x[79:32] -----------------------------------
    // table 2^(i/1024), i = L[41:32], + linear interpolation over L[31:14]
    (* rom_style = "block" *) logic [61:0] rom [0:1023];
    initial $readmemh(TABLE_FILE, rom);

    logic [47:0] l1;
    logic [5:0]  n [7];
    logic [17:0] fr [3];
    logic [61:0] q2, q3;
    logic [35:0] t [4:6];
    (* use_dsp = "yes" *) logic [43:0] p4;
    logic [43:0] p5, p6;
    logic [36:0] m7;
    logic [83:0] sh8;
    logic [47:0] lin [9];
    logic [47:0] ftw_log;

    always_ff @(posedge clk) begin
        // c1
        l1    <= x[79:32];
        // c2: table address
        q2    <= rom[l1[41:32]];
        n[0]  <= l1[47:42];
        fr[0] <= l1[31:14];
        // c3
        q3    <= q2;
        n[1]  <= n[0];   fr[1] <= fr[0];
        // c4..c6: D·fr
        p4    <= q3[61:36] * fr[1];
        t[4]  <= q3[35:0];
        n[2]  <= n[1];
        p5    <= p4;          t[5] <= t[4];   n[3] <= n[2];
        p6    <= p5;          t[6] <= t[5];   n[4] <= n[3];
        // c7: mantissa 1.35
        m7    <= {1'b0, t[6]} + 37'(p6 >> 18);
        n[5]  <= n[4];
        // c8: shift by 0..7 (low exponent bits), then c9 - by 8*(0..5)
        sh8   <= 84'(m7) << n[5][2:0];
        n[6]  <= n[5];
        ftw_log <= 48'((sh8 << {n[6][5:3], 3'd0}) >> 35);
    end

    // linear - with the same delay (ftw_log: c9)
    always_ff @(posedge clk) begin
        lin[0] <= x[79:32];
        for (int i = 1; i < 9; i++) lin[i] <= lin[i-1];
    end

    logic [1:0] mode_d [10];
    always_ff @(posedge clk) begin
        mode_d[0] <= mode_i;
        for (int i = 1; i < 10; i++) mode_d[i] <= mode_d[i-1];
    end

    // ---- output -------------------------------------------------------------
    logic sync_d [10];
    logic up_d = 1'b1;
    always_ff @(posedge clk) begin
        sync_d[0] <= sync_r;
        for (int i = 1; i < 10; i++) sync_d[i] <= sync_d[i-1];
        up_d <= up;
        unique case (mode_d[9])
            M_LIN:   ftw_o <= lin[8];
            M_LOG:   ftw_o <= ftw_log;
            default: ftw_o <= ftw_i;
        endcase
        sync_o    <= sync_d[9];
        running_o <= (mode_i != M_OFF) && (st != S_IDLE);
        marker_o  <= (mode_d[9] != M_OFF) &&
                     (up_d ? (ftw_o[47:16] < mark_i) : (ftw_o[47:16] > mark_i));
    end

endmodule
