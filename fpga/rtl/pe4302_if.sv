// Последовательный интерфейс аттенюатора PE4302 (6 бит, 0.5 дБ/LSB, 0..31.5 дБ).
//
// Даташит: сдвиговый регистр загружается при LE = 0, старший бит (16 дБ)
// первым, по фронту CLK; затем импульс LE защёлкивает код. Такт до 10 МГц —
// здесь ~1 МГц (полупериод HALF тактов), с большим запасом на провода.
//
// Запись во время передачи не теряется: последний код передаётся после
// текущего. После сброса передаётся код init_i, чтобы регистр и микросхема
// совпадали.
module pe4302_if #(
    parameter int HALF = 64            // 122.88 МГц / 128 ≈ 0.96 МГц
) (
    input  logic       clk,
    input  logic       rstn,
    input  logic [5:0] code_i,
    input  logic       load_i,         // импульс: передать code_i
    output logic       busy_o,
    output logic       sclk_o,
    output logic       sdata_o,
    output logic       le_o
);

    logic [5:0]  pend_code = '0, sh = '0;
    logic        pend = 1'b0;
    logic [7:0]  div = '0;
    logic [3:0]  step = '0;            // 0..11: 6 бит × (данные, фронт); 12, 13: LE
    logic        act = 1'b0;

    always_ff @(posedge clk) begin
        if (!rstn) begin
            pend <= 1'b1;  pend_code <= code_i;   // после сброса — передать
            act  <= 1'b0;  sclk_o <= 1'b0;  le_o <= 1'b0;  sdata_o <= 1'b0;
        end else begin
            if (load_i) begin pend <= 1'b1; pend_code <= code_i; end
            if (!act) begin
                if (pend && !load_i) begin
                    act <= 1'b1;  pend <= 1'b0;
                    sh  <= pend_code;  step <= '0;  div <= '0;
                    sdata_o <= pend_code[5];
                end
            end else if (div != 8'(HALF - 1)) begin
                div <= div + 8'd1;
            end else begin
                div  <= '0;
                step <= step + 4'd1;
                if (step < 4'd12) begin
                    if (!step[0]) sclk_o <= 1'b1;          // фронт: бит защёлкнут
                    else begin                             // спад: следующий бит
                        sclk_o  <= 1'b0;
                        sh      <= {sh[4:0], 1'b0};
                        sdata_o <= sh[4];
                    end
                end else if (step == 4'd12) begin
                    le_o <= 1'b1;
                end else begin                             // 13
                    le_o <= 1'b0;  sdata_o <= 1'b0;  act <= 1'b0;
                end
            end
        end
    end
    assign busy_o = act || pend;

endmodule
