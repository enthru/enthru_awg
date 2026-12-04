#!/bin/bash
# Running the testbenches in xsim. Run from the repo root on a machine with Vivado:
#   source /opt/AMD/2025.2/Vivado/settings64.sh && fpga/sim/run_sim.sh
set -e
root=$(cd "$(dirname "$0")/../.." && pwd)
work=$root/build/sim
mkdir -p "$work" && cd "$work"
cp "$root"/fpga/rtl/*.mem .
# Arb interpolator coefficients (as awg.py loads them)
python3 -c "
import sys; sys.path.insert(0, '$root/sw/awg')
import resamp
with open('resamp_coef.mem', 'w') as f:
    for v in resamp.tables().reshape(-1): f.write('%05x\\n' % (int(v) & 0x3FFFF))
"
python3 -c "
import sys; sys.path.insert(0, '$root/sw/awg')
import invsinc
with open('invsinc_coef.mem', 'w') as f:
    for v in invsinc.taps(0.4)[0]: f.write('%05x\\n' % (v & 0x3FFFF))
"

rtl="$root/fpga/rtl/sine_taylor.sv $root/fpga/rtl/wave_blep.sv $root/fpga/rtl/mod_src.sv $root/fpga/rtl/dds_core.sv $root/fpga/rtl/awg_regs.sv $root/fpga/rtl/sweep_gen.sv $root/fpga/rtl/trig_unit.sv $root/fpga/rtl/pe4302_if.sv $root/fpga/rtl/arb_engine.sv $root/fpga/rtl/arb_resamp.sv $root/fpga/rtl/arb_cic.sv $root/fpga/rtl/invsinc_fir.sv $root/fpga/rtl/ref_unit.sv $root/fpga/rtl/ch2_core.sv"
fail=0
for tb in tb_sine_taylor tb_ch2 tb_awg_regs tb_wave_blep tb_mod tb_sweep tb_burst tb_arb tb_resamp tb_cic tb_arb_rs tb_invsinc tb_ref; do
    xvlog -sv $rtl "$root/fpga/sim/$tb.sv" > "$tb.xvlog.log"
    xelab -debug off --timescale 1ns/1ps "$tb" -s "$tb" > "$tb.xelab.log"
    xsim "$tb" -R > "$tb.log"
    if [[ $tb == tb_wave_blep ]]; then
        res=$(python3 "$root/fpga/sim/analyze_blep.py" | tee "$tb.analysis" | tail -1)
        grep -v -E "^(PASS|FAIL)" "$tb.analysis"
    elif [[ $tb == tb_resamp || $tb == tb_arb_rs ]]; then
        grep -E "^(ERR|FAIL)" "$tb.log" || true
        res=$(python3 "$root/fpga/sim/analyze_resamp.py" | tee "$tb.analysis" | tail -1)
        grep -v -E "^(PASS|FAIL)" "$tb.analysis"
        grep -q "^PASS-INLINE" "$tb.log" || res="FAIL (inline)"
    elif [[ $tb == tb_cic ]]; then
        grep -E "^(ERR|FAIL)" "$tb.log" || true
        res=$(python3 "$root/fpga/sim/analyze_cic.py" | tee "$tb.analysis" | tail -1)
        grep -v -E "^(PASS|FAIL)" "$tb.analysis"
        grep -q "^PASS-INLINE" "$tb.log" || res="FAIL (inline)"
    elif [[ $tb == tb_mod || $tb == tb_sweep || $tb == tb_burst || $tb == tb_invsinc ]]; then
        res=$(python3 "$root/fpga/sim/analyze_${tb#tb_}.py" | tee "$tb.analysis" | tail -1)
        grep -v -E "^(PASS|FAIL)" "$tb.analysis"
    else
        res=$(grep -E "^(PASS|FAIL)" "$tb.log" || echo "FAIL (no result)")
    fi
    echo "$tb: $res"
    grep -E "^(ERR|sine_taylor:)" "$tb.log" || true
    [[ $res == PASS ]] || fail=1
done
exit $fail
