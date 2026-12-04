// sine_taylor check: random and boundary phases, compared with
// 32767.75*sin(2*pi*phase/2^32). Criterion: |error| <= 1.0 LSB.
`timescale 1ns/1ps
module tb_sine_taylor;

    localparam int LAT = 7;
    localparam int N   = 200000;

    logic clk = 0;
    always #4.069 clk = ~clk;

    logic [31:0]        phase;
    logic signed [15:0] y;
    sine_taylor dut (.clk, .phase_i(phase), .sample_o(y));

    logic [31:0] hist [LAT+1];
    real max_err = 0.0, sum_err2 = 0.0;
    int  checked = 0;

    initial begin
        phase = 0;
        for (int i = 0; i < N + LAT + 1; i++) begin
            @(negedge clk);
            // the first 4096 - uniformly around the circle, then random
            phase = (i < 4096) ? 32'(i) << 20 | 32'(i) * 32'd37 : $urandom;
            hist[0] = phase;
            for (int k = LAT; k > 0; k--) hist[k] = hist[k-1];
            @(posedge clk); #0.1;
            if (i >= LAT) begin
                real ideal, err;
                ideal = 32767.75 * $sin(2.0 * 3.14159265358979 * real'(hist[LAT]) / 4294967296.0);
                err   = real'(y) - ideal;
                if (err < 0) err = -err;
                if (err > max_err) max_err = err;
                sum_err2 += err * err;
                checked++;
            end
        end
        $display("sine_taylor: checked=%0d max_err=%.3f LSB rms=%.3f LSB",
                 checked, max_err, $sqrt(sum_err2 / checked));
        if (max_err <= 1.0) $display("PASS");
        else                $display("FAIL");
        $finish;
    end

endmodule
