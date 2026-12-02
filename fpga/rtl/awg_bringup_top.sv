// Bring-up M1: проверка такта, шины и ЦАП без PS.
//
//   CVHD-950 (Y2) -> K17 -> BUFG -> clk (122.88 МГц)
//   clk -> ODDR -> Y16 (J4.5)  -> CLK ЦАП
//   clk -> тестовый сигнал -> IOB-регистры -> D13..D0 ЦАП
//
// Тестовый режим задаётся при сборке (generic TEST_MODE):
//   0 — синус с частотой FTW (по умолчанию 1 МГц)
//   1 — пила по всем кодам (122.88e6 / 16384 = 7.5 кГц): проверка порядка бит
//   2 — середина шкалы (код 0x2000): проверка постоянного уровня
//   3 — меандр полной шкалы fs/2^(SQ_DIV+1): проверка фронтов, звона
//
// Светодиоды (активный 0):
//   led[0] — мигает ~0.9 Гц, если 122.88 МГц приходит
//   led[1] — горит постоянно (битстрим загружен)
//   led[3:2] — номер TEST_MODE
module awg_bringup_top #(
    parameter int          TEST_MODE = 0,
    parameter logic [31:0] FTW       = 32'd34952533,  // 1.000 МГц
    parameter int          SQ_DIV    = 6              // 960 кГц
) (
    // PS7: выводы DDR и MIO (обязательны, см. fpga/scripts/ps7_bd.tcl)
    inout  wire  [14:0] DDR_addr,
    inout  wire  [2:0]  DDR_ba,
    inout  wire         DDR_cas_n,
    inout  wire         DDR_ck_n,
    inout  wire         DDR_ck_p,
    inout  wire         DDR_cke,
    inout  wire         DDR_cs_n,
    inout  wire  [3:0]  DDR_dm,
    inout  wire  [31:0] DDR_dq,
    inout  wire  [3:0]  DDR_dqs_n,
    inout  wire  [3:0]  DDR_dqs_p,
    inout  wire         DDR_odt,
    inout  wire         DDR_ras_n,
    inout  wire         DDR_reset_n,
    inout  wire         DDR_we_n,
    inout  wire         FIXED_IO_ddr_vrn,
    inout  wire         FIXED_IO_ddr_vrp,
    inout  wire  [53:0] FIXED_IO_mio,
    inout  wire         FIXED_IO_ps_clk,
    inout  wire         FIXED_IO_ps_porb,
    inout  wire         FIXED_IO_ps_srstb,

    input  logic        clk_122m88_i,
    output logic [13:0] dac_dat_o,
    output logic        dac_clk_o,
    output logic [3:0]  led_n_o
);

    ps_wrapper u_ps (.*);

    logic clk_ibuf, clk;

    IBUF u_ibuf (.I(clk_122m88_i), .O(clk_ibuf));
    BUFG u_bufg (.I(clk_ibuf),     .O(clk));

    // --- тестовый сигнал ---------------------------------------------------
    logic signed [13:0] sine;
    logic        [13:0] ramp_q = '0;
    logic        [15:0] sq_cnt_q = '0;
    logic signed [13:0] sample_q = '0;

    nco_sine u_nco (
        .clk     (clk),
        .ftw_i   (FTW),
        .sample_o(sine)
    );

    always_ff @(posedge clk) begin
        ramp_q   <= ramp_q + 14'd1;
        sq_cnt_q <= sq_cnt_q + 16'd1;
        unique case (TEST_MODE)
            0: sample_q <= sine;
            1: sample_q <= signed'(ramp_q ^ 14'h2000);  // 0..3FFF на выходе ЦАП
            2: sample_q <= '0;
            default:
                sample_q <= sq_cnt_q[SQ_DIV] ? 14'sh1FFF : -14'sh1FFF;
        endcase
    end

    dac904_if u_dac (
        .clk      (clk),
        .clk_dac  (clk),
        .sample_i (sample_q),
        .dac_dat_o(dac_dat_o),
        .dac_clk_o(dac_clk_o)
    );

    // --- светодиоды ----------------------------------------------------------
    logic [26:0] hb_q = '0;
    always_ff @(posedge clk) hb_q <= hb_q + 27'd1;

    localparam logic [1:0] MODE2 = 2'(TEST_MODE);
    assign led_n_o = ~{MODE2, 1'b1, hb_q[26]};

endmodule
