// Простой NCO для bring-up: 32-битная фаза, таблица синуса 4096 x 14 в BRAM.
// Без интерполяции: SFDR от усечения фазы ~72 дБ. Для проверки тракта
// этого достаточно, полноценный DDS будет отдельным модулем.
// Латентность от ftw_i до sample_o — 3 такта.
module nco_sine #(
    parameter string LUT_FILE = "sine_lut_4096x14.mem"
) (
    input  logic               clk,
    input  logic [31:0]        ftw_i,
    output logic signed [13:0] sample_o
);

    logic [31:0] phase_q = '0;
    logic [11:0] addr_q  = '0;
    logic [13:0] rom_q   = '0;
    logic [13:0] out_q   = '0;

    (* rom_style = "block" *) logic [13:0] rom [0:4095];
    initial $readmemh(LUT_FILE, rom);

    always_ff @(posedge clk) begin
        phase_q <= phase_q + ftw_i;
        addr_q  <= phase_q[31:20];
        rom_q   <= rom[addr_q];
        out_q   <= rom_q;           // выходной регистр BRAM
    end

    assign sample_o = signed'(out_q);

endmodule
