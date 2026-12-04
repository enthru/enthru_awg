// Channel 2 (simplified path): DDS with modulation and burst, couplings with CH1.
//
// Modes (mode_i):
//   0 DDS   - own accumulator (FTW2 - with its own sweep in awg_top), waveforms sine /
//             square / triangle / saw / noise / DC; own AM/FM/PM/FSK/PSK/PWM
//             (mod_src) and burst (shared trigger). The phase is reset together with CH1
//             (CTRL phase reset): at equal frequencies the channels are coherent.
//   1 TRACK - CH1 phase (with sweep, FM, PM, burst) + POFF2 (+ own PM);
//             own waveform, own AM.
//   2 COPY  - CH1 waveform after AM (before inv-sinc), own level and offset:
//             AMPL2 < 0 - inverted (differential output). Own AM has no effect.
//   3 ARB   - the second sample of an Arb pair (Q or the right channel), CH1 outputs the first
//             (I or left) without upconversion; own AM applies.
//
// Square and saw without BLEP. Inv-sinc - the same coefficients as CH1. Modulation,
// burst and the output stage replicate dds_core: with equal parameters (CH1 BLEP
// off) sample_o matches dds_core.sample_o bit for bit (tb_ch2).
//
// Input timing (T - the clock at which dds_core.y_am holds the sample):
//   ph_i    - CH1 phase (dds_core.ph) at clock T-14;
//   x_i     - dds_core.y_am at clock T, gate_i - "CH1 packet running" for the same sample;
//   arb_q_i - the Q sample at clock T-3 (like arb_i of dds_core).
module ch2_core (
    input  logic               clk,
    input  logic               enable_i,
    input  logic               phase_rst_i,  // shared with CH1
    input  logic [1:0]         mode_i,
    input  logic [47:0]        ftw_i,
    input  logic [31:0]        poff_i,
    input  logic [2:0]         wave_i,       // CH1 WAVE codes: 0..5
    input  logic [31:0]        duty_i,
    input  logic signed [15:0] ampl_i,
    input  logic signed [15:0] offs_i,
    input  logic [2:0]         mod_type_i,   // as in dds_core: 0 off, 1 AM, 2 FM, 3 PM, 4 PWM
    input  logic [2:0]         mod_shape_i,
    input  logic [47:0]        mod_ftw_i,
    input  logic signed [31:0] mod_dev_i,
    input  logic signed [15:0] mod_amc_i,
    input  logic               bst_en_i,
    input  logic               bst_gated_i,
    input  logic [31:0]        bst_ncyc_i,
    input  logic               bst_trig_i,
    input  logic               bst_stop_i,
    input  logic               gate_i,       // external input level (gated)
    input  logic [8:0][17:0]   invs_c_i,
    input  logic [31:0]        ph_i,
    input  logic signed [15:0] x_i,
    input  logic               ch1_gate_i,
    input  logic signed [15:0] arb_q_i,
    output logic               bst_run_o,
    output logic               ph_msb_o,     // phase MSB (clock T-13)
    output logic signed [13:0] sample_o,
    output logic               clip_o
);

    localparam logic [1:0] M_DDS = 2'd0, M_TRACK = 2'd1, M_COPY = 2'd2, M_ARB = 2'd3;

    localparam logic [2:0] WAVE_SINE   = 3'd0;
    localparam logic [2:0] WAVE_SQUARE = 3'd1;
    localparam logic [2:0] WAVE_TRI    = 3'd2;
    localparam logic [2:0] WAVE_SAW    = 3'd3;
    localparam logic [2:0] WAVE_NOISE  = 3'd4;
    localparam logic [2:0] WAVE_DC     = 3'd5;

    localparam logic [2:0] MOD_AM  = 3'd1;
    localparam logic [2:0] MOD_FM  = 3'd2;
    localparam logic [2:0] MOD_PM  = 3'd3;
    localparam logic [2:0] MOD_PWM = 3'd4;

    // --- modulation: mt = m * DEV >> 15 (as in dds_core) -----------------------
    logic signed [16:0] m;
    mod_src u_mod (.clk, .phase_rst_i, .ftw_i(mod_ftw_i), .shape_i(mod_shape_i), .m_o(m));

    logic signed [48:0] mp1 = '0, mp2 = '0;
    logic signed [33:0] mt  = '0;
    always_ff @(posedge clk) begin
        mp1 <= m * mod_dev_i;
        mp2 <= mp1;
        mt  <= 34'(mp2 >>> 15);
    end

    logic [47:0]        ftw_m  = '0;
    logic [31:0]        pm_t   = '0;
    logic [31:0]        duty_m = 32'h8000_0000;
    logic signed [35:0] duty_s;
    assign duty_s = 36'(signed'({1'b0, duty_i})) + (36'(mt) <<< 1);
    always_ff @(posedge clk) begin
        ftw_m  <= ftw_i + ((mod_type_i == MOD_FM) ? {mt[31:0], 16'd0} : 48'd0);
        pm_t   <= (mod_type_i == MOD_PM) ? mt[31:0] : 32'd0;
        if (mod_type_i != MOD_PWM) duty_m <= duty_i;
        else if (duty_s < 0)       duty_m <= 32'd0;
        else if (duty_s[35:32] != 0) duty_m <= 32'hFFFF_FFFF;
        else                       duty_m <= duty_s[31:0];
    end

    // --- phase and burst (as in dds_core); q2 - at the CH1 ph clock -------------
    logic [47:0] acc = '0;
    logic [48:0] acc_n;
    assign acc_n = {1'b0, acc} + {1'b0, ftw_m};
    logic        run = 1'b0, stop_req = 1'b0, start, last;
    logic [31:0] ncnt = '0;
    assign start = bst_en_i && !run && (bst_gated_i ? gate_i : bst_trig_i);
    assign last  = (!bst_gated_i && bst_ncyc_i != 0 && ncnt == bst_ncyc_i - 32'd1) ||
                   (bst_gated_i && !gate_i) || stop_req;
    logic [31:0] q2 = '0, p2 = '0;
    always_ff @(posedge clk) begin
        if (!bst_en_i) begin
            run <= 1'b0;  stop_req <= 1'b0;  ncnt <= '0;
            acc <= phase_rst_i ? 48'd0 : acc_n[47:0];
        end else if (phase_rst_i || start) begin
            acc <= '0;  run <= 1'b1;  ncnt <= '0;  stop_req <= 1'b0;
        end else if (!run) begin
            acc <= '0;
        end else begin
            if (bst_stop_i) stop_req <= 1'b1;
            if (acc_n[48]) begin
                ncnt <= ncnt + 32'd1;
                if (last) begin
                    acc <= '0;  run <= 1'b0;  stop_req <= 1'b0;
                end else
                    acc <= acc_n[47:0];
            end else
                acc <= acc_n[47:0];
        end
        q2 <= acc[47:16] + poff_i + pm_t;
        p2 <= (mode_i == M_TRACK) ? ph_i + poff_i + pm_t : q2;   // T-13
    end
    assign bst_run_o = run && bst_en_i;
    assign ph_msb_o  = p2[31];

    // packet: run (acc clock) -> waveform select (T-2), like gd in dds_core
    localparam int GD = 12;
    logic gd [GD];
    always_ff @(posedge clk) begin
        gd[0] <= run || !bst_en_i;
        for (int i = 1; i < GD; i++) gd[i] <= gd[i-1];
    end

    // --- sine: T-6 ---------------------------------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(p2), .sample_o(sine));

    // --- naive waveforms: T-12, delayed to T-6 ----------------------------------
    logic [31:0] xs = 32'h8765_4321;   // xorshift32, own seed
    logic [31:0] xs_n;
    always_comb begin
        xs_n = xs ^ (xs << 13);
        xs_n = xs_n ^ (xs_n >> 17);
        xs_n = xs_n ^ (xs_n << 5);
    end

    logic [15:0] tri_u;
    assign tri_u = p2[31] ? ~p2[30:15] : p2[30:15];

    logic signed [15:0] nv;
    logic [31:0]        duty_d = 32'h8000_0000;   // p2 is one clock later than the phase: so is the duty
    always_ff @(posedge clk) begin
        xs <= xs_n;
        duty_d <= duty_m;
        unique case (wave_i)
            WAVE_SQUARE: nv <= (p2 < duty_d) ? 16'sd32767 : -16'sd32767;
            WAVE_TRI:    nv <= signed'(tri_u ^ 16'h8000);
            WAVE_SAW:    nv <= signed'(p2[31:16] ^ 16'h8000);
            WAVE_NOISE:  nv <= signed'(xs[15:0]);
            WAVE_DC:     nv <= 16'sd32767;
            default:     nv <= '0;
        endcase
    end

    localparam int ND = 6;   // nv (T-12) -> nd[ND-1] (T-6)
    logic signed [15:0] nd [ND];
    always_ff @(posedge clk) begin
        nd[0] <= nv;
        for (int i = 1; i < ND; i++) nd[i] <= nd[i-1];
    end

    // --- waveform select: wv (T-5) -> wd (T-4, T-3) -> sel (T-2) ----------------
    logic signed [15:0] wv, wd0, wd1, sel;
    always_ff @(posedge clk) begin
        wv  <= (wave_i == WAVE_SINE) ? sine : nd[ND-1];
        wd0 <= wv;
        wd1 <= wd0;
        if (mode_i == M_ARB)       sel <= arb_q_i;          // T-3 -> T-2
        else if (!gd[GD-1])        sel <= '0;               // outside its own packet
        else                       sel <= wd1;
    end

    // --- AM: y = sel * (AMC + mt) >> 15 (T-2 -> T), as in dds_core --------------
    logic signed [17:0] g = '0;
    logic signed [33:0] pa;
    logic signed [15:0] sel_d;
    logic               am_on = 1'b0;
    logic signed [15:0] y_am;
    always_ff @(posedge clk) begin
        g     <= 18'(mod_amc_i) + 18'(mt);
        am_on <= (mod_type_i == MOD_AM);
        pa    <= sel * g;
        sel_d <= sel;
        if (!am_on)                     y_am <= sel_d;
        else if (pa >  34'sd1073709056) y_am <=  16'sd32767;
        else if (pa < -34'sd1073709056) y_am <= -16'sd32767;
        else                            y_am <= 16'(pa >>> 15);
    end

    logic signed [15:0] x2;
    always_comb
        unique case (mode_i)
            M_COPY:  x2 = x_i;
            M_TRACK: x2 = ch1_gate_i ? y_am : 16'sd0;   // outside a CH1 burst packet - 0
            default: x2 = y_am;
        endcase

    // --- inv-sinc, amplitude, offset, saturation (as in CH1) --------------------
    logic signed [15:0] y_is;
    logic               is_clip;
    invsinc_fir u_is (.clk, .x_i(x2), .c_i(invs_c_i), .y_o(y_is), .clip_o(is_clip));

    logic signed [31:0] prod;
    logic signed [17:0] s;
    logic signed [15:0] sat;
    logic               clip;
    always_ff @(posedge clk) begin
        prod <= y_is * ampl_i;
        s    <= 18'(prod >>> 15) + 18'(offs_i);
        if (s > 18'sd32767) begin
            sat <= 16'sd32767;  clip <= 1'b1;
        end else if (s < -18'sd32768) begin
            sat <= -16'sd32768; clip <= 1'b1;
        end else begin
            sat <= 16'(s);      clip <= 1'b0;
        end
        sample_o <= enable_i ? sat[15:2] : 14'sd0;
        clip_o   <= enable_i & (clip | is_clip);
    end

endmodule
