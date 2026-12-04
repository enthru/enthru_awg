// arb_engine -> arb_resamp chain, as in awg_top: I/Q, sparse adv
// (Fin = 1 Msps at fs = 122.88 Msps), DDR - a model with latencies.
// The memory holds a complex tone f = 0.1 (cycles per sample), the output is written to
// rs_chain.txt for analyze_resamp.py.
`timescale 1ns/1ps
module tb_arb_rs;
    logic clk = 0, rstn = 0;
    always #4.069 clk = ~clk;

    logic        en = 0;
    logic signed [15:0] xi, xq, yi, yq;
    logic        adv, armed, pass, play, ready, underrun;
    logic [27:0] pos;
    logic [31:0] araddr;  logic [3:0] arlen;  logic [2:0] arsize;
    logic [1:0]  arburst; logic [3:0] arcache; logic [2:0] arprot;
    logic [1:0]  arlock;  logic [3:0] arqos;   logic [5:0] arid;
    logic        arvalid, arready = 0;
    logic [63:0] rdata = 0;
    logic        rlast = 0, rvalid = 0, rready;
    logic        we = 0;  logic [14:0] waddr = 0;  logic signed [17:0] wdata = 0;
    localparam logic [31:0] STEP = 32'h0215_5555;
    localparam int NS = 1000;                         // samples in the buffer (100 periods)

    arb_engine u (
        .clk, .rstn, .en_i(en), .mode_i(1'b0), .iq_i(1'b1), .seq_i(1'b0),
        .seq_we_i(1'b0), .seq_waddr_i(10'd0), .seq_wdata_i(32'd0),
        .done_o(), .mark_o(), .entry_o(),
        .base_i(32'h0), .len_i(28'(2 * NS)), .restart_i(1'b0), .trig_i(1'b0), .adv_i(adv),
        .sample_o(xi), .sample_q_o(xq), .pass_o(pass), .play_o(play), .ready_o(ready),
        .armed_o(armed), .underrun_o(underrun), .pos_o(pos),
        .m_araddr(araddr), .m_arlen(arlen), .m_arsize(arsize), .m_arburst(arburst),
        .m_arcache(arcache), .m_arprot(arprot), .m_arlock(arlock), .m_arqos(arqos),
        .m_arid(arid), .m_arvalid(arvalid), .m_arready(arready),
        .m_rdata(rdata), .m_rlast(rlast), .m_rvalid(rvalid), .m_rready(rready)
    );
    arb_resamp r (
        .clk, .bypass_i(1'b0), .hold_i(armed), .step_i(STEP), .adv_o(adv),
        .xi_i(xi), .xq_i(xq), .yi_o(yi), .yq_o(yq),
        .coef_we_i(we), .coef_addr_i(waddr), .coef_data_i(wdata)
    );

    // word k (16 bits) of the buffer: even - I, odd - Q of sample k/2
    function automatic logic [15:0] f(input int k);
        int m;  real ph;
        m = (k >> 1) % NS;
        ph = 6.283185307179586 * 0.1 * m;
        return (k & 1) ? 16'($rtoi($floor(30000.0 * $sin(ph) + 0.5)))
                       : 16'($rtoi($floor(30000.0 * $cos(ph) + 0.5)));
    endfunction
    function automatic logic [63:0] word(input logic [31:0] a);
        int k = a >> 1;
        return {f(k + 3), f(k + 2), f(k + 1), f(k)};
    endfunction

    // --- slave: request queue, 20..40 clock latency, stalls in R ---------------
    logic [31:0] q_addr [$];
    int          q_time [$];
    int          cyc = 0;
    int          nburst_err = 0;
    always @(posedge clk) begin
        cyc <= cyc + 1;
        arready <= ($urandom % 4) != 0;
        if (arvalid && arready) begin
            if (arlen != 15 || arsize != 3 || arburst != 1 || araddr[6:0] != 0)
                nburst_err++;
            q_addr.push_back(araddr);
            q_time.push_back(cyc + 20 + $urandom % 20);
        end
    end

    initial begin : rch
        logic [31:0] a;
        forever begin
            @(posedge clk);
            rvalid <= 0;  rlast <= 0;
            if (q_addr.size() && q_time[0] <= cyc) begin
                a = q_addr.pop_front();  void'(q_time.pop_front());
                for (int i = 0; i < 16; i++) begin
                    while (($urandom % 10) < 3) begin      // stalls ~30 %
                        rvalid <= 0;  @(posedge clk);
                    end
                    rvalid <= 1;  rdata <= word(a + 8 * i);  rlast <= (i == 15);
                    @(posedge clk);
                    while (!rready) @(posedge clk);
                end
                rvalid <= 0;  rlast <= 0;
            end
        end
    end


    logic [17:0] coef [32768];
    int nunder = 0;
    always @(posedge clk) if (underrun) nunder++;
    initial begin
        int fd;
        $readmemh("resamp_coef.mem", coef);
        repeat (5) @(posedge clk);
        for (int a = 0; a < 32768; a++) begin
            @(posedge clk);  we <= 1;  waddr <= 15'(a);  wdata <= coef[a];
        end
        @(posedge clk);  we <= 0;
        rstn <= 1;  en <= 1;
        repeat (8000) @(posedge clk);
        fd = $fopen("rs_chain.txt", "w");
        for (int i = 0; i < 65536; i++) begin
            @(posedge clk);
            $fdisplay(fd, "%0d %0d", yi, yq);
        end
        $fclose(fd);
        fd = $fopen("rs_cases.txt", "w");
        $fdisplay(fd, "chain %0d %f", STEP, 0.1);
        $fclose(fd);
        if (nunder) $display("ERR underruns %0d", nunder);
        else        $display("PASS-INLINE");
        $finish;
    end
endmodule
