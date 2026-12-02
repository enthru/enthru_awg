// Источник модуляции: второй DDS (48-битная фаза, шаг 0.44 мкГц) и форма сигнала.
//
// Выход m — знаковые 17 бит. Двуполярные формы: ±32767 (синус, меандр,
// треугольник, пилы, шум). Униполярные (для FSK/PSK): 0 или 32768 ровно,
// чтобы m·DEV >> 15 давало ровно DEV.
//
// PRBS-15 (x^15 + x^14 + 1) сдвигается при каждом переполнении фазы:
// скорость символов = частота источника.
//
// Латентность от ftw_i/phase_rst_i не важна (это модулирующий сигнал),
// но постоянна для всех форм.
module mod_src (
    input  logic               clk,
    input  logic               phase_rst_i,
    input  logic [47:0]        ftw_i,
    input  logic [2:0]         shape_i,
    output logic signed [16:0] m_o
);

    localparam logic [2:0] SH_SINE   = 3'd0;
    localparam logic [2:0] SH_SQUARE = 3'd1;
    localparam logic [2:0] SH_TRI    = 3'd2;
    localparam logic [2:0] SH_RAMPUP = 3'd3;
    localparam logic [2:0] SH_RAMPDN = 3'd4;
    localparam logic [2:0] SH_NOISE  = 3'd5;
    localparam logic [2:0] SH_USQ    = 3'd6;   // униполярный меандр 0 / +1
    localparam logic [2:0] SH_PRBS   = 3'd7;   // PRBS-15, 0 / +1

    localparam int SIN_LAT = 7;   // = sine_taylor.LATENCY

    // --- фаза ---------------------------------------------------------------
    logic [47:0] acc = '0;
    logic [31:0] ph  = '0;
    logic        wrap = 1'b0;
    logic [48:0] acc_n;
    assign acc_n = {1'b0, acc} + {1'b0, ftw_i};
    always_ff @(posedge clk) begin
        acc  <= phase_rst_i ? 48'd0 : acc_n[47:0];
        wrap <= acc_n[48] & !phase_rst_i;
        ph   <= acc[47:16];
    end

    // --- PRBS-15 и шум ------------------------------------------------------
    logic [14:0] lfsr = 15'h7FFF;
    always_ff @(posedge clk)
        if (phase_rst_i)  lfsr <= 15'h7FFF;
        else if (wrap)    lfsr <= {lfsr[13:0], lfsr[14] ^ lfsr[13]};

    logic [31:0] xs = 32'h9E37_79B9;   // xorshift32
    logic [31:0] xs_n;
    always_comb begin
        xs_n = xs ^ (xs << 13);
        xs_n = xs_n ^ (xs_n >> 17);
        xs_n = xs_n ^ (xs_n << 5);
    end
    always_ff @(posedge clk) xs <= xs_n;

    // --- синус --------------------------------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(ph), .sample_o(sine));

    // --- остальные формы (1 такт) + выравнивание до SIN_LAT ------------------
    logic [15:0] tri_u;
    assign tri_u = ph[31] ? ~ph[30:15] : ph[30:15];

    logic signed [16:0] misc;
    always_ff @(posedge clk)
        unique case (shape_i)
            SH_SQUARE: misc <= ph[31] ? -17'sd32767 : 17'sd32767;
            SH_TRI:    misc <= 17'(signed'(tri_u ^ 16'h8000));
            SH_RAMPUP: misc <= 17'(signed'(ph[31:16] ^ 16'h8000));
            SH_RAMPDN: misc <= 17'(signed'(~(ph[31:16] ^ 16'h8000)));
            SH_NOISE:  misc <= 17'(signed'(xs[15:0]));
            SH_USQ:    misc <= ph[31] ? 17'sd0 : 17'sd32768;
            SH_PRBS:   misc <= lfsr[0] ? 17'sd32768 : 17'sd0;
            default:   misc <= '0;
        endcase

    logic signed [16:0] misc_d [SIN_LAT-1];
    always_ff @(posedge clk) begin
        misc_d[0] <= misc;
        for (int i = 1; i < SIN_LAT - 1; i++) misc_d[i] <= misc_d[i-1];
    end

    always_ff @(posedge clk)
        m_o <= (shape_i == SH_SINE) ? 17'(sine) : misc_d[SIN_LAT-2];

endmodule
