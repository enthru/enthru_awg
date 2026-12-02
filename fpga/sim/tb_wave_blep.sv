// wave_blep: запись отсчётов для спектрального анализа (fpga/sim/analyze_blep.py).
// Для каждого режима — файл blep_<name>.txt, по отсчёту в строке.
`timescale 1ns/1ps
module tb_wave_blep;

    localparam int    N   = 16384;
    localparam int    LAT = 10;
    localparam real   FS  = 122.88e6;

    logic clk = 0;
    always #4.069 clk = ~clk;

    logic [31:0] ph = 0, duty = 32'h8000_0000, inv = 0;
    logic        saw = 0, en = 0;
    logic signed [15:0] y;

    wave_blep dut (.clk, .phase_i(ph), .duty_i(duty), .inv_i(inv),
                   .saw_i(saw), .blep_i(en), .sample_o(y));

    task automatic run(input string name, input real f, input logic s,
                       input logic e, input real d);
        logic [47:0] ftw, acc;
        logic [31:0] f32;
        int fd;
        ftw  = 48'(longint'(f / FS * 2.0**48));
        f32  = ftw[47:16];
        inv  = 32'((64'd1 << 46) / f32);
        saw  = s; en = e;
        duty = 32'(longint'(d * 4294967295.0));
        acc  = 0;
        fd = $fopen({"blep_", name, ".txt"}, "w");
        for (int i = 0; i < N + LAT + 4; i++) begin
            @(negedge clk);
            ph  = acc[47:16];
            acc = acc + ftw;
            if (i >= LAT + 4) $fdisplay(fd, "%0d", y);
        end
        $fclose(fd);
        $display("%s: f=%.6f MHz written", name, real'(f32) * FS / 4294967296.0 / 1e6);
    endtask

    initial begin
        run("sq_raw", 5.1234e6, 0, 0, 0.5);
        run("sq_bl",  5.1234e6, 0, 1, 0.5);
        run("sq30_bl",5.1234e6, 0, 1, 0.3);
        run("saw_raw",5.1234e6, 1, 0, 0.5);
        run("saw_bl", 5.1234e6, 1, 1, 0.5);
        run("sq_bl_hi",17.777e6,0, 1, 0.5);
        $display("DONE");
        $finish;
    end

endmodule
