// invsinc_fir: bit-exact check (analyze_invsinc.py) - delta and working
// coefficients (invsinc_coef.mem from sw/awg/invsinc.py), input - a sum of tones
// near full scale and a square (saturation).
`timescale 1ns/1ps
module tb_invsinc;
    logic clk = 0;
    always #4.069 clk = ~clk;

    logic signed [15:0] x = 0, y;
    logic [8:0][17:0]   c = {18'h10000, 144'd0};
    logic               clip;
    invsinc_fir dut (.clk, .x_i(x), .c_i(c), .y_o(y), .clip_o(clip));

    logic [17:0] cm [0:8];
    int fd, nclip;

    task automatic run(input string name, input int n);
        fd = $fopen({"is_", name, ".txt"}, "w");
        nclip = 0;
        for (int i = 0; i < n; i++) begin
            real v;
            if (name == "dfull")
                x = (i % 3 == 0) ? 16'sd32767 : (i % 3 == 1) ? -16'sd32767 : 16'sd0;
            else if (name == "sq")
                x = ((i / 37) % 2 == 0 && i % 2) ? 16'sd32767 : -16'sd32767;   // fs/2 bursts
            else begin
                v = 0.24 * $sin(2 * 3.141592653589793 * 0.013 * i) + 0.24 * $sin(2 * 3.141592653589793 * 0.211 * i)
                  + 0.24 * $sin(2 * 3.141592653589793 * 0.377 * i) + 0.24 * $sin(2 * 3.141592653589793 * 0.444 * i + 1.0);
                x = 16'(int'(v * 32767.0));
            end
            @(posedge clk); #0.1;
            if (clip) nclip++;
            $fdisplay(fd, "%0d %0d %0d", x, y, clip);
        end
        $fclose(fd);
        $display("%s written, clips %0d", name, nclip);
    endtask

    initial begin
        $readmemh("invsinc_coef.mem", cm);
        repeat (20) @(posedge clk);
        run("delta", 4096);
        run("dfull", 256);      // delta at +/-32767: no saturation and no false clip
        for (int k = 0; k < 9; k++) c[k] = cm[k];
        repeat (20) @(posedge clk);
        run("tones", 8192);
        run("sq", 2048);
        $display("DONE");
        $finish;
    end
endmodule
