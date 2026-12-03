// DDS-ядро: 48-битная фаза, стандартные формы, модуляция, амплитуда, смещение.
//
// Модуляция: источник m (mod_src, 17 бит) умножается на DEV, mt = m·DEV >> 15:
//   FM  — mt прибавляется к FTW[47:16]           (DEV: 2^32 = fs)
//   PM  — mt прибавляется к фазе                  (DEV: 2^32 = 360°)
//   PWM — 2·mt прибавляется к скважности, с насыщением (DEV: 2^31 = 100 %,
//         чтобы размах ±100 % гарантированно доставал до 0 и 100 %)
//   AM  — форма умножается на g = AMC + mt        (DEV = K, Q1.15)
// FSK/PSK — те же FM/PM с униполярным источником (0 / +1).
//
// Внутренний формат отсчёта — знаковые 16 бит (±32767 = полная шкала).
// На выходе — 14 бит в доп. коде для dac904_if.
module dds_core (
    input  logic               clk,
    input  logic               enable_i,     // 0 -> середина шкалы
    input  logic               phase_rst_i,  // импульс: обнулить фазу
    input  logic [47:0]        ftw_i,
    input  logic [31:0]        poff_i,       // фазовый сдвиг, полный оборот = 2^32
    input  logic [2:0]         wave_i,       // см. WAVE_*
    input  logic               blep_i,       // фронты с ограниченной полосой
    input  logic [31:0]        inv_i,        // 2^46 / ftw_i[47:16] (для BLEP)
    input  logic [31:0]        duty_i,       // меандр: доля периода в "1", 2^32 = 100 %
    input  logic signed [15:0] ampl_i,       // Q1.15, 0x7FFF ≈ 1.0, знак инвертирует
    input  logic signed [15:0] offs_i,       // в единицах 16-битной шкалы
    input  logic [2:0]         mod_type_i,   // см. MOD_*
    input  logic [2:0]         mod_shape_i,  // форма источника, см. mod_src
    input  logic [47:0]        mod_ftw_i,    // частота источника, 2^48 = fs
    input  logic signed [31:0] mod_dev_i,
    input  logic signed [15:0] mod_amc_i,    // AM: несущая, Q1.15
    input  logic [7:0][47:0]   mt_ftw_i,     // мультитон: частоты тонов 1..7 (тон 0 — FTW)
    input  logic [7:0][31:0]   mt_poff_i,    // фазы тонов 1..7 (тон 0 — POFF)
    input  logic [7:0][15:0]   mt_amp_i,     // уровни тонов 0..7, знаковые Q1.15
    input  logic               bst_en_i,     // бурст: вне пачки — x = 0 (на выходе OFFS)
    input  logic               bst_gated_i,  // 1 — пока gate_i = 1 (+ до конца периода)
    input  logic [31:0]        bst_ncyc_i,   // периодов в пачке, 0 — бесконечно
    input  logic               bst_trig_i,   // импульс: начать пачку (если не идёт)
    input  logic               bst_stop_i,   // импульс: остановить (в конце периода)
    input  logic               gate_i,       // уровень для gated-режима
    input  logic signed [15:0] arb_i,        // WAVE_ARB: отсчёт (I) из arb_engine
    input  logic signed [15:0] arb_q_i,      // WAVE_ARB, I/Q: Q
    input  logic               arb_iq_i,     // 1 — y = I·cos(ф) - Q·sin(ф), ф — фаза несущей
    input  logic [8:0][17:0]   invs_c_i,     // inv-sinc: коэффициенты Q2.16 (δ — без коррекции)
    output logic               bst_run_o,    // пачка идёт (с аккумулятора)
    output logic               cyc_o,        // импульс: переход фазы несущей через 0
    output logic               ph_msb_o,     // старший бит фазы (меандр на частоте несущей)
    output logic [31:0]        ph_o,         // CH2: фаза несущей (за 14 тактов до y_am_o)
    output logic signed [15:0] y_am_o,       // CH2: форма после AM, до inv-sinc
    output logic               gate_o,       // CH2: пачка бурста идёт (для отсчёта y_am_o)
    output logic signed [13:0] sample_o,
    output logic               clip_o        // импульс: было насыщение
);

    localparam logic [2:0] WAVE_SINE   = 3'd0;
    localparam logic [2:0] WAVE_SQUARE = 3'd1;
    localparam logic [2:0] WAVE_TRI    = 3'd2;
    localparam logic [2:0] WAVE_SAW    = 3'd3;
    localparam logic [2:0] WAVE_NOISE  = 3'd4;
    localparam logic [2:0] WAVE_DC     = 3'd5;
    localparam logic [2:0] WAVE_TWO    = 3'd6;   // мультитон: сумма до 8 синусов (двухтон — частный случай)
    localparam logic [2:0] WAVE_ARB    = 3'd7;   // отсчёты из DDR (arb_engine), без бурста

    localparam logic [2:0] MOD_OFF = 3'd0;
    localparam logic [2:0] MOD_AM  = 3'd1;
    localparam logic [2:0] MOD_FM  = 3'd2;
    localparam logic [2:0] MOD_PM  = 3'd3;
    localparam logic [2:0] MOD_PWM = 3'd4;

    localparam int SIN_LAT = 7;   // = sine_taylor.LATENCY
    localparam int BL_LAT  = 10;  // = wave_blep.LATENCY
    localparam int LAT     = 11;  // общая латентность форм (мультитону нужно SIN_LAT + 4)

    // --- модуляция: mt = m · DEV >> 15 ----------------------------------------
    logic signed [16:0] m;
    mod_src u_mod (.clk, .phase_rst_i, .ftw_i(mod_ftw_i), .shape_i(mod_shape_i), .m_o(m));

    logic signed [48:0] mp1 = '0, mp2 = '0;
    logic signed [33:0] mt  = '0;
    always_ff @(posedge clk) begin
        mp1 <= m * mod_dev_i;
        mp2 <= mp1;
        mt  <= 34'(mp2 >>> 15);
    end

    // FM: частота, PM: фаза, PWM: скважность (с насыщением 0..2^32-1)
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

    // --- фаза и бурст ---------------------------------------------------------
    // Пачка начинается с фазы 0 (+POFF) и кончается ровно на переходе фазы
    // через 0 после N периодов (gated — на первом переходе при gate = 0;
    // стоп — на ближайшем переходе). Вне пачки аккумулятор стоит в 0.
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
        if (!bst_en_i) begin            // без бурста: непрерывно; включение -> сразу пауза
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

    // run по конвейеру — до выбора формы (acc -> ph -> форма -> sel)
    localparam int GD = LAT + 1;   // sel(k+LAT+2) <- acc(k), run(k) = gd[LAT]
    logic gd [GD];
    always_ff @(posedge clk) begin
        gd[0] <= run || !bst_en_i;
        for (int i = 1; i < GD; i++) gd[i] <= gd[i-1];
    end

    // --- синус (+ выравнивание до LAT) ---------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(ph), .sample_o(sine));

    // --- мультитон: тоны 1..7 со своими аккумуляторами, y = Σ A_k·s_k >> 15 ----
    // Тон 0 — основной синус (FTW, POFF). Фазы всех тонов обнуляются вместе
    // (CTRL.сброс фазы), вне пачки бурста аккумуляторы стоят в 0.
    // Синус тона 1 в режиме Arb I/Q даёт cos фазы несущей (ф + 90°).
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

    // sine: +0 -> произведения +1 -> 4 пары +2 -> 2 четвёрки +3 -> сумма с насыщением +4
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

    // перенос I/Q: y = (I·cos - Q·sin) >> 15, с насыщением (|I + jQ| <= 1)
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

    // --- меандр / пила с BLEP --------------------------------------------------
    logic signed [15:0] bl0, bl;
    wave_blep u_bl (
        .clk, .phase_i(ph), .duty_i(duty_m), .inv_i,
        .saw_i(wave_i == WAVE_SAW), .blep_i,
        .sample_o(bl0)
    );
    always_ff @(posedge clk) bl <= bl0;   // BL_LAT + 1 = LAT

    // --- остальные формы (1 такт) + выравнивание до LAT -----------------------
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
        if (wave_i == WAVE_ARB)       sel <= arb_iq_i ? mix : arb_i;  // свой запуск, без бурста
        else if (!gd[LAT])            sel <= '0;     // вне пачки бурста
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

    // пачка для CH2: gd[LAT] (sel) -> y_am — ещё 3 такта; Arb не стробируется
    logic [2:0] gq = '0;
    always_ff @(posedge clk) gq <= {gq[1:0], gd[LAT] || wave_i == WAVE_ARB};
    assign y_am_o = y_am;
    assign gate_o = gq[2];

    // --- inv-sinc: КИХ 17 отводов (после сброса — δ, y = x) --------------------
    logic signed [15:0] y_is;
    logic               is_clip;
    invsinc_fir u_is (.clk, .x_i(y_am), .c_i(invs_c_i), .y_o(y_is), .clip_o(is_clip));

    // --- амплитуда, смещение, насыщение -------------------------------------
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
