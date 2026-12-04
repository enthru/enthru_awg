// Arb: playback of samples from DDR (awg_buf buffer) through the PS S_AXI_HP0,
// with a segment sequencer.
//
// Segment: N signed 16-bit words (little-endian) from address BASE.
// iq_i = 0 - word = sample; iq_i = 1 - word pairs (I, Q), the sample is complex,
// N/2 samples. N is a multiple of 64 (= 128 bytes = one AXI burst of 16 64-bit words).
//
// The reader walks the segment sequence in 128-byte bursts, up to 4
// requests in flight, into the data FIFO (1024 words = 4096 samples). At the start
// of each segment pass it pushes a pass descriptor (length, wait for trigger,
// marker, segment number) into the descriptor FIFO. The player outputs one sample
// per adv_i strobe and takes the next descriptor at a pass boundary -
// transitions between segments and repeats without gaps.
//
// Table (seq_i = 1): up to 256 entries of 4 words (SEQ_ADDR/SEQ_DATA):
//   0 BASE  - byte address, multiple of 128
//   1 LEN   - words in the segment, multiple of 64
//   2 LOOPS - repeats; 0 - repeat until a trigger (trig_i), then move on
//   3 CTRL  - [7:0] NEXT (next entry), [8] WAIT (wait for a trigger before
//             the first pass), [9] MARK (marker_o during the passes),
//             [10] STOP (stop after the entry, output 0 until restart)
// The sequence starts at entry 0.
//
// Without the sequencer (seq_i = 0) - one virtual entry from base_i/len_i:
//   mode_i = 0 - LOOPS = 0 (loop), mode_i = 1 - LOOPS = 1, WAIT
//   (one pass per trigger; 0 between passes; the start of the next pass
//   is already in the FIFO - constant trigger latency).
//
// "Until trigger" (LOOPS = 0): a trigger that arrives while this segment plays
// is taken by the reader at the nearest pass boundary it has not issued yet:
// the passes already read (up to 4096 samples in the FIFO) play, then the next
// segment - a transition without a gap, but with a delay of up to one pass + FIFO.
//
// restart_i (or en_i deasserted): no new requests are issued, responses to
// issued ones are accepted and dropped, then the FIFOs are cleared and everything
// starts over. base_i/len_i/mode_i/iq_i/seq_i are read at restart.
module arb_engine #(
    parameter int FIFO_AW = 10            // 2^10 64-bit words
) (
    input  logic        clk,
    input  logic        rstn,
    input  logic        en_i,
    input  logic        mode_i,           // 0 - loop, 1 - one pass per trigger
    input  logic        iq_i,             // 1 - pairs (I, Q)
    input  logic        seq_i,            // 1 - from the segment table
    input  logic [31:0] base_i,           // byte address, multiple of 128
    input  logic [27:0] len_i,            // words, multiple of 64, >= 64
    input  logic        restart_i,        // pulse
    input  logic        trig_i,           // pulse: trigger
    input  logic        adv_i,            // strobe: next sample

    // segment table write: [9:2] entry, [1:0] word
    input  logic        seq_we_i,
    input  logic [9:0]  seq_waddr_i,
    input  logic [31:0] seq_wdata_i,

    output logic signed [15:0] sample_o,  // I (or the real sample)
    output logic signed [15:0] sample_q_o,  // Q (0 when iq_i = 0)
    output logic        pass_o,           // pulse: start of a pass
    output logic        play_o,           // pass in progress
    output logic        ready_o,          // FIFO filled, ready to play
    output logic        armed_o,          // waiting for a trigger
    output logic        done_o,           // sequence finished (STOP)
    output logic        mark_o,           // a pass of a segment with MARK in progress
    output logic [7:0]  entry_o,          // number of the entry playing
    output logic        underrun_o,       // pulse: FIFO empty during a pass
    output logic [27:0] pos_o,            // index of the current word in the pass

    // AXI3 master, read only (S_AXI_HP0)
    output logic [31:0] m_araddr,
    output logic [3:0]  m_arlen,
    output logic [2:0]  m_arsize,
    output logic [1:0]  m_arburst,
    output logic [3:0]  m_arcache,
    output logic [2:0]  m_arprot,
    output logic [1:0]  m_arlock,
    output logic [3:0]  m_arqos,
    output logic [5:0]  m_arid,
    output logic        m_arvalid,
    input  logic        m_arready,
    input  logic [63:0] m_rdata,
    input  logic        m_rlast,
    input  logic        m_rvalid,
    output logic        m_rready
);

    localparam int DEPTH = 1 << FIFO_AW;
    localparam int BURST = 16;                       // words per burst
    localparam int MAXOUT = 4;                       // bursts in flight
    localparam int THR = DEPTH / 2;                  // fill level before start
    localparam int DAW = 6;                          // descriptor FIFO: 64

    assign m_arlen   = 4'(BURST - 1);
    assign m_arsize  = 3'd3;                         // 8 bytes
    assign m_arburst = 2'b01;                        // INCR
    assign m_arcache = 4'b0011;
    assign m_arprot  = 3'd0;
    assign m_arlock  = 2'd0;
    assign m_arqos   = 4'd0;
    assign m_arid    = 6'd0;
    assign m_rready  = 1'b1;                         // space in the FIFO reserved

    // --- data FIFO ---------------------------------------------------------------
    logic [63:0]        mem [DEPTH];
    logic [FIFO_AW-1:0] wp = '0, rp = '0;
    logic [FIFO_AW:0]   cnt = '0;                    // words in the FIFO
    logic               push, pop, flush;
    logic [63:0]        head;                        // word read from memory
    logic               head_v = 1'b0;               // head valid
    logic               take;                        // the player takes head

    always_ff @(posedge clk) if (push) mem[wp] <= m_rdata;

    // head is the BRAM read register: reloaded when empty or taken
    assign pop = (cnt != 0) && (!head_v || take) && !flush;
    always_ff @(posedge clk) if (pop) head <= mem[rp];

    always_ff @(posedge clk) begin
        if (!rstn || flush) begin
            wp <= '0;  rp <= '0;  cnt <= '0;  head_v <= 1'b0;
        end else begin
            if (push) wp <= wp + 1'b1;
            if (pop)  rp <= rp + 1'b1;
            cnt <= cnt + (push ? 1'b1 : 1'b0) - (pop ? 1'b1 : 1'b0);
            if (pop)       head_v <= 1'b1;
            else if (take) head_v <= 1'b0;
        end
    end

    // --- segment table (BRAM, registered read) ----------------------------------
    logic [24:0] t_base  [256];                      // BASE[31:7]
    logic [21:0] t_nb    [256];                      // LEN[27:6] - bursts
    logic [31:0] t_loops [256];
    logic [10:0] t_ctl   [256];
    logic [24:0] tr_base;
    logic [21:0] tr_nb;
    logic [31:0] tr_loops;
    logic [10:0] tr_ctl;
    logic [7:0]  idx = '0;                           // entry being read by the reader

    initial for (int i = 0; i < 256; i++) begin
        t_base[i] = '0;  t_nb[i] = '0;  t_loops[i] = '0;  t_ctl[i] = '0;
    end

    always_ff @(posedge clk) begin
        if (seq_we_i) unique case (seq_waddr_i[1:0])
            2'd0: t_base [seq_waddr_i[9:2]] <= seq_wdata_i[31:7];
            2'd1: t_nb   [seq_waddr_i[9:2]] <= seq_wdata_i[27:6];
            2'd2: t_loops[seq_waddr_i[9:2]] <= seq_wdata_i;
            2'd3: t_ctl  [seq_waddr_i[9:2]] <= seq_wdata_i[10:0];
        endcase
        tr_base  <= t_base [idx];
        tr_nb    <= t_nb   [idx];
        tr_loops <= t_loops[idx];
        tr_ctl   <= t_ctl  [idx];
    end

    // --- pass descriptor FIFO (distributed memory) ------------------------------
    typedef struct packed {
        logic [7:0]  entry;
        logic [7:0]  visit;                          // number of the reader's visit to the entry
        logic        wait_t;                         // wait for a trigger before the pass
        logic        inf;                            // "until trigger" entry
        logic        mark;
        logic [21:0] nb;                             // bursts per pass
    } desc_t;

    // LUTRAM: otherwise Vivado puts the length register into the BRAM output register (slow
    // clock-to-out) - the path length -> pass_last -> dpop did not meet timing with the MMCM
    (* ram_style = "distributed" *) desc_t dmem [1 << DAW];
    logic [DAW-1:0] dwp = '0, drp = '0;
    logic [DAW:0]   dcnt = '0;
    logic           dpush, dpop;
    desc_t          dnew, dhead;

    assign dhead = dmem[drp];
    always_ff @(posedge clk) if (dpush) dmem[dwp] <= dnew;
    always_ff @(posedge clk) begin
        if (!rstn || flush) begin
            dwp <= '0;  drp <= '0;  dcnt <= '0;
        end else begin
            if (dpush) dwp <= dwp + 1'b1;
            if (dpop)  drp <= drp + 1'b1;
            dcnt <= dcnt + (dpush ? 1'b1 : 1'b0) - (dpop ? 1'b1 : 1'b0);
        end
    end

    // --- reader ----------------------------------------------------------------
    typedef enum logic [2:0] {R_IDLE, R_LOAD, R_LOAD2, R_RUN, R_HOLD, R_DRAIN} rstate_t;
    rstate_t     rs = R_IDLE;
    logic        active;                             // the reader is busy (not IDLE/DRAIN)
    logic [2:0]  outst = '0;                         // bursts issued but not completed
    logic        seq_q = 1'b0, mode_q = 1'b0, iq_q = 1'b0;
    logic [24:0] base0_q = '0;                       // virtual entry (without the sequencer)
    logic [21:0] nb0_q = '0;
    // current reader entry
    logic [31:0] addr = '0;
    logic [24:0] e_base = '0;
    logic [21:0] e_nb = '0, bcnt = '0;
    logic [31:0] e_rem = '0;                         // passes left (incl. the current one)
    logic        e_inf = 1'b0, e_wait = 1'b0, e_mark = 1'b0, e_stop = 1'b0;
    logic        e_first = 1'b0;                     // first pass of the visit
    logic [7:0]  e_next = '0, visit = '0;
    logic        pend = 1'b0;                        // trigger for "until trigger"
    logic        room;
    logic        rdone;                              // last word of the burst
    logic        issue;                              // issue a request in this clock
    logic        pass_end;                           // the last burst of the pass is being issued
    logic        fetched_all;                        // STOP: everything read and accepted
    logic        pend_set;

    assign active = (rs == R_LOAD) || (rs == R_LOAD2) || (rs == R_RUN) || (rs == R_HOLD);
    assign room  = (32'(cnt) + 32'(outst) * BURST + BURST) <= DEPTH;
    assign rdone = m_rvalid && m_rlast;
    assign push  = m_rvalid && active;
    assign issue = (rs == R_RUN) && !restart_i && en_i &&
                   !m_arvalid && outst < MAXOUT && room &&
                   (bcnt != 0 || dcnt < (1 << DAW) - 1);
    assign pass_end = issue && (bcnt == e_nb - 22'd1);
    assign fetched_all = (rs == R_HOLD) && outst == 0 && !m_arvalid;

    assign dpush = issue && (bcnt == 0);
    assign dnew  = '{entry: idx, visit: visit, wait_t: e_wait && e_first,
                     inf: e_inf, mark: e_mark, nb: e_nb};

    always_ff @(posedge clk) begin
        flush <= 1'b0;
        if (!rstn) begin
            rs <= R_IDLE;  outst <= '0;  m_arvalid <= 1'b0;  pend <= 1'b0;
        end else begin
            // bursts in flight: +1 when a request is issued, -1 on RLAST
            outst <= outst + (issue ? 3'd1 : 3'd0) - (rdone ? 3'd1 : 3'd0);
            if (m_arvalid && m_arready) m_arvalid <= 1'b0;
            if (pend_set) pend <= 1'b1;

            unique case (rs)
                R_IDLE: begin
                    pend <= 1'b0;
                    if (en_i) begin
                        seq_q   <= seq_i;
                        mode_q  <= mode_i;
                        iq_q    <= iq_i;
                        base0_q <= base_i[31:7];
                        nb0_q   <= (len_i[27:6] != 0) ? len_i[27:6] : 22'd1;
                        idx     <= '0;
                        visit   <= visit + 8'd1;
                        rs      <= R_LOAD;
                    end
                end
                R_LOAD: rs <= (restart_i || !en_i) ? R_DRAIN : R_LOAD2;  // tr_* <= t[idx]
                R_LOAD2: if (restart_i || !en_i) rs <= R_DRAIN;
                else begin
                    if (seq_q) begin
                        e_base <= tr_base;
                        e_nb   <= (tr_nb != 0) ? tr_nb : 22'd1;
                        e_rem  <= tr_loops;
                        e_inf  <= (tr_loops == 0);
                        e_next <= tr_ctl[7:0];
                        e_wait <= tr_ctl[8];
                        e_mark <= tr_ctl[9];
                        e_stop <= tr_ctl[10];
                        addr   <= {tr_base, 7'd0};
                    end else begin
                        e_base <= base0_q;
                        e_nb   <= nb0_q;
                        e_rem  <= mode_q ? 32'd1 : 32'd0;
                        e_inf  <= !mode_q;
                        e_next <= '0;
                        e_wait <= mode_q;
                        e_mark <= 1'b0;
                        e_stop <= 1'b0;
                        addr   <= {base0_q, 7'd0};
                    end
                    e_first <= 1'b1;
                    bcnt    <= '0;
                    rs      <= R_RUN;
                end
                R_RUN: begin
                    if (restart_i || !en_i) rs <= R_DRAIN;
                    else if (issue) begin
                        m_arvalid <= 1'b1;
                        m_araddr  <= addr;
                        if (pass_end) begin
                            bcnt    <= '0;
                            e_first <= 1'b0;
                            addr    <= {e_base, 7'd0};
                            // decision on the next pass
                            if (e_inf ? (pend || pend_set) : (e_rem == 32'd1)) begin
                                pend  <= 1'b0;
                                visit <= visit + 8'd1;  // triggers for this entry are ignored
                                if (e_stop) rs <= R_HOLD;
                                else begin idx <= e_next;  rs <= R_LOAD; end
                            end else if (!e_inf)
                                e_rem <= e_rem - 32'd1;
                        end else begin
                            bcnt <= bcnt + 22'd1;  addr <= addr + 32'd128;
                        end
                    end
                end
                R_HOLD: if (restart_i || !en_i) rs <= R_DRAIN;
                R_DRAIN: begin
                    // wait for all responses (an AR already asserted is held until READY)
                    pend <= 1'b0;
                    if (outst == 0 && !m_arvalid) begin
                        flush <= 1'b1;
                        rs    <= R_IDLE;
                    end
                end
                default: rs <= R_IDLE;
            endcase
        end
    end

    // --- player ----------------------------------------------------------------
    typedef enum logic [2:0] {P_FILL, P_ARMED, P_PLAY, P_DONE} pstate_t;
    pstate_t     ps = P_FILL;
    logic [63:0] cur = '0;
    logic        cur_v = 1'b0;
    logic [1:0]  lane = '0;
    logic [27:0] pos = '0, last_q = '0;              // last_q = length - lstep: the last sample
    logic        p_inf = 1'b0, p_mark = 1'b0;
    logic [7:0]  p_visit = '0, p_entry = '0;
    logic        need;                               // a new cur is needed
    logic        lane_last;                          // last sample of word cur
    logic [1:0]  lstep;
    logic        start_ok;                           // may start (FILL)
    logic        pass_last;                          // last sample of the pass

    assign lstep     = iq_q ? 2'd2 : 2'd1;
    assign lane_last = (lane == 2'd3) || (iq_q && lane == 2'd2);
    assign need = !cur_v || (ps == P_PLAY && adv_i && lane_last);
    assign take = need && head_v && !flush;
    assign pos_o   = pos;
    assign play_o  = (ps == P_PLAY);
    assign ready_o = (ps != P_FILL);
    assign armed_o = (ps == P_ARMED);
    assign done_o  = (ps == P_DONE);
    assign mark_o  = (ps == P_PLAY) && p_mark;
    assign entry_o = p_entry;

    assign start_ok  = (dcnt != 0) && (cnt >= THR || fetched_all);
    assign pass_last = (ps == P_PLAY) && adv_i && cur_v && (pos == last_q);
    // while the FIFO is empty there is nothing to trigger; a trigger during an "until trigger" pass
    // of the same entry (the reader is still in it) - go to the next one
    assign dpop = active && !flush && (dcnt != 0) &&
                  ((ps == P_FILL && start_ok) || pass_last);
    assign pend_set = trig_i && active && (ps == P_PLAY) && p_inf && (p_visit == visit);

    always_ff @(posedge clk) begin
        pass_o     <= 1'b0;
        underrun_o <= 1'b0;
        if (!rstn || flush || !active) begin
            ps <= P_FILL;  cur_v <= 1'b0;  lane <= '0;  pos <= '0;
            sample_o <= '0;  sample_q_o <= '0;
            p_mark <= 1'b0;  p_inf <= 1'b0;
        end else begin
            if (take) begin
                cur <= head;  cur_v <= 1'b1;  lane <= '0;
            end
            if (dpop) begin
                last_q  <= {dhead.nb, 6'd0} - 28'(lstep);
                p_inf   <= dhead.inf;
                p_mark  <= dhead.mark;
                p_visit <= dhead.visit;
                p_entry <= dhead.entry;
            end
            unique case (ps)
                P_FILL: begin
                    sample_o <= '0;  sample_q_o <= '0;
                    if (dpop) begin
                        pos <= '0;
                        if (dhead.wait_t) ps <= P_ARMED;
                        else begin ps <= P_PLAY;  pass_o <= 1'b1; end
                    end
                end
                P_ARMED: begin
                    sample_o <= '0;  sample_q_o <= '0;
                    if (trig_i) begin ps <= P_PLAY;  pass_o <= 1'b1;  pos <= '0; end
                end
                P_PLAY: if (adv_i) begin
                    if (!cur_v) begin
                        sample_o   <= '0;            // no data: stall
                        sample_q_o <= '0;
                        underrun_o <= 1'b1;
                    end else begin
                        sample_o   <= signed'(cur[16*lane +: 16]);
                        sample_q_o <= iq_q ? signed'(cur[16*(lane | 2'd1) +: 16]) : 16'sd0;
                        if (!take) lane <= lane + lstep;
                        if (lane_last && !take) cur_v <= 1'b0;
                        if (pass_last) begin
                            pos <= '0;
                            if (dpop) begin
                                if (dhead.wait_t) ps <= P_ARMED;
                                else              pass_o <= 1'b1;
                            end else if (fetched_all)
                                ps <= P_DONE;        // STOP: the sequence has ended
                            else begin
                                ps <= P_FILL;        // no descriptor - underrun
                                underrun_o <= 1'b1;
                            end
                        end else
                            pos <= pos + 28'(lstep);
                    end
                end
                P_DONE: begin
                    sample_o <= '0;  sample_q_o <= '0;
                end
                default: ps <= P_FILL;
            endcase
        end
    end

endmodule
