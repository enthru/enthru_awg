// M2/M3: AWG с управлением из Linux (DDS, формы, модуляции, свип, двухтон).
//
//   CVHD-950 -> K17 -> BUFG -> clk (122.88 МГц): DDS, регистры, AXI GP0
//   PS M_AXI_GP0 -> AXI4-Lite -> awg_regs -> sweep_gen -> dds_core -> dac904_if -> ЦАП
//                                                         \-> ch2_core -> маршрут -> DAC1 / DAC2
//
// Внимание: интерфейс AXI тактуется от внешнего VCXO. Без такта 122.88 МГц
// обращение CPU к 0x4000_0000 повесит систему.
//
// Светодиоды (активный 0):
//   led[0] — мигает ~0.9 Гц: такт есть
//   led[1] — выход включён (CTRL.enable или CH2_CTRL.enable)
//   led[2] — было насыщение (STATUS.clip, любой канал)
//   led[3] — MMCM такта ЦАП захвачен (LOCKED)
//
// Профиль сборки (build_awg.tcl): z020 — всё; z010 (XC7Z010: 80 DSP) — вместо
// полифазного arb_resamp (126 DSP) CIC-интерполятор ×2^k (arb_cic, 0 DSP).
// Регистр FEATURES (0xC8) говорит программе, что есть в битстриме:
//   [0] RESAMP — полифазный пересчёт Arb (любой STEP, коэффициенты)
//   [1] CIC    — CIC ×2^k (STEP = 2^(32-k), k = 1…16)
//   [2] CH2  [3] мультитон  [4] BLEP  [5] инв-синк  [6] секвенсор  [7] опора 10 МГц
//   [8] INTCLK — такт от PS (без VCXO)
//   [31:28] профиль: 0 — z020, 1 — z010
// INT_CLK (стоковая плата без генератора 122.88 МГц): такт из PS FCLK0 =
// DDR PLL / 10 = 106.667 МГц (ставит start.sh) -> MMCM ×36/5/6.25 -> 122.88 МГц
// (точно относительно кварца PS 33.333 МГц). Опоры 10 МГц нет (нечего подстраивать).
module awg_top #(
    parameter bit HAS_RESAMP = 1'b1,
    parameter bit INT_CLK    = 1'b0,
    parameter int PROFILE    = 0
) (
    inout  wire  [14:0] DDR_addr,
    inout  wire  [2:0]  DDR_ba,
    inout  wire         DDR_cas_n,
    inout  wire         DDR_ck_n,
    inout  wire         DDR_ck_p,
    inout  wire         DDR_cke,
    inout  wire         DDR_cs_n,
    inout  wire  [3:0]  DDR_dm,
    inout  wire  [31:0] DDR_dq,
    inout  wire  [3:0]  DDR_dqs_n,
    inout  wire  [3:0]  DDR_dqs_p,
    inout  wire         DDR_odt,
    inout  wire         DDR_ras_n,
    inout  wire         DDR_reset_n,
    inout  wire         DDR_we_n,
    inout  wire         FIXED_IO_ddr_vrn,
    inout  wire         FIXED_IO_ddr_vrp,
    inout  wire  [53:0] FIXED_IO_mio,
    inout  wire         FIXED_IO_ps_clk,
    inout  wire         FIXED_IO_ps_porb,
    inout  wire         FIXED_IO_ps_srstb,

    input  logic        clk_122m88_i,
    input  logic        trig_in_i,     // J6.5: внешний триггер, 3.3 В
    output logic        sync_o,        // J6.15: sync / маркер
    output logic        att_clk_o,     // PE4302: J5.5 CLK
    output logic        att_le_o,      //         J5.15 LE
    output logic        att_data_o,    //         J5.11 DATA
    output wire         vc_o,          // J5.12: ΣΔ -> RC -> Vc генератора (Z, когда выкл.)
    input  logic        ref_in_i,      // J4.15: опора 10 МГц, 3.3 В
    output logic [13:0] dac_dat_o,
    output logic        dac_clk_o,     // J4.5: такт обоих ЦАП
    output logic [13:0] dac2_dat_o,    // DAC2: J6.11/J6.12, J7, J8, J9
    output logic [3:0]  led_n_o
);

    // --- такт и сброс --------------------------------------------------------
    logic clk, fclk0, clk_ok;
    if (INT_CLK) begin : g_iclk
        logic c0, fb;
        MMCME2_BASE #(
            .CLKIN1_PERIOD    (9.375),
            .DIVCLK_DIVIDE    (5),
            .CLKFBOUT_MULT_F  (36.000),
            .CLKOUT0_DIVIDE_F (6.250)
        ) u_mmcm (
            .CLKIN1(fclk0), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKFBOUTB(),
            .CLKOUT0(c0), .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(), .CLKOUT2(), .CLKOUT2B(),
            .CLKOUT3(), .CLKOUT3B(), .CLKOUT4(), .CLKOUT5(), .CLKOUT6(),
            .LOCKED(clk_ok), .PWRDWN(1'b0), .RST(1'b0)
        );
        BUFG u_bufg (.I(c0), .O(clk));
    end else begin : g_xclk
        logic clk_ibuf;
        IBUF u_ibuf (.I(clk_122m88_i), .O(clk_ibuf));
        BUFG u_bufg (.I(clk_ibuf),     .O(clk));
        assign clk_ok = 1'b1;
    end

    // Сброс после старта такта (и захвата MMCM): ~0.5 мс.
    logic [15:0] por_cnt = '0;
    logic        rstn    = 1'b0;
    logic [1:0]  ok_s    = '0;
    always_ff @(posedge clk) begin
        ok_s <= {ok_s[0], clk_ok};
        if (!ok_s[1])            por_cnt <= '0;
        else if (!(&por_cnt))    por_cnt <= por_cnt + 16'd1;
        rstn <= &por_cnt;
    end

    // --- PS7 + AXI4-Lite -----------------------------------------------------
    logic [31:0] awaddr, araddr, wdata, rdata;
    logic [2:0]  awprot, arprot;
    logic [3:0]  wstrb;
    logic [1:0]  bresp, rresp;
    logic [31:0] hp_araddr;
    logic [3:0]  hp_arlen, hp_arcache, hp_arqos;
    logic [2:0]  hp_arsize, hp_arprot;
    logic [1:0]  hp_arburst, hp_arlock;
    logic [5:0]  hp_arid;
    logic        hp_arvalid, hp_arready, hp_rlast, hp_rvalid, hp_rready;
    logic [63:0] hp_rdata;
    logic        awvalid, awready, wvalid, wready, bvalid, bready;
    logic        arvalid, arready, rvalid, rready;

    ps_wrapper u_ps (
        .DDR_addr, .DDR_ba, .DDR_cas_n, .DDR_ck_n, .DDR_ck_p, .DDR_cke,
        .DDR_cs_n, .DDR_dm, .DDR_dq, .DDR_dqs_n, .DDR_dqs_p, .DDR_odt,
        .DDR_ras_n, .DDR_reset_n, .DDR_we_n,
        .FIXED_IO_ddr_vrn, .FIXED_IO_ddr_vrp, .FIXED_IO_mio,
        .FIXED_IO_ps_clk, .FIXED_IO_ps_porb, .FIXED_IO_ps_srstb,
        .aclk          (clk),
        .aresetn       (rstn),
        .FCLK_CLK0     (fclk0),
        .M_AXI_awaddr  (awaddr),  .M_AXI_awprot (awprot),
        .M_AXI_awvalid (awvalid), .M_AXI_awready(awready),
        .M_AXI_wdata   (wdata),   .M_AXI_wstrb  (wstrb),
        .M_AXI_wvalid  (wvalid),  .M_AXI_wready (wready),
        .M_AXI_bresp   (bresp),   .M_AXI_bvalid (bvalid),
        .M_AXI_bready  (bready),
        .M_AXI_araddr  (araddr),  .M_AXI_arprot (arprot),
        .M_AXI_arvalid (arvalid), .M_AXI_arready(arready),
        .M_AXI_rdata   (rdata),   .M_AXI_rresp  (rresp),
        .M_AXI_rvalid  (rvalid),  .M_AXI_rready (rready),
        // PS SPI0 (EMIO) пока без выводов: J7/J8 отданы DAC2, дисплей переедет
        .SPI0_SCLK_O   (), .SPI0_MOSI_O (),
        .SPI0_MISO_I   (1'b1), .SPI0_SS_O  (),
        // HP0: только чтение DDR (arb_engine), запись не используется
        .S_AXI_HP0_araddr (hp_araddr),  .S_AXI_HP0_arburst(hp_arburst),
        .S_AXI_HP0_arcache(hp_arcache), .S_AXI_HP0_arid   (hp_arid),
        .S_AXI_HP0_arlen  (hp_arlen),   .S_AXI_HP0_arlock (hp_arlock),
        .S_AXI_HP0_arprot (hp_arprot),  .S_AXI_HP0_arqos  (hp_arqos),
        .S_AXI_HP0_arready(hp_arready), .S_AXI_HP0_arsize (hp_arsize),
        .S_AXI_HP0_arvalid(hp_arvalid),
        .S_AXI_HP0_rdata  (hp_rdata),   .S_AXI_HP0_rid    (),
        .S_AXI_HP0_rlast  (hp_rlast),   .S_AXI_HP0_rready (hp_rready),
        .S_AXI_HP0_rresp  (),           .S_AXI_HP0_rvalid (hp_rvalid),
        .S_AXI_HP0_awaddr (32'd0), .S_AXI_HP0_awburst(2'b01), .S_AXI_HP0_awcache(4'd0),
        .S_AXI_HP0_awid   (6'd0),  .S_AXI_HP0_awlen  (4'd0),  .S_AXI_HP0_awlock (2'd0),
        .S_AXI_HP0_awprot (3'd0),  .S_AXI_HP0_awqos  (4'd0),  .S_AXI_HP0_awready(),
        .S_AXI_HP0_awsize (3'd3),  .S_AXI_HP0_awvalid(1'b0),
        .S_AXI_HP0_bid    (),      .S_AXI_HP0_bready (1'b1),  .S_AXI_HP0_bresp  (),
        .S_AXI_HP0_bvalid (),
        .S_AXI_HP0_wdata  (64'd0), .S_AXI_HP0_wid    (6'd0),  .S_AXI_HP0_wlast  (1'b0),
        .S_AXI_HP0_wready (),      .S_AXI_HP0_wstrb  (8'd0),  .S_AXI_HP0_wvalid (1'b0)
    );

    // --- регистры и DDS ------------------------------------------------------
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
    logic               swp_single, swp_trig, swp_running, swp_marker, swp_sync;
    logic [47:0]        swp_start, swp_stop, ftw_swp;
    logic [63:0]        swp_step, swp_rstep;
    logic [31:0]        swp_holde, swp_holds, swp_mark;
    logic [7:0][47:0]   mt_ftw;
    logic [7:0][31:0]   mt_poff;
    logic [7:0][15:0]   mt_amp;
    logic [8:0][17:0]   invs_c;
    logic               bst_en, bst_gated, bst_stop, bst_run;
    logic [31:0]        bst_ncyc, trg_period, trg_delay;
    logic [1:0]         trg_src;
    logic               trg_edge, trg_sweep, trg_sw, trg, gate, trg_ext;
    logic [15:0]        trg_count;
    logic [3:0]         sync_src;
    logic               sync_inv, ph_msb, cyc;
    logic [5:0]         att_code;
    logic               att_load, att_busy;
    logic [2:0]         lcd_ctl;
    logic               arb_en, arb_mode, arb_restart, arb_ready, arb_play, arb_under, arb_pass;
    logic               arb_iq, arb_rs, arb_armed, arb_adv, coef_we;
    logic               arb_seq, arb_done, arb_mark, seq_we, arb_dual;
    logic               ch2_en, ch2_clip, gate_ch2;
    logic [1:0]         ch2_mode;
    logic [2:0]         ch2_wave;
    logic [47:0]        ch2_ftw;
    logic [31:0]        ch2_poff, ch2_duty, ph_ch1;
    logic signed [15:0] ch2_ampl, ch2_offs, y_ch1;
    logic signed [13:0] sample2;
    logic [2:0]         ch2_mod_type, ch2_mod_shape;
    logic [47:0]        ch2_mod_ftw, ch2_swp_start, ch2_swp_stop, ch2_ftw_swp;
    logic signed [31:0] ch2_mod_dev;
    logic signed [15:0] ch2_mod_amc;
    logic [1:0]         ch2_swp_mode;
    logic               ch2_swp_single, ch2_swp_trig, ch2_swp_running, ch2_swp_marker, ch2_swp_sync;
    logic [63:0]        ch2_swp_step, ch2_swp_rstep;
    logic [31:0]        ch2_swp_holde, ch2_swp_holds, ch2_swp_mark, ch2_bst_ncyc;
    logic               ch2_bst_en, ch2_bst_gated, ch2_bst_run, ch2_ph_msb;
    logic               route_swap, route_comb;
    logic [7:0]         arb_entry;
    logic [9:0]         seq_waddr;
    logic [31:0]        seq_wdata;
    logic [31:0]        arb_base, arb_step;
    logic [27:0]        arb_len, arb_pos;
    logic [14:0]        coef_addr;
    logic signed [17:0] coef_data;
    logic signed [15:0] arb_xi, arb_xq, arb_yi, arb_yq;

    logic        ref_oe, ref_ok, vc_sd;
    logic [23:0] ref_dac;
    logic [15:0] ref_gate, ref_seq;
    logic [31:0] ref_nclk, ref_phsum;

    logic [8:0] dacph, dacph_pos;
    logic       dacph_locked, clk_dac;

    localparam logic [31:0] FEATURES = {4'(PROFILE), 20'd0, (INT_CLK ? 8'h7C : 8'hFC)}
                                     | (HAS_RESAMP ? 32'd1 : 32'd2) | (INT_CLK ? 32'h100 : 32'd0);

    awg_regs #(.FEATURES(FEATURES)) u_regs (
        .clk, .rstn,
        .s_awaddr(awaddr[15:0]), .s_awvalid(awvalid), .s_awready(awready),
        .s_wdata(wdata), .s_wstrb(wstrb), .s_wvalid(wvalid), .s_wready(wready),
        .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
        .s_araddr(araddr[15:0]), .s_arvalid(arvalid), .s_arready(arready),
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
        .swp_running_i(swp_running), .swp_marker_i(swp_marker), .swp_ftw_i(ftw_swp),
        .mt_ftw_o(mt_ftw), .mt_poff_o(mt_poff), .mt_amp_o(mt_amp), .invs_c_o(invs_c),
        .bst_en_o(bst_en), .bst_gated_o(bst_gated), .bst_ncyc_o(bst_ncyc),
        .trg_src_o(trg_src), .trg_edge_o(trg_edge), .trg_sweep_o(trg_sweep),
        .trg_period_o(trg_period), .trg_delay_o(trg_delay),
        .trg_sw_o(trg_sw), .bst_stop_o(bst_stop),
        .sync_src_o(sync_src), .sync_inv_o(sync_inv),
        .trg_ext_i(trg_ext), .bst_run_i(bst_run), .trg_count_i(trg_count),
        .att_code_o(att_code), .att_load_o(att_load), .att_busy_i(att_busy),
        .lcd_ctl_o(lcd_ctl),
        .arb_en_o(arb_en), .arb_mode_o(arb_mode), .arb_base_o(arb_base),
        .arb_iq_o(arb_iq), .arb_rs_o(arb_rs), .arb_step_o(arb_step),
.arb_seq_o(arb_seq), .arb_dual_o(arb_dual), .seq_we_o(seq_we), .seq_waddr_o(seq_waddr), .seq_wdata_o(seq_wdata),
        .coef_we_o(coef_we), .coef_addr_o(coef_addr), .coef_data_o(coef_data),
        .arb_len_o(arb_len), .arb_restart_o(arb_restart),
        .arb_ready_i(arb_ready), .arb_play_i(arb_play),
        .arb_underrun_i(arb_under), .arb_pos_i(arb_pos),
        .arb_armed_i(arb_armed), .arb_done_i(arb_done), .arb_entry_i(arb_entry),
        .ref_oe_o(ref_oe), .ref_dac_o(ref_dac), .ref_gate_o(ref_gate),
        .ref_ok_i(ref_ok), .ref_seq_i(ref_seq), .ref_nclk_i(ref_nclk), .ref_phsum_i(ref_phsum),
        .ch2_en_o(ch2_en), .ch2_mode_o(ch2_mode), .ch2_wave_o(ch2_wave),
        .ch2_ftw_o(ch2_ftw), .ch2_poff_o(ch2_poff), .ch2_duty_o(ch2_duty),
        .ch2_ampl_o(ch2_ampl), .ch2_offs_o(ch2_offs), .ch2_clip_i(ch2_clip),
        .ch2_mod_type_o(ch2_mod_type), .ch2_mod_shape_o(ch2_mod_shape), .ch2_mod_ftw_o(ch2_mod_ftw),
        .ch2_mod_dev_o(ch2_mod_dev), .ch2_mod_amc_o(ch2_mod_amc),
        .ch2_swp_mode_o(ch2_swp_mode), .ch2_swp_single_o(ch2_swp_single),
        .ch2_swp_start_o(ch2_swp_start), .ch2_swp_stop_o(ch2_swp_stop),
        .ch2_swp_step_o(ch2_swp_step), .ch2_swp_rstep_o(ch2_swp_rstep),
        .ch2_swp_hold_stop_o(ch2_swp_holde), .ch2_swp_hold_start_o(ch2_swp_holds),
        .ch2_swp_mark_o(ch2_swp_mark), .ch2_swp_trig_o(ch2_swp_trig),
        .ch2_swp_running_i(ch2_swp_running), .ch2_swp_marker_i(ch2_swp_marker), .ch2_swp_ftw_i(ch2_ftw_swp),
        .ch2_bst_en_o(ch2_bst_en), .ch2_bst_gated_o(ch2_bst_gated), .ch2_bst_ncyc_o(ch2_bst_ncyc),
        .ch2_bst_run_i(ch2_bst_run), .route_swap_o(route_swap), .route_comb_o(route_comb),
        .dacph_o(dacph), .dacph_pos_i(dacph_pos), .dacph_locked_i(dacph_locked)
    );

    // опора 10 МГц: ΣΔ на Vc (вывод в Z, пока выключен) и измеритель
    ref_unit u_ref (
        .clk, .rstn, .dac_i(ref_dac), .gate_i(ref_gate), .ref_i(ref_in_i),
        .vc_o(vc_sd), .nclk_o(ref_nclk), .phsum_o(ref_phsum), .seq_o(ref_seq), .ref_ok_o(ref_ok)
    );
    OBUFT u_vc (.I(vc_sd), .T(!ref_oe), .O(vc_o));

    // такт ЦАП со сдвигом фазы (регистр DACPH)
    dac_clk_phase u_ph (
        .clk, .target_i(dacph), .clk_dac_o(clk_dac),
        .pos_o(dacph_pos), .locked_o(dacph_locked)
    );

    // свип: подменяет FTW несущей (маркер/sync — на выводы в M3c)
    sweep_gen u_swp (
        .clk, .mode_i(swp_mode), .single_i(swp_single),
        .start_i(swp_start), .stop_i(swp_stop),
        .step_i(swp_step), .rstep_i(swp_rstep),
        .hold_stop_i(swp_holde), .hold_start_i(swp_holds),
        .mark_i(swp_mark), .trig_i(swp_trig || (trg && trg_sweep)), .ftw_i(ftw),
        .ftw_o(ftw_swp), .running_o(swp_running), .marker_o(swp_marker),
        .sync_o(swp_sync)
    );

    dds_core u_dds (
        .clk, .enable_i(enable), .phase_rst_i(phase_rst),
        .ftw_i(ftw_swp), .poff_i(poff), .wave_i(wave), .duty_i(duty),
        .blep_i(blep), .inv_i(inv),
        .ampl_i(ampl), .offs_i(offs),
        .mod_type_i(mod_type), .mod_shape_i(mod_shape), .mod_ftw_i(mod_ftw),
        .mod_dev_i(mod_dev), .mod_amc_i(mod_amc),
        .mt_ftw_i(mt_ftw), .mt_poff_i(mt_poff), .mt_amp_i(mt_amp),
        .bst_en_i(bst_en), .bst_gated_i(bst_gated), .bst_ncyc_i(bst_ncyc),
        .bst_trig_i(trg), .bst_stop_i(bst_stop), .gate_i(gate),
        .arb_i(arb_yi), .arb_q_i(arb_yq), .arb_iq_i(arb_iq && !arb_dual), .invs_c_i(invs_c),
        .bst_run_o(bst_run), .cyc_o(cyc), .ph_msb_o(ph_msb),
        .ph_o(ph_ch1), .y_am_o(y_ch1), .gate_o(gate_ch2),
        .sample_o(sample), .clip_o(clip)
    );

    // второй канал: свой DDS / фаза CH1 / копия CH1 / Q из Arb
    sweep_gen u_swp2 (
        .clk, .mode_i(ch2_swp_mode), .single_i(ch2_swp_single),
        .start_i(ch2_swp_start), .stop_i(ch2_swp_stop),
        .step_i(ch2_swp_step), .rstep_i(ch2_swp_rstep),
        .hold_stop_i(ch2_swp_holde), .hold_start_i(ch2_swp_holds),
        .mark_i(ch2_swp_mark), .trig_i(ch2_swp_trig || (trg && trg_sweep)), .ftw_i(ch2_ftw),
        .ftw_o(ch2_ftw_swp), .running_o(ch2_swp_running), .marker_o(ch2_swp_marker),
        .sync_o(ch2_swp_sync)
    );

    ch2_core u_ch2 (
        .clk, .enable_i(ch2_en), .phase_rst_i(phase_rst), .mode_i(ch2_mode),
        .ftw_i(ch2_ftw_swp), .poff_i(ch2_poff), .wave_i(ch2_wave), .duty_i(ch2_duty),
        .ampl_i(ch2_ampl), .offs_i(ch2_offs),
        .mod_type_i(ch2_mod_type), .mod_shape_i(ch2_mod_shape), .mod_ftw_i(ch2_mod_ftw),
        .mod_dev_i(ch2_mod_dev), .mod_amc_i(ch2_mod_amc),
        .bst_en_i(ch2_bst_en), .bst_gated_i(ch2_bst_gated), .bst_ncyc_i(ch2_bst_ncyc),
        .bst_trig_i(trg), .bst_stop_i(bst_stop), .gate_i(gate), .invs_c_i(invs_c),
        .ph_i(ph_ch1), .x_i(y_ch1), .ch1_gate_i(gate_ch2), .arb_q_i(arb_yq),
        .bst_run_o(ch2_bst_run), .ph_msb_o(ch2_ph_msb),
        .sample_o(sample2), .clip_o(ch2_clip)
    );

    // Arb: отсчёты из DDR через HP0 -> пересчёт частоты -> dds_core
    // (вещественный — как форма, I/Q — перенос на несущую DDS)
    arb_engine u_arb (
        .clk, .rstn, .en_i(arb_en), .mode_i(arb_mode), .iq_i(arb_iq), .seq_i(arb_seq),
        .base_i(arb_base), .len_i(arb_len), .restart_i(arb_restart),
        .trig_i(trg), .adv_i(arb_adv),
        .seq_we_i(seq_we), .seq_waddr_i(seq_waddr), .seq_wdata_i(seq_wdata),
        .done_o(arb_done), .mark_o(arb_mark), .entry_o(arb_entry),
        .sample_o(arb_xi), .sample_q_o(arb_xq), .pass_o(arb_pass), .play_o(arb_play),
        .ready_o(arb_ready), .armed_o(arb_armed), .underrun_o(arb_under), .pos_o(arb_pos),
        .m_araddr(hp_araddr), .m_arlen(hp_arlen), .m_arsize(hp_arsize),
        .m_arburst(hp_arburst), .m_arcache(hp_arcache), .m_arprot(hp_arprot),
        .m_arlock(hp_arlock), .m_arqos(hp_arqos), .m_arid(hp_arid),
        .m_arvalid(hp_arvalid), .m_arready(hp_arready),
        .m_rdata(hp_rdata), .m_rlast(hp_rlast), .m_rvalid(hp_rvalid),
        .m_rready(hp_rready)
    );

    if (HAS_RESAMP) begin : g_rs
        arb_resamp u_rs (
            .clk, .bypass_i(!arb_rs), .hold_i(arb_armed), .step_i(arb_step),
            .adv_o(arb_adv), .xi_i(arb_xi), .xq_i(arb_xq), .yi_o(arb_yi), .yq_o(arb_yq),
            .coef_we_i(coef_we), .coef_addr_i(coef_addr), .coef_data_i(coef_data)
        );
    end else begin : g_cic
        // z010: CIC ×2^k, запись коэффициентов игнорируется
        arb_cic u_rs (
            .clk, .bypass_i(!arb_rs), .hold_i(arb_armed), .step_i(arb_step),
            .adv_o(arb_adv), .xi_i(arb_xi), .xq_i(arb_xq), .yi_o(arb_yi), .yq_o(arb_yq)
        );
    end

    // триггер
    trig_unit u_trg (
        .clk, .src_i(trg_src), .edge_i(trg_edge), .period_i(trg_period),
        .delay_i(trg_delay), .sw_i(trg_sw), .ext_i(trig_in_i),
        .trig_o(trg), .gate_o(gate), .ext_lvl_o(trg_ext), .count_o(trg_count)
    );

    // выход sync: источник по SYNC_CTRL. Фаза несущей и пачка бурста
    // задержаны примерно до выхода ЦАП (±1 такт, с учётом маршрута выходов);
    // импульсы — 1 мкс. CH2: фаза p2 на такт позже фазы CH1.
    localparam int D_PH = 19, D_RUN = 20, PULSE = 123;
    logic [D_PH-1:0]  ph_d  = '0, ph2_d = '0;
    logic [D_RUN-1:0] run_d = '0, run2_d = '0;
    logic [7:0]       tp = '0, sp = '0, ap = '0, sp2 = '0;  // растяжка импульсов
    logic             sync_r = 1'b0;
    always_ff @(posedge clk) begin
        ph_d  <= {ph_d[D_PH-2:0], ph_msb};
        ph2_d <= {ph2_d[D_PH-2:0], ch2_ph_msb};
        run_d <= {run_d[D_RUN-2:0], bst_run};
        run2_d <= {run2_d[D_RUN-2:0], ch2_bst_run};
        sp2 <= ch2_swp_sync ? 8'(PULSE) : (sp2 != 0 ? sp2 - 8'd1 : 8'd0);
        tp <= trg      ? 8'(PULSE) : (tp != 0 ? tp - 8'd1 : 8'd0);
        sp <= swp_sync ? 8'(PULSE) : (sp != 0 ? sp - 8'd1 : 8'd0);
        ap <= arb_pass ? 8'(PULSE) : (ap != 0 ? ap - 8'd1 : 8'd0);
        unique case (sync_src)
            4'd1:    sync_r <= !ph_d[D_PH-1];          // несущая: 1 в первой половине периода
            4'd2:    sync_r <= run_d[D_RUN-1] && bst_en; // пачка бурста
            4'd3:    sync_r <= (tp != 0);              // событие триггера
            4'd4:    sync_r <= swp_marker;             // маркер свипа
            4'd5:    sync_r <= (sp != 0);              // начало прохода свипа
            4'd6:    sync_r <= (ap != 0);              // начало прохода Arb (1 мкс)
            4'd7:    sync_r <= arb_play;               // идёт проход Arb
            4'd8:    sync_r <= arb_mark;               // идёт сегмент с MARK (секвенсор)
            4'd9:    sync_r <= !ph2_d[D_PH-2];         // несущая CH2 (p2 на такт позже)
            4'd10:   sync_r <= run2_d[D_RUN-1] && ch2_bst_en; // пачка бурста CH2
            4'd11:   sync_r <= ch2_swp_marker;         // маркер свипа CH2
            4'd12:   sync_r <= (sp2 != 0);             // начало прохода свипа CH2
            default: sync_r <= 1'b0;
        endcase
        sync_o <= sync_r ^ sync_inv;
    end

    // аттенюатор PE4302
    pe4302_if u_att (
        .clk, .rstn, .code_i(att_code), .load_i(att_load), .busy_o(att_busy),
        .sclk_o(att_clk_o), .sdata_o(att_data_o), .le_o(att_le_o)
    );

    // маршрут выходов: CH1 (полный тракт) — на DAC1 (через PE4302) или DAC2 (DC),
    // CH2 — на другой; сложение: на разъёме CH1 сумма CH1 + CH2 с насыщением
    logic signed [14:0] sum_w;
    logic signed [13:0] sum_s, out1, out2, main_o;
    assign sum_w = 15'(sample) + 15'(sample2);
    assign sum_s = (sum_w > 15'sd8191) ? 14'sd8191 : (sum_w < -15'sd8192) ? -14'sd8192 : 14'(sum_w);
    assign main_o = route_comb ? sum_s : sample;
    always_ff @(posedge clk) begin
        out1 <= route_swap ? sample2 : main_o;
        out2 <= route_swap ? main_o : sample2;
    end

    dac904_if u_dac (
        .clk, .clk_dac, .sample_i(out1), .dac_dat_o, .dac_clk_o
    );

    dac904_if #(.CLK_OUT(0)) u_dac2 (
        .clk, .clk_dac, .sample_i(out2), .dac_dat_o(dac2_dat_o), .dac_clk_o()
    );

    // --- светодиоды ----------------------------------------------------------
    logic [26:0] hb = '0;
    logic        clip_led = 1'b0;
    always_ff @(posedge clk) begin
        hb <= hb + 27'd1;
        if (clip || ch2_clip) clip_led <= 1'b1;
        else if (&hb[22:0]) clip_led <= 1'b0;   // гаснет через ~70 мс
    end
    assign led_n_o = ~{dacph_locked, clip_led, enable || ch2_en, hb[26]};

endmodule
