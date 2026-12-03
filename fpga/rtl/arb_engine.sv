// Arb: воспроизведение отсчётов из DDR (буфер awg_buf) через PS S_AXI_HP0,
// с секвенсором сегментов.
//
// Сегмент: N знаковых 16-битных слов (little-endian) с адреса BASE.
// iq_i = 0 — слово = отсчёт; iq_i = 1 — пары слов (I, Q), отсчёт комплексный,
// N/2 отсчётов. N кратно 64 (= 128 байт = один пакет AXI из 16 слов по 64 бита).
//
// Читатель идёт по последовательности сегментов пакетами по 128 байт, до 4
// запросов в полёте, в FIFO данных (1024 слова = 4096 отсчётов). В начале
// каждого прохода сегмента он кладёт описатель прохода (длина, ждать запуска,
// маркер, номер сегмента) в FIFO описателей. Проигрыватель выдаёт по отсчёту
// на каждый строб adv_i и на границе прохода берёт следующий описатель —
// переходы между сегментами и повторами без пропусков.
//
// Таблица (seq_i = 1): до 256 записей по 4 слова (SEQ_ADDR/SEQ_DATA):
//   0 BASE  — байтовый адрес, кратно 128
//   1 LEN   — слов в сегменте, кратно 64
//   2 LOOPS — повторов; 0 — повторять до запуска (trig_i), затем дальше
//   3 CTRL  — [7:0] NEXT (следующая запись), [8] WAIT (перед первым проходом
//             ждать запуска), [9] MARK (marker_o во время проходов),
//             [10] STOP (после записи — стоп, выход 0 до перезапуска)
// Последовательность начинается с записи 0.
//
// Без секвенсора (seq_i = 0) — одна виртуальная запись из base_i/len_i:
//   mode_i = 0 — LOOPS = 0 (по кругу), mode_i = 1 — LOOPS = 1, WAIT
//   (один проход на запуск; между проходами 0; начало следующего прохода
//   уже в FIFO — задержка запуска постоянная).
//
// «До запуска» (LOOPS = 0): запуск, пришедший, пока играет этот сегмент,
// читатель учитывает на ближайшей границе прохода, которую он ещё не выдал:
// играются уже прочитанные проходы (до 4096 отсчётов в FIFO), затем следующий
// сегмент — переход без пропуска, но с задержкой до одного прохода + FIFO.
//
// restart_i (или снятие en_i): новые запросы не выдаются, ответы на
// выданные принимаются и выбрасываются, затем FIFO очищаются и всё
// начинается сначала. base_i/len_i/mode_i/iq_i/seq_i читаются при перезапуске.
module arb_engine #(
    parameter int FIFO_AW = 10            // 2^10 слов по 64 бита
) (
    input  logic        clk,
    input  logic        rstn,
    input  logic        en_i,
    input  logic        mode_i,           // 0 — по кругу, 1 — проход на запуск
    input  logic        iq_i,             // 1 — пары (I, Q)
    input  logic        seq_i,            // 1 — по таблице сегментов
    input  logic [31:0] base_i,           // байтовый адрес, кратно 128
    input  logic [27:0] len_i,            // слов, кратно 64, >= 64
    input  logic        restart_i,        // импульс
    input  logic        trig_i,           // импульс: запуск
    input  logic        adv_i,            // строб: следующий отсчёт

    // запись таблицы сегментов: [9:2] запись, [1:0] слово
    input  logic        seq_we_i,
    input  logic [9:0]  seq_waddr_i,
    input  logic [31:0] seq_wdata_i,

    output logic signed [15:0] sample_o,  // I (или вещественный отсчёт)
    output logic signed [15:0] sample_q_o,  // Q (0 при iq_i = 0)
    output logic        pass_o,           // импульс: начало прохода
    output logic        play_o,           // идёт проход
    output logic        ready_o,          // FIFO наполнено, можно играть
    output logic        armed_o,          // ждёт запуска
    output logic        done_o,           // последовательность закончилась (STOP)
    output logic        mark_o,           // идёт проход сегмента с MARK
    output logic [7:0]  entry_o,          // номер играющей записи
    output logic        underrun_o,       // импульс: FIFO пусто во время прохода
    output logic [27:0] pos_o,            // номер текущего слова в проходе

    // AXI3 master, только чтение (S_AXI_HP0)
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
    localparam int BURST = 16;                       // слов в пакете
    localparam int MAXOUT = 4;                       // пакетов в полёте
    localparam int THR = DEPTH / 2;                  // наполнение перед стартом
    localparam int DAW = 6;                          // FIFO описателей: 64

    assign m_arlen   = 4'(BURST - 1);
    assign m_arsize  = 3'd3;                         // 8 байт
    assign m_arburst = 2'b01;                        // INCR
    assign m_arcache = 4'b0011;
    assign m_arprot  = 3'd0;
    assign m_arlock  = 2'd0;
    assign m_arqos   = 4'd0;
    assign m_arid    = 6'd0;
    assign m_rready  = 1'b1;                         // место в FIFO зарезервировано

    // --- FIFO данных -------------------------------------------------------------
    logic [63:0]        mem [DEPTH];
    logic [FIFO_AW-1:0] wp = '0, rp = '0;
    logic [FIFO_AW:0]   cnt = '0;                    // слов в FIFO
    logic               push, pop, flush;
    logic [63:0]        head;                        // слово, прочитанное из памяти
    logic               head_v = 1'b0;               // head действительно
    logic               take;                        // проигрыватель забирает head

    always_ff @(posedge clk) if (push) mem[wp] <= m_rdata;

    // head — регистр чтения BRAM: перезаряжается, когда пуст или забран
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

    // --- таблица сегментов (BRAM, чтение с регистром) ---------------------------
    logic [24:0] t_base  [256];                      // BASE[31:7]
    logic [21:0] t_nb    [256];                      // LEN[27:6] — пакетов
    logic [31:0] t_loops [256];
    logic [10:0] t_ctl   [256];
    logic [24:0] tr_base;
    logic [21:0] tr_nb;
    logic [31:0] tr_loops;
    logic [10:0] tr_ctl;
    logic [7:0]  idx = '0;                           // запись, которую читает читатель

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

    // --- FIFO описателей проходов (распределённая память) -----------------------
    typedef struct packed {
        logic [7:0]  entry;
        logic [7:0]  visit;                          // номер захода читателя в запись
        logic        wait_t;                         // перед проходом ждать запуска
        logic        inf;                            // запись «до запуска»
        logic        mark;
        logic [21:0] nb;                             // пакетов в проходе
    } desc_t;

    // LUTRAM: иначе Vivado кладёт регистр длины в выходной регистр BRAM (медленный
    // clock-to-out) — путь длина -> pass_last -> dpop не укладывался с MMCM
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

    // --- читатель --------------------------------------------------------------
    typedef enum logic [2:0] {R_IDLE, R_LOAD, R_LOAD2, R_RUN, R_HOLD, R_DRAIN} rstate_t;
    rstate_t     rs = R_IDLE;
    logic        active;                             // читатель работает (не IDLE/DRAIN)
    logic [2:0]  outst = '0;                         // выданных, не завершённых пакетов
    logic        seq_q = 1'b0, mode_q = 1'b0, iq_q = 1'b0;
    logic [24:0] base0_q = '0;                       // виртуальная запись (без секвенсора)
    logic [21:0] nb0_q = '0;
    // текущая запись читателя
    logic [31:0] addr = '0;
    logic [24:0] e_base = '0;
    logic [21:0] e_nb = '0, bcnt = '0;
    logic [31:0] e_rem = '0;                         // проходов осталось (вкл. текущий)
    logic        e_inf = 1'b0, e_wait = 1'b0, e_mark = 1'b0, e_stop = 1'b0;
    logic        e_first = 1'b0;                     // первый проход захода
    logic [7:0]  e_next = '0, visit = '0;
    logic        pend = 1'b0;                        // запуск для «до запуска»
    logic        room;
    logic        rdone;                              // последнее слово пакета
    logic        issue;                              // выдать запрос в этом такте
    logic        pass_end;                           // выдаётся последний пакет прохода
    logic        fetched_all;                        // STOP: всё прочитано и принято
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
            // учёт пакетов в полёте: +1 при выдаче запроса, -1 по RLAST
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
                            // решение о следующем проходе
                            if (e_inf ? (pend || pend_set) : (e_rem == 32'd1)) begin
                                pend  <= 1'b0;
                                visit <= visit + 8'd1;  // запуски для этой записи — мимо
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
                    // ждём все ответы (AR, уже выставленный, держим до READY)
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

    // --- проигрыватель ---------------------------------------------------------
    typedef enum logic [2:0] {P_FILL, P_ARMED, P_PLAY, P_DONE} pstate_t;
    pstate_t     ps = P_FILL;
    logic [63:0] cur = '0;
    logic        cur_v = 1'b0;
    logic [1:0]  lane = '0;
    logic [27:0] pos = '0, last_q = '0;              // last_q = длина − lstep: последний отсчёт
    logic        p_inf = 1'b0, p_mark = 1'b0;
    logic [7:0]  p_visit = '0, p_entry = '0;
    logic        need;                               // нужен новый cur
    logic        lane_last;                          // последний отсчёт слова cur
    logic [1:0]  lstep;
    logic        start_ok;                           // можно начинать (FILL)
    logic        pass_last;                          // последний отсчёт прохода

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
    // пока FIFO пусто, запускать нечего; запуск во время прохода «до запуска»
    // этой же записи (читатель ещё в ней) — переход к следующей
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
                        sample_o   <= '0;            // нет данных: стоим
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
                                ps <= P_DONE;        // STOP: последовательность кончилась
                            else begin
                                ps <= P_FILL;        // описателя нет — недобор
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
