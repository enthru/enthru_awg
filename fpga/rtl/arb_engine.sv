// Arb: воспроизведение отсчётов из DDR (буфер awg_buf) через PS S_AXI_HP0.
//
// Буфер: N знаковых 16-битных слов (little-endian) с адреса BASE.
// Режим iq_i = 0 — слово = отсчёт; iq_i = 1 — пары слов (I, Q), отсчёт
// комплексный, N/2 отсчётов. N кратно 64 (= 128 байт = один пакет AXI из 16 слов по 64 бита).
// Читатель крутит буфер по кругу пакетами по 128 байт, до 4 запросов в
// полёте, в FIFO (1024 слова = 4096 отсчётов). Проигрыватель выдаёт по
// отсчёту на каждый строб adv_i (сейчас — каждый такт, 122.88 Msps).
//
// Режимы: 0 — по кругу непрерывно; 1 — один проход на запуск (trig_i),
// между проходами выход 0, начало следующего прохода уже лежит в FIFO,
// поэтому задержка запуска постоянная.
//
// restart_i (или снятие en_i): новые запросы не выдаются, ответы на
// выданные принимаются и выбрасываются, затем FIFO очищается и всё
// начинается с BASE. Параметры BASE/LEN читаются при перезапуске.
module arb_engine #(
    parameter int FIFO_AW = 10            // 2^10 слов по 64 бита
) (
    input  logic        clk,
    input  logic        rstn,
    input  logic        en_i,
    input  logic        mode_i,           // 0 — по кругу, 1 — проход на запуск
    input  logic        iq_i,             // 1 — пары (I, Q); читается при перезапуске
    input  logic [31:0] base_i,           // байтовый адрес, кратно 128
    input  logic [27:0] len_i,            // отсчётов, кратно 64, >= 64
    input  logic        restart_i,        // импульс
    input  logic        trig_i,           // импульс: запуск прохода (режим 1)
    input  logic        adv_i,            // строб: следующий отсчёт

    output logic signed [15:0] sample_o,  // I (или вещественный отсчёт)
    output logic signed [15:0] sample_q_o,  // Q (0 при iq_i = 0)
    output logic        pass_o,           // импульс: начало прохода
    output logic        play_o,           // идёт проход
    output logic        ready_o,          // FIFO наполнено, можно играть
    output logic        armed_o,          // ждёт запуска (режим 1)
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

    assign m_arlen   = 4'(BURST - 1);
    assign m_arsize  = 3'd3;                         // 8 байт
    assign m_arburst = 2'b01;                        // INCR
    assign m_arcache = 4'b0011;
    assign m_arprot  = 3'd0;
    assign m_arlock  = 2'd0;
    assign m_arqos   = 4'd0;
    assign m_arid    = 6'd0;
    assign m_rready  = 1'b1;                         // место в FIFO зарезервировано

    // --- FIFO ----------------------------------------------------------------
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

    // --- читатель --------------------------------------------------------------
    typedef enum logic [1:0] {R_IDLE, R_RUN, R_DRAIN} rstate_t;
    rstate_t     rs = R_IDLE;
    logic [2:0]  outst = '0;                         // выданных, не завершённых пакетов
    logic [31:0] base_q = '0, addr = '0;
    logic [21:0] nburst = '0, bcnt = '0;             // пакетов в проходе
    logic        room;
    logic        rdone;                              // последнее слово пакета
    logic        issue;                              // выдать запрос в этом такте

    assign room  = (32'(cnt) + 32'(outst) * BURST + BURST) <= DEPTH;
    assign rdone = m_rvalid && m_rlast;
    assign push  = m_rvalid && (rs == R_RUN);
    assign issue = (rs == R_RUN) && !restart_i && en_i &&
                   !m_arvalid && outst < MAXOUT && room;

    always_ff @(posedge clk) begin
        flush <= 1'b0;
        if (!rstn) begin
            rs <= R_IDLE;  outst <= '0;  m_arvalid <= 1'b0;
        end else begin
            // учёт пакетов в полёте: +1 при выдаче запроса, -1 по RLAST
            outst <= outst + (issue ? 3'd1 : 3'd0) - (rdone ? 3'd1 : 3'd0);
            if (m_arvalid && m_arready) m_arvalid <= 1'b0;

            unique case (rs)
                R_IDLE: if (en_i) begin
                    base_q <= {base_i[31:7], 7'd0};
                    addr   <= {base_i[31:7], 7'd0};
                    nburst <= (len_i[27:6] != 0) ? len_i[27:6] : 22'd1;
                    bcnt   <= '0;
                    rs     <= R_RUN;
                end
                R_RUN: begin
                    if (restart_i || !en_i) rs <= R_DRAIN;
                    else if (issue) begin
                        m_arvalid <= 1'b1;
                        m_araddr  <= addr;
                        if (bcnt == nburst - 22'd1) begin
                            bcnt <= '0;  addr <= base_q;
                        end else begin
                            bcnt <= bcnt + 22'd1;  addr <= addr + 32'd128;
                        end
                    end
                end
                R_DRAIN: begin
                    // ждём все ответы (AR, уже выставленный, держим до READY)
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
    typedef enum logic [1:0] {P_FILL, P_ARMED, P_PLAY} pstate_t;
    pstate_t     ps = P_FILL;
    logic [63:0] cur = '0;
    logic        cur_v = 1'b0;
    logic [1:0]  lane = '0;
    logic [27:0] pos = '0, len_q = '0;
    logic        iq_q = 1'b0;
    logic        need;                               // нужен новый cur
    logic        lane_last;                          // последний отсчёт слова cur
    logic [1:0]  lstep;

    assign lstep     = iq_q ? 2'd2 : 2'd1;
    assign lane_last = (lane == 2'd3) || (iq_q && lane == 2'd2);
    assign need = !cur_v || (ps == P_PLAY && adv_i && lane_last);
    assign take = need && head_v && !flush;
    assign pos_o   = pos;
    assign play_o  = (ps == P_PLAY);
    assign ready_o = (ps != P_FILL);
    assign armed_o = (ps == P_ARMED);

    always_ff @(posedge clk) begin
        pass_o     <= 1'b0;
        underrun_o <= 1'b0;
        if (!rstn || flush || rs != R_RUN) begin
            ps <= P_FILL;  cur_v <= 1'b0;  lane <= '0;  pos <= '0;
            sample_o <= '0;  sample_q_o <= '0;
            len_q <= (len_i[27:6] != 0) ? {len_i[27:6], 6'd0} : 28'd64;
            iq_q  <= iq_i;
        end else begin
            if (take) begin
                cur <= head;  cur_v <= 1'b1;  lane <= '0;
            end
            unique case (ps)
                P_FILL: begin
                    sample_o <= '0;  sample_q_o <= '0;
                    if (cnt >= THR) begin
                        if (mode_i) ps <= P_ARMED;
                        else begin ps <= P_PLAY;  pass_o <= 1'b1;  pos <= '0; end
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
                        if (pos == len_q - 28'(lstep)) begin
                            pos <= '0;
                            if (mode_i) ps <= P_ARMED;
                            else        pass_o <= 1'b1;
                        end else
                            pos <= pos + 28'(lstep);
                    end
                end
                default: ps <= P_FILL;
            endcase
        end
    end

endmodule
