// ref_unit test:
//   1) sigma-delta: average fraction of ones = dac/2^24 (several codes);
//   2) reference exactly 10 MHz: nclk = 3072*gate, the phase stands still (average delta < 1 clock);
//   3) reference +1 ppm... rather +50 ppm: nclk smaller by 3072*gate*50e-6 (+/-1),
//      the average phase per window drifts by -3072*gate*50e-6 clocks;
//   4) reference lost - ref_ok = 0, no windows.
`timescale 1ns/1fs
module tb_ref;
    logic clk = 0, rstn = 0;
    localparam real TCLK = 1000.0 / 122.88;          // ns
    always #(TCLK / 2) clk = ~clk;

    real   tref = 100.0;                             // reference period, ns
    logic  ref_on = 0, refc = 0;
    // initial offset: the reference edges do not coincide with the clock edges (at exactly
    // 10 MHz every 250th edge would otherwise land exactly on a clock edge - a race)
    initial begin
        #13.7;
        forever begin
            #(tref / 2);
            refc = ref_on ? ~refc : 1'b0;
        end
    end

    logic [23:0] dac = 24'h80_0000;
    logic [15:0] gate = 16'd200;                     // 5 ms - faster in simulation
    logic        vc, ok;
    logic [31:0] nclk;
    logic signed [31:0] phsum;
    logic [15:0] seq;

    ref_unit u (.clk, .rstn, .dac_i(dac), .gate_i(gate), .ref_i(refc), .vc_o(vc),
                .nclk_o(nclk), .phsum_o(phsum), .seq_o(seq), .ref_ok_o(ok));

    int errs = 0;

    // fraction of sigma-delta ones over n clocks
    task automatic duty(input logic [23:0] code, input int n);
        int ones = 0;
        real d, want;
        dac = code;
        repeat (4) @(posedge clk);
        for (int i = 0; i < n; i++) begin @(posedge clk); ones += vc; end
        d = real'(ones) / n;  want = real'(code) / 16777216.0;
        $display("sd   code %06h duty %.6f want %.6f", code, d, want);
        if (d - want > 2.0 / n || want - d > 2.0 / n) errs++;
    endtask

    // wait for k new windows, return the last nclk/phsum
    task automatic windows(input int k, output logic [31:0] n, output logic signed [31:0] p);
        logic [15:0] s0;
        for (int i = 0; i < k; i++) begin
            s0 = seq;
            wait (seq != s0);
        end
        n = nclk;  p = phsum;
    endtask

    logic [31:0] n1, n2;
    logic signed [31:0] p1, p2;
    real m1, m2, exp_d;
    initial begin
        repeat (10) @(posedge clk);
        rstn = 1;

        duty(24'h80_0000, 4096);
        duty(24'h00_1000, 1 << 16);
        duty(24'hC0_0001, 4096);
        duty(24'hFF_FFFF, 4096);

        // 2) exactly 10 MHz
        ref_on = 1;  tref = 100.0;
        windows(2, n1, p1);
        windows(1, n1, p1);
        windows(1, n2, p2);
        m1 = real'(p1) / gate;  m2 = real'(p2) / gate;
        $display("ref0 nclk %0d (exp %0d) phase %.3f -> %.3f ok=%0d", n2, 3072 * gate, m1, m2, ok);
        if (n2 > 3072 * gate + 1 || n2 < 3072 * gate - 1 || (m2 - m1) > 0.2 || (m1 - m2) > 0.2 || !ok) errs++;

        // 3) reference faster by 50 ppm: shorter window
        tref = 100.0 / (1.0 + 50e-6);
        windows(2, n1, p1);
        windows(1, n2, p2);
        m1 = real'(p1) / gate;  m2 = real'(p2) / gate;
        exp_d = -3072.0 * gate * 50e-6;
        $display("ref+50ppm nclk %0d (exp %.1f) phase step %.3f (exp %.3f)", n2,
                 3072.0 * gate / (1.0 + 50e-6), m2 - m1, exp_d);
        if (real'(n2) - 3072.0 * gate / (1.0 + 50e-6) > 1.5 ||
            3072.0 * gate / (1.0 + 50e-6) - real'(n2) > 1.5) errs++;
        if ((m2 - m1) - exp_d > 0.3 || exp_d - (m2 - m1) > 0.3) errs++;

        // 4) reference lost
        ref_on = 0;
        repeat (500) @(posedge clk);
        n1 = seq;
        repeat (5000) @(posedge clk);
        $display("ref off: ok=%0d windows %0d", ok, seq - n1);
        if (ok || seq != n1) errs++;

        if (errs == 0) $display("PASS");
        else           $display("FAIL errs=%0d", errs);
        $finish;
    end
endmodule
