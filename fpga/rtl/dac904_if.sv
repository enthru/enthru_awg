// Интерфейс DAC904: выходные регистры в IOB + проброс такта через ODDR.
//
// Такт на ЦАП выдаётся ИНВЕРТИРОВАННЫМ (ODDR D1=0, D2=1): данные меняются
// по фронту clk внутри FPGA, а ЦАП защёлкивает их по своему фронту, который
// приходится на спад clk. Получается примерно полпериода (4.07 нс) на
// setup (tS = 1.0 нс) и hold (tH = 1.5 нс) с учётом перекоса проводов.
//
// DAC904 принимает прямой двоичный код, поэтому вход в доп. коде
// преобразуется инверсией MSB.
//
// CLK_OUT = 0 — только данные (второй ЦАП тактуется тем же выводом такта).
module dac904_if #(
    parameter bit CLK_OUT = 1
) (
    input  logic               clk,        // такт данных
    input  logic               clk_dac,    // такт для ODDR (может быть сдвинут)
    input  logic signed [13:0] sample_i,   // доп. код
    output logic [13:0]        dac_dat_o,  // прямой двоичный -> ножки
    output logic               dac_clk_o
);

    (* IOB = "TRUE" *) logic [13:0] dat_q = 14'h2000;

    always_ff @(posedge clk)
        dat_q <= {~sample_i[13], sample_i[12:0]};

    assign dac_dat_o = dat_q;

    if (CLK_OUT) begin : g_clk
    ODDR #(
        .DDR_CLK_EDGE("OPPOSITE_EDGE"),
        .INIT        (1'b0),
        .SRTYPE      ("SYNC")
    ) u_clk_fwd (
        .Q (dac_clk_o),
        .C (clk_dac),
        .CE(1'b1),
        .D1(1'b0),   // по фронту clk -> низкий уровень
        .D2(1'b1),   // по спаду clk  -> высокий: фронт такта ЦАП
        .R (1'b0),
        .S (1'b0)
    );
    end else begin : g_noclk
        assign dac_clk_o = 1'b0;
    end

endmodule
