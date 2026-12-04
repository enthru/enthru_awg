// Serial interface of the PE4302 attenuator (6 bits, 0.5 dB/LSB, 0..31.5 dB).
//
// Datasheet: the shift register loads while LE = 0, MSB (16 dB)
// first, on the CLK rising edge; then an LE pulse latches the code. Clock up to 10 MHz -
// here ~1 MHz (half period of HALF clocks), with a big margin for the wires.
//
// A write during a transfer is not lost: the last code is sent after
// the current one. After reset the code init_i is sent, so that the register and the chip
// agree.
module pe4302_if #(
    parameter int HALF = 64            // 122.88 MHz / 128 ~ 0.96 MHz
) (
    input  logic       clk,
    input  logic       rstn,
    input  logic [5:0] code_i,
    input  logic       load_i,         // pulse: send code_i
    output logic       busy_o,
    output logic       sclk_o,
    output logic       sdata_o,
    output logic       le_o
);

    logic [5:0]  pend_code = '0, sh = '0;
    logic        pend = 1'b0;
    logic [7:0]  div = '0;
    logic [3:0]  step = '0;            // 0..11: 6 bits x (data, edge); 12, 13: LE
    logic        act = 1'b0;

    always_ff @(posedge clk) begin
        if (!rstn) begin
            pend <= 1'b1;  pend_code <= code_i;   // send after reset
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
                    if (!step[0]) sclk_o <= 1'b1;          // rising edge: bit latched
                    else begin                             // falling edge: next bit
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
