// sweep_gen: запись FTW по тактам для fpga/sim/analyze_sweep.py.
// Файл swp_<name>.txt: первая строка — параметры, затем по такту в строке
// "ftw running marker sync" (ftw — hex).
`timescale 1ns/1ps
module tb_sweep;

    logic clk = 0;
    always #4.069 clk = ~clk;

    logic [1:0]  mode = 0;
    logic        single = 0, trig = 0;
    logic [47:0] start = 0, stop = 0, ftw = 0;
    logic [63:0] step = 0, rstep = 0;
    logic [31:0] holde = 0, holds = 0, mark = 0;
    logic [47:0] ftw_o;
    logic        running, marker, sync;

    sweep_gen dut (
        .clk, .mode_i(mode), .single_i(single),
        .start_i(start), .stop_i(stop), .step_i(step), .rstep_i(rstep),
        .hold_stop_i(holde), .hold_start_i(holds), .mark_i(mark),
        .trig_i(trig), .ftw_i(ftw),
        .ftw_o, .running_o(running), .marker_o(marker), .sync_o(sync)
    );

    // L = log2(f) · 2^42 для лог. режима (точно считает Python; здесь — real)
    function automatic logic [47:0] lg(input longint f);
        return 48'(longint'($ln(real'(f)) / $ln(2.0) * 4398046511104.0));
    endfunction

    task automatic run(input string name, input logic [1:0] md, input logic sg,
                       input logic [47:0] s, input logic [47:0] e,
                       input logic [63:0] st, input logic [63:0] rs,
                       input int he, input int hs, input logic [31:0] mk,
                       input int n, input int trig_at);
        int fd;
        // выключить: на выходе ftw_i = 0
        @(negedge clk) mode = 0; ftw = 0;
        repeat (20) @(negedge clk);
        fd = $fopen({"swp_", name, ".txt"}, "w");
        $fdisplay(fd, "%0d %0d %h %h %h %h %0d %0d %h %0d", md, sg, s, e, st, rs, he, hs, mk, trig_at);
        mode = md; single = sg; start = s; stop = e; step = st; rstep = rs;
        holde = he; holds = hs; mark = mk;
        for (int i = 0; i < n; i++) begin
            trig = (i == trig_at);
            @(negedge clk);
            $fdisplay(fd, "%h %0d %0d %0d", ftw_o, running, marker, sync);
        end
        trig = 0;
        $fclose(fd);
        $display("%s written", name);
    endtask

    localparam logic [47:0] F1M  = 48'h0215_5555_5555;   // 1 МГц
    localparam logic [47:0] F2M  = 48'h042A_AAAA_AAAB;   // 2 МГц

    initial begin
        repeat (20) @(negedge clk);
        // лин. вверх, скачок назад, hold 50/20
        run("lin_up", 2'd1, 0, F1M, F2M, {F2M - F1M, 32'd0} / 2000, 64'd0, 50, 20,
            32'((F1M + (F2M - F1M) / 3) >> 16), 5000, -1);
        // лин. вниз туда-обратно (треугольник), шаг обратно вдвое больше
        run("lin_tri", 2'd1, 0, F2M, F1M, {F2M - F1M, 32'd0} / 2400, {F2M - F1M, 32'd0} / 1200,
            0, 0, 32'((F1M + F2M) / 2 >> 16), 8000, -1);
        // одиночный: стоит на START до триггера, один проход, снова START
        run("lin_single", 2'd1, 1, F1M, F2M, {F2M - F1M, 32'd0} / 1500, 64'd0, 10, 10,
            32'd0, 3000, 300);
        // лог.: 1 Гц .. 61 МГц (26 октав) за 60000 тактов (минимум ~53000: шаг < 2^63)
        run("log_wide", 2'd2, 0, lg(48'd2290649), lg(48'h7FFF_FFFF_FFFF),
            {lg(48'h7FFF_FFFF_FFFF) - lg(48'd2290649), 32'd0} / 60000, 64'd0, 5, 5,
            32'(F1M >> 16), 62000, -1);
        // лог. вниз 10 МГц -> 9.9 МГц медленно (дробная часть, интерполяция)
        run("log_fine", 2'd2, 0, lg(48'h14D5_5555_5555), lg(48'h14A0_0000_0000),
            {lg(48'h14D5_5555_5555) - lg(48'h14A0_0000_0000), 32'd0} / 4000, 64'd0, 0, 0,
            32'd0, 4500, -1);
        $display("DONE");
        $finish;
    end

endmodule
