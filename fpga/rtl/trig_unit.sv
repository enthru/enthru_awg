// Триггер: внешний вход, внутренний таймер, программный запуск; задержка.
//
// Событие источника (внешний фронт/спад или период таймера) или программный
// запуск (работает при любом источнике) взводит задержку; через delay_i
// тактов — импульс trig_o. Событие во время отсчёта задержки теряется.
//
// gate_o — уровень внешнего входа с учётом полярности (edge_i = 1: активный 0),
// для бурста по уровню. Вход асинхронный: два триггера синхронизации.
module trig_unit (
    input  logic        clk,
    input  logic [1:0]  src_i,      // 0 программный, 1 таймер, 2 внешний
    input  logic        edge_i,     // внешний: 0 — фронт / активная 1, 1 — спад / активный 0
    input  logic [31:0] period_i,   // таймер: период в тактах (< 2 — выкл.)
    input  logic [31:0] delay_i,    // задержка, тактов
    input  logic        sw_i,       // импульс: программный запуск
    input  logic        ext_i,      // вывод, асинхронно
    output logic        trig_o,
    output logic        gate_o,
    output logic        ext_lvl_o,  // уровень вывода (как есть)
    output logic [15:0] count_o     // число событий trig_o
);

    localparam logic [1:0] S_SW = 2'd0, S_TIMER = 2'd1, S_EXT = 2'd2;

    // синхронизация внешнего входа
    (* ASYNC_REG = "TRUE" *) logic [1:0] sync = '0;
    logic ext_q = 1'b0;
    always_ff @(posedge clk) begin
        sync  <= {sync[0], ext_i};
        ext_q <= sync[1];
    end
    logic act, act_q;
    assign act   = sync[1] ^ edge_i;
    assign act_q = ext_q ^ edge_i;
    assign ext_lvl_o = sync[1];
    assign gate_o    = act;

    // таймер
    logic [31:0] tcnt = '0;
    logic        tick = 1'b0;
    always_ff @(posedge clk) begin
        tick <= 1'b0;
        if (src_i != S_TIMER || period_i < 32'd2)
            tcnt <= '0;
        else if (tcnt >= period_i - 32'd1) begin
            tcnt <= '0;
            tick <= 1'b1;
        end else
            tcnt <= tcnt + 32'd1;
    end

    logic ev;
    assign ev = sw_i ||
                (src_i == S_TIMER && tick) ||
                (src_i == S_EXT && act && !act_q);

    // задержка
    logic        pend = 1'b0;
    logic [31:0] dcnt = '0;
    always_ff @(posedge clk) begin
        trig_o <= 1'b0;
        if (pend) begin
            if (dcnt <= 32'd1) begin
                pend <= 1'b0;  trig_o <= 1'b1;
            end else
                dcnt <= dcnt - 32'd1;
        end else if (ev) begin
            if (delay_i == '0) trig_o <= 1'b1;
            else begin pend <= 1'b1; dcnt <= delay_i; end
        end
    end

    logic [15:0] cnt = '0;
    always_ff @(posedge clk) if (trig_o) cnt <= cnt + 16'd1;
    assign count_o = cnt;

endmodule
