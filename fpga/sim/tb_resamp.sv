// arb_resamp test: coefficients from resamp_coef.mem (sw/awg/resamp.py),
// loaded through the write port; the source is a complex exponential
// exp(j*2*pi*f*n), the sample one clock after adv (like arb_engine).
// The output is written to rs_<name>.txt, the spectrum is checked by analyze_resamp.py.
// Also: bypass (y = x) and hold (the sample is taken in the first clock after).
`timescale 1ns/1ps
module tb_resamp;
    logic clk = 0;
    always #4.069 clk = ~clk;

    logic        bypass = 0, hold = 0, we = 0;
    logic [31:0] step = 32'h4000_0000;
    logic [14:0] waddr = 0;
    logic signed [17:0] wdata = 0;
    logic        adv;
    logic signed [15:0] xi = 0, xq = 0, yi, yq;

    arb_resamp u (
        .clk, .bypass_i(bypass), .hold_i(hold), .step_i(step), .adv_o(adv),
        .xi_i(xi), .xq_i(xq), .yi_o(yi), .yq_o(yq),
        .coef_we_i(we), .coef_addr_i(waddr), .coef_data_i(wdata)
    );

    // source
    real    f = 0.1;
    longint n = 0;
    localparam real A = 30000.0;
    localparam real PI2 = 6.283185307179586;
    always @(posedge clk)
        if (adv) begin
            xi <= 16'($rtoi(A * $cos(PI2 * f * n) + (A * $cos(PI2 * f * n) >= 0 ? 0.5 : -0.5)));
            xq <= 16'($rtoi(A * $sin(PI2 * f * n) + (A * $sin(PI2 * f * n) >= 0 ? 0.5 : -0.5)));
            n  <= n + 1;
        end

    logic [17:0] coef [32768];
    int errs = 0;

    task automatic run(input string name, input logic [31:0] st, input real fr, input int settle);
        int fd;
        step = st;  f = fr;
        repeat (settle) @(posedge clk);
        fd = $fopen({"rs_", name, ".txt"}, "w");
        for (int i = 0; i < 32768; i++) begin
            @(posedge clk);
            $fdisplay(fd, "%0d %0d", yi, yq);
        end
        $fclose(fd);
    endtask

    int fd_list;
    int nadv, first;
    initial begin
        $readmemh("resamp_coef.mem", coef);
        repeat (5) @(posedge clk);
        for (int a = 0; a < 32768; a++) begin
            @(posedge clk);  we <= 1;  waddr <= 15'(a);  wdata <= coef[a];
        end
        @(posedge clk);  we <= 0;

        fd_list = $fopen("rs_cases.txt", "w");
        // name, STEP = Fin/fs*2^32, f (cycles per input sample)
        run("r030", 32'h4CCC_CCCD,  0.37,  300);   // near the band edge
        $fdisplay(fd_list, "r030 %0d %f", 32'h4CCC_CCCD, 0.37);
        run("r093", 32'hEE14_7AE1, -0.20,  300);
        $fdisplay(fd_list, "r093 %0d %f", 32'hEE14_7AE1, -0.20);
        run("r005", 32'h0CCC_CCCD,  0.33, 1500);   // large factor
        $fdisplay(fd_list, "r005 %0d %f", 32'h0CCC_CCCD, 0.33);
        run("r0999", 32'hFFBE_76C9,  0.05,  300);  // almost 1:1
        $fdisplay(fd_list, "r0999 %0d %f", 32'hFFBE_76C9, 0.05);
        run("r0008", 32'h0215_5555,  0.10, 5000);  // 1 Msps -> 122.88 Msps
        $fdisplay(fd_list, "r0008 %0d %f", 32'h0215_5555, 0.10);
        $fclose(fd_list);

        // bypass: adv every clock, y(t+1) = x(t)
        bypass <= 1;  f = 0.01;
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

        // hold: while 1 - no adv; after release adv in the very first clock
        step = 32'h0100_0000;                     // 1/256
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
