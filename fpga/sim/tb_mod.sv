// dds_core with modulation: dumping samples for fpga/sim/analyze_mod.py.
// For each case - a file mod_<name>.txt, one sample per line.
`timescale 1ns/1ps
module tb_mod;

    localparam real FS = 122.88e6;
    localparam real P2 = 4294967296.0;

    logic clk = 0;
    always #4.069 clk = ~clk;

    logic               phase_rst = 0;
    logic [47:0]        ftw = 0;
    logic [2:0]         wave = 0, mtype = 0, mshape = 0;
    logic [31:0]        duty = 32'h8000_0000;
    logic [47:0]        mftw = 0;
    logic signed [31:0] mdev = 0;
    logic signed [15:0] amc = 16'sh7FFF;
    logic signed [13:0] y;
    logic [7:0][47:0]   mt_ftw  = '0;
    logic [7:0][31:0]   mt_poff = '0;
    logic [7:0][15:0]   mt_amp  = {96'd0, 16'h4000, 16'h4000};

    dds_core dut (
        .clk, .enable_i(1'b1), .phase_rst_i(phase_rst),
        .ftw_i(ftw), .poff_i(32'd0), .wave_i(wave), .duty_i(duty),
        .blep_i(1'b0), .inv_i(32'd0),
        .ampl_i(16'sh7FFF), .offs_i(16'sd0),
        .mod_type_i(mtype), .mod_shape_i(mshape), .mod_ftw_i(mftw),
        .mod_dev_i(mdev), .mod_amc_i(amc),
        .mt_ftw_i(mt_ftw), .mt_poff_i(mt_poff), .mt_amp_i(mt_amp), .invs_c_i({18'h10000, 144'd0}),
        .bst_en_i(1'b0), .bst_gated_i(1'b0), .bst_ncyc_i(32'd0), .bst_trig_i(1'b0),
        .bst_stop_i(1'b0), .gate_i(1'b0), .bst_run_o(), .cyc_o(), .ph_msb_o(),
        .sample_o(y), .clip_o()
    );

    function automatic logic [47:0] f48(input real f);
        return 48'(longint'(f / FS * 2.0**48));
    endfunction
    function automatic logic [31:0] f32(input real f);
        return 32'(longint'(f / FS * P2));
    endfunction

    task automatic run(input string name, input int n, input real fc,
                       input logic [2:0] w, input logic [2:0] t, input logic [2:0] sh,
                       input real fm, input longint dev, input int c, input real d);
        int fd;
        ftw = f48(fc); wave = w; mtype = t; mshape = sh; mftw = f48(fm);
        mdev = 32'(dev); amc = 16'(c); duty = 32'(longint'(d * 4294967295.0));
        @(negedge clk) phase_rst = 1;
        @(negedge clk) phase_rst = 0;
        repeat (64) @(negedge clk);   // pipeline settling
        fd = $fopen({"mod_", name, ".txt"}, "w");
        for (int i = 0; i < n; i++) begin
            @(negedge clk);
            $fdisplay(fd, "%0d", y);
        end
        $fclose(fd);
        $display("%s written", name);
    endtask

    localparam real BETA = 2.404826;   // first zero of J0
    localparam real FM   = FS / 1024;  // 120 kHz

    initial begin
        repeat (100) @(negedge clk);  // fill the pipelines (otherwise X accumulates in the phase)
        // FM: sine, deviation beta*fm -> the carrier vanishes
        run("fm",  65536, 10e6, 3'd0, 3'd2, 3'd0, FM, longint'(BETA * FM / FS * P2), 0, 0.5);
        // PM: beta rad
        run("pm",  65536, 10e6, 3'd0, 3'd3, 3'd0, FM, longint'(BETA / (2 * 3.141592653589793) * P2), 0, 0.5);
        // AM 50 %: C = 1/1.5, K = 0.5/1.5 -> sidebands -12.04 dBc
        run("am",  65536, 10e6, 3'd0, 3'd1, 3'd0, FM, longint'(32767.0 * 0.5 / 1.5),
            int'(32767.0 / 1.5), 0.5);
        // FSK 5 / 7 MHz, unipolar square 120 kHz
        run("fsk", 65536, 5e6,  3'd0, 3'd2, 3'd6, FM, longint'(2e6 / FS * P2), 0, 0.5);
        // BPSK: PRBS-15, 960 ksym/s, carrier 7.68 MHz, 180 deg (DEV = -2^31)
        run("psk", 128 * 600, FS / 16, 3'd0, 3'd3, 3'd7, FS / 128, -64'sd2147483648, 0, 0.5);
        // PWM: square 960 kHz, duty 50 +/- 25 % (DEV 2^31 = 100 %), sine fs/8192
        run("pwm", 8192 * 2, FS / 128, 3'd1, 3'd4, 3'd0, FS / 8192, 64'sd536870912, 0, 0.5);
        // PWM 0 <-> 100 % with a +/-32767 square (worst case for the extremes):
        // DEV = ceil(2^30 * 32768/32767) + 1 (driver margin)
        // two-tone 10.0 / 10.48 MHz (480 kHz spacing), tone 2 6 dB lower:
        // A1 = 2/3, A2 = 1/3 -> peak 1.0; digital IMD3 - quantization noise only
        mt_ftw[1] = f48(10e6 + FM * 4); mt_amp[0] = 16'sd21845; mt_amp[1] = 16'sd10922;
        run("tt",  65536, 10e6, 3'd6, 3'd0, 3'd0, 0, 0, 0, 0.5);
        // multitone: 8 tones, different frequencies/phases/levels (one negative);
        // analyze_mod.py compares the samples with the exact model (phases from reset)
        begin
            real fr [8] = '{1.0e6, 3.3e6, 7.7e6, 10.0e6, 12.5e6, 20.0e6, 33.3e6, 45.0e6};
            int  am [8] = '{6000, 5000, -4000, 4000, 3000, 3500, 2500, 4000};
            int  fd;
            fd = $fopen("mod_mt_params.txt", "w");
            for (int k = 0; k < 8; k++) begin
                mt_ftw[k]  = (k == 0) ? 48'd0 : f48(fr[k]);
                mt_poff[k] = (k == 0) ? 32'd0 : 32'(k * 32'h1234_5678);
                mt_amp[k]  = 16'(am[k]);
                $fdisplay(fd, "%0d %0d %0d", (k == 0) ? f48(fr[0]) : mt_ftw[k], mt_poff[k], am[k]);
            end
            $fclose(fd);
        end
        run("mt",  8192, 1.0e6, 3'd6, 3'd0, 3'd0, 0, 0, 0, 0.5);
        mt_ftw = '0; mt_poff = '0; mt_amp = {96'd0, 16'h4000, 16'h4000};
        run("pwmfull", 8192 * 2, FS / 128, 3'd1, 3'd4, 3'd1, FS / 8192, 64'sd1073774594, 0, 0.5);
        $display("DONE");
        $finish;
    end

endmodule
