// Второй канал (DAC2): упрощённый DDS и связки с первым каналом.
//
// Режимы (mode_i):
//   0 DDS   — свой аккумулятор (FTW2, POFF2), формы синус / меандр / треугольник /
//             пила / шум / DC; фаза сбрасывается вместе с CH1 (CTRL.сброс фазы),
//             поэтому при равных частотах каналы когерентны.
//   1 TRACK — фаза CH1 (со свипом, FM, PM, бурстом) + POFF2: квадратура,
//             сдвиг фазы на любой угол; форма — своя (WAVE2).
//   2 COPY  — форма CH1 после AM (до inv-sinc), свои уровень и смещение:
//             AMPL2 < 0 — инверсия (дифференциальный выход).
//   3 ARB   — второй отсчёт пары Arb (Q или правый канал), CH1 выдаёт первый
//             (I или левый) без переноса на несущую.
//
// Меандр и пила — без BLEP (наивные). Inv-sinc — те же коэффициенты, что у CH1.
// Выход выровнен по времени с CH1: при одинаковых параметрах (TRACK/COPY,
// POFF2 = 0, BLEP CH1 выкл.) sample_o совпадает с sample_o dds_core бит в бит.
//
// Привязка входов (T — такт, на котором dds_core.y_am содержит отсчёт):
//   ph_i    — фаза CH1 (dds_core.ph) в такте T-14;
//   x_i     — dds_core.y_am в такте T, gate_i — «пачка идёт» для того же отсчёта;
//   arb_q_i — отсчёт Q в такте T-3 (как arb_i у dds_core).
module ch2_core (
    input  logic               clk,
    input  logic               enable_i,
    input  logic               phase_rst_i,  // общий с CH1
    input  logic [1:0]         mode_i,
    input  logic [47:0]        ftw_i,
    input  logic [31:0]        poff_i,
    input  logic [2:0]         wave_i,       // коды WAVE CH1: 0..5
    input  logic [31:0]        duty_i,
    input  logic signed [15:0] ampl_i,
    input  logic signed [15:0] offs_i,
    input  logic [8:0][17:0]   invs_c_i,
    input  logic [31:0]        ph_i,
    input  logic signed [15:0] x_i,
    input  logic               gate_i,
    input  logic signed [15:0] arb_q_i,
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

    // --- фаза: p2 в такте T-13 (ph CH1 + 1) -------------------------------------
    logic [47:0] acc = '0;
    logic [31:0] q2 = '0, p2 = '0;
    always_ff @(posedge clk) begin
        acc <= phase_rst_i ? 48'd0 : acc + ftw_i;    // как у CH1 без бурста
        q2  <= acc[47:16] + poff_i;                  // такт ph CH1
        p2  <= (mode_i == M_TRACK) ? ph_i + poff_i : q2;
    end

    // --- синус: T-6 -------------------------------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(p2), .sample_o(sine));

    // --- наивные формы: T-12, задержка до T-6 -----------------------------------
    logic [31:0] xs = 32'h8765_4321;   // xorshift32, своё зерно
    logic [31:0] xs_n;
    always_comb begin
        xs_n = xs ^ (xs << 13);
        xs_n = xs_n ^ (xs_n >> 17);
        xs_n = xs_n ^ (xs_n << 5);
    end

    logic [15:0] tri_u;
    assign tri_u = p2[31] ? ~p2[30:15] : p2[30:15];

    logic signed [15:0] nv;
    always_ff @(posedge clk) begin
        xs <= xs_n;
        unique case (wave_i)
            WAVE_SQUARE: nv <= (p2 < duty_i) ? 16'sd32767 : -16'sd32767;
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

    // --- выбор формы (T-5) и выравнивание до T ----------------------------------
    localparam int WD = 5;   // wv (T-5) -> wd[WD-1] (T)
    logic signed [15:0] wv;
    logic signed [15:0] wd [WD];
    always_ff @(posedge clk) begin
        wv    <= (wave_i == WAVE_SINE) ? sine : nd[ND-1];
        wd[0] <= wv;
        for (int i = 1; i < WD; i++) wd[i] <= wd[i-1];
    end

    // Arb Q: T-3 -> T
    logic signed [15:0] aq [3];
    always_ff @(posedge clk) begin
        aq[0] <= arb_q_i;
        aq[1] <= aq[0];
        aq[2] <= aq[1];
    end

    logic signed [15:0] x2;
    always_comb
        unique case (mode_i)
            M_COPY:  x2 = x_i;
            M_ARB:   x2 = aq[2];
            M_TRACK: x2 = gate_i ? wd[WD-1] : 16'sd0;   // вне пачки бурста CH1 — 0
            default: x2 = wd[WD-1];
        endcase

    // --- inv-sinc, амплитуда, смещение, насыщение (как у CH1) -------------------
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
