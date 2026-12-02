// Меандр и пила с фронтами ограниченной полосы (BLEP).
//
// Наивная форма строится по фазе, к ней добавляется поправка у каждого
// разрыва: T(d) = 2A·(1 − step_bl(d)) из таблицы (fpga/scripts/gen_blep_table.py),
// d — расстояние от отсчёта до разрыва в отсчётах (0..4, шаг 1/64).
//
// Расстояние в отсчётах = Δфазы / f, f = phase increment за отсчёт (32 бит).
// Деления нет: d·64 = (Δфазы · INV) >> 40, INV = 2^46 / f считает Linux.
// При малых f (INV не помещается в 32 бита) BLEP выключается программно.
//
// Разрывы: подъём меандра и спад пилы — при переходе фазы через 0,
// спад меандра — при фазе = DUTY. Для каждого берутся ближайший прошедший
// и ближайший будущий.
//
// Латентность LATENCY тактов от phase_i до sample_o.
module wave_blep #(
    parameter string TABLE_FILE = "blep_table_256.mem"
) (
    input  logic               clk,
    input  logic [31:0]        phase_i,
    input  logic [31:0]        duty_i,
    input  logic [31:0]        inv_i,      // 2^46 / f
    input  logic               saw_i,      // 0 — меандр, 1 — пила
    input  logic               blep_i,     // 1 — сглаживание фронтов
    output logic signed [15:0] sample_o
);

    localparam int LATENCY = 10;
    localparam int A_BL    = 28000;   // амплитуда в режиме BLEP (запас под выброс)
    localparam int A_RAW   = 32767;

    logic signed [15:0] tbl [0:255];
    initial $readmemh(TABLE_FILE, tbl);

    // ---- c1: фаза и расстояния до разрывов по фазе ----
    logic [31:0] p1, q1, d1, inv1;
    logic        saw1, en1;
    always_ff @(posedge clk) begin
        p1   <= phase_i;
        d1   <= duty_i;
        q1   <= phase_i - duty_i;
        inv1 <= inv_i;
        saw1 <= saw_i;
        en1  <= blep_i;
    end

    // ---- c2: операнды (33 бит: «будущее» расстояние 2^32 − x, при x=0 = 2^32) ----
    logic [32:0] x2 [4];   // 0: прошедший 0, 1: будущий 0, 2: прошедший DUTY, 3: будущий DUTY
    logic [31:0] inv2;
    always_ff @(posedge clk) begin
        x2[0] <= {1'b0, p1};
        x2[1] <= 33'h1_0000_0000 - {1'b0, p1};
        x2[2] <= {1'b0, q1};
        x2[3] <= 33'h1_0000_0000 - {1'b0, q1};
        inv2  <= inv1;
    end

    // ---- c3..c6: произведения (конвейер для DSP) ----
    (* use_dsp = "yes" *) logic [64:0] m3 [4];
    logic [64:0] m4 [4], m5 [4], m6 [4];
    always_ff @(posedge clk)
        for (int i = 0; i < 4; i++) begin
            m3[i] <= x2[i] * inv2;
            m4[i] <= m3[i];
            m5[i] <= m4[i];
            m6[i] <= m5[i];
        end

    // ---- c7: индекс таблицы и попадание в окно ±4 отсчёта ----
    logic [7:0] idx7 [4];
    logic       val7 [4];
    always_ff @(posedge clk)
        for (int i = 0; i < 4; i++) begin
            idx7[i] <= m6[i][47:40];
            val7[i] <= (m6[i][64:48] == '0);
        end

    // ---- c8: чтение таблицы ----
    logic signed [15:0] t8 [4];
    always_ff @(posedge clk)
        for (int i = 0; i < 4; i++)
            t8[i] <= val7[i] ? tbl[idx7[i]] : 16'sd0;

    // ---- наивная форма (c2) и её задержка до c9 ----
    logic signed [15:0] naive2;
    always_ff @(posedge clk) begin
        if (saw1)
            naive2 <= en1 ? 16'(($signed({1'b0, p1[31:16]}) * A_BL >>> 15) - A_BL)
                          : signed'(p1[31:16] ^ 16'h8000);
        else
            naive2 <= (p1 < d1) ? (en1 ?  16'(A_BL) :  16'(A_RAW))
                                    : (en1 ? -16'(A_BL) : -16'(A_RAW));
    end

    localparam int ND = 6;              // naive2 (c2) -> nd[ND-1] (c8) -> naive9 (c9)
    logic signed [15:0] nd [ND];
    logic               en_d [8], saw_d [8];   // c1 -> c9
    always_ff @(posedge clk) begin
        nd[0] <= naive2;
        for (int i = 1; i < ND; i++) nd[i] <= nd[i-1];
        en_d[0] <= en1;   saw_d[0] <= saw1;
        for (int i = 1; i < 8; i++) begin
            en_d[i] <= en_d[i-1]; saw_d[i] <= saw_d[i-1];
        end
    end

    // ---- c9: сумма поправок ----
    logic signed [17:0] corr9;
    logic signed [15:0] naive9;
    always_ff @(posedge clk) begin
        naive9 <= nd[ND-1];
        if (!en_d[6])
            corr9 <= '0;
        else if (saw_d[6])     // спад высотой −2A в 0
            corr9 <=  18'(t8[0]) - 18'(t8[1]);
        else                   // подъём +2A в 0, спад −2A в DUTY
            corr9 <= -18'(t8[0]) + 18'(t8[1]) + 18'(t8[2]) - 18'(t8[3]);
    end

    // ---- c10: сумма и насыщение ----
    logic signed [18:0] s10;
    assign s10 = 19'(naive9) + 19'(corr9);
    always_ff @(posedge clk)
        sample_o <= (s10 >  19'sd32767) ?  16'sd32767 :
                    (s10 < -19'sd32767) ? -16'sd32767 : 16'(s10);

endmodule
