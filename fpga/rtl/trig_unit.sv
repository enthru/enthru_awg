// Trigger: external input, internal timer, software trigger; delay.
//
// A source event (external rising/falling edge or a timer period) or a software
// trigger (works with any source) arms the delay; after delay_i
// clocks - a trig_o pulse. An event while the delay is counting is lost.
//
// gate_o - external input level with polarity applied (edge_i = 1: active low),
// for level-gated burst. The input is asynchronous: two synchronizer flip-flops.
module trig_unit (
    input  logic        clk,
    input  logic [1:0]  src_i,      // 0 software, 1 timer, 2 external
    input  logic        edge_i,     // external: 0 - rising edge / active high, 1 - falling edge / active low
    input  logic [31:0] period_i,   // timer: period in clocks (< 2 - off)
    input  logic [31:0] delay_i,    // delay, clocks
    input  logic        sw_i,       // pulse: software trigger
    input  logic        ext_i,      // pin, asynchronous
    output logic        trig_o,
    output logic        gate_o,
    output logic        ext_lvl_o,  // pin level (as is)
    output logic [15:0] count_o     // number of trig_o events
);

    localparam logic [1:0] S_SW = 2'd0, S_TIMER = 2'd1, S_EXT = 2'd2;

    // external input synchronization
    (* ASYNC_REG = "TRUE" *) logic [1:0] sync = '0;
    logic ext_q = 1'b0;
    always_ff @(posedge clk) begin
        sync  <= {sync[0], ext_i};
        ext_q <= sync[1];
    end
    logic act, act_q;
    assign act   = sync[1] ^ edge_i;
    assign act_q = ext_q ^ edge_i;
    assign ext_lvl_o = sync[1];
    assign gate_o    = act;

    // timer
    logic [31:0] tcnt = '0;
    logic        tick = 1'b0;
    always_ff @(posedge clk) begin
        tick <= 1'b0;
        if (src_i != S_TIMER || period_i < 32'd2)
            tcnt <= '0;
        else if (tcnt >= period_i - 32'd1) begin
            tcnt <= '0;
            tick <= 1'b1;
        end else
            tcnt <= tcnt + 32'd1;
    end

    logic ev;
    assign ev = sw_i ||
                (src_i == S_TIMER && tick) ||
                (src_i == S_EXT && act && !act_q);

    // delay
    logic        pend = 1'b0;
    logic [31:0] dcnt = '0;
    always_ff @(posedge clk) begin
        trig_o <= 1'b0;
        if (pend) begin
            if (dcnt <= 32'd1) begin
                pend <= 1'b0;  trig_o <= 1'b1;
            end else
                dcnt <= dcnt - 32'd1;
        end else if (ev) begin
            if (delay_i == '0) trig_o <= 1'b1;
            else begin pend <= 1'b1; dcnt <= delay_i; end
        end
    end

    logic [15:0] cnt = '0;
    always_ff @(posedge clk) if (trig_o) cnt <= cnt + 16'd1;
    assign count_o = cnt;

endmodule
