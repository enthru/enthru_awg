// Опора 10 МГц: ΣΔ-ЦАП на вход Vc генератора и измеритель опоры.
//
// ЦАП: ΣΔ первого порядка, 24 бит, на такте 122.88 МГц -> вывод vc_o
// (J5.12) -> RC-фильтр 2×(1 кОм, 10 мкФ) -> Vc CVHD-950. Напряжение =
// dac_i/2^24 · 3.3 В. vc_oe_o = 0 — вывод в Z (ничего не подключаем к Vc).
//
// Измеритель (петля — программная): опора (J4.15) синхронизируется двумя
// триггерами, по фронту — деление на 250 (40 кГц). Местный счётчик тактов
// по модулю 3072 (122.88 МГц / 3072 = 40 кГц). На каждом тике опоры берётся
// фаза e = счётчик − 1536 (−1536…1535 тактов, 1 такт = 8.14 нс).
// Каждые gate_i тиков опоры (по умолчанию 4000 = 0.1 с) защёлкиваются:
//   nclk_o  — тактов от начала до конца окна (точно 3072·gate при совпадении),
//   phsum_o — Σe за окно (средняя фаза = phsum/gate, разрешение лучше такта:
//             фронты опоры асинхронны к такту),
//   seq_o   — номер окна (+1 на каждое).
// ref_ok_o — опора есть: фронты приходили последние ~1.6 мкс (16 периодов).
module ref_unit (
    input  logic        clk,
    input  logic        rstn,
    input  logic [23:0] dac_i,
    input  logic [15:0] gate_i,       // тиков 40 кГц в окне (0 — как 1)
    input  logic        ref_i,        // вывод, асинхронно
    output logic        vc_o,
    output logic [31:0] nclk_o,
    output logic signed [31:0] phsum_o,
    output logic [15:0] seq_o,
    output logic        ref_ok_o
);

    // --- ΣΔ ------------------------------------------------------------------
    logic [24:0] acc = '0;
    always_ff @(posedge clk) begin
        acc  <= {1'b0, acc[23:0]} + {1'b0, dac_i};
        vc_o <= acc[24];                              // перенос = 1
    end

    // --- опора ---------------------------------------------------------------
    (* ASYNC_REG = "TRUE" *) logic [1:0] rs = '0;
    logic r_q = 1'b0, redge;
    always_ff @(posedge clk) begin
        rs  <= {rs[0], ref_i};
        r_q <= rs[1];
    end
    assign redge = rs[1] && !r_q;

    logic [7:0]  rdiv = '0;           // /250
    logic        tick;
    logic [11:0] lcnt = '0;           // местный /3072
    logic [7:0]  quiet = '0;          // тактов без фронта опоры
    assign tick = redge && (rdiv == 8'd249);

    logic [15:0] gcnt = '0;
    logic [31:0] ncnt = '0;
    logic signed [31:0] psum = '0;
    logic signed [12:0] e;
    assign e = $signed({1'b0, lcnt}) - 13'sd1536;

    always_ff @(posedge clk) begin
        lcnt <= (lcnt == 12'd3071) ? 12'd0 : lcnt + 12'd1;
        if (redge) rdiv <= (rdiv == 8'd249) ? 8'd0 : rdiv + 8'd1;
        quiet    <= redge ? 8'd0 : (quiet == 8'hFF ? quiet : quiet + 8'd1);
        ref_ok_o <= (quiet < 8'd200);
        ncnt <= ncnt + 32'd1;
        if (!rstn) begin
            gcnt <= '0;  psum <= '0;  seq_o <= '0;  ncnt <= '0;
            nclk_o <= '0;  phsum_o <= '0;
        end else if (tick) begin
            if (gcnt + 16'd1 >= gate_i) begin        // конец окна
                nclk_o  <= ncnt + 32'd1;             // этот такт — последний в окне
                phsum_o <= psum + 32'(e);
                seq_o   <= seq_o + 16'd1;
                ncnt    <= '0;
                psum    <= '0;
                gcnt    <= '0;
            end else begin
                psum <= psum + 32'(e);
                gcnt <= gcnt + 16'd1;
            end
        end
    end

endmodule
