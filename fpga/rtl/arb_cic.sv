// Пересчёт частоты отсчётов Arb для профиля z010 (нет DSP на полифазный
// arb_resamp): CIC-интерполятор 5-го порядка с коэффициентом R = 2^k,
// k = 1…16, без умножителей.
//
// Вход — отсчёты с частотой fs/R, выход — fs. Интерфейс как у arb_resamp:
// STEP = 2^32/R (= Fin/fs·2^32, программа пишет только степени двойки;
// R берётся по старшему единичному биту STEP), строб adv_o — взять
// следующий отсчёт, отсчёт приходит со следующего такта.
//
// Hogenauer: 5 гребёнок (M = 1) на входной частоте -> вставка нулей ->
// 5 интеграторов на fs. Усиление R^4 = 2^(4k) — точный сдвиг. Арифметика
// по модулю 2^W, W = 16 + 4·16 = 80: результат точный (переполнения
// интеграторов взаимно уничтожаются), если сброс в ноль — при смене k.
// АЧХ относительно входной частоты: [sin(πν)/(R·sin(πν/R))]^5 — спад в
// полосе программа компенсирует при пересчёте файла (cicresamp.py), образы
// при запасе по частоте ×4 (полоса ≤ 0.1 входной частоты) ниже −95 дБ.
//
// Два канала (I, Q). bypass_i: adv_o = 1, y = x (через такт).
// hold_i (проигрыватель ждёт запуска) и смена k: состояние обнуляется,
// первый adv — в первом такте после снятия.
module arb_cic #(
    parameter int N     = 5,
    parameter int K_MAX = 16
) (
    input  logic               clk,
    input  logic               bypass_i,
    input  logic               hold_i,
    input  logic [31:0]        step_i,
    output logic               adv_o,
    input  logic signed [15:0] xi_i,          // отсчёт через такт после adv_o
    input  logic signed [15:0] xq_i,
    output logic signed [15:0] yi_o,
    output logic signed [15:0] yq_o
);

    localparam int W  = 16 + (N - 1) * K_MAX;   // интеграторы
    localparam int CW = 16 + N;                  // гребёнки

    // --- k по старшему биту STEP ------------------------------------------------
    // STEP = 2^(32-k): бит 31 -> k = 1, бит 16 -> k = 16; меньше — k = K_MAX.
    // STEP регистрируется; маска R−1 и k — по регистру (короткие пути):
    // mask[j] = 1, если в STEP[31:32-j] единиц нет (j < k).
    logic [31:0] step_q = 32'h8000_0000;
    logic [4:0]  k_new, k = 5'd1;
    logic [15:0] mask_new;
    logic        chg;                                // STEP изменился — сброс
    always_comb begin
        k_new = 5'(K_MAX);
        for (int b = 32 - K_MAX; b < 32; b++)
            if (step_q[b]) k_new = 5'(32 - b);
        mask_new[0] = 1'b1;
        for (int j = 1; j < 16; j++)
            mask_new[j] = (step_q[31 -: 16] >> (16 - j)) == 16'd0;
    end
    assign chg = (step_i != step_q);

    // clr (на такт позже) обнуляет гребёнки и интеграторы; счётчик после
    // hold / смены STEP = все единицы: adv в первом же такте
    logic clr = 1'b1;
    logic [15:0] mask = 16'd1, cnt = '1;
    logic        adv = 1'b0;
    always_ff @(posedge clk) begin
        step_q <= step_i;
        k      <= k_new;
        mask   <= mask_new;
        clr    <= bypass_i || hold_i || chg;
        if (bypass_i) begin
            adv <= 1'b1;  cnt <= '0;
        end else if (hold_i || chg) begin
            adv <= 1'b0;  cnt <= '1;
        end else begin
            cnt <= (cnt + 16'd1) & mask;
            adv <= ((cnt + 16'd1) & mask) == 16'd0;
        end
    end
    assign adv_o = adv;

    // --- гребёнки: по ступени на такт, отсчёт приходит через такт после adv ----
    logic              v [N+1];                  // v[i]: на входе ступени i есть отсчёт
    logic signed [CW-1:0] ci [N+1], cq [N+1];
    logic              adv1 = 1'b0;
    always_ff @(posedge clk) adv1 <= adv && !bypass_i;
    assign v[0]  = adv1;
    assign ci[0] = CW'(xi_i);
    assign cq[0] = CW'(xq_i);

    for (genvar s = 0; s < N; s++) begin : g_comb
        logic vr = 1'b0;
        logic signed [CW-1:0] ri = '0, rq = '0, di = '0, dq = '0;   // выход, задержка
        always_ff @(posedge clk) begin
            if (clr) begin
                vr <= 1'b0;  ri <= '0;  rq <= '0;  di <= '0;  dq <= '0;
            end else begin
                vr <= v[s];
                if (v[s]) begin
                    ri <= ci[s] - di;  di <= ci[s];
                    rq <= cq[s] - dq;  dq <= cq[s];
                end
            end
        end
        assign v[s+1]  = vr;
        assign ci[s+1] = ri;
        assign cq[s+1] = rq;
    end

    // --- вставка нулей и интеграторы на fs -------------------------------------
    logic signed [W-1:0] ii [N+1], iq [N+1];
    assign ii[0] = v[N] ? W'(ci[N]) : '0;
    assign iq[0] = v[N] ? W'(cq[N]) : '0;
    for (genvar s = 0; s < N; s++) begin : g_int
        logic signed [W-1:0] ai = '0, aq = '0;
        always_ff @(posedge clk)
            if (clr) begin
                ai <= '0;  aq <= '0;
            end else begin
                ai <= ai + ii[s];
                aq <= aq + iq[s];
            end
        assign ii[s+1] = ai;
        assign iq[s+1] = aq;
    end

    // --- деление на 2^(4k): сдвиг в два такта (по 16·k[4:2], затем 4·k[1:0]) ----
    logic signed [W-1:0] si1, sq1;
    logic signed [W-1:0] si2, sq2;
    logic [1:0]          klo;
    always_ff @(posedge clk) begin
        si1 <= ii[N] >>> (16 * k[4:2]);
        sq1 <= iq[N] >>> (16 * k[4:2]);
        klo <= k[1:0];
        si2 <= si1 >>> (4 * klo);
        sq2 <= sq1 >>> (4 * klo);
        yi_o <= bypass_i ? xi_i : si2[15:0];
        yq_o <= bypass_i ? xq_i : sq2[15:0];
    end

endmodule
