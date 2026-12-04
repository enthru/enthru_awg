// arb_cic test (z010 profile): random samples and a tone, different k; the inputs
// (per adv) and the output (every clock) are written to cic_<name>_x.txt / _y.txt,
// analyze_cic.py compares them with the exact model (cicresamp.cic_model) bit for bit.
// Also: bypass (y = x), hold (the first adv in the first clock after release),
// k change on the fly (state is reset, no garbage), k = 16 (DC).
`timescale 1ns/1ps
module tb_cic;
    logic clk = 0;
    always #4.069 clk = ~clk;

    logic        bypass = 0, hold = 1;
    logic [31:0] step = 32'h8000_0000;
    logic        adv;
    logic signed [15:0] xi = 0, xq = 0, yi, yq;

    arb_cic u (
        .clk, .bypass_i(bypass), .hold_i(hold), .step_i(step), .adv_o(adv),
        .xi_i(xi), .xq_i(xq), .yi_o(yi), .yq_o(yq)
    );

    int mode = 0;           // 0 - random, 1 - tone, 2 - constant
    real f = 0.1;
    longint n = 0;
    int fx = 0;
    localparam real PI2 = 6.283185307179586;
    always @(posedge clk)
        if (adv) begin
            unique case (mode)
                0: begin xi <= 16'($urandom);  xq <= 16'($urandom); end
                1: begin xi <= 16'($rtoi(32000.0 * $cos(PI2 * f * n)));
                         xq <= 16'($rtoi(32000.0 * $sin(PI2 * f * n))); end
                default: begin xi <= 16'sd20000;  xq <= -16'sd20000; end
            endcase
            n <= n + 1;
        end
    // recorded input: the sample that arrived one clock after adv
    logic adv1 = 0;
    always @(posedge clk) begin
        adv1 <= adv;
        if (adv1 && fx != 0) $fdisplay(fx, "%0d %0d", xi, xq);
    end

    int errs = 0;
    task automatic run(input string name, input int k, input int md, input int ncyc);
        int fy;
        @(posedge clk) hold <= 1;
        step <= 32'd1 << (32 - k);  mode = md;  n = 0;
        repeat (8) @(posedge clk);
        fx = $fopen({"cic_", name, "_x.txt"}, "w");
        fy = $fopen({"cic_", name, "_y.txt"}, "w");
        @(posedge clk) hold <= 0;
        for (int i = 0; i < ncyc; i++) begin
            @(posedge clk);
            $fdisplay(fy, "%0d %0d", yi, yq);
        end
        @(posedge clk);
        $fclose(fx);  fx = 0;
        $fclose(fy);
    endtask

    int fl, nadv, first;
    initial begin
        repeat (5) @(posedge clk);
        fl = $fopen("cic_cases.txt", "w");
        run("k1r", 1, 0, 6000);    $fdisplay(fl, "k1r 1");
        run("k2r", 2, 0, 6000);    $fdisplay(fl, "k2r 2");
        run("k4r", 4, 0, 12000);   $fdisplay(fl, "k4r 4");
        run("k7t", 7, 1, 40000);   $fdisplay(fl, "k7t 7");
        run("k9r", 9, 0, 40000);   $fdisplay(fl, "k9r 9");
        run("k11r", 11, 0, 60000); $fdisplay(fl, "k11r 11");
        $fclose(fl);

        // k = 16: a constant -> the same constant at the output after 5 samples
        @(posedge clk) hold <= 1;  step <= 32'h0001_0000;  mode = 2;
        repeat (4) @(posedge clk);
        @(posedge clk) hold <= 0;
        repeat (65536 * 7) @(posedge clk);
        #1;
        if (yi !== 16'sd20000 || yq !== -16'sd20000) begin
            $display("ERR k16 DC: %0d %0d", yi, yq);  errs++;
        end
        // k change on the fly (16 -> 3): reset, then an exact constant again
        @(posedge clk) step <= 32'h2000_0000;
        repeat (100) @(posedge clk);
        #1;
        if (yi !== 16'sd20000 || yq !== -16'sd20000) begin
            $display("ERR k change: %0d %0d", yi, yq);  errs++;
        end

        // bypass: adv every clock, y(t+1) = x(t)
        bypass <= 1;  mode = 0;
        repeat (10) @(posedge clk);
        #1;
        for (int i = 0; i < 200; i++) begin
            logic signed [15:0] x0;
            x0 = xi;
            @(posedge clk);  #1;
            if (!adv || yi !== x0) begin
                if (errs < 5) $display("ERR bypass i=%0d adv=%b y=%0d x=%0d", i, adv, yi, x0);
                errs++;
            end
        end
        bypass <= 0;

        // hold: while 1 - no adv; after release adv in the very first clock, then every R
        step = 32'h0100_0000;                     // R = 256
        @(posedge clk) hold <= 1;
        nadv = 0;
        repeat (600) begin @(posedge clk); #1; if (adv) nadv++; end
        if (nadv > 1) begin $display("ERR hold: adv during hold (%0d)", nadv); errs++; end
        @(posedge clk) hold <= 0;
        first = -1;  nadv = 0;
        for (int i = 0; i < 300; i++) begin
            @(posedge clk); #1;
            if (adv) begin
                if (nadv == 0) first = i;
                else if (i - first != 256) begin
                    $display("ERR hold: second adv after %0d", i - first); errs++;
                end
                nadv++;
            end
        end
        if (nadv != 2) begin $display("ERR hold: %0d adv after release", nadv); errs++; end
        if (first != 0) begin $display("ERR hold: first adv at %0d", first); errs++; end

        if (errs == 0) $display("PASS-INLINE");
        else           $display("FAIL errs=%0d", errs);
        $finish;
    end
endmodule
