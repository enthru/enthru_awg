// Sine from a 32-bit phase: a 4096 x 18-bit table + a first-order Taylor
// correction sin(a + d) ~ sin(a) + d*cos(a).
//
//   addr = phase[31:20]          - table index
//   frac = phase[19:8]           - fraction of a table step (12 bits)
//   d    = frac * 2*pi / 2^24    - in radians; 2*pi ~ 201/32 (error 3e-4)
//   cos(a) = sin[addr + 1024]    - second port of the same BRAM
//
// Error relative to 32767.75*sin(2*pi*phase/2^32) - under 1 LSB of 16 bits
// (checked in fpga/sim/tb_sine_taylor.sv).
// Latency: LATENCY clocks from phase_i to sample_o.
module sine_taylor #(
    parameter string LUT_FILE = "sine_lut_4096x18.mem"
) (
    input  logic               clk,
    input  logic [31:0]        phase_i,
    output logic signed [15:0] sample_o
);

    localparam int LATENCY = 7;

    (* rom_style = "block" *) logic signed [17:0] rom [0:4095];
    initial $readmemh(LUT_FILE, rom);

    // c1: addresses and fraction
    logic [11:0] addr_s, addr_c;
    logic [11:0] frac1;
    always_ff @(posedge clk) begin
        addr_s <= phase_i[31:20];
        addr_c <= phase_i[31:20] + 12'd1024;
        frac1  <= phase_i[19:8];
    end

    // c2: BRAM read, c3: BRAM output register
    logic signed [17:0] sin2, cos2, sin3, cos3;
    logic [11:0] frac2, frac3;
    always_ff @(posedge clk) begin
        sin2  <= rom[addr_s];
        cos2  <= rom[addr_c];
        sin3  <= sin2;
        cos3  <= cos2;
        frac2 <= frac1;
        frac3 <= frac2;
    end

    // c4: cos · frac
    logic signed [30:0] p4;
    logic signed [17:0] sin4;
    always_ff @(posedge clk) begin
        p4   <= cos3 * signed'({1'b0, frac3});
        sin4 <= sin3;
    end

    // c5: · 201 (2π·32)
    logic signed [38:0] p5;
    logic signed [17:0] sin5;
    always_ff @(posedge clk) begin
        p5   <= p4 * 39'sd201;
        sin5 <= sin4;
    end

    // c6: sum at the 18-bit scale (correction: >>> 24 for frac/2^24, >>> 5 for /32)
    logic signed [19:0] sum6;
    always_ff @(posedge clk)
        sum6 <= sin5 + 20'(p5 >>> 29);

    // c7: rounding to 16 bits with saturation
    logic signed [19:0] r;
    assign r = (sum6 + 20'sd2) >>> 2;
    always_ff @(posedge clk)
        sample_o <= (r > 20'sd32767)  ?  16'sd32767 :
                    (r < -20'sd32767) ? -16'sd32767 : 16'(r);

endmodule
