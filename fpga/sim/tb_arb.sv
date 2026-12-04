// arb_engine test: an S_AXI_HP0 model (AXI3, 64 bits) with latency and stalls.
//   1) loop: output = buffer, pass after pass, without gaps;
//   2) restart with a different length and base in the middle of a pass;
//   3) one pass per trigger: exactly N samples, 0 between passes;
//   4) I/Q: word pairs (I, Q), one sample per clock, in a loop.
//   5) sequencer: a chain of entries with repeats, marker, in a loop - bit-exact stream;
//   6) WAIT + STOP: the sequence once per trigger, then done and 0;
//   7) "until trigger" (LOOPS = 0): a transition on a trigger without gaps, exactly once.
`timescale 1ns/1ps
module tb_arb;
    logic clk = 0, rstn = 0;
    always #4.069 clk = ~clk;

    logic        en = 0, mode = 0, restart = 0, trig = 0, iq = 0, seq = 0;
    logic        seq_we = 0;  logic [9:0] seq_waddr = 0;  logic [31:0] seq_wdata = 0;
    logic        done, mark;  logic [7:0] entry;
    logic [31:0] base = 0;
    logic [27:0] len = 0;
    logic signed [15:0] sample, sample_q;
    logic        armed;
    logic        pass, play, ready, underrun;
    logic [27:0] pos;

    logic [31:0] araddr;  logic [3:0] arlen;  logic [2:0] arsize;
    logic [1:0]  arburst; logic [3:0] arcache; logic [2:0] arprot;
    logic [1:0]  arlock;  logic [3:0] arqos;   logic [5:0] arid;
    logic        arvalid, arready = 0;
    logic [63:0] rdata = 0;
    logic        rlast = 0, rvalid = 0, rready;

    arb_engine u (
        .clk, .rstn, .en_i(en), .mode_i(mode), .iq_i(iq), .seq_i(seq),
        .base_i(base), .len_i(len),
        .restart_i(restart), .trig_i(trig), .adv_i(1'b1),
        .seq_we_i(seq_we), .seq_waddr_i(seq_waddr), .seq_wdata_i(seq_wdata),
        .done_o(done), .mark_o(mark), .entry_o(entry),
        .sample_o(sample), .sample_q_o(sample_q), .armed_o(armed),
        .pass_o(pass), .play_o(play), .ready_o(ready),
        .underrun_o(underrun), .pos_o(pos),
        .m_araddr(araddr), .m_arlen(arlen), .m_arsize(arsize), .m_arburst(arburst),
        .m_arcache(arcache), .m_arprot(arprot), .m_arlock(arlock), .m_arqos(arqos),
        .m_arid(arid), .m_arvalid(arvalid), .m_arready(arready),
        .m_rdata(rdata), .m_rlast(rlast), .m_rvalid(rvalid), .m_rready(rready)
    );

    // --- memory: 16-bit sample at address a (bytes) = f(a/2) -------------------
    function automatic logic [15:0] f(input int k);
        return 16'(k * 40503 + (k >> 5));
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

    // --- output check ------------------------------------------------------------
    // sample at clock t+1 - the sample issued in PLAY at clock t (if cur_v was set)
    logic v_d = 0;  logic [27:0] pos_d;  logic [31:0] base_d;
    int errs = 0, nsamp = 0, nunder = 0, npass = 0, nzero_err = 0;
    logic check_zero = 0;
    logic seqchk = 0;                      // sequencer: accumulate the stream in got
    logic signed [15:0] got [$];
    logic               got_mark [$];
    logic mark_d = 0;
    always @(posedge clk) begin
        if (v_d && seqchk) begin
            nsamp++;
            got.push_back(sample);
            got_mark.push_back(mark_d);
        end else if (v_d && !seq) begin
            nsamp++;
            if (sample !== signed'(f((base_d >> 1) + pos_d)) ||
                sample_q !== (u.iq_q ? signed'(f((base_d >> 1) + pos_d + 1)) : 16'sd0)) begin
                if (errs < 10) $display("ERR t=%0d pos=%0d got %h exp %h", cyc, pos_d, sample, f((base_d >> 1) + pos_d));
                errs++;
            end
        end else if (check_zero && sample !== 0) nzero_err++;
        v_d    <= (u.ps == u.P_PLAY) && u.cur_v && u.active && !u.flush;
        mark_d <= mark;
        pos_d  <= pos;
        base_d <= {u.base0_q, 7'd0};
        if (underrun) nunder++;
        if (pass) npass++;
    end

    task pulse_restart; @(posedge clk) restart <= 1; @(posedge clk) restart <= 0; endtask
    task pulse_trig;    @(posedge clk) trig    <= 1; @(posedge clk) trig    <= 0; endtask

    task wr_entry(input int i, input logic [31:0] b, l, loops, ctl);
        logic [31:0] v [4];
        v[0] = b;  v[1] = l;  v[2] = loops;  v[3] = ctl;
        for (int w = 0; w < 4; w++) begin
            @(posedge clk) seq_we <= 1;  seq_waddr <= 10'(i * 4 + w);  seq_wdata <= v[w];
        end
        @(posedge clk) seq_we <= 0;
    endtask
    localparam logic [31:0] WAIT = 32'h100, MARK = 32'h200, STOP = 32'h400;

    // expected stream: samples of the segment (base b, n words)
    logic signed [15:0] expq [$];
    logic               expm [$];
    task exp_seg(input logic [31:0] b, input int n, input logic m);
        for (int k = 0; k < n; k++) begin
            expq.push_back(signed'(f((b >> 1) + k)));  expm.push_back(m);
        end
    endtask
    task cmp_stream(input string what);
        int n, e = 0;
        n = (got.size() < expq.size()) ? got.size() : expq.size();
        for (int k = 0; k < n; k++)
            if (got[k] !== expq[k] || got_mark[k] !== expm[k]) begin
                if (e < 5) $display("ERR %s k=%0d got %h/%0d exp %h/%0d", what, k, got[k], got_mark[k], expq[k], expm[k]);
                e++;
            end
        $display("%s: got=%0d exp=%0d mismatches=%0d", what, got.size(), expq.size(), e);
        if (e) errs++;
    endtask

    int s0, p0, plen;
    initial begin
        repeat (10) @(posedge clk);
        rstn <= 1;

        // 1) loop: 640 samples (10 bursts), ~20 passes
        base <= 32'h0000_1000;  len <= 28'd640;  mode <= 0;  en <= 1;
        repeat (6000) @(posedge clk);
        pulse_trig;                          // in loop mode a trigger changes nothing
        repeat (8000) @(posedge clk);
        $display("loop: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp, npass, nunder, errs);
        if (npass < 15 || nunder != 0) errs++;

        // 2) restart in the middle of a pass: another base and length (64 - minimum)
        s0 = nsamp;  p0 = npass;
        base <= 32'h0002_0080;  len <= 28'd64;
        pulse_restart;
        repeat (3000) @(posedge clk);
        $display("restart: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp - s0, npass - p0, nunder, errs);
        if (npass - p0 < 30 || nunder != 0) errs++;

        // 3) one pass per trigger: 192 samples, three triggers
        en <= 0;  repeat (200) @(posedge clk);
        base <= 32'h0000_4000;  len <= 28'd192;  mode <= 1;  en <= 1;
        wait (ready);
        repeat (50) @(posedge clk);
        check_zero <= 1;
        for (int k = 0; k < 3; k++) begin
            s0 = nsamp;  p0 = npass;
            pulse_trig;
            repeat (400) @(posedge clk);
            plen = nsamp - s0;
            $display("single %0d: samples=%0d passes=%0d", k, plen, npass - p0);
            if (plen != 192 || npass - p0 != 1) errs++;
        end
        check_zero <= 0;
        if (armed !== 1'b1) begin $display("ERR armed_o"); errs++; end
        $display("zero errs between passes=%0d, bad bursts=%0d, underruns=%0d", nzero_err, nburst_err, nunder);
        if (nzero_err || nburst_err || nunder) errs++;

        // 4) I/Q in a loop: 320 pairs (len 640 words)
        en <= 0;  repeat (200) @(posedge clk);
        s0 = nsamp;  p0 = npass;
        base <= 32'h0000_8000;  len <= 28'd640;  mode <= 0;  iq <= 1;  en <= 1;
        repeat (8000) @(posedge clk);
        $display("iq: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp - s0, npass - p0, nunder, errs);
        if (npass - p0 < 15 || nunder != 0 || nsamp - s0 < 7000) errs++;

        // 5) sequencer in a loop: 0: Ax3 (128) -> 1: Bx2 (64, MARK) -> 2: Cx1 (192) -> 0
        en <= 0;  iq <= 0;  repeat (200) @(posedge clk);
        wr_entry(0, 32'h0001_0000, 128, 3, 1);
        wr_entry(1, 32'h0002_0000,  64, 2, 2 | MARK);
        wr_entry(2, 32'h0003_0080, 192, 1, 0);
        got.delete();  got_mark.delete();  expq.delete();  expm.delete();
        for (int r = 0; r < 10; r++) begin
            repeat (3) exp_seg(32'h0001_0000, 128, 0);
            repeat (2) exp_seg(32'h0002_0000,  64, 1);
            exp_seg(32'h0003_0080, 192, 0);
        end
        seqchk <= 1;  seq <= 1;  mode <= 0;  en <= 1;
        repeat (6000) @(posedge clk);
        seqchk <= 0;
        cmp_stream("seq loop");
        if (got.size() < 4000 || nunder != 0) errs++;

        // 6) WAIT + STOP: 0: A×2 (64, WAIT) -> 1: B×1 (128, STOP)
        en <= 0;  repeat (200) @(posedge clk);
        wr_entry(0, 32'h0004_0000,  64, 2, 1 | WAIT);
        wr_entry(1, 32'h0005_0000, 128, 1, STOP);
        got.delete();  got_mark.delete();  expq.delete();  expm.delete();
        repeat (2) exp_seg(32'h0004_0000, 64, 0);
        exp_seg(32'h0005_0000, 128, 0);
        seqchk <= 1;  en <= 1;
        wait (armed);
        repeat (300) @(posedge clk);
        if (got.size() != 0) begin $display("ERR played before trigger"); errs++; end
        pulse_trig;
        repeat (600) @(posedge clk);
        pulse_trig;                          // after STOP - nothing
        repeat (300) @(posedge clk);
        seqchk <= 0;
        cmp_stream("seq wait/stop");
        if (got.size() != 256) errs++;
        if (done !== 1'b1 || sample !== 0) begin $display("ERR done_o/sample after STOP"); errs++; end

        // 7) "until trigger": 0: A (64, LOOPS 0) -> 1: Bx1 (128, MARK) -> 0
        en <= 0;  repeat (200) @(posedge clk);
        wr_entry(0, 32'h0006_0000,  64, 0, 1);
        wr_entry(1, 32'h0007_0000, 128, 1, 0 | MARK);
        got.delete();  got_mark.delete();
        seqchk <= 1;  en <= 1;
        repeat (3000) @(posedge clk);
        pulse_trig;                          // B - after the passes already in the FIFO
        repeat (7000) @(posedge clk);
        seqchk <= 0;
        begin
            int k = 0, na = 0, nb = 0, bad = 0, nmb = 0;
            logic signed [15:0] a0, b0;
            a0 = signed'(f(32'h0006_0000 >> 1));  b0 = signed'(f(32'h0007_0000 >> 1));
            while (k + 128 <= got.size()) begin
                if (got[k] === a0) begin
                    for (int j = 0; j < 64; j++)
                        if (got[k+j] !== signed'(f((32'h0006_0000 >> 1) + j)) || got_mark[k+j]) bad++;
                    na++;  k += 64;
                end else if (got[k] === b0) begin
                    for (int j = 0; j < 128; j++)
                        if (got[k+j] !== signed'(f((32'h0007_0000 >> 1) + j)) || !got_mark[k+j]) bad++;
                    nb++;  k += 128;
                end else begin bad++;  k += 1; end
            end
            $display("seq until-trig: A passes=%0d B passes=%0d bad=%0d underruns=%0d", na, nb, bad, nunder);
            if (nb != 1 || na < 60 || bad || nunder) errs++;
        end

        if (errs == 0) $display("PASS");
        else           $display("FAIL errs=%0d", errs);
        $finish;
    end
endmodule
