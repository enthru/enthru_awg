// Бурст и триггер: dds_core + trig_unit, отсчёты для fpga/sim/analyze_burst.py.
// Несущая — период 64 отсчёта, синус с POFF = 90° (косинус: пачка
// начинается с максимума). Файл bst_<name>.txt: "y ext trig" по тактам.
`timescale 1ns/1ps
module tb_burst;

    logic clk = 0;
    always #4.069 clk = ~clk;

    logic        bst_en = 0, gated = 0, sw = 0, stop = 0, ext = 0, edge_f = 0;
    logic [31:0] ncyc = 1, period = 0, delay = 0;
    logic [1:0]  src = 0;
    logic        trg, gate, run;
    logic signed [13:0] y;

    trig_unit u_trg (
        .clk, .src_i(src), .edge_i(edge_f), .period_i(period), .delay_i(delay),
        .sw_i(sw), .ext_i(ext), .trig_o(trg), .gate_o(gate), .ext_lvl_o(), .count_o()
    );

    dds_core dut (
        .clk, .enable_i(1'b1), .phase_rst_i(1'b0),
        .ftw_i(48'h0400_0000_0000), .poff_i(32'h4000_0000), .wave_i(3'd0), .duty_i(32'h8000_0000),
        .blep_i(1'b0), .inv_i(32'd0), .ampl_i(16'sh7FFF), .offs_i(16'sd0),
        .mod_type_i(3'd0), .mod_shape_i(3'd0), .mod_ftw_i(48'd0),
        .mod_dev_i(32'sd0), .mod_amc_i(16'sh7FFF),
        .mt_ftw_i('0), .mt_poff_i('0), .mt_amp_i({96'd0, 16'h4000, 16'h4000}), .invs_c_i({18'h10000, 144'd0}),
        .bst_en_i(bst_en), .bst_gated_i(gated), .bst_ncyc_i(ncyc),
        .bst_trig_i(trg), .bst_stop_i(stop), .gate_i(gate),
        .bst_run_o(run), .cyc_o(), .ph_msb_o(),
        .sample_o(y), .clip_o()
    );

    int fd = 0;
    int waits [4] = '{37, 37, 120, 220};
    always @(negedge clk) if (fd) $fdisplay(fd, "%0d %0d %0d", y, ext, trg);

    task automatic open_f(input string name);
        fd = $fopen({"bst_", name, ".txt"}, "w");
    endtask
    task automatic close_f(input string name);
        $fclose(fd); fd = 0;
        $display("%s written", name);
    endtask
    task automatic pulse_sw();
        @(negedge clk) sw = 1;
        @(negedge clk) sw = 0;
    endtask

    initial begin
        repeat (100) @(negedge clk);
        // 1. программный запуск, 3 периода
        bst_en = 1; ncyc = 3; src = 0;
        repeat (50) @(negedge clk);
        open_f("n3");
        repeat (37) @(negedge clk);
        pulse_sw();
        repeat (400) @(negedge clk);
        pulse_sw();                        // второй запуск — снова 3 периода
        repeat (400) @(negedge clk);
        close_f("n3");

        // 2. таймер: период 1000 тактов, 2 периода несущей, задержка 100
        ncyc = 2; period = 1000; delay = 100; src = 1;
        open_f("timer");
        repeat (5000) @(negedge clk);
        close_f("timer");
        src = 0; delay = 0;

        // 3. по уровню: вход 1 на 300 тактов
        gated = 1; src = 2;
        repeat (50) @(negedge clk);
        open_f("gated");
        repeat (61) @(negedge clk);
        ext = 1;
        repeat (300) @(negedge clk);
        ext = 0;
        repeat (300) @(negedge clk);
        close_f("gated");
        gated = 0;

        // 4. бесконечно + стоп
        ncyc = 0; src = 0;
        repeat (50) @(negedge clk);
        open_f("inf");
        repeat (20) @(negedge clk);
        pulse_sw();
        repeat (500) @(negedge clk);
        @(negedge clk) stop = 1;
        @(negedge clk) stop = 0;
        repeat (300) @(negedge clk);
        close_f("inf");

        // 5. внешний спад, 1 период на каждый спад; запуск во время пачки теряется
        ncyc = 1; src = 2; edge_f = 1; ext = 1;
        repeat (50) @(negedge clk);
        open_f("ext");
        // спады через 47 (теряется: пачка 64 такта ещё идёт), 130, 230 тактов
        foreach (waits[i]) begin
            repeat (waits[i]) @(negedge clk);
            ext = 0;
            repeat (10) @(negedge clk);
            ext = 1;
        end
        repeat (300) @(negedge clk);
        close_f("ext");

        $display("DONE");
        $finish;
    end

endmodule
