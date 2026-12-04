// Inv-sinc: symmetric 17-tap FIR (linear phase) - compensates the
// DAC droop sin(pi*f/fs)/(pi*f/fs) (-3.92 dB at fs/2). Coefficients come from software
// (the driver computes them for the desired band; the analog path droop
// can be included too), Q2.16: 65536 = 1.0.
//
//   y = sum_{k=0..7} c[k]*(x[n-k] + x[n-16+k]) + c[8]*x[n-8],  >> 16 with rounding,
//   saturated to +/-32767 (clip_o - a pulse).
//
// After reset c = delta (c[8] = 1.0, the rest 0): y = x bit for bit, same delay.
// Latency (with delta coefficients): y_o = x_i applied LATENCY clocks
// earlier (pipeline 6 + group delay 8).
module invsinc_fir (
    input  logic                clk,
    input  logic signed [15:0]  x_i,
    input  logic [8:0][17:0]    c_i,      // signed Q2.16, c[8] - center
    output logic signed [15:0]  y_o,
    output logic                clip_o
);

    localparam int LATENCY = 6 + 8;   // pipeline + group delay

    logic signed [15:0] d   [0:16] = '{default: '0};
    logic signed [16:0] pa  [0:8]  = '{default: '0};
    logic signed [34:0] p   [0:8]  = '{default: '0};
    logic signed [35:0] s1  [0:4]  = '{default: '0};
    logic signed [36:0] s2  [0:2]  = '{default: '0};
    logic signed [37:0] s3  [0:1]  = '{default: '0};
    logic signed [38:0] acc = '0;

    always_ff @(posedge clk) begin
        d[0] <= x_i;
        for (int i = 1; i < 17; i++) d[i] <= d[i-1];
        for (int k = 0; k < 8; k++) pa[k] <= 17'(d[k]) + 17'(d[16-k]);
        pa[8] <= 17'(d[8]);
        for (int k = 0; k < 9; k++) p[k] <= pa[k] * signed'(c_i[k]);
        for (int k = 0; k < 4; k++) s1[k] <= 36'(p[2*k]) + 36'(p[2*k+1]);
        s1[4] <= 36'(p[8]);
        s2[0] <= 37'(s1[0]) + 37'(s1[1]);
        s2[1] <= 37'(s1[2]) + 37'(s1[3]);
        s2[2] <= 37'(s1[4]) + 37'sd32768;            // + 0.5 LSB: rounding
        s3[0] <= 38'(s2[0]) + 38'(s2[1]);
        s3[1] <= 38'(s2[2]);
        acc   <= 39'(s3[0]) + 39'(s3[1]);
        if (acc > 39'sd2147483647) begin             // (32767 << 16) + 0xFFFF
            y_o <= 16'sd32767;   clip_o <= 1'b1;
        end else if (acc < -39'sd2147418112) begin   // -32767 << 16
            y_o <= -16'sd32767;  clip_o <= 1'b1;
        end else begin
            y_o <= 16'(acc >>> 16);  clip_o <= 1'b0;
        end
    end

endmodule
