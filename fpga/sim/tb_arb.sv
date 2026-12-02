// Тест arb_engine: модель S_AXI_HP0 (AXI3, 64 бита) с задержкой и паузами.
//   1) по кругу: выход = буфер, проход за проходом, без пропусков;
//   2) перезапуск с другой длиной и базой посреди прохода;
//   3) проход на запуск: ровно N отсчётов, между проходами 0;
//   4) I/Q: пары слов (I, Q), отсчёт в такт, по кругу.
`timescale 1ns/1ps
module tb_arb;
    logic clk = 0, rstn = 0;
    always #4.069 clk = ~clk;

    logic        en = 0, mode = 0, restart = 0, trig = 0, iq = 0;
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
        .clk, .rstn, .en_i(en), .mode_i(mode), .iq_i(iq), .base_i(base), .len_i(len),
        .restart_i(restart), .trig_i(trig), .adv_i(1'b1),
        .sample_o(sample), .sample_q_o(sample_q), .armed_o(armed),
        .pass_o(pass), .play_o(play), .ready_o(ready),
        .underrun_o(underrun), .pos_o(pos),
        .m_araddr(araddr), .m_arlen(arlen), .m_arsize(arsize), .m_arburst(arburst),
        .m_arcache(arcache), .m_arprot(arprot), .m_arlock(arlock), .m_arqos(arqos),
        .m_arid(arid), .m_arvalid(arvalid), .m_arready(arready),
        .m_rdata(rdata), .m_rlast(rlast), .m_rvalid(rvalid), .m_rready(rready)
    );

    // --- память: 16-битный отсчёт по адресу a (байты) = f(a/2) ---------------
    function automatic logic [15:0] f(input int k);
        return 16'(k * 40503 + (k >> 5));
    endfunction
    function automatic logic [63:0] word(input logic [31:0] a);
        int k = a >> 1;
        return {f(k + 3), f(k + 2), f(k + 1), f(k)};
    endfunction

    // --- слейв: очередь запросов, задержка 20..40 тактов, паузы в R ----------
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
                    while (($urandom % 10) < 3) begin      // паузы ~30 %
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

    // --- проверка выхода ---------------------------------------------------------
    // sample в такте t+1 — отсчёт, выданный в PLAY в такте t (если был cur_v)
    logic v_d = 0;  logic [27:0] pos_d;  logic [31:0] base_d;
    int errs = 0, nsamp = 0, nunder = 0, npass = 0, nzero_err = 0;
    logic check_zero = 0;
    always @(posedge clk) begin
        if (v_d) begin
            nsamp++;
            if (sample !== signed'(f((base_d >> 1) + pos_d)) ||
                sample_q !== (u.iq_q ? signed'(f((base_d >> 1) + pos_d + 1)) : 16'sd0)) begin
                if (errs < 10) $display("ERR t=%0d pos=%0d got %h exp %h", cyc, pos_d, sample, f((base_d >> 1) + pos_d));
                errs++;
            end
        end else if (check_zero && sample !== 0) nzero_err++;
        v_d    <= (u.ps == u.P_PLAY) && u.cur_v && (u.rs == u.R_RUN) && !u.flush;
        pos_d  <= pos;
        base_d <= u.base_q;
        if (underrun) nunder++;
        if (pass) npass++;
    end

    task pulse_restart; @(posedge clk) restart <= 1; @(posedge clk) restart <= 0; endtask
    task pulse_trig;    @(posedge clk) trig    <= 1; @(posedge clk) trig    <= 0; endtask

    int s0, p0, plen;
    initial begin
        repeat (10) @(posedge clk);
        rstn <= 1;

        // 1) по кругу: 640 отсчётов (10 пакетов), ~20 проходов
        base <= 32'h0000_1000;  len <= 28'd640;  mode <= 0;  en <= 1;
        repeat (14000) @(posedge clk);
        $display("loop: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp, npass, nunder, errs);
        if (npass < 15 || nunder != 0) errs++;

        // 2) перезапуск посреди прохода: другая база и длина (64 — минимум)
        s0 = nsamp;  p0 = npass;
        base <= 32'h0002_0080;  len <= 28'd64;
        pulse_restart;
        repeat (3000) @(posedge clk);
        $display("restart: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp - s0, npass - p0, nunder, errs);
        if (npass - p0 < 30 || nunder != 0) errs++;

        // 3) проход на запуск: 192 отсчёта, три запуска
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

        // 4) I/Q по кругу: 320 пар (len 640 слов)
        en <= 0;  repeat (200) @(posedge clk);
        s0 = nsamp;  p0 = npass;
        base <= 32'h0000_8000;  len <= 28'd640;  mode <= 0;  iq <= 1;  en <= 1;
        repeat (8000) @(posedge clk);
        $display("iq: samples=%0d passes=%0d underruns=%0d errs=%0d", nsamp - s0, npass - p0, nunder, errs);
        if (npass - p0 < 15 || nunder != 0 || nsamp - s0 < 7000) errs++;

        if (errs == 0) $display("PASS");
        else           $display("FAIL errs=%0d", errs);
        $finish;
    end
endmodule
