// Channel 2: ch2_core next to dds_core. In the modes where CH2 must
// repeat CH1 (TRACK with POFF2 = 0, COPY, DDS with the same frequency after a phase
// reset, ARB with Q = I), the outputs are compared bit for bit; plus a 90 deg TRACK offset
// (CH2 = cosine of CH1) and COPY inversion.
`timescale 1ns/1ps
module tb_ch2;

    logic clk = 0;
    always #4.069 clk = ~clk;

    // CH1
    logic               phase_rst = 0, bst_en = 0, trg = 0;
    logic [47:0]        ftw = 48'h0123_4567_89AB, mod_ftw = 48'h0001_0000_0000;
    logic [31:0]        poff = 32'h1000_0000, duty = 32'h6000_0000;
    logic [2:0]         wave = 0, mod_type = 0;
    logic signed [31:0] mod_dev = 0;
    logic signed [15:0] ampl = 16'sh6000, offs = 16'sd100;
    logic signed [15:0] arb_i = 0;
    logic [8:0][17:0]   invs = {18'h10000, 144'd0};
    // CH2
    logic [1:0]         m2 = 0;
    logic [2:0]         w2 = 0;
    logic [47:0]        ftw2 = 0;
    logic [31:0]        poff2 = 0, duty2 = 32'h6000_0000;
    logic signed [15:0] ampl2 = 16'sh6000, offs2 = 16'sd100;
    logic               same_mod = 0, same_bst = 0;   // CH2: modulation / burst as in CH1
    logic [2:0]         mod_shape = 0;
    logic signed [15:0] mod_amc = 16'sh4000;
    logic               bst_gated = 0;

    logic [31:0]        ph;
    logic signed [15:0] y_am;
    logic               gate;
    logic signed [13:0] y1, y2;

    dds_core u1 (
        .clk, .enable_i(1'b1), .phase_rst_i(phase_rst),
        .ftw_i(ftw), .poff_i(poff), .wave_i(wave), .duty_i(duty),
        .blep_i(1'b0), .inv_i(32'd0), .ampl_i(ampl), .offs_i(offs),
        .mod_type_i(mod_type), .mod_shape_i(mod_shape), .mod_ftw_i(mod_ftw),
        .mod_dev_i(mod_dev), .mod_amc_i(mod_amc),
        .mt_ftw_i('0), .mt_poff_i('0), .mt_amp_i({96'd0, 16'h4000, 16'h4000}), .invs_c_i(invs),
        .bst_en_i(bst_en), .bst_gated_i(bst_gated), .bst_ncyc_i(32'd2),
        .bst_trig_i(trg), .bst_stop_i(1'b0), .gate_i(1'b0),
        .arb_i(arb_i), .arb_q_i(arb_i), .arb_iq_i(1'b0),
        .bst_run_o(), .cyc_o(), .ph_msb_o(),
        .ph_o(ph), .y_am_o(y_am), .gate_o(gate),
        .sample_o(y1), .clip_o()
    );

    ch2_core u2 (
        .clk, .enable_i(1'b1), .phase_rst_i(phase_rst), .mode_i(m2),
        .ftw_i(ftw2), .poff_i(poff2), .wave_i(w2), .duty_i(duty2),
        .ampl_i(ampl2), .offs_i(offs2), .invs_c_i(invs),
        .mod_type_i(same_mod ? mod_type : 3'd0), .mod_shape_i(mod_shape), .mod_ftw_i(mod_ftw),
        .mod_dev_i(mod_dev), .mod_amc_i(mod_amc),
        .bst_en_i(same_bst && bst_en), .bst_gated_i(bst_gated), .bst_ncyc_i(32'd2),
        .bst_trig_i(trg), .bst_stop_i(1'b0), .gate_i(1'b0),
        .ph_i(ph), .x_i(y_am), .ch1_gate_i(gate), .arb_q_i(arb_i),
        .bst_run_o(), .ph_msb_o(),
        .sample_o(y2), .clip_o()
    );

    // arb: pseudo-random samples
    always @(posedge clk) arb_i <= $random;

    int errs = 0;

    // n clocks: y2 == y1 (or a function of y1)
    task automatic expect_eq(input string name, input int n, input bit neg = 0);
        int bad = 0, nz = 0;
        for (int i = 0; i < n; i++) begin
            @(negedge clk);
            if (y1 != 0) nz++;
            // inversion: (-x*a) >>> 15 rounds down - 1 LSB tolerance
            if (neg ? (y2 + y1 > 1 || y2 + y1 < -1) : (y1 != y2)) begin
                if (bad < 3) $display("ERR %s: t=%0d y1=%0d y2=%0d", name, i, y1, y2);
                bad++;
            end
        end
        if (nz < n / 4) begin $display("ERR %s: CH1 silent", name); bad++; end
        if (bad) errs++;
        $display("%s: %0d/%0d mismatches", name, bad, n);
    endtask

    task automatic settle();
        repeat (60) @(negedge clk);
    endtask

    task automatic prst();
        @(negedge clk) phase_rst = 1;
        @(negedge clk) phase_rst = 0;
        settle();
    endtask

    initial begin
        repeat (20) @(negedge clk);

        // 1. TRACK, sine with FM and inv-sinc: exact match
        invs = {18'h1_2000, 18'h3_F000, 18'h0_0800, 18'h3_FC00, 18'h0_0200, 126'd0};
        ampl = 16'sh3000; ampl2 = 16'sh3000;
        mod_type = 3'd2; mod_dev = 32'sh0010_0000;
        m2 = 1; poff2 = 0; w2 = 0;
        settle();
        expect_eq("track sine+FM+invsinc", 3000);

        // 2. TRACK, triangle, square, saw (CH1 without BLEP)
        mod_type = 0; invs = {18'h10000, 144'd0}; ampl = 16'sh6000; ampl2 = 16'sh6000;
        wave = 2; w2 = 2; settle(); expect_eq("track tri", 2000);
        wave = 1; w2 = 1; settle(); expect_eq("track square", 2000);
        wave = 3; w2 = 3; settle(); expect_eq("track saw", 2000);

        // 3. TRACK + CH1 burst: CH2 is silent outside the packet just the same
        wave = 0; w2 = 0; bst_en = 1; ftw = 48'h0400_0000_0000;
        settle();
        fork
            expect_eq("track burst", 600);
            begin
                repeat (100) @(negedge clk);
                @(negedge clk) trg = 1;
                @(negedge clk) trg = 0;
            end
        join
        bst_en = 0;

        // 4. COPY: the same waveform; inversion (AMPL2 = -AMPL, OFFS = 0)
        m2 = 2; wave = 1; offs = 0; offs2 = 0;
        settle(); expect_eq("copy square", 2000);
        ampl2 = -ampl; settle(); expect_eq("copy inverted", 2000, 1);
        ampl2 = ampl; offs = 16'sd100; offs2 = 16'sd100;

        // 5. DDS: own phase, the same frequency after a common reset
        m2 = 0; wave = 0; w2 = 0; ftw = 48'h0123_4567_89AB; ftw2 = ftw; poff2 = poff;
        prst(); expect_eq("dds sine coherent", 3000);
        wave = 2; w2 = 2; prst(); expect_eq("dds tri coherent", 2000);

        // 5b. DDS + own modulation/burst with the same parameters as CH1
        same_mod = 1; same_bst = 1; mod_ftw = 48'h0001_0000_0000;
        wave = 0; w2 = 0;
        mod_type = 2; mod_dev = 32'sh0010_0000; prst(); expect_eq("dds FM", 3000);
        mod_type = 3; mod_dev = 32'sh2000_0000; prst(); expect_eq("dds PM", 3000);
        mod_type = 1; mod_dev = 32'sh2000; mod_amc = 16'sh4000; prst(); expect_eq("dds AM", 3000);
        mod_type = 2; mod_shape = 6; mod_dev = 32'sh0080_0000; prst(); expect_eq("dds FSK", 3000);
        wave = 1; w2 = 1; mod_type = 4; mod_shape = 2; mod_dev = 32'sh4000_0000;
        prst(); expect_eq("dds PWM", 3000);
        mod_type = 0; mod_shape = 0; mod_amc = 16'sh4000; wave = 0; w2 = 0;
        bst_en = 1; ftw = 48'h0400_0000_0000; ftw2 = ftw;
        prst();
        fork
            expect_eq("dds burst", 600);
            begin
                repeat (100) @(negedge clk);
                @(negedge clk) trg = 1;
                @(negedge clk) trg = 0;
            end
        join
        bst_en = 0; same_mod = 0; same_bst = 0;
        ftw = 48'h0123_4567_89AB; ftw2 = ftw;

        // 6. ARB: CH1 = I without upconversion, CH2 = Q (here Q = I)
        wave = 7; m2 = 3;
        settle(); expect_eq("arb dual", 2000);

        // 7. TRACK + 90 deg: after a phase reset CH2 with POFF2 = 90 deg repeats CH2
        //    with POFF2 = 0 at CH1 POFF + 90 deg (CH2 phase = CH1 phase + POFF2)
        wave = 0; w2 = 0; m2 = 1; poff2 = 32'h4000_0000;
        prst();
        begin
            int bad = 0;
            logic signed [13:0] s2 [0:1999];
            for (int i = 0; i < 2000; i++) begin @(negedge clk); s2[i] = y2; end
            poff = poff + 32'h4000_0000; poff2 = 0;
            prst();
            for (int i = 0; i < 2000; i++) begin
                @(negedge clk);
                if (y2 != s2[i]) bad++;
            end
            if (bad) errs++;
            $display("track +90: %0d/2000 mismatches", bad);
        end

        if (errs == 0) $display("PASS");
        else           $display("FAIL (%0d)", errs);
        $finish;
    end

endmodule
