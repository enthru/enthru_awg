// awg_regs + dds_core check: AXI4-Lite exchange (with a check of the handshake
// order), shadow registers/APPLY, ID, phase reset, saw frequency.
`timescale 1ns/1ps
module tb_awg_regs;

    logic clk = 0;
    always #4.069 clk = ~clk;
    logic rstn = 0;

    logic [15:0] awaddr = 0, araddr = 0;
    logic        awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
    logic [31:0] wdata = 0;
    logic        awready, wready, bvalid, arready, rvalid;
    logic [1:0]  bresp, rresp;
    logic [31:0] rdata;

    logic               enable, phase_rst, clip;
    logic [47:0]        ftw;
    logic [31:0]        poff, duty;
    logic [2:0]         wave;
    logic               blep;
    logic [31:0]        inv;
    logic signed [15:0] ampl, offs;
    logic signed [13:0] sample;
    logic [2:0]         mod_type, mod_shape;
    logic [47:0]        mod_ftw;
    logic signed [31:0] mod_dev;
    logic signed [15:0] mod_amc;
    logic [1:0]         swp_mode;
    logic               swp_single, swp_trig;
    logic [47:0]        swp_start, swp_stop;
    logic [63:0]        swp_step, swp_rstep;
    logic [31:0]        swp_holde, swp_holds, swp_mark;
    logic [7:0][47:0]   mt_ftw;
    logic [7:0][31:0]   mt_poff;
    logic [7:0][15:0]   mt_amp;
    logic [8:0][17:0]   invs_c;
    logic [47:0]        tt_ftw;
    logic [31:0]        tt_poff;
    logic signed [15:0] tt_a1, tt_a2;
    assign tt_ftw = mt_ftw[1];  assign tt_poff = mt_poff[1];
    assign tt_a1 = mt_amp[0];   assign tt_a2 = mt_amp[1];
    logic [5:0]         att_code;
    logic               att_load, att_busy, att_clk, att_le, att_data;
    logic [2:0]         lcd_ctl;
    logic               arb_en, arb_mode, arb_restart, arb_under = 0;
    logic [31:0]        arb_base;
    logic [27:0]        arb_len;
    int                 n_restart = 0;
    always @(posedge clk) if (arb_restart) n_restart++;
    logic               arb_iq, arb_rs, coef_we, arb_seq, seq_we;
    logic               ref_oe;
    logic               arb_dual, ch2_en, ch2_clip = 0;
    logic [1:0]         ch2_mode;
    logic [2:0]         ch2_wave;
    logic [47:0]        ch2_ftw;
    logic [31:0]        ch2_poff, ch2_duty;
    logic signed [15:0] ch2_ampl, ch2_offs;
    logic [2:0]         ch2_mod_type, ch2_mod_shape;
    logic [47:0]        ch2_mod_ftw, ch2_swp_start, ch2_swp_stop;
    logic signed [31:0] ch2_mod_dev;
    logic [63:0]        ch2_swp_step;
    logic [31:0]        ch2_bst_ncyc;
    logic [1:0]         ch2_swp_mode;
    logic               ch2_swp_trig, ch2_bst_en, ch2_bst_gated, route_swap, route_comb;
    int                 n_swp2 = 0;
    always @(posedge clk) if (ch2_swp_trig) n_swp2++;
    logic [23:0]        ref_dac;
    logic [15:0]        ref_gate;
    logic [9:0]         seq_waddr;
    logic [31:0]        seq_wdata;
    int                 n_sw = 0;
    logic [9:0]         sw_addr [3];
    logic [31:0]        sw_data [3];
    always @(posedge clk) if (seq_we) begin
        if (n_sw < 3) begin sw_addr[n_sw] = seq_waddr; sw_data[n_sw] = seq_wdata; end
        n_sw++;
    end
    logic [31:0]        arb_step;
    logic [14:0]        coef_addr;
    logic signed [17:0] coef_data;
    int                 n_cw = 0;
    logic [14:0]        cw_addr [4];
    logic [17:0]        cw_data [4];
    always @(posedge clk) if (coef_we) begin
        if (n_cw < 4) begin cw_addr[n_cw] = coef_addr; cw_data[n_cw] = coef_data; end
        n_cw++;
    end

    awg_regs dut (
        .clk, .rstn,
        .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready),
        .s_wdata(wdata), .s_wstrb(4'hF), .s_wvalid(wvalid), .s_wready(wready),
        .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
        .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready),
        .s_rdata(rdata), .s_rresp(rresp), .s_rvalid(rvalid), .s_rready(rready),
        .enable_o(enable), .phase_rst_o(phase_rst),
        .ftw_o(ftw), .poff_o(poff), .wave_o(wave), .duty_o(duty),
        .blep_o(blep), .inv_o(inv),
        .ampl_o(ampl), .offs_o(offs), .clip_i(clip),
        .mod_type_o(mod_type), .mod_shape_o(mod_shape), .mod_ftw_o(mod_ftw),
        .mod_dev_o(mod_dev), .mod_amc_o(mod_amc),
        .swp_mode_o(swp_mode), .swp_single_o(swp_single),
        .swp_start_o(swp_start), .swp_stop_o(swp_stop),
        .swp_step_o(swp_step), .swp_rstep_o(swp_rstep),
        .swp_hold_stop_o(swp_holde), .swp_hold_start_o(swp_holds),
        .swp_mark_o(swp_mark), .swp_trig_o(swp_trig),
        .swp_running_i(1'b1), .swp_marker_i(1'b0), .swp_ftw_i(48'h1234_5678_9ABC),
        .mt_ftw_o(mt_ftw), .mt_poff_o(mt_poff), .mt_amp_o(mt_amp), .invs_c_o(invs_c),
        .trg_ext_i(1'b0), .bst_run_i(1'b0), .trg_count_i(16'd0),
        .att_code_o(att_code), .att_load_o(att_load), .att_busy_i(att_busy),
        .lcd_ctl_o(lcd_ctl),
        .arb_en_o(arb_en), .arb_mode_o(arb_mode), .arb_base_o(arb_base),
        .arb_len_o(arb_len), .arb_restart_o(arb_restart),
        .arb_iq_o(arb_iq), .arb_rs_o(arb_rs), .arb_step_o(arb_step),
        .arb_seq_o(arb_seq), .arb_dual_o(arb_dual), .seq_we_o(seq_we), .seq_waddr_o(seq_waddr), .seq_wdata_o(seq_wdata),
        .arb_armed_i(1'b1), .arb_done_i(1'b0), .arb_entry_i(8'hA5),
        .coef_we_o(coef_we), .coef_addr_o(coef_addr), .coef_data_o(coef_data),
        .arb_ready_i(1'b1), .arb_play_i(1'b0), .arb_underrun_i(arb_under),
        .arb_pos_i(28'h123_4567),
        .ref_oe_o(ref_oe), .ref_dac_o(ref_dac), .ref_gate_o(ref_gate),
        .ref_ok_i(1'b1), .ref_seq_i(16'h1234), .ref_nclk_i(32'd12_288_000), .ref_phsum_i(-32'sd5),
        .ch2_en_o(ch2_en), .ch2_mode_o(ch2_mode), .ch2_wave_o(ch2_wave),
        .ch2_ftw_o(ch2_ftw), .ch2_poff_o(ch2_poff), .ch2_duty_o(ch2_duty),
        .ch2_ampl_o(ch2_ampl), .ch2_offs_o(ch2_offs), .ch2_clip_i(ch2_clip),
        .ch2_mod_type_o(ch2_mod_type), .ch2_mod_shape_o(ch2_mod_shape), .ch2_mod_ftw_o(ch2_mod_ftw),
        .ch2_mod_dev_o(ch2_mod_dev), .ch2_mod_amc_o(),
        .ch2_swp_mode_o(ch2_swp_mode), .ch2_swp_single_o(),
        .ch2_swp_start_o(ch2_swp_start), .ch2_swp_stop_o(ch2_swp_stop),
        .ch2_swp_step_o(ch2_swp_step), .ch2_swp_rstep_o(),
        .ch2_swp_hold_stop_o(), .ch2_swp_hold_start_o(), .ch2_swp_mark_o(),
        .ch2_swp_trig_o(ch2_swp_trig),
        .ch2_swp_running_i(1'b1), .ch2_swp_marker_i(1'b1), .ch2_swp_ftw_i(48'hABCD_1234_5678),
        .ch2_bst_en_o(ch2_bst_en), .ch2_bst_gated_o(ch2_bst_gated), .ch2_bst_ncyc_o(ch2_bst_ncyc),
        .ch2_bst_run_i(1'b1), .route_swap_o(route_swap), .route_comb_o(route_comb),
        .dacph_o(), .dacph_pos_i(9'd0), .dacph_locked_i(1'b1)
    );

    dds_core u_dds (
        .clk, .enable_i(enable), .phase_rst_i(phase_rst),
        .ftw_i(ftw), .poff_i(poff), .wave_i(wave), .duty_i(duty),
        .blep_i(blep), .inv_i(inv),
        .ampl_i(ampl), .offs_i(offs),
        .mod_type_i(mod_type), .mod_shape_i(mod_shape), .mod_ftw_i(mod_ftw),
        .mod_dev_i(mod_dev), .mod_amc_i(mod_amc),
        .mt_ftw_i(mt_ftw), .mt_poff_i(mt_poff), .mt_amp_i(mt_amp), .invs_c_i(invs_c),
        .bst_en_i(1'b0), .bst_gated_i(1'b0), .bst_ncyc_i(32'd0), .bst_trig_i(1'b0),
        .bst_stop_i(1'b0), .gate_i(1'b0), .bst_run_o(), .cyc_o(), .ph_msb_o(),
        .sample_o(sample), .clip_o(clip)
    );

    pe4302_if #(.HALF(4)) u_att (
        .clk, .rstn, .code_i(att_code), .load_i(att_load), .busy_o(att_busy),
        .sclk_o(att_clk), .sdata_o(att_data), .le_o(att_le)
    );

    // PE4302 model: shift on the CLK edge, latch on the LE edge
    logic [5:0] pe_sh = '0, pe_q = 6'h3F;
    always @(posedge att_clk) pe_sh <= {pe_sh[4:0], att_data};
    always @(posedge att_le)  pe_q  <= pe_sh;

    int errors = 0;

    // Protocol: the response (B/R) not earlier than the address handshake.
    bit aw_done, ar_done;
    always @(posedge clk) begin
        if (bvalid && !aw_done) begin $display("ERR: BVALID before AW handshake"); errors++; end
        if (rvalid && !ar_done) begin $display("ERR: RVALID before AR handshake"); errors++; end
    end

    task automatic axi_write(input logic [15:0] a, input logic [31:0] d);
        @(negedge clk);
        awaddr = a; wdata = d; awvalid = 1; wvalid = 1; bready = 1; aw_done = 0;
        do @(posedge clk); while (!(awvalid && awready));
        aw_done = 1;
        @(negedge clk); awvalid = 0; wvalid = 0;
        while (!bvalid) @(posedge clk);
        @(negedge clk); bready = 0;
    endtask

    task automatic axi_read(input logic [15:0] a, output logic [31:0] d);
        @(negedge clk);
        araddr = a; arvalid = 1; rready = 1; ar_done = 0;
        do @(posedge clk); while (!(arvalid && arready));
        ar_done = 1;
        @(negedge clk); arvalid = 0;
        while (!rvalid) @(posedge clk);
        d = rdata;
        @(negedge clk); rready = 0;
    endtask

    task automatic check(input string what, input logic [31:0] got, exp);
        if (got !== exp) begin
            $display("ERR: %s = %h, expected %h", what, got, exp); errors++;
        end
    endtask

    logic [31:0] r;
    initial begin
        aw_done = 1; ar_done = 1;
        repeat (5) @(posedge clk);
        rstn = 1;

        axi_read(16'h00, r);  check("ID", r, 32'h4157_4731);
        axi_read(16'h34, r);  check("FS", r, 32'd122_880_000);

        // the shadow has no effect until APPLY
        axi_write(16'h1C, 32'd3);          // saw
        axi_write(16'h10, 32'h0000_0000);
        axi_write(16'h14, 32'h0000_0100);  // FTW = 2^40 -> period of 256 clocks
        axi_read (16'h1C, r);  check("WAVE shadow", r, 32'd3);
        check("wave before apply", {29'd0, wave}, 32'd0);
        check("ftw before apply", ftw[31:0], 32'd0);
        axi_write(16'h0C, 32'd1);          // APPLY
        @(posedge clk);
        check("wave after apply", {29'd0, wave}, 32'd3);
        check("ftw_hi after apply", {16'd0, ftw[47:32]}, 32'h100);

        // enable, reset the phase, check the saw period
        axi_write(16'h08, 32'd3);          // enable + phase_rst
        axi_read (16'h08, r);  check("CTRL", r, 32'd1);
        repeat (64) @(posedge clk);   // enable/phase reset transient
        begin
            int t0 = -1, t1 = -1;
            logic signed [13:0] prev;
            #0.1 prev = sample;
            for (int i = 0; i < 2000 && t1 < 0; i++) begin
                @(posedge clk); #0.1;
                if (int'(sample) < int'(prev) - 4000) begin   // saw fall
                    if (t0 < 0) t0 = i; else t1 = i;
                end
                prev = sample;
            end
            check("saw period", 32'(t1 - t0), 32'd256);
        end

        // saturation: DC, ampl=1, offs=+0.5 -> clip
        axi_write(16'h1C, 32'd5);
        axi_write(16'h28, 32'h0000_4000);
        axi_write(16'h0C, 32'd1);
        repeat (60) @(posedge clk);
        axi_read (16'h2C, r);  check("STATUS clip", r, 32'd1);
        axi_write(16'h28, 32'h0);
        axi_write(16'h0C, 32'd1);
        repeat (60) @(posedge clk);
        axi_write(16'h2C, 32'd1);          // W1C
        axi_read (16'h2C, r);  check("STATUS cleared", r, 32'd0);

        // modulation registers: shadow, APPLY
        axi_write(16'h40, 32'h0000_0602);  // FM, unipolar square
        axi_write(16'h44, 32'h1234_5678);
        axi_write(16'h50, 32'hFFFF_9ABC);
        axi_write(16'h48, 32'hF000_0001);
        axi_write(16'h4C, 32'h0000_8001);
        axi_read (16'h40, r);  check("MOD shadow", r, 32'h0000_0602);
        axi_read (16'h4C, r);  check("MOD_AMC sext", r, 32'hFFFF_8001);
        check("mod_type before apply", {29'd0, mod_type}, 32'd0);
        axi_write(16'h0C, 32'd1);
        @(posedge clk);
        check("mod_type", {29'd0, mod_type}, 32'd2);
        check("mod_shape", {29'd0, mod_shape}, 32'd6);
        check("mod_ftw lo", mod_ftw[31:0], 32'h1234_5678);
        check("mod_ftw hi", {16'd0, mod_ftw[47:32]}, 32'h9ABC);
        axi_read (16'h50, r);  check("MOD_FTW_HI", r, 32'h9ABC);
        check("mod_dev", mod_dev, 32'hF000_0001);
        axi_write(16'h40, 32'h0);
        axi_write(16'h0C, 32'd1);
        axi_read (16'h04, r);  check("VERSION", r, 32'h0003_0011);
        axi_read (16'hC8, r);  check("FEATURES", r, 32'h0000_00FD);

        // PE4302: 0 sent after reset; write 0x2D (22.5 dB), two in a row - the last one is sent
        wait (!att_busy);
        check("PE4302 after reset", {26'd0, pe_q}, 32'd0);
        axi_write(16'hC0, 32'h2D);
        axi_read (16'hC0, r);  check("ATT busy+code", r, 32'h8000_002D);
        wait (!att_busy);
        check("PE4302 code", {26'd0, pe_q}, 32'h2D);
        axi_write(16'hC0, 32'h01);
        axi_write(16'hC0, 32'h3E);
        wait (!att_busy);
        check("PE4302 last code", {26'd0, pe_q}, 32'h3E);
        axi_read (16'hC0, r);  check("ATT idle", r, 32'h3E);

        // display: DC/RST/BL, 0 after reset
        check("LCD after reset", {29'd0, lcd_ctl}, 32'd0);
        axi_write(16'hC4, 32'hFFFF_FFF5);
        axi_read (16'hC4, r);  check("LCD reg", r, 32'h5);
        check("LCD pins", {29'd0, lcd_ctl}, 32'h5);

        // Arb: base/length are aligned, a CTRL write = restart, underrun W1C
        axi_read (16'hD4, r);  check("ARB_BASE reset", r, 32'h2000_0000);
        axi_write(16'hD4, 32'h2345_67FF);
        axi_write(16'hD8, 32'hFFFF_FFFF);
        axi_read (16'hD4, r);  check("ARB_BASE", r, 32'h2345_6780);
        axi_read (16'hD8, r);  check("ARB_LEN", r, 32'h0FFF_FFC0);
        axi_write(16'hD0, 32'h3);
        @(posedge clk);
        check("ARB en/mode", {30'd0, arb_mode, arb_en}, 32'h3);
        check("ARB restart pulses", n_restart, 1);
        @(posedge clk) arb_under <= 1;  @(posedge clk) arb_under <= 0;
        axi_read (16'hDC, r);  check("ARB_STAT underrun", r, 32'hA50D);
        axi_write(16'hDC, 32'h4);
        axi_read (16'hDC, r);  check("ARB_STAT cleared", r, 32'hA509);
        axi_read (16'hE0, r);  check("ARB_POS", r, 32'h0123_4567);
        axi_write(16'hD0, 32'h1D);
        axi_read (16'hD0, r);  check("ARB_CTRL iq/rs/seq", r, 32'h1D);
        check("ARB seq out", {31'd0, arb_seq}, 32'h1);
        // sequencer table: SEQ_ADDR, SEQ_DATA with auto-increment
        axi_write(16'hF8, 32'hFFFF_F3FE);
        axi_read (16'hF8, r);  check("SEQ_ADDR", r, 32'h3FE);
        axi_write(16'hFC, 32'h1111_1111);
        axi_write(16'hFC, 32'h2222_2222);
        axi_write(16'hFC, 32'h3333_3333);
        axi_read (16'hF8, r);  check("SEQ_ADDR wrap", r, 32'h001);
        check("seq writes", n_sw, 3);
        check("seq0 a", sw_addr[0], 10'h3FE);  check("seq0 d", sw_data[0], 32'h1111_1111);
        check("seq1 a", sw_addr[1], 10'h3FF);  check("seq1 d", sw_data[1], 32'h2222_2222);
        check("seq2 a", sw_addr[2], 10'h000);  check("seq2 d", sw_data[2], 32'h3333_3333);
        // reference: 0x180..0x198
        axi_read (16'h180, r);  check("REF_CTRL reset", r, 32'h0);
        check("REF oe reset", {31'd0, ref_oe}, 32'h0);
        axi_read (16'h184, r);  check("REF_DAC reset", r, 32'h0080_0000);
        axi_read (16'h188, r);  check("REF_GATE reset", r, 32'd4000);
        axi_write(16'h180, 32'hFFFF_FF0B);
        axi_read (16'h180, r);  check("REF_CTRL", r, 32'h0000_0009);
        check("REF oe", {31'd0, ref_oe}, 32'h1);
        axi_write(16'h184, 32'hAB12_3456);
        check("REF dac out", {8'd0, ref_dac}, 32'h0012_3456);
        axi_write(16'h188, 32'h0);
        check("REF gate 0 -> 1", {16'd0, ref_gate}, 32'h1);
        axi_read (16'h18C, r);  check("REF_STAT", r, 32'h1234_0001);
        axi_read (16'h190, r);  check("REF_NCLK", r, 32'd12_288_000);
        axi_read (16'h194, r);  check("REF_PHSUM", r, 32'hFFFF_FFFB);
        axi_write(16'h198, 32'd2500);
        axi_read (16'h198, r);  check("REF_BW", r, 32'd2500);
        axi_read (16'h19C, r);  check("0x19C unmapped", r, 32'hDEAD_BEEF);
        // channel 2: bank 0x200 (= CH1 + 0x200)
        axi_read (16'h208, r);  check("CH2 CTRL reset", r, 32'h0);
        axi_read (16'h200, r);  check("CH2 MODE reset", r, 32'h0);
        axi_read (16'h220, r);  check("CH2 DUTY reset", r, 32'h8000_0000);
        axi_read (16'h224, r);  check("CH2 AMPL reset", r, 32'h7FFF);
        axi_read (16'h24C, r);  check("CH2 MOD_AMC reset", r, 32'h7FFF);
        axi_read (16'h2A4, r);  check("CH2 BST_NCYC reset", r, 32'd1);
        axi_write(16'h208, 32'hFFFF_FFFF);
        axi_read (16'h208, r);  check("CH2 CTRL en", r, 32'h1);
        check("CH2 en out (immediate)", {31'd0, ch2_en}, 32'h1);
        axi_write(16'h204, 32'h3);
        axi_read (16'h204, r);  check("ROUTE", r, 32'h3);
        check("ROUTE out (immediate)", {30'd0, route_comb, route_swap}, 32'h3);
        axi_write(16'h204, 32'h0);
        axi_write(16'h200, 32'hFFFF_FFF3);
        axi_read (16'h200, r);  check("CH2 MODE", r, 32'h3);
        axi_write(16'h21C, 32'hFFFF_FF05);
        axi_read (16'h21C, r);  check("CH2 WAVE", r, 32'h5);
        axi_write(16'h210, 32'h89AB_CDEF);
        axi_write(16'h214, 32'hFFFF_4567);
        axi_read (16'h214, r);  check("CH2 FTW_HI", r, 32'h4567);
        axi_write(16'h218, 32'h4000_0000);
        axi_write(16'h220, 32'h2000_0000);
        axi_write(16'h224, 32'h0000_C000);
        axi_read (16'h224, r);  check("CH2 AMPL signed", r, 32'hFFFF_C000);
        axi_write(16'h228, 32'h0000_FF00);
        axi_write(16'h240, 32'h0000_0502);
        axi_read (16'h240, r);  check("CH2 MOD", r, 32'h0502);
        axi_write(16'h244, 32'h1111_2222);
        axi_write(16'h250, 32'h0000_0033);
        axi_write(16'h248, 32'h8000_0001);
        axi_write(16'h254, 32'h0000_0012);
        axi_write(16'h258, 32'h0000_1000);
        axi_write(16'h260, 32'h0000_2000);
        axi_write(16'h26C, 32'h0000_0007);
        axi_write(16'h2A0, 32'h3);
        axi_write(16'h2A4, 32'd5);
        check("CH2 mode before APPLY", {30'd0, ch2_mode}, 32'h0);
        axi_write(16'h0C, 32'd1);
        check("CH2 mode/wave", {27'd0, ch2_mode, ch2_wave}, 32'h1D);
        check("CH2 ftw lo", ch2_ftw[31:0], 32'h89AB_CDEF);
        check("CH2 ftw hi", {16'd0, ch2_ftw[47:32]}, 32'h4567);
        check("CH2 poff", ch2_poff, 32'h4000_0000);
        check("CH2 duty", ch2_duty, 32'h2000_0000);
        check("CH2 ampl", {{16{ch2_ampl[15]}}, ch2_ampl}, 32'hFFFF_C000);
        check("CH2 offs", {{16{ch2_offs[15]}}, ch2_offs}, 32'hFFFF_FF00);
        check("CH2 mod type/shape", {26'd0, ch2_mod_shape, ch2_mod_type}, 32'h2A);
        check("CH2 mod ftw lo", ch2_mod_ftw[31:0], 32'h1111_2222);
        check("CH2 mod ftw hi", {16'd0, ch2_mod_ftw[47:32]}, 32'h33);
        check("CH2 mod dev", ch2_mod_dev, 32'h8000_0001);
        check("CH2 swp mode", {30'd0, ch2_swp_mode}, 32'h2);
        check("CH2 swp start", ch2_swp_start[31:0], 32'h1000);
        check("CH2 swp stop", ch2_swp_stop[31:0], 32'h2000);
        check("CH2 swp step hi", ch2_swp_step[63:32], 32'h7);
        check("CH2 bst", {30'd0, ch2_bst_gated, ch2_bst_en}, 32'h3);
        check("CH2 bst ncyc", ch2_bst_ncyc, 32'd5);
        axi_write(16'h284, 32'h1);
        check("CH2 SWP_TRIG pulse", n_swp2, 1);
        check("CH1 SWP_TRIG untouched", {31'd0, swp_trig}, 32'h0);
        axi_read (16'h288, r);  check("CH2 SWP_STAT", r, 32'h3);
        axi_read (16'h28C, r);  check("CH2 SWP_CUR", r, 32'hABCD_1234);
        axi_read (16'h2BC, r);  check("CH2 BST run", r, 32'h2);
        @(posedge clk) ch2_clip <= 1;  @(posedge clk) ch2_clip <= 0;
        axi_read (16'h2C, r);  check("STATUS clip2", r, 32'h2);
        axi_read (16'h22C, r); check("CH2 STATUS", r, 32'h1);
        axi_write(16'h22C, 32'h1);
        axi_read (16'h2C, r);  check("STATUS clip2 cleared", r, 32'h0);
        axi_read (16'h2C0, r); check("0x2C0 unmapped", r, 32'hDEAD_BEEF);
        axi_read (16'h1A0, r); check("0x1A0 unmapped", r, 32'hDEAD_BEEF);
        axi_write(16'hD0, 32'h25);
        axi_read (16'hD0, r);  check("ARB_CTRL dual", r, 32'h25);
        check("ARB dual out", {31'd0, arb_dual}, 32'h1);
        axi_write(16'hD0, 32'h1D);
        check("ARB iq/rs out", {30'd0, arb_rs, arb_iq}, 32'h3);
        axi_read (16'hE4, r);  check("ARB_STEP reset", r, 32'h8000_0000);
        axi_write(16'hE4, 32'h1234_5678);
        check("ARB_STEP", arb_step, 32'h1234_5678);
        axi_write(16'hE8, 32'h7FFE);
        axi_write(16'hEC, 32'h0001_FFFF);
        axi_write(16'hEC, 32'h0002_0000);
        axi_write(16'hEC, 32'h0000_0005);
        axi_read (16'hE8, r);  check("ARB_CADDR wrap", r, 32'h0001);
        check("coef writes", n_cw, 3);
        check("coef0 a", cw_addr[0], 15'h7FFE);  check("coef0 d", cw_data[0], 18'h1FFFF);
        check("coef1 a", cw_addr[1], 15'h7FFF);  check("coef1 d", cw_data[1], 18'h20000);
        check("coef2 a", cw_addr[2], 15'h0000);  check("coef2 d", cw_data[2], 18'h00005);

        // burst/trigger: shadow, CMD pulses, STAT
        axi_write(16'hA0, 32'd3);
        axi_write(16'hA4, 32'd5);
        axi_write(16'hA8, 32'h0000_0112);
        axi_write(16'hB8, 32'h0000_0104);
        axi_read (16'hA8, r);  check("TRG_CTRL shadow", r, 32'h112);
        axi_read (16'hB8, r);  check("SYNC_CTRL shadow", r, 32'h104);
        axi_read (16'hAC, r);  check("TRG_PERIOD reset", r, 32'd122880);
        axi_read (16'hBC, r);  check("TRG_STAT", r, 32'h0000_0000);
        axi_write(16'hA0, 32'd0);
        axi_write(16'hA8, 32'd0);
        axi_write(16'hB8, 32'd0);

        // two-tone: shadow, APPLY, A1/A2 packing
        axi_write(16'h90, 32'hDEAD_0001);
        axi_write(16'h94, 32'h0000_0123);
        axi_write(16'h98, 32'h4000_0000);
        axi_write(16'h9C, 32'hE000_2000);
        axi_read (16'h9C, r);  check("TT_AMP shadow", r, 32'hE000_2000);
        check("tt_a1 before apply", {{16{tt_a1[15]}}, tt_a1}, 32'h4000);
        axi_write(16'h0C, 32'd1);
        @(posedge clk);
        check("tt_ftw lo", tt_ftw[31:0], 32'hDEAD_0001);
        check("tt_ftw hi", {16'd0, tt_ftw[47:32]}, 32'h123);
        check("tt_poff", tt_poff, 32'h4000_0000);
        check("tt_a1", {{16{tt_a1[15]}}, tt_a1}, 32'h2000);
        check("tt_a2", {{16{tt_a2[15]}}, tt_a2}, 32'hFFFF_E000);

        // multitone: MT bank 0x100 + 0x10*k, TT_* - aliases of tone 1
        axi_read (16'h110, r);  check("MT1 FTW_LO = TT_FTW", r, 32'hDEAD_0001);
        axi_read (16'h11C, r);  check("MT1 AMP = TT_AMP[31:16]", r, 32'hFFFF_E000);
        axi_read (16'h10C, r);  check("MT0 AMP = TT_AMP[15:0]", r, 32'h2000);
        axi_write(16'h170, 32'h0123_4567);
        axi_write(16'h174, 32'h0000_89AB);
        axi_write(16'h178, 32'h8000_0000);
        axi_write(16'h17C, 32'h0000_1111);
        axi_write(16'h100, 32'hFFFF_FFFF);  // tone 0: FTW/POFF are not written
        axi_write(16'h108, 32'hFFFF_FFFF);
        axi_write(16'h11C, 32'h0000_7000);  // A1 through the bank -> visible in TT_AMP
        axi_read (16'h174, r);  check("MT7 FTW_HI shadow", r, 32'h89AB);
        axi_read (16'h100, r);  check("MT0 FTW_LO = 0", r, 32'h0);
        axi_read (16'h108, r);  check("MT0 POFF = 0", r, 32'h0);
        axi_read (16'h09C, r);  check("TT_AMP via bank", r, 32'h7000_2000);
        axi_read (16'h300, r);  check("0x300 unmapped", r, 32'hDEAD_BEEF);
        axi_write(16'h01C, 32'h0000_0016);  // WAVE 6 + tag 1
        axi_read (16'h01C, r);  check("WAVE tag", r, 32'h16);
        check("mt7 before apply", mt_ftw[7][31:0], 32'h0);
        axi_write(16'h0C, 32'd1);
        @(posedge clk);
        check("mt7 ftw", mt_ftw[7][31:0], 32'h0123_4567);
        check("mt7 ftw hi", {16'd0, mt_ftw[7][47:32]}, 32'h89AB);
        check("mt7 poff", mt_poff[7], 32'h8000_0000);
        check("mt7 amp", {16'd0, mt_amp[7]}, 32'h1111);
        check("mt0 ftw", mt_ftw[0][31:0], 32'h0);
        check("wave 6", {29'd0, wave}, 32'd6);
        axi_write(16'h01C, 32'h0000_0000);
        axi_write(16'h17C, 32'h0);
        axi_write(16'h0C, 32'd1);

        // inv-sinc: reset - delta, write with auto-increment, shadow until APPLY
        check("invs c8 reset", {14'd0, invs_c[8]}, 32'h10000);
        axi_write(16'hF0, 32'd0);
        for (int k = 0; k < 9; k++) axi_write(16'hF4, 32'(-k * 1000 - 1));
        axi_read (16'hF0, r);  check("INVS_CADDR after 9", r, 32'd9);
        axi_write(16'hF0, 32'd3);
        axi_read (16'hF4, r);  check("INVS c3 shadow", r, 32'hFFFF_F447);   // -3001
        check("invs c3 before apply", {14'd0, invs_c[3]}, 32'h0);
        axi_write(16'h0C, 32'd1);
        @(posedge clk);
        check("invs c3", {{14{invs_c[3][17]}}, invs_c[3]}, 32'hFFFF_F447);
        check("invs c8", {{14{invs_c[8][17]}}, invs_c[8]}, 32'hFFFF_E0BF);  // -8001
        axi_write(16'hF0, 32'd0);                    // back to delta
        for (int k = 0; k < 9; k++) axi_write(16'hF4, (k == 8) ? 32'h10000 : 32'd0);
        axi_write(16'h0C, 32'd1);

        // sweep registers: shadow, APPLY, TRIG (pulse, without APPLY), STAT/CUR
        axi_write(16'h54, 32'h0000_0012);  // log., single
        axi_write(16'h58, 32'hA5A5_0001);
        axi_write(16'h5C, 32'hFFFF_0102);
        axi_write(16'h64, 32'h0000_0304);
        axi_write(16'h6C, 32'h8000_0005);
        axi_write(16'h70, 32'h0000_0006);
        axi_write(16'h78, 32'd7);
        axi_write(16'h7C, 32'd8);
        axi_write(16'h80, 32'd9);
        axi_read (16'h54, r);  check("SWP_CTRL shadow", r, 32'h12);
        axi_read (16'h5C, r);  check("SWP_START_HI", r, 32'h0102);
        check("swp_mode before apply", {30'd0, swp_mode}, 32'd0);
        axi_write(16'h0C, 32'd1);
        @(posedge clk);
        check("swp_mode", {30'd0, swp_mode}, 32'd2);
        check("swp_single", {31'd0, swp_single}, 32'd1);
        check("swp_start lo", swp_start[31:0], 32'hA5A5_0001);
        check("swp_start hi", {16'd0, swp_start[47:32]}, 32'h0102);
        check("swp_stop hi", {16'd0, swp_stop[47:32]}, 32'h0304);
        check("swp_step hi", swp_step[63:32], 32'h8000_0005);
        check("swp_rstep lo", swp_rstep[31:0], 32'h6);
        check("swp_holds", swp_holds, 32'd8);
        check("swp_mark", swp_mark, 32'd9);
        begin
            bit seen = 0;
            fork
                axi_write(16'h84, 32'd1);
                repeat (12) @(posedge clk) if (swp_trig) seen = 1;
            join
            check("swp_trig pulse", {31'd0, seen}, 32'd1);
            check("swp_trig back to 0", {31'd0, swp_trig}, 32'd0);
        end
        axi_read (16'h88, r);  check("SWP_STAT", r, 32'd1);
        axi_read (16'h8C, r);  check("SWP_CUR", r, 32'h1234_5678);
        axi_write(16'h54, 32'h0);
        axi_write(16'h0C, 32'd1);

        axi_read (16'h30, r);
        begin
            logic [31:0] r2;
            axi_read(16'h30, r2);
            if (!(r2 > r)) begin $display("ERR: CLKCNT not counting"); errors++; end
        end

        if (errors == 0) $display("PASS"); else $display("FAIL (%0d errors)", errors);
        $finish;
    end

endmodule
