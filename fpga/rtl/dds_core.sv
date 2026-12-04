// DDS core: 48-bit phase, standard waveforms, modulation, amplitude, offset.
//
// Modulation: source m (mod_src, 17 bits) is multiplied by DEV, mt = m*DEV >> 15:
//   FM  - mt is added to FTW[47:16]               (DEV: 2^32 = fs)
//   PM  - mt is added to the phase                (DEV: 2^32 = 360 deg)
//   PWM - 2*mt is added to the duty, with saturation (DEV: 2^31 = 100 %,
//         so that a +/-100 % swing is guaranteed to reach 0 and 100 %)
//   AM  - the waveform is multiplied by g = AMC + mt (DEV = K, Q1.15)
// FSK/PSK - the same FM/PM with a unipolar source (0 / +1).
//
// Internal sample format - signed 16 bits (+/-32767 = full scale).
// Output - 14-bit two's complement for dac904_if.
module dds_core (
    input  logic               clk,
    input  logic               enable_i,     // 0 -> mid-scale
    input  logic               phase_rst_i,  // pulse: reset the phase
    input  logic [47:0]        ftw_i,
    input  logic [31:0]        poff_i,       // phase offset, full turn = 2^32
    input  logic [2:0]         wave_i,       // see WAVE_*
    input  logic               blep_i,       // band-limited edges
    input  logic [31:0]        inv_i,        // 2^46 / ftw_i[47:16] (for BLEP)
    input  logic [31:0]        duty_i,       // square: fraction of the period at "1", 2^32 = 100 %
    input  logic signed [15:0] ampl_i,       // Q1.15, 0x7FFF ~ 1.0, the sign inverts
    input  logic signed [15:0] offs_i,       // in units of the 16-bit scale
    input  logic [2:0]         mod_type_i,   // see MOD_*
    input  logic [2:0]         mod_shape_i,  // source shape, see mod_src
    input  logic [47:0]        mod_ftw_i,    // source frequency, 2^48 = fs
    input  logic signed [31:0] mod_dev_i,
    input  logic signed [15:0] mod_amc_i,    // AM: carrier, Q1.15
    input  logic [7:0][47:0]   mt_ftw_i,     // multitone: frequencies of tones 1..7 (tone 0 - FTW)
    input  logic [7:0][31:0]   mt_poff_i,    // phases of tones 1..7 (tone 0 - POFF)
    input  logic [7:0][15:0]   mt_amp_i,     // levels of tones 0..7, signed Q1.15
    input  logic               bst_en_i,     // burst: outside the packet x = 0 (OFFS at the output)
    input  logic               bst_gated_i,  // 1 - while gate_i = 1 (+ until the end of the period)
    input  logic [31:0]        bst_ncyc_i,   // periods per packet, 0 - infinite
    input  logic               bst_trig_i,   // pulse: start a packet (if not running)
    input  logic               bst_stop_i,   // pulse: stop (at the end of the period)
    input  logic               gate_i,       // level for gated mode
    input  logic signed [15:0] arb_i,        // WAVE_ARB: sample (I) from arb_engine
    input  logic signed [15:0] arb_q_i,      // WAVE_ARB, I/Q: Q
    input  logic               arb_iq_i,     // 1 - y = I*cos(ph) - Q*sin(ph), ph - carrier phase
    input  logic [8:0][17:0]   invs_c_i,     // inv-sinc: Q2.16 coefficients (delta - no correction)
    output logic               bst_run_o,    // packet running (from the accumulator)
    output logic               cyc_o,        // pulse: carrier phase crosses 0
    output logic               ph_msb_o,     // phase MSB (square at the carrier frequency)
    output logic [31:0]        ph_o,         // CH2: carrier phase (14 clocks before y_am_o)
    output logic signed [15:0] y_am_o,       // CH2: waveform after AM, before inv-sinc
    output logic               gate_o,       // CH2: burst packet running (for the y_am_o sample)
    output logic signed [13:0] sample_o,
    output logic               clip_o        // pulse: saturation occurred
);

    localparam logic [2:0] WAVE_SINE   = 3'd0;
    localparam logic [2:0] WAVE_SQUARE = 3'd1;
    localparam logic [2:0] WAVE_TRI    = 3'd2;
    localparam logic [2:0] WAVE_SAW    = 3'd3;
    localparam logic [2:0] WAVE_NOISE  = 3'd4;
    localparam logic [2:0] WAVE_DC     = 3'd5;
    localparam logic [2:0] WAVE_TWO    = 3'd6;   // multitone: sum of up to 8 sines (two-tone is a special case)
    localparam logic [2:0] WAVE_ARB    = 3'd7;   // samples from DDR (arb_engine), without burst

    localparam logic [2:0] MOD_OFF = 3'd0;
    localparam logic [2:0] MOD_AM  = 3'd1;
    localparam logic [2:0] MOD_FM  = 3'd2;
    localparam logic [2:0] MOD_PM  = 3'd3;
    localparam logic [2:0] MOD_PWM = 3'd4;

    localparam int SIN_LAT = 7;   // = sine_taylor.LATENCY
    localparam int BL_LAT  = 10;  // = wave_blep.LATENCY
    localparam int LAT     = 11;  // common waveform latency (multitone needs SIN_LAT + 4)

    // --- modulation: mt = m * DEV >> 15 ----------------------------------------
    logic signed [16:0] m;
    mod_src u_mod (.clk, .phase_rst_i, .ftw_i(mod_ftw_i), .shape_i(mod_shape_i), .m_o(m));

    logic signed [48:0] mp1 = '0, mp2 = '0;
    logic signed [33:0] mt  = '0;
    always_ff @(posedge clk) begin
        mp1 <= m * mod_dev_i;
        mp2 <= mp1;
        mt  <= 34'(mp2 >>> 15);
    end

    // FM: frequency, PM: phase, PWM: duty (saturated to 0..2^32-1)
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

    // --- phase and burst -------------------------------------------------------
    // A packet starts at phase 0 (+POFF) and ends exactly at the phase crossing
    // of 0 after N periods (gated - at the first crossing with gate = 0;
    // stop - at the nearest crossing). Outside the packet the accumulator stays at 0.
    logic [47:0] acc = '0;
    logic [31:0] ph  = '0;
    logic [48:0] acc_n;
    assign acc_n = {1'b0, acc} + {1'b0, ftw_m};
    logic        run = 1'b0, stop_req = 1'b0, start;
    logic [31:0] ncnt = '0;
    logic        last;
    assign start = bst_en_i && !run &&
                   (bst_gated_i ? gate_i : bst_trig_i);
    assign last  = (!bst_gated_i && bst_ncyc_i != 0 && ncnt == bst_ncyc_i - 32'd1) ||
                   (bst_gated_i && !gate_i) || stop_req;
    always_ff @(posedge clk) begin
        cyc_o <= 1'b0;
        if (!bst_en_i) begin            // without burst: continuous; enabling -> pause right away
            run <= 1'b0;  stop_req <= 1'b0;  ncnt <= '0;
            acc <= phase_rst_i ? 48'd0 : acc_n[47:0];
            cyc_o <= acc_n[48];
        end else if (phase_rst_i || start) begin
            acc <= '0;  run <= 1'b1;  ncnt <= '0;  stop_req <= 1'b0;
            cyc_o <= 1'b1;
        end else if (!run) begin
            acc <= '0;
        end else begin
            if (bst_stop_i) stop_req <= 1'b1;
            if (acc_n[48]) begin
                cyc_o <= 1'b1;
                ncnt  <= ncnt + 32'd1;
                if (last) begin
                    acc <= '0;  run <= 1'b0;  stop_req <= 1'b0;
                end else
                    acc <= acc_n[47:0];
            end else
                acc <= acc_n[47:0];
        end
        ph <= acc[47:16] + poff_i + pm_t;
    end
    assign bst_run_o = run && bst_en_i;
    assign ph_msb_o  = ph[31];
    assign ph_o      = ph;

    // run through the pipeline - up to the waveform select (acc -> ph -> waveform -> sel)
    localparam int GD = LAT + 1;   // sel(k+LAT+2) <- acc(k), run(k) = gd[LAT]
    logic gd [GD];
    always_ff @(posedge clk) begin
        gd[0] <= run || !bst_en_i;
        for (int i = 1; i < GD; i++) gd[i] <= gd[i-1];
    end

    // --- sine (+ alignment to LAT) ---------------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(ph), .sample_o(sine));

    // --- multitone: tones 1..7 with their own accumulators, y = sum A_k*s_k >> 15 ----
    // Tone 0 is the main sine (FTW, POFF). The phases of all tones are reset together
    // (CTRL phase reset), outside a burst packet the accumulators stay at 0.
    // In Arb I/Q mode the tone 1 sine gives the cos of the carrier phase (ph + 90 deg).
    logic arb_iq;
    assign arb_iq = (wave_i == WAVE_ARB) && arb_iq_i;
    logic [47:0]        macc [1:7] = '{default: '0};
    logic [31:0]        mph  [1:7] = '{default: '0};
    logic signed [15:0] ms   [0:7];
    assign ms[0] = sine;
    always_ff @(posedge clk)
        for (int k = 1; k < 8; k++) begin
            macc[k] <= (phase_rst_i || (bst_en_i && !run)) ? 48'd0 : macc[k] + mt_ftw_i[k];
            mph[k]  <= (k == 1 && arb_iq) ? acc[47:16] + poff_i + pm_t + 32'h4000_0000
                                          : macc[k][47:16] + mt_poff_i[k];
        end
    for (genvar k = 1; k < 8; k++) begin : g_tone
        sine_taylor u_sin (.clk(clk), .phase_i(mph[k]), .sample_o(ms[k]));
    end
    logic signed [15:0] sine2;
    assign sine2 = ms[1];

    // sine: +0 -> products +1 -> 4 pairs +2 -> 2 quads +3 -> saturated sum +4
    logic signed [31:0] tp  [0:7] = '{default: '0};
    logic signed [32:0] ts2 [0:3] = '{default: '0};
    logic signed [33:0] ts4 [0:1] = '{default: '0};
    logic signed [34:0] tsum;
    logic signed [15:0] tt4 = '0;
    assign tsum = 35'(ts4[0]) + 35'(ts4[1]);
    always_ff @(posedge clk) begin
        for (int k = 0; k < 8; k++) tp[k] <= ms[k] * signed'(mt_amp_i[k]);
        for (int k = 0; k < 4; k++) ts2[k] <= 33'(tp[2*k]) + 33'(tp[2*k+1]);
        for (int k = 0; k < 2; k++) ts4[k] <= 34'(ts2[2*k]) + 34'(ts2[2*k+1]);
        tt4 <= (tsum >  35'sd1073709056) ?  16'sd32767 :
               (tsum < -35'sd1073709056) ? -16'sd32767 : 16'(tsum >>> 15);
    end

    // I/Q upconversion: y = (I*cos - Q*sin) >> 15, saturated (|I + jQ| <= 1)
    logic signed [31:0] mi = '0, mq = '0;
    logic signed [32:0] msum;
    logic signed [15:0] mix = '0;
    assign msum = 33'(mi) - 33'(mq);
    always_ff @(posedge clk) begin
        mi  <= arb_i * sine2;
        mq  <= arb_q_i * sine;
        mix <= (msum >  33'sd1073709056) ?  16'sd32767 :
               (msum < -33'sd1073709056) ? -16'sd32767 : 16'(msum >>> 15);
    end

    logic signed [15:0] sine_d [LAT-SIN_LAT];
    always_ff @(posedge clk) begin
        sine_d[0] <= sine;
        for (int i = 1; i < LAT - SIN_LAT; i++) sine_d[i] <= sine_d[i-1];
    end

    // --- square / saw with BLEP ------------------------------------------------
    logic signed [15:0] bl0, bl;
    wave_blep u_bl (
        .clk, .phase_i(ph), .duty_i(duty_m), .inv_i,
        .saw_i(wave_i == WAVE_SAW), .blep_i,
        .sample_o(bl0)
    );
    always_ff @(posedge clk) bl <= bl0;   // BL_LAT + 1 = LAT

    // --- other waveforms (1 clock) + alignment to LAT --------------------------
    logic [31:0] xs = 32'h1234_5678;   // xorshift32
    logic [31:0] xs_n;
    always_comb begin
        xs_n = xs ^ (xs << 13);
        xs_n = xs_n ^ (xs_n >> 17);
        xs_n = xs_n ^ (xs_n << 5);
    end

    logic [15:0] tri_u;
    assign tri_u = ph[31] ? ~ph[30:15] : ph[30:15];

    logic signed [15:0] misc;
    always_ff @(posedge clk) begin
        xs <= xs_n;
        unique case (wave_i)
            WAVE_TRI:   misc <= signed'(tri_u ^ 16'h8000);
            WAVE_NOISE: misc <= signed'(xs[15:0]);
            WAVE_DC:    misc <= 16'sd32767;
            default:    misc <= '0;
        endcase
    end

    logic signed [15:0] misc_d [LAT-1];
    always_ff @(posedge clk) begin
        misc_d[0] <= misc;
        for (int i = 1; i < LAT - 1; i++) misc_d[i] <= misc_d[i-1];
    end

    logic signed [15:0] sel;
    always_ff @(posedge clk)
        if (wave_i == WAVE_ARB)       sel <= arb_iq_i ? mix : arb_i;  // own trigger, without burst
        else if (!gd[LAT])            sel <= '0;     // outside a burst packet
        else unique case (wave_i)
            WAVE_SINE:            sel <= sine_d[LAT-SIN_LAT-1];
            WAVE_SQUARE, WAVE_SAW: sel <= bl;
            WAVE_TWO:             sel <= tt4;
            default:              sel <= misc_d[LAT-2];
        endcase

    // --- AM: y = sel · (AMC + mt) >> 15 -------------------------------------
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
        if (!am_on)                   y_am <= sel_d;
        else if (pa >  34'sd1073709056) y_am <=  16'sd32767;   // 32767 << 15
        else if (pa < -34'sd1073709056) y_am <= -16'sd32767;
        else                          y_am <= 16'(pa >>> 15);
    end

    // packet for CH2: gd[LAT] (sel) -> y_am - 3 more clocks; Arb is not gated
    logic [2:0] gq = '0;
    always_ff @(posedge clk) gq <= {gq[1:0], gd[LAT] || wave_i == WAVE_ARB};
    assign y_am_o = y_am;
    assign gate_o = gq[2];

    // --- inv-sinc: 17-tap FIR (after reset - delta, y = x) ----------------------
    logic signed [15:0] y_is;
    logic               is_clip;
    invsinc_fir u_is (.clk, .x_i(y_am), .c_i(invs_c_i), .y_o(y_is), .clip_o(is_clip));

    // --- amplitude, offset, saturation -----------------------------------------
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
