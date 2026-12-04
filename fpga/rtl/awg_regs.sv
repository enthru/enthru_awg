// AWG registers, AXI4-Lite slave (32-bit, full 32-bit writes only).
// Register map - docs/en/regmap.md.
//
// Generator parameters are written to shadow registers and copied to the working
// ones atomically by a write to APPLY: frequency, phase, waveform and amplitude change
// in the same clock.
module awg_regs #(
    parameter logic [31:0] VERSION  = 32'h0003_0011,
    parameter logic [31:0] FEATURES = 32'h0000_00FD,   // see awg_top, docs/en/regmap.md
    parameter logic [31:0] FS_HZ   = 32'd122_880_000
) (
    input  logic        clk,
    input  logic        rstn,

    // AXI4-Lite
    input  logic [15:0] s_awaddr,
    input  logic        s_awvalid,
    output logic        s_awready,
    input  logic [31:0] s_wdata,
    input  logic [3:0]  s_wstrb,
    input  logic        s_wvalid,
    output logic        s_wready,
    output logic [1:0]  s_bresp,
    output logic        s_bvalid,
    input  logic        s_bready,
    input  logic [15:0] s_araddr,
    input  logic        s_arvalid,
    output logic        s_arready,
    output logic [31:0] s_rdata,
    output logic [1:0]  s_rresp,
    output logic        s_rvalid,
    input  logic        s_rready,

    // to the DDS
    output logic               enable_o,
    output logic               phase_rst_o,
    output logic [47:0]        ftw_o,
    output logic [31:0]        poff_o,
    output logic [2:0]         wave_o,
    output logic               blep_o,
    output logic [31:0]        inv_o,
    output logic [31:0]        duty_o,
    output logic signed [15:0] ampl_o,
    output logic signed [15:0] offs_o,
    output logic [2:0]         mod_type_o,
    output logic [2:0]         mod_shape_o,
    output logic [47:0]        mod_ftw_o,
    output logic signed [31:0] mod_dev_o,
    output logic signed [15:0] mod_amc_o,
    input  logic               clip_i,

    // sweep (sweep_gen)
    output logic [1:0]         swp_mode_o,
    output logic               swp_single_o,
    output logic [47:0]        swp_start_o,
    output logic [47:0]        swp_stop_o,
    output logic [63:0]        swp_step_o,
    output logic [63:0]        swp_rstep_o,
    output logic [31:0]        swp_hold_stop_o,
    output logic [31:0]        swp_hold_start_o,
    output logic [31:0]        swp_mark_o,
    output logic               swp_trig_o,
    input  logic               swp_running_i,
    input  logic               swp_marker_i,
    input  logic [47:0]        swp_ftw_i,

    // multitone (WAVE 6): tone k = 0..7; tone 0 takes frequency and phase from FTW/POFF,
    // so mt_ftw_o[0] / mt_poff_o[0] are always 0. TT_* are aliases of tone 1.
    output logic [7:0][47:0]   mt_ftw_o,
    output logic [7:0][31:0]   mt_poff_o,
    output logic [7:0][15:0]   mt_amp_o,     // signed Q1.15

    // inv-sinc: 9 Q2.16 coefficients (c[8] - center), shadowed, on APPLY
    output logic [8:0][17:0]   invs_c_o,

    // burst, trigger, sync
    output logic               bst_en_o,
    output logic               bst_gated_o,
    output logic [31:0]        bst_ncyc_o,
    output logic [1:0]         trg_src_o,
    output logic               trg_edge_o,
    output logic               trg_sweep_o,
    output logic [31:0]        trg_period_o,
    output logic [31:0]        trg_delay_o,
    output logic               trg_sw_o,      // pulse
    output logic               bst_stop_o,    // pulse
    output logic [3:0]         sync_src_o,
    output logic               sync_inv_o,
    input  logic               trg_ext_i,
    input  logic               bst_run_i,
    input  logic [15:0]        trg_count_i,

    // PE4302 attenuator
    output logic [5:0]         att_code_o,
    output logic               att_load_o,    // pulse
    input  logic               att_busy_i,

    // ILI9341 display: control lines (SPI - PS SPI0 through EMIO)
    output logic [2:0]         lcd_ctl_o,     // [0] DC, [1] RST, [2] backlight

    // Arb: playback from DDR (arb_engine), registers without APPLY
    output logic               arb_en_o,
    output logic               arb_mode_o,    // 0 - loop, 1 - one pass per trigger
    output logic               arb_iq_o,      // 1 - pairs (I, Q) upconverted to the carrier
    output logic               arb_rs_o,      // 1 - rate conversion (STEP), 0 - fs
    output logic               arb_seq_o,     // 1 - from the segment table
    output logic               arb_dual_o,    // 1 - pairs: I -> CH1, Q -> CH2 (no upconversion)
    output logic               seq_we_o,      // pulse: table word write
    output logic [9:0]         seq_waddr_o,
    output logic [31:0]        seq_wdata_o,
    output logic [31:0]        arb_step_o,    // Fin/fs·2^32
    output logic               coef_we_o,     // pulse: coefficient write
    output logic [14:0]        coef_addr_o,
    output logic signed [17:0] coef_data_o,
    output logic [31:0]        arb_base_o,
    output logic [27:0]        arb_len_o,
    output logic               arb_restart_o, // pulse on an ARB_CTRL write
    input  logic               arb_ready_i,
    input  logic               arb_play_i,
    input  logic               arb_underrun_i, // pulse
    input  logic [27:0]        arb_pos_i,
    input  logic               arb_armed_i,
    input  logic               arb_done_i,
    input  logic [7:0]         arb_entry_i,

    // 10 MHz reference: sigma-delta DAC to Vc and a meter (ref_unit), without APPLY
    output logic               ref_oe_o,      // 1 - Vc output (J5.12) enabled, 0 - Z
    output logic [23:0]        ref_dac_o,
    output logic [15:0]        ref_gate_o,
    input  logic               ref_ok_i,
    input  logic [15:0]        ref_seq_i,
    input  logic [31:0]        ref_nclk_i,
    input  logic [31:0]        ref_phsum_i,

    // channel 2 (ch2_core): bank 0x200 + CH1 address; CTRL/ROUTE/SWP_TRIG - immediate,
    // the rest - on the common APPLY
    output logic               ch2_en_o,
    output logic [1:0]         ch2_mode_o,
    output logic [2:0]         ch2_wave_o,
    output logic [47:0]        ch2_ftw_o,
    output logic [31:0]        ch2_poff_o,
    output logic [31:0]        ch2_duty_o,
    output logic signed [15:0] ch2_ampl_o,
    output logic signed [15:0] ch2_offs_o,
    output logic [2:0]         ch2_mod_type_o,
    output logic [2:0]         ch2_mod_shape_o,
    output logic [47:0]        ch2_mod_ftw_o,
    output logic signed [31:0] ch2_mod_dev_o,
    output logic signed [15:0] ch2_mod_amc_o,
    output logic [1:0]         ch2_swp_mode_o,
    output logic               ch2_swp_single_o,
    output logic [47:0]        ch2_swp_start_o,
    output logic [47:0]        ch2_swp_stop_o,
    output logic [63:0]        ch2_swp_step_o,
    output logic [63:0]        ch2_swp_rstep_o,
    output logic [31:0]        ch2_swp_hold_stop_o,
    output logic [31:0]        ch2_swp_hold_start_o,
    output logic [31:0]        ch2_swp_mark_o,
    output logic               ch2_swp_trig_o,
    input  logic               ch2_swp_running_i,
    input  logic               ch2_swp_marker_i,
    input  logic [47:0]        ch2_swp_ftw_i,
    output logic               ch2_bst_en_o,
    output logic               ch2_bst_gated_o,
    output logic [31:0]        ch2_bst_ncyc_o,
    input  logic               ch2_bst_run_i,
    input  logic               ch2_clip_i,
    output logic               route_swap_o,   // 1 - CH1 to DAC2, CH2 to DAC1
    output logic               route_comb_o,   // 1 - the CH1 output carries the sum CH1 + CH2

    // DAC clock phase (MMCM)
    output logic [8:0]         dacph_o,
    input  logic [8:0]         dacph_pos_i,
    input  logic               dacph_locked_i
);

    localparam logic [31:0] ID = 32'h4157_4731;  // "AWG1"

    // addresses (bytes)
    localparam logic [7:0] A_ID      = 8'h00;
    localparam logic [7:0] A_VERSION = 8'h04;
    localparam logic [7:0] A_CTRL    = 8'h08;
    localparam logic [7:0] A_APPLY   = 8'h0C;
    localparam logic [7:0] A_FTW_LO  = 8'h10;
    localparam logic [7:0] A_FTW_HI  = 8'h14;
    localparam logic [7:0] A_POFF    = 8'h18;
    localparam logic [7:0] A_WAVE    = 8'h1C;
    localparam logic [7:0] A_DUTY    = 8'h20;
    localparam logic [7:0] A_AMPL    = 8'h24;
    localparam logic [7:0] A_OFFS    = 8'h28;
    localparam logic [7:0] A_STATUS  = 8'h2C;
    localparam logic [7:0] A_CLKCNT  = 8'h30;
    localparam logic [7:0] A_FS      = 8'h34;
    localparam logic [7:0] A_DACPH   = 8'h38;
    localparam logic [7:0] A_INV     = 8'h3C;
    localparam logic [7:0] A_MOD     = 8'h40;
    localparam logic [7:0] A_MOD_FTW = 8'h44;
    localparam logic [7:0] A_MOD_DEV = 8'h48;
    localparam logic [7:0] A_MOD_AMC = 8'h4C;
    localparam logic [7:0] A_MOD_FTW_HI = 8'h50;
    localparam logic [7:0] A_SWP_CTRL   = 8'h54;
    localparam logic [7:0] A_SWP_STA_LO = 8'h58;
    localparam logic [7:0] A_SWP_STA_HI = 8'h5C;
    localparam logic [7:0] A_SWP_STO_LO = 8'h60;
    localparam logic [7:0] A_SWP_STO_HI = 8'h64;
    localparam logic [7:0] A_SWP_STP_LO = 8'h68;
    localparam logic [7:0] A_SWP_STP_HI = 8'h6C;
    localparam logic [7:0] A_SWP_RST_LO = 8'h70;
    localparam logic [7:0] A_SWP_RST_HI = 8'h74;
    localparam logic [7:0] A_SWP_HOLDE  = 8'h78;
    localparam logic [7:0] A_SWP_HOLDS  = 8'h7C;
    localparam logic [7:0] A_SWP_MARK   = 8'h80;
    localparam logic [7:0] A_SWP_TRIG   = 8'h84;
    localparam logic [7:0] A_SWP_STAT   = 8'h88;
    localparam logic [7:0] A_SWP_CUR    = 8'h8C;
    localparam logic [7:0] A_TT_FTW_LO  = 8'h90;
    localparam logic [7:0] A_TT_FTW_HI  = 8'h94;
    localparam logic [7:0] A_TT_POFF    = 8'h98;
    localparam logic [7:0] A_TT_AMP     = 8'h9C;
    localparam logic [7:0] A_BST_CTRL   = 8'hA0;
    localparam logic [7:0] A_BST_NCYC   = 8'hA4;
    localparam logic [7:0] A_TRG_CTRL   = 8'hA8;
    localparam logic [7:0] A_TRG_PERIOD = 8'hAC;
    localparam logic [7:0] A_TRG_DELAY  = 8'hB0;
    localparam logic [7:0] A_TRG_CMD    = 8'hB4;
    localparam logic [7:0] A_SYNC_CTRL  = 8'hB8;
    localparam logic [7:0] A_TRG_STAT   = 8'hBC;
    localparam logic [7:0] A_ATT        = 8'hC0;
    localparam logic [7:0] A_LCD        = 8'hC4;
    localparam logic [7:0] A_FEATURES   = 8'hC8;
    localparam logic [7:0] A_ARB_CTRL   = 8'hD0;
    localparam logic [7:0] A_ARB_BASE   = 8'hD4;
    localparam logic [7:0] A_ARB_LEN    = 8'hD8;
    localparam logic [7:0] A_ARB_STAT   = 8'hDC;
    localparam logic [7:0] A_ARB_POS    = 8'hE0;
    localparam logic [7:0] A_ARB_STEP   = 8'hE4;
    localparam logic [7:0] A_ARB_CADDR  = 8'hE8;
    localparam logic [7:0] A_ARB_CDATA  = 8'hEC;
    localparam logic [7:0] A_INVS_CADDR = 8'hF0;
    localparam logic [7:0] A_INVS_CDATA = 8'hF4;
    localparam logic [7:0] A_SEQ_ADDR   = 8'hF8;
    localparam logic [7:0] A_SEQ_DATA   = 8'hFC;
    localparam logic [8:0][17:0] INVS_RST = {18'h10000, 144'd0};   // δ: c[8] = 1.0

    // shadow
    logic [47:0]        sh_ftw;
    logic [31:0]        sh_poff, sh_duty;
    logic [2:0]         sh_wave;
    logic               sh_blep;
    logic [31:0]        sh_inv;
    logic signed [15:0] sh_ampl, sh_offs;
    logic [2:0]         sh_mod_type, sh_mod_shape;
    logic [47:0]        sh_mod_ftw;
    logic signed [31:0] sh_mod_dev;
    logic signed [15:0] sh_mod_amc;
    logic [1:0]         sh_swp_mode;
    logic               sh_swp_single;
    logic [47:0]        sh_swp_start, sh_swp_stop;
    logic [63:0]        sh_swp_step, sh_swp_rstep;
    logic [31:0]        sh_swp_holde, sh_swp_holds, sh_swp_mark;
    logic [7:0][47:0]   sh_mt_ftw;
    logic [7:0][31:0]   sh_mt_poff;
    logic [7:0][15:0]   sh_mt_amp;
    logic [8:0][17:0]   sh_invs;
    logic [3:0]         invs_addr;
    logic [3:0]         sh_wave_tag;          // WAVE[7:4]: tag for the software, unused in the PL
    localparam logic [7:0][15:0] MT_AMP_RST = {96'd0, 16'h4000, 16'h4000};
    logic [2:0] wk, rk;                       // tone number in the MT bank (0x100 + 0x10*k)
    assign wk = s_awaddr[6:4];
    logic [15:0] ra;                          // read address (latched)
    logic        rpend;                       // data for ra in this clock
    assign rk = ra[6:4];
    logic               sh_bst_en, sh_bst_gated, sh_trg_edge, sh_trg_sweep, sh_sync_inv;
    logic [31:0]        sh_bst_ncyc, sh_trg_period, sh_trg_delay;
    logic [1:0]         sh_trg_src;
    logic [3:0]         sh_sync_src;

    logic        clip_sticky, clip2_sticky;
    logic [1:0]         sh_ch2_mode;
    logic [2:0]         sh_ch2_wave;
    logic [47:0]        sh_ch2_ftw;
    logic [31:0]        sh_ch2_poff, sh_ch2_duty;
    logic signed [15:0] sh_ch2_ampl, sh_ch2_offs;
    logic [2:0]         sh2_mod_type, sh2_mod_shape;
    logic [47:0]        sh2_mod_ftw;
    logic signed [31:0] sh2_mod_dev;
    logic signed [15:0] sh2_mod_amc;
    logic [1:0]         sh2_swp_mode;
    logic               sh2_swp_single, sh2_bst_en, sh2_bst_gated;
    logic [47:0]        sh2_swp_start, sh2_swp_stop;
    logic [63:0]        sh2_swp_step, sh2_swp_rstep;
    logic [31:0]        sh2_swp_holde, sh2_swp_holds, sh2_swp_mark, sh2_bst_ncyc;
    logic        arb_under_sticky;
    logic [9:0]  seq_addr;
    logic [5:0]  ref_tag;                     // REF_CTRL[7:2]: mode for the software
    logic [31:0] ref_bw;                      // REF_BW: for the software (loop bandwidth, mHz)                    // segment table word for SEQ_DATA
    logic [14:0] caddr;                       // address of the next coefficient write
    logic [31:0] clk_cnt;

    assign s_bresp = 2'b00;
    assign s_rresp = 2'b00;

    always_ff @(posedge clk) clk_cnt <= clk_cnt + 32'd1;

    always_ff @(posedge clk) begin
        phase_rst_o <= 1'b0;
        swp_trig_o  <= 1'b0;
        ch2_swp_trig_o <= 1'b0;
        trg_sw_o    <= 1'b0;
        bst_stop_o  <= 1'b0;
        att_load_o  <= 1'b0;
        arb_restart_o <= 1'b0;
        coef_we_o     <= 1'b0;
        seq_we_o      <= 1'b0;
        if (arb_underrun_i) arb_under_sticky <= 1'b1;
        if (clip_i) clip_sticky <= 1'b1;
        if (ch2_clip_i) clip2_sticky <= 1'b1;

        if (!rstn) begin
            s_awready <= 1'b0;  s_wready <= 1'b0;  s_bvalid <= 1'b0;
            s_arready <= 1'b0;  s_rvalid <= 1'b0;  s_rdata  <= '0;  rpend <= 1'b0;
            enable_o  <= 1'b0;
            sh_ftw  <= '0;            ftw_o  <= '0;
            sh_poff <= '0;            poff_o <= '0;
            sh_wave <= '0;            wave_o <= '0;
            sh_blep <= 1'b0;          blep_o <= 1'b0;
            sh_inv  <= '0;            inv_o  <= '0;
            sh_duty <= 32'h8000_0000; duty_o <= 32'h8000_0000;
            sh_ampl <= 16'sh7FFF;     ampl_o <= 16'sh7FFF;
            sh_offs <= '0;            offs_o <= '0;
            sh_mod_type  <= '0;       mod_type_o  <= '0;
            sh_mod_shape <= '0;       mod_shape_o <= '0;
            sh_mod_ftw   <= '0;       mod_ftw_o   <= '0;
            sh_mod_dev   <= '0;       mod_dev_o   <= '0;
            sh_mod_amc   <= 16'sh7FFF; mod_amc_o  <= 16'sh7FFF;
            sh_swp_mode  <= '0;       swp_mode_o       <= '0;
            sh_swp_single <= 1'b0;    swp_single_o     <= 1'b0;
            sh_swp_start <= '0;       swp_start_o      <= '0;
            sh_swp_stop  <= '0;       swp_stop_o       <= '0;
            sh_swp_step  <= '0;       swp_step_o       <= '0;
            sh_swp_rstep <= '0;       swp_rstep_o      <= '0;
            sh_swp_holde <= '0;       swp_hold_stop_o  <= '0;
            sh_swp_holds <= '0;       swp_hold_start_o <= '0;
            sh_swp_mark  <= '0;       swp_mark_o       <= '0;
            sh_mt_ftw    <= '0;       mt_ftw_o  <= '0;
            sh_mt_poff   <= '0;       mt_poff_o <= '0;
            sh_mt_amp    <= MT_AMP_RST; mt_amp_o <= MT_AMP_RST;
            sh_wave_tag  <= '0;
            sh_invs      <= INVS_RST; invs_c_o <= INVS_RST;
            invs_addr    <= '0;
            sh_bst_en    <= 1'b0;     bst_en_o     <= 1'b0;
            sh_bst_gated <= 1'b0;     bst_gated_o  <= 1'b0;
            sh_bst_ncyc  <= 32'd1;    bst_ncyc_o   <= 32'd1;
            sh_trg_src   <= '0;       trg_src_o    <= '0;
            sh_trg_edge  <= 1'b0;     trg_edge_o   <= 1'b0;
            sh_trg_sweep <= 1'b0;     trg_sweep_o  <= 1'b0;
            sh_trg_period <= 32'd122_880; trg_period_o <= 32'd122_880;   // 1 ms
            sh_trg_delay <= '0;       trg_delay_o  <= '0;
            sh_sync_src  <= '0;       sync_src_o   <= '0;
            sh_sync_inv  <= 1'b0;     sync_inv_o   <= 1'b0;
            att_code_o   <= '0;
            lcd_ctl_o    <= '0;
            arb_en_o     <= 1'b0;   arb_mode_o <= 1'b0;
            arb_iq_o     <= 1'b0;   arb_rs_o   <= 1'b0;
            arb_seq_o    <= 1'b0;   seq_addr   <= '0;
            ref_oe_o     <= 1'b0;   ref_tag    <= '0;
            ref_dac_o    <= 24'h80_0000;
            ref_gate_o   <= 16'd4000;
            ref_bw       <= 32'd100;
            arb_step_o   <= 32'h8000_0000;
            caddr        <= '0;
            arb_base_o   <= 32'h2000_0000;
            arb_len_o    <= 28'd64;
            arb_under_sticky <= 1'b0;
            clip_sticky <= 1'b0;
            clip2_sticky <= 1'b0;
            dacph_o     <= '0;
            arb_dual_o  <= 1'b0;
            ch2_en_o    <= 1'b0;
            route_swap_o <= 1'b0;     route_comb_o <= 1'b0;
            sh_ch2_mode <= '0;            ch2_mode_o <= '0;
            sh_ch2_wave <= '0;            ch2_wave_o <= '0;
            sh_ch2_ftw  <= '0;            ch2_ftw_o  <= '0;
            sh_ch2_poff <= '0;            ch2_poff_o <= '0;
            sh_ch2_duty <= 32'h8000_0000; ch2_duty_o <= 32'h8000_0000;
            sh_ch2_ampl <= 16'sh7FFF;     ch2_ampl_o <= 16'sh7FFF;
            sh_ch2_offs <= '0;            ch2_offs_o <= '0;
            sh2_mod_type  <= '0;          ch2_mod_type_o  <= '0;
            sh2_mod_shape <= '0;          ch2_mod_shape_o <= '0;
            sh2_mod_ftw   <= '0;          ch2_mod_ftw_o   <= '0;
            sh2_mod_dev   <= '0;          ch2_mod_dev_o   <= '0;
            sh2_mod_amc   <= 16'sh7FFF;   ch2_mod_amc_o   <= 16'sh7FFF;
            sh2_swp_mode  <= '0;          ch2_swp_mode_o  <= '0;
            sh2_swp_single <= 1'b0;       ch2_swp_single_o <= 1'b0;
            sh2_swp_start <= '0;          ch2_swp_start_o <= '0;
            sh2_swp_stop  <= '0;          ch2_swp_stop_o  <= '0;
            sh2_swp_step  <= '0;          ch2_swp_step_o  <= '0;
            sh2_swp_rstep <= '0;          ch2_swp_rstep_o <= '0;
            sh2_swp_holde <= '0;          ch2_swp_hold_stop_o  <= '0;
            sh2_swp_holds <= '0;          ch2_swp_hold_start_o <= '0;
            sh2_swp_mark  <= '0;          ch2_swp_mark_o  <= '0;
            sh2_bst_en    <= 1'b0;        ch2_bst_en_o    <= 1'b0;
            sh2_bst_gated <= 1'b0;        ch2_bst_gated_o <= 1'b0;
            sh2_bst_ncyc  <= 32'd1;       ch2_bst_ncyc_o  <= 32'd1;
        end else begin
            // ---- write: address and data are accepted together ----
            // Clock N: decision + register write, AWREADY/WREADY := 1.
            // Clock N+1: AW/W handshake, BVALID := 1 (response strictly after).
            s_awready <= 1'b0;
            s_wready  <= 1'b0;
            if (s_awready)
                s_bvalid <= 1'b1;
            else if (s_bvalid && s_bready)
                s_bvalid <= 1'b0;

            if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
                s_awready <= 1'b1;
                s_wready  <= 1'b1;
                if (s_awaddr[15:7] == 9'b0_0000_0010) begin   // 0x100..0x17F: MT bank
                    unique case (s_awaddr[3:2])
                        2'd0: if (wk != 0) sh_mt_ftw[wk][31:0]  <= s_wdata;
                        2'd1: if (wk != 0) sh_mt_ftw[wk][47:32] <= s_wdata[15:0];
                        2'd2: if (wk != 0) sh_mt_poff[wk]       <= s_wdata;
                        2'd3: sh_mt_amp[wk] <= s_wdata[15:0];
                    endcase
                end else if (s_awaddr[15:5] == 11'h00C) begin   // 0x180..0x19F: reference
                    unique case (s_awaddr[6:0])
                        7'h00: begin ref_oe_o <= s_wdata[0];  ref_tag <= s_wdata[7:2]; end
                        7'h04: ref_dac_o  <= s_wdata[23:0];
                        7'h08: ref_gate_o <= (s_wdata[15:0] != 0) ? s_wdata[15:0] : 16'd1;
                        7'h18: ref_bw     <= s_wdata;
                        default: ;
                    endcase
                end else if (s_awaddr[15:8] == 8'h02) begin   // 0x200..0x2FF: CH2 (= CH1 + 0x200)
                    unique case (s_awaddr[7:0])
                        8'h00: sh_ch2_mode <= s_wdata[1:0];
                        8'h04: begin                           // immediate, without APPLY
                            route_swap_o <= s_wdata[0];
                            route_comb_o <= s_wdata[1];
                        end
                        A_CTRL:   ch2_en_o <= s_wdata[0];      // immediate, without APPLY
                        A_FTW_LO: sh_ch2_ftw[31:0]  <= s_wdata;
                        A_FTW_HI: sh_ch2_ftw[47:32] <= s_wdata[15:0];
                        A_POFF:   sh_ch2_poff <= s_wdata;
                        A_WAVE:   sh_ch2_wave <= s_wdata[2:0];
                        A_DUTY:   sh_ch2_duty <= s_wdata;
                        A_AMPL:   sh_ch2_ampl <= s_wdata[15:0];
                        A_OFFS:   sh_ch2_offs <= s_wdata[15:0];
                        A_STATUS: if (s_wdata[0]) clip2_sticky <= 1'b0;   // W1C
                        A_MOD: begin
                            sh2_mod_type  <= s_wdata[2:0];
                            sh2_mod_shape <= s_wdata[10:8];
                        end
                        A_MOD_FTW:    sh2_mod_ftw[31:0]  <= s_wdata;
                        A_MOD_FTW_HI: sh2_mod_ftw[47:32] <= s_wdata[15:0];
                        A_MOD_DEV:    sh2_mod_dev <= s_wdata;
                        A_MOD_AMC:    sh2_mod_amc <= s_wdata[15:0];
                        A_SWP_CTRL: begin
                            sh2_swp_mode   <= s_wdata[1:0];
                            sh2_swp_single <= s_wdata[4];
                        end
                        A_SWP_STA_LO: sh2_swp_start[31:0]  <= s_wdata;
                        A_SWP_STA_HI: sh2_swp_start[47:32] <= s_wdata[15:0];
                        A_SWP_STO_LO: sh2_swp_stop[31:0]   <= s_wdata;
                        A_SWP_STO_HI: sh2_swp_stop[47:32]  <= s_wdata[15:0];
                        A_SWP_STP_LO: sh2_swp_step[31:0]   <= s_wdata;
                        A_SWP_STP_HI: sh2_swp_step[63:32]  <= s_wdata;
                        A_SWP_RST_LO: sh2_swp_rstep[31:0]  <= s_wdata;
                        A_SWP_RST_HI: sh2_swp_rstep[63:32] <= s_wdata;
                        A_SWP_HOLDE:  sh2_swp_holde <= s_wdata;
                        A_SWP_HOLDS:  sh2_swp_holds <= s_wdata;
                        A_SWP_MARK:   sh2_swp_mark  <= s_wdata;
                        A_SWP_TRIG:   ch2_swp_trig_o <= s_wdata[0];   // immediate
                        A_BST_CTRL: begin
                            sh2_bst_en    <= s_wdata[0];
                            sh2_bst_gated <= s_wdata[1];
                        end
                        A_BST_NCYC:   sh2_bst_ncyc <= s_wdata;
                        default: ;
                    endcase
                end else if (s_awaddr[15:8] == 8'd0)
                unique case (s_awaddr[7:0])
                    A_CTRL: begin
                        enable_o    <= s_wdata[0];
                        phase_rst_o <= s_wdata[1];
                    end
                    A_APPLY: if (s_wdata[0]) begin
                        ftw_o  <= sh_ftw;   poff_o <= sh_poff;
                        wave_o <= sh_wave;  duty_o <= sh_duty;
                        blep_o <= sh_blep;  inv_o  <= sh_inv;
                        ampl_o <= sh_ampl;  offs_o <= sh_offs;
                        mod_type_o <= sh_mod_type;  mod_shape_o <= sh_mod_shape;
                        mod_ftw_o  <= sh_mod_ftw;   mod_dev_o   <= sh_mod_dev;
                        mod_amc_o  <= sh_mod_amc;
                        swp_mode_o  <= sh_swp_mode;   swp_single_o <= sh_swp_single;
                        swp_start_o <= sh_swp_start;  swp_stop_o   <= sh_swp_stop;
                        swp_step_o  <= sh_swp_step;   swp_rstep_o  <= sh_swp_rstep;
                        swp_hold_stop_o  <= sh_swp_holde;
                        swp_hold_start_o <= sh_swp_holds;
                        swp_mark_o  <= sh_swp_mark;
                        mt_ftw_o <= sh_mt_ftw;  mt_poff_o <= sh_mt_poff;
                        mt_amp_o <= sh_mt_amp;
                        invs_c_o <= sh_invs;
                        bst_en_o <= sh_bst_en;  bst_gated_o <= sh_bst_gated;
                        bst_ncyc_o <= sh_bst_ncyc;
                        trg_src_o <= sh_trg_src;  trg_edge_o <= sh_trg_edge;
                        trg_sweep_o <= sh_trg_sweep;
                        trg_period_o <= sh_trg_period;  trg_delay_o <= sh_trg_delay;
                        sync_src_o <= sh_sync_src;  sync_inv_o <= sh_sync_inv;
                        ch2_mode_o <= sh_ch2_mode;  ch2_wave_o <= sh_ch2_wave;
                        ch2_ftw_o  <= sh_ch2_ftw;   ch2_poff_o <= sh_ch2_poff;
                        ch2_duty_o <= sh_ch2_duty;  ch2_ampl_o <= sh_ch2_ampl;
                        ch2_offs_o <= sh_ch2_offs;
                        ch2_mod_type_o <= sh2_mod_type;  ch2_mod_shape_o <= sh2_mod_shape;
                        ch2_mod_ftw_o  <= sh2_mod_ftw;   ch2_mod_dev_o   <= sh2_mod_dev;
                        ch2_mod_amc_o  <= sh2_mod_amc;
                        ch2_swp_mode_o  <= sh2_swp_mode;   ch2_swp_single_o <= sh2_swp_single;
                        ch2_swp_start_o <= sh2_swp_start;  ch2_swp_stop_o   <= sh2_swp_stop;
                        ch2_swp_step_o  <= sh2_swp_step;   ch2_swp_rstep_o  <= sh2_swp_rstep;
                        ch2_swp_hold_stop_o  <= sh2_swp_holde;
                        ch2_swp_hold_start_o <= sh2_swp_holds;
                        ch2_swp_mark_o  <= sh2_swp_mark;
                        ch2_bst_en_o <= sh2_bst_en;  ch2_bst_gated_o <= sh2_bst_gated;
                        ch2_bst_ncyc_o <= sh2_bst_ncyc;
                    end
                    A_FTW_LO: sh_ftw[31:0]  <= s_wdata;
                    A_FTW_HI: sh_ftw[47:32] <= s_wdata[15:0];
                    A_POFF:   sh_poff <= s_wdata;
                    A_WAVE: begin
                        sh_wave <= s_wdata[2:0];
                        sh_wave_tag <= s_wdata[7:4];
                        sh_blep <= s_wdata[8];
                    end
                    A_INV:    sh_inv  <= s_wdata;
                    A_DUTY:   sh_duty <= s_wdata;
                    A_AMPL:   sh_ampl <= s_wdata[15:0];
                    A_OFFS:   sh_offs <= s_wdata[15:0];
                    A_MOD: begin
                        sh_mod_type  <= s_wdata[2:0];
                        sh_mod_shape <= s_wdata[10:8];
                    end
                    A_MOD_FTW: sh_mod_ftw[31:0] <= s_wdata;
                    A_MOD_FTW_HI: sh_mod_ftw[47:32] <= s_wdata[15:0];
                    A_MOD_DEV: sh_mod_dev <= s_wdata;
                    A_MOD_AMC: sh_mod_amc <= s_wdata[15:0];
                    A_SWP_CTRL: begin
                        sh_swp_mode   <= s_wdata[1:0];
                        sh_swp_single <= s_wdata[4];
                    end
                    A_SWP_STA_LO: sh_swp_start[31:0]  <= s_wdata;
                    A_SWP_STA_HI: sh_swp_start[47:32] <= s_wdata[15:0];
                    A_SWP_STO_LO: sh_swp_stop[31:0]   <= s_wdata;
                    A_SWP_STO_HI: sh_swp_stop[47:32]  <= s_wdata[15:0];
                    A_SWP_STP_LO: sh_swp_step[31:0]   <= s_wdata;
                    A_SWP_STP_HI: sh_swp_step[63:32]  <= s_wdata;
                    A_SWP_RST_LO: sh_swp_rstep[31:0]  <= s_wdata;
                    A_SWP_RST_HI: sh_swp_rstep[63:32] <= s_wdata;
                    A_SWP_HOLDE:  sh_swp_holde <= s_wdata;
                    A_SWP_HOLDS:  sh_swp_holds <= s_wdata;
                    A_SWP_MARK:   sh_swp_mark  <= s_wdata;
                    A_SWP_TRIG:   swp_trig_o   <= s_wdata[0];   // immediate, without APPLY
                    A_TT_FTW_LO:  sh_mt_ftw[1][31:0]  <= s_wdata;
                    A_TT_FTW_HI:  sh_mt_ftw[1][47:32] <= s_wdata[15:0];
                    A_TT_POFF:    sh_mt_poff[1] <= s_wdata;
                    A_TT_AMP: begin
                        sh_mt_amp[0] <= s_wdata[15:0];
                        sh_mt_amp[1] <= s_wdata[31:16];
                    end
                    A_BST_CTRL: begin
                        sh_bst_en    <= s_wdata[0];
                        sh_bst_gated <= s_wdata[1];
                    end
                    A_BST_NCYC:   sh_bst_ncyc <= s_wdata;
                    A_TRG_CTRL: begin
                        sh_trg_src   <= s_wdata[1:0];
                        sh_trg_edge  <= s_wdata[4];
                        sh_trg_sweep <= s_wdata[8];
                    end
                    A_TRG_PERIOD: sh_trg_period <= s_wdata;
                    A_TRG_DELAY:  sh_trg_delay  <= s_wdata;
                    A_TRG_CMD: begin                       // immediate, without APPLY
                        trg_sw_o   <= s_wdata[0];
                        bst_stop_o <= s_wdata[1];
                    end
                    A_ATT: begin                          // immediate, without APPLY
                        att_code_o <= s_wdata[5:0];
                        att_load_o <= 1'b1;
                    end
                    A_LCD:  lcd_ctl_o <= s_wdata[2:0];    // immediate, without APPLY
                    A_ARB_CTRL: begin                     // immediate; a write = restart
                        arb_en_o      <= s_wdata[0];
                        arb_mode_o    <= s_wdata[1];
                        arb_iq_o      <= s_wdata[2];
                        arb_rs_o      <= s_wdata[3];
                        arb_seq_o     <= s_wdata[4];
                        arb_dual_o    <= s_wdata[5];
                        arb_restart_o <= 1'b1;
                    end
                    A_ARB_BASE: arb_base_o <= {s_wdata[31:7], 7'd0};
                    A_ARB_LEN:  arb_len_o  <= {s_wdata[27:6], 6'd0};
                    A_ARB_STAT: if (s_wdata[2]) arb_under_sticky <= 1'b0;  // W1C
                    A_ARB_STEP: arb_step_o <= s_wdata;
                    A_ARB_CADDR: caddr <= s_wdata[14:0];
                    A_SEQ_ADDR:  seq_addr <= s_wdata[9:0];
                    A_SEQ_DATA: begin                     // write and address + 1
                        seq_we_o    <= 1'b1;
                        seq_waddr_o <= seq_addr;
                        seq_wdata_o <= s_wdata;
                        seq_addr    <= seq_addr + 10'd1;
                    end
                    A_INVS_CADDR: invs_addr <= s_wdata[3:0];
                    A_INVS_CDATA: begin                   // write and address + 1
                        if (invs_addr <= 4'd8) sh_invs[invs_addr] <= s_wdata[17:0];
                        invs_addr <= invs_addr + 4'd1;
                    end
                    A_ARB_CDATA: begin                    // write and address + 1
                        coef_we_o   <= 1'b1;
                        coef_addr_o <= caddr;
                        coef_data_o <= s_wdata[17:0];
                        caddr       <= caddr + 15'd1;
                    end
                    A_SYNC_CTRL: begin
                        sh_sync_src <= s_wdata[3:0];
                        sh_sync_inv <= s_wdata[8];
                    end
                    A_STATUS: begin                       // W1C
                        if (s_wdata[0]) clip_sticky  <= 1'b0;
                        if (s_wdata[1]) clip2_sticky <= 1'b0;
                    end
                    A_DACPH:  dacph_o <= s_wdata[8:0];
                    default: ;
                endcase
            end

            // ---- read: the address is latched on the AR handshake, the data comes in the
            // next clock (the read decoder is not in the same clock as the protocol
            // converter - otherwise it does not meet 122.88 MHz from the MMCM), RVALID follows ----
            s_arready <= 1'b0;
            rpend     <= 1'b0;
            if (rpend)
                s_rvalid <= 1'b1;
            else if (s_rvalid && s_rready)
                s_rvalid <= 1'b0;

            if (s_arvalid && !s_arready && !rpend && !s_rvalid) begin
                s_arready <= 1'b1;
                ra        <= s_araddr;
            end

            if (s_arready) begin
                rpend <= 1'b1;
                if (ra[15:7] == 9'b0_0000_0010)
                    unique case (ra[3:2])
                        2'd0: s_rdata <= sh_mt_ftw[rk][31:0];
                        2'd1: s_rdata <= {16'd0, sh_mt_ftw[rk][47:32]};
                        2'd2: s_rdata <= sh_mt_poff[rk];
                        2'd3: s_rdata <= {{16{sh_mt_amp[rk][15]}}, sh_mt_amp[rk]};
                    endcase
                else if (ra[15:5] == 11'h00C)
                    unique case (ra[6:0])
                        7'h00:   s_rdata <= {24'd0, ref_tag, 1'b0, ref_oe_o};
                        7'h04:   s_rdata <= {8'd0, ref_dac_o};
                        7'h08:   s_rdata <= {16'd0, ref_gate_o};
                        7'h0C:   s_rdata <= {ref_seq_i, 15'd0, ref_ok_i};
                        7'h10:   s_rdata <= ref_nclk_i;
                        7'h14:   s_rdata <= ref_phsum_i;
                        7'h18:   s_rdata <= ref_bw;
                        default: s_rdata <= 32'hDEAD_BEEF;
                    endcase
                else if (ra[15:8] == 8'h02)
                    unique case (ra[7:0])
                        8'h00:     s_rdata <= {30'd0, sh_ch2_mode};
                        8'h04:     s_rdata <= {30'd0, route_comb_o, route_swap_o};
                        A_CTRL:    s_rdata <= {31'd0, ch2_en_o};
                        A_FTW_LO:  s_rdata <= sh_ch2_ftw[31:0];
                        A_FTW_HI:  s_rdata <= {16'd0, sh_ch2_ftw[47:32]};
                        A_POFF:    s_rdata <= sh_ch2_poff;
                        A_WAVE:    s_rdata <= {29'd0, sh_ch2_wave};
                        A_DUTY:    s_rdata <= sh_ch2_duty;
                        A_AMPL:    s_rdata <= {{16{sh_ch2_ampl[15]}}, sh_ch2_ampl};
                        A_OFFS:    s_rdata <= {{16{sh_ch2_offs[15]}}, sh_ch2_offs};
                        A_STATUS:  s_rdata <= {31'd0, clip2_sticky};
                        A_MOD:     s_rdata <= {21'd0, sh2_mod_shape, 5'd0, sh2_mod_type};
                        A_MOD_FTW: s_rdata <= sh2_mod_ftw[31:0];
                        A_MOD_FTW_HI: s_rdata <= {16'd0, sh2_mod_ftw[47:32]};
                        A_MOD_DEV: s_rdata <= sh2_mod_dev;
                        A_MOD_AMC: s_rdata <= {{16{sh2_mod_amc[15]}}, sh2_mod_amc};
                        A_SWP_CTRL:   s_rdata <= {27'd0, sh2_swp_single, 2'd0, sh2_swp_mode};
                        A_SWP_STA_LO: s_rdata <= sh2_swp_start[31:0];
                        A_SWP_STA_HI: s_rdata <= {16'd0, sh2_swp_start[47:32]};
                        A_SWP_STO_LO: s_rdata <= sh2_swp_stop[31:0];
                        A_SWP_STO_HI: s_rdata <= {16'd0, sh2_swp_stop[47:32]};
                        A_SWP_STP_LO: s_rdata <= sh2_swp_step[31:0];
                        A_SWP_STP_HI: s_rdata <= sh2_swp_step[63:32];
                        A_SWP_RST_LO: s_rdata <= sh2_swp_rstep[31:0];
                        A_SWP_RST_HI: s_rdata <= sh2_swp_rstep[63:32];
                        A_SWP_HOLDE:  s_rdata <= sh2_swp_holde;
                        A_SWP_HOLDS:  s_rdata <= sh2_swp_holds;
                        A_SWP_MARK:   s_rdata <= sh2_swp_mark;
                        A_SWP_STAT:   s_rdata <= {30'd0, ch2_swp_marker_i, ch2_swp_running_i};
                        A_SWP_CUR:    s_rdata <= ch2_swp_ftw_i[47:16];
                        A_BST_CTRL:   s_rdata <= {30'd0, sh2_bst_gated, sh2_bst_en};
                        A_BST_NCYC:   s_rdata <= sh2_bst_ncyc;
                        A_TRG_STAT:   s_rdata <= {30'd0, ch2_bst_run_i, 1'b0};
                        default:      s_rdata <= 32'hDEAD_BEEF;
                    endcase
                else if (ra[15:8] != 8'd0)
                    s_rdata <= 32'hDEAD_BEEF;
                else
                unique case (ra[7:0])
                    A_ID:      s_rdata <= ID;
                    A_VERSION: s_rdata <= VERSION;
                    A_CTRL:    s_rdata <= {31'd0, enable_o};
                    A_FTW_LO:  s_rdata <= sh_ftw[31:0];
                    A_FTW_HI:  s_rdata <= {16'd0, sh_ftw[47:32]};
                    A_POFF:    s_rdata <= sh_poff;
                    A_WAVE:    s_rdata <= {23'd0, sh_blep, sh_wave_tag, 1'b0, sh_wave};
                    A_INV:     s_rdata <= sh_inv;
                    A_DUTY:    s_rdata <= sh_duty;
                    A_AMPL:    s_rdata <= {{16{sh_ampl[15]}}, sh_ampl};
                    A_OFFS:    s_rdata <= {{16{sh_offs[15]}}, sh_offs};
                    A_MOD:     s_rdata <= {21'd0, sh_mod_shape, 5'd0, sh_mod_type};
                    A_MOD_FTW: s_rdata <= sh_mod_ftw[31:0];
                    A_MOD_FTW_HI: s_rdata <= {16'd0, sh_mod_ftw[47:32]};
                    A_MOD_DEV: s_rdata <= sh_mod_dev;
                    A_MOD_AMC: s_rdata <= {{16{sh_mod_amc[15]}}, sh_mod_amc};
                    A_SWP_CTRL:   s_rdata <= {27'd0, sh_swp_single, 2'd0, sh_swp_mode};
                    A_SWP_STA_LO: s_rdata <= sh_swp_start[31:0];
                    A_SWP_STA_HI: s_rdata <= {16'd0, sh_swp_start[47:32]};
                    A_SWP_STO_LO: s_rdata <= sh_swp_stop[31:0];
                    A_SWP_STO_HI: s_rdata <= {16'd0, sh_swp_stop[47:32]};
                    A_SWP_STP_LO: s_rdata <= sh_swp_step[31:0];
                    A_SWP_STP_HI: s_rdata <= sh_swp_step[63:32];
                    A_SWP_RST_LO: s_rdata <= sh_swp_rstep[31:0];
                    A_SWP_RST_HI: s_rdata <= sh_swp_rstep[63:32];
                    A_SWP_HOLDE:  s_rdata <= sh_swp_holde;
                    A_SWP_HOLDS:  s_rdata <= sh_swp_holds;
                    A_SWP_MARK:   s_rdata <= sh_swp_mark;
                    A_SWP_STAT:   s_rdata <= {30'd0, swp_marker_i, swp_running_i};
                    A_SWP_CUR:    s_rdata <= swp_ftw_i[47:16];
                    A_TT_FTW_LO:  s_rdata <= sh_mt_ftw[1][31:0];
                    A_TT_FTW_HI:  s_rdata <= {16'd0, sh_mt_ftw[1][47:32]};
                    A_TT_POFF:    s_rdata <= sh_mt_poff[1];
                    A_TT_AMP:     s_rdata <= {sh_mt_amp[1], sh_mt_amp[0]};
                    A_BST_CTRL:   s_rdata <= {30'd0, sh_bst_gated, sh_bst_en};
                    A_BST_NCYC:   s_rdata <= sh_bst_ncyc;
                    A_TRG_CTRL:   s_rdata <= {23'd0, sh_trg_sweep, 3'd0, sh_trg_edge, 2'd0, sh_trg_src};
                    A_TRG_PERIOD: s_rdata <= sh_trg_period;
                    A_TRG_DELAY:  s_rdata <= sh_trg_delay;
                    A_SYNC_CTRL:  s_rdata <= {23'd0, sh_sync_inv, 4'd0, sh_sync_src};
                    A_TRG_STAT:   s_rdata <= {trg_count_i, 14'd0, bst_run_i, trg_ext_i};
                    A_ATT:        s_rdata <= {att_busy_i, 25'd0, att_code_o};
                    A_LCD:        s_rdata <= {29'd0, lcd_ctl_o};
                    A_FEATURES:   s_rdata <= FEATURES;
                    A_ARB_CTRL:   s_rdata <= {26'd0, arb_dual_o, arb_seq_o, arb_rs_o, arb_iq_o, arb_mode_o, arb_en_o};
                    A_ARB_BASE:   s_rdata <= arb_base_o;
                    A_ARB_LEN:    s_rdata <= {4'd0, arb_len_o};
                    A_ARB_STAT:   s_rdata <= {16'd0, arb_entry_i, 3'd0, arb_done_i, arb_armed_i,
                                               arb_under_sticky, arb_play_i, arb_ready_i};
                    A_ARB_POS:    s_rdata <= {4'd0, arb_pos_i};
                    A_ARB_STEP:   s_rdata <= arb_step_o;
                    A_ARB_CADDR:  s_rdata <= {17'd0, caddr};
                    A_INVS_CADDR: s_rdata <= {28'd0, invs_addr};
                    A_SEQ_ADDR:   s_rdata <= {22'd0, seq_addr};
                    A_INVS_CDATA: s_rdata <= (invs_addr <= 4'd8)
                                  ? {{14{sh_invs[invs_addr][17]}}, sh_invs[invs_addr]} : 32'd0;
                    A_STATUS:  s_rdata <= {30'd0, clip2_sticky, clip_sticky};
                    A_CLKCNT:  s_rdata <= clk_cnt;
                    A_FS:      s_rdata <= FS_HZ;
                    A_DACPH:   s_rdata <= {dacph_locked_i, 6'd0, dacph_o, 7'd0, dacph_pos_i};
                    default:   s_rdata <= 32'hDEAD_BEEF;
                endcase
            end
        end
    end

endmodule
