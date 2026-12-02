// Пересчёт частоты отсчётов Arb: произвольная входная частота Fin <= fs.
//
// Полифазный интерполятор: прототип ФНЧ длиной TAPS·P (P = 2^PH_BITS фаз на
// входной отсчёт) хранится по отводам: таблица отвода k, запись e =
// h[k·P + e], e = 0..P (запись P = h[(k+1)·P], для последнего отвода 0).
// Коэффициенты загружает программа (scipy), формат Q2.16 (±2).
//
// Каждый такт фазовый аккумулятор (32 бит, 2^32 = один входной отсчёт)
// прибавляет STEP = Fin/fs·2^32; перенос — строб adv_o: взять следующий
// входной отсчёт (приходит со следующего такта, как у arb_engine).
// mu = acc/2^32 — сколько прошло после последнего входного отсчёта:
//   y = Σ_k c_k·x[n-k],  c_k = h(k·P + mu·P)
// c_k — линейная интерполяция между соседними записями таблицы (DSP:
// (hb - ha)·d + ha), поэтому ошибка от конечного числа фаз ~ -100 дБ.
//
// Два канала (I, Q) с общими коэффициентами. bypass_i: adv_o = 1, y = x.
// hold_i (проигрыватель ждёт запуска): acc = -STEP, чтобы первый же такт
// после запуска взял отсчёт — задержка запуска постоянная.
module arb_resamp #(
    parameter int TAPS    = 32,
    parameter int PH_BITS = 9
) (
    input  logic               clk,
    input  logic               bypass_i,
    input  logic               hold_i,
    input  logic [31:0]        step_i,
    output logic               adv_o,
    input  logic signed [15:0] xi_i,          // отсчёт через такт после adv_o
    input  logic signed [15:0] xq_i,
    output logic signed [15:0] yi_o,
    output logic signed [15:0] yq_o,
    // загрузка коэффициентов: адрес {отвод, запись[9:0]}
    input  logic               coef_we_i,
    input  logic [14:0]        coef_addr_i,
    input  logic signed [17:0] coef_data_i
);

    localparam int DB = 32 - PH_BITS;            // бит дробной части фазы
    localparam int DW = 17;                      // бит d (дробь между фазами)

    // --- фазовый аккумулятор ----------------------------------------------------
    // такт 0: acc и adv (adv = в этом такте взят новый отсчёт)
    logic [31:0] acc = '0;
    logic        adv = 1'b0;
    always_ff @(posedge clk) begin
        if (bypass_i) begin
            acc <= '0;  adv <= 1'b1;
        end else if (hold_i) begin
            acc <= -step_i;  adv <= 1'b0;
        end else
            {adv, acc} <= {1'b0, acc} + {1'b0, step_i};
    end
    assign adv_o = adv;

    // --- адреса таблиц (такт 1), чтение (2), выходной регистр BRAM (3) ------
    logic [PH_BITS:0]   pa1 = '0, pb1 = '0;
    logic [DW-1:0]      d1 = '0, d2 = '0, d3 = '0, d4 = '0;
    always_ff @(posedge clk) begin
        pa1 <= {1'b0, acc[31 -: PH_BITS]};
        pb1 <= {1'b0, acc[31 -: PH_BITS]} + 1'b1;
        d1  <= acc[DB-1 -: DW];
        d2  <= d1;  d3 <= d2;  d4 <= d3;
    end

    // --- данные: линия задержки, сдвиг с задержкой до коэффициентов ---------
    // adv в такте 0 -> отсчёт в такте 1 -> сдвиг в конце такта 6 -> линия в 7,
    // вместе с c_k (такт 7).
    localparam int XD = 5;                       // задержка отсчёта: 1 -> 6
    logic               advd [7];
    logic signed [15:0] xid [XD], xqd [XD];
    always_ff @(posedge clk) begin
        advd[0] <= adv;
        for (int i = 1; i < 7; i++) advd[i] <= advd[i-1];
        xid[0] <= xi_i;  xqd[0] <= xq_i;
        for (int i = 1; i < XD; i++) begin xid[i] <= xid[i-1];  xqd[i] <= xqd[i-1]; end
    end
    // advd[5] — adv такта 0, видимый в такте 6; xid[XD-1] — отсчёт такта 1 в такте 6
    logic signed [15:0] dli [TAPS], dlq [TAPS];
    always_ff @(posedge clk)
        if (advd[5]) begin
            dli[0] <= xid[XD-1];  dlq[0] <= xqd[XD-1];
            for (int k = 1; k < TAPS; k++) begin dli[k] <= dli[k-1];  dlq[k] <= dlq[k-1]; end
        end

    // --- отводы: таблица, интерполяция коэффициента, произведения ------------
    logic signed [33:0] pi [TAPS], pq [TAPS];    // такт 9

    for (genvar k = 0; k < TAPS; k++) begin : g_tap
        (* ram_style = "block" *) logic signed [17:0] m [1 << (PH_BITS + 1)];
        logic                we;
        logic [PH_BITS:0]    ab;
        logic signed [17:0]  ra, rb, ha, hb;
        logic signed [18:0]  dd;
        logic signed [18:0]  ha4, ha5, ha6;
        logic signed [36:0]  pr5, pr6;
        logic signed [17:0]  c7;
        logic signed [15:0]  xi8, xq8;
        logic signed [17:0]  c8;
        logic signed [33:0]  pi8, pq8;

        assign we = coef_we_i && (coef_addr_i[14:10] == 5'(k));
        assign ab = we ? coef_addr_i[PH_BITS:0] : pb1;
        always_ff @(posedge clk) ra <= m[pa1];                  // порт A
        always_ff @(posedge clk) begin                          // порт B
            if (we) m[ab] <= coef_data_i;
            rb <= m[ab];
        end
        always_ff @(posedge clk) begin
            ha  <= ra;  hb <= rb;                               // 3
            dd  <= 19'(hb) - 19'(ha);  ha4 <= 19'(ha);          // 4
            pr5 <= dd * signed'({1'b0, d4});  ha5 <= ha4;       // 5
            pr6 <= pr5;  ha6 <= ha5;                            // 6
            c7  <= 18'(ha6 + 19'(pr6 >>> DW));                  // 7
            c8  <= c7;  xi8 <= dli[k];  xq8 <= dlq[k];          // 8
            pi8 <= c8 * xi8;  pq8 <= c8 * xq8;                  // 9
        end
        assign pi[k] = pi8;
        assign pq[k] = pq8;
    end

    // --- сумма: дерево сумматоров по уровню на такт ----------------------------
    localparam int LV = $clog2(TAPS);
    localparam int SW = 34 + LV;
    logic signed [SW-1:0] ti [LV+1][TAPS], tq [LV+1][TAPS];
    always_comb
        for (int k = 0; k < TAPS; k++) begin ti[0][k] = SW'(pi[k]);  tq[0][k] = SW'(pq[k]); end
    for (genvar l = 0; l < LV; l++) begin : g_lv
        for (genvar k = 0; k < (TAPS >> (l + 1)); k++) begin : g_add
            always_ff @(posedge clk) begin
                ti[l+1][k] <= ti[l][2*k] + ti[l][2*k+1];
                tq[l+1][k] <= tq[l][2*k] + tq[l][2*k+1];
            end
        end
    end

    function automatic logic signed [15:0] sat16(input logic signed [SW-1:0] v);
        logic signed [SW-1:0] s;
        s = v >>> 16;                               // Q2.16
        if (s >  SW'(32767))  return  16'sd32767;
        if (s < -SW'(32768))  return -16'sd32768;
        return 16'(s);
    endfunction

    always_ff @(posedge clk) begin
        yi_o <= bypass_i ? xi_i : sat16(ti[LV][0]);
        yq_o <= bypass_i ? xq_i : sat16(tq[LV][0]);
    end

endmodule
