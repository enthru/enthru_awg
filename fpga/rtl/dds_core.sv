// DDS-ядро: 48-битная фаза, стандартные формы, амплитуда, смещение.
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
    output logic signed [13:0] sample_o,
    output logic               clip_o        // импульс: было насыщение
);

    localparam logic [2:0] WAVE_SINE   = 3'd0;
    localparam logic [2:0] WAVE_SQUARE = 3'd1;
    localparam logic [2:0] WAVE_TRI    = 3'd2;
    localparam logic [2:0] WAVE_SAW    = 3'd3;
    localparam logic [2:0] WAVE_NOISE  = 3'd4;
    localparam logic [2:0] WAVE_DC     = 3'd5;

    localparam int SIN_LAT = 7;   // = sine_taylor.LATENCY
    localparam int LAT     = 10;  // = wave_blep.LATENCY, общая латентность форм

    // --- фаза ---------------------------------------------------------------
    logic [47:0] acc = '0;
    logic [31:0] ph  = '0;
    always_ff @(posedge clk) begin
        acc <= phase_rst_i ? 48'd0 : acc + ftw_i;
        ph  <= acc[47:16] + poff_i;
    end

    // --- синус (+ выравнивание до LAT) ---------------------------------------
    logic signed [15:0] sine;
    sine_taylor u_sin (.clk(clk), .phase_i(ph), .sample_o(sine));

    logic signed [15:0] sine_d [LAT-SIN_LAT];
    always_ff @(posedge clk) begin
        sine_d[0] <= sine;
        for (int i = 1; i < LAT - SIN_LAT; i++) sine_d[i] <= sine_d[i-1];
    end

    // --- меандр / пила с BLEP --------------------------------------------------
    logic signed [15:0] bl;
    wave_blep u_bl (
        .clk, .phase_i(ph), .duty_i, .inv_i,
        .saw_i(wave_i == WAVE_SAW), .blep_i,
        .sample_o(bl)
    );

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
        unique case (wave_i)
            WAVE_SINE:            sel <= sine_d[LAT-SIN_LAT-1];
            WAVE_SQUARE, WAVE_SAW: sel <= bl;
            default:              sel <= misc_d[LAT-2];
        endcase

    // --- амплитуда, смещение, насыщение -------------------------------------
    logic signed [31:0] prod;
    logic signed [17:0] s;
    logic signed [15:0] sat;
    logic               clip;
    always_ff @(posedge clk) begin
        prod <= sel * ampl_i;
        s    <= 18'(prod >>> 15) + 18'(offs_i);
        if (s > 18'sd32767) begin
            sat <= 16'sd32767;  clip <= 1'b1;
        end else if (s < -18'sd32768) begin
            sat <= -16'sd32768; clip <= 1'b1;
        end else begin
            sat <= 16'(s);      clip <= 1'b0;
        end
        sample_o <= enable_i ? sat[15:2] : 14'sd0;
        clip_o   <= enable_i & clip;
    end

endmodule
