"""
Unreal Engine memreport before/after comparison.

Parses two .memreport files and produces a Korean Markdown report with 8
sections matching a hand-analysis style:

  1. 전체 프로세스 메모리 (Top-Line)
  2. Niagara / Particle
  3. UObject Class Instance 변화
  4. Texture / RHI 메모리
  5. Mesh
  6. 기타 변화
  7. 결론 - 핵심 문제
  8. 추천 검증 액션

Usage:
  python compare_memreport.py --dir "<directory>"
      Auto-detects a pair whose names contain "before"/"after"
      (case-insensitive). Falls back to mtime ordering if substrings absent.

  python compare_memreport.py --before "<a>.memreport" --after "<b>.memreport"
      Explicit paths.
"""

from __future__ import annotations
import argparse
import re
import sys
from pathlib import Path


# ============================================================================
# File pair resolution
# ============================================================================
TIME_SINCE_BOOT_RE = re.compile(r"Time Since Boot:\s*([\d.]+)\s*Seconds")


def read_time_since_boot(path: Path) -> float | None:
    """Read 'Time Since Boot' from the top of a memreport without loading
    the whole file. Returns None if the header is missing or unreadable."""
    try:
        with path.open(encoding="utf-8", errors="ignore") as f:
            for _ in range(20):
                line = f.readline()
                if not line:
                    break
                m = TIME_SINCE_BOOT_RE.search(line)
                if m:
                    return float(m.group(1))
    except OSError:
        pass
    return None


def resolve_pair(args) -> tuple[Path, Path, str]:
    """Return (before, after, method) where method is one of:
    'explicit' | 'filename' | 'time-since-boot' | 'mtime'."""
    if args.before and args.after:
        return Path(args.before), Path(args.after), "explicit"

    if args.dir:
        d = Path(args.dir)
        if not d.is_dir():
            sys.exit(f"--dir is not a directory: {d}")
        files = sorted(d.glob("*.memreport"))
        if len(files) < 2:
            sys.exit(f"need at least 2 .memreport files in {d}, found {len(files)}")
        before = next((f for f in files if "before" in f.name.lower()), None)
        after  = next((f for f in files if "after"  in f.name.lower()), None)
        if before and after:
            return before, after, "filename"

        # Filenames don't carry before/after. Narrow to the two most recent
        # files by mtime, then prefer the in-file 'Time Since Boot' value as
        # the ordering signal (smaller TSB = earlier snapshot). Falls back
        # to mtime if TSB is missing in either file.
        files.sort(key=lambda p: p.stat().st_mtime)
        c0, c1 = files[-2], files[-1]
        t0 = read_time_since_boot(c0)
        t1 = read_time_since_boot(c1)
        if t0 is not None and t1 is not None and t0 != t1:
            if t0 < t1:
                return c0, c1, "time-since-boot"
            return c1, c0, "time-since-boot"
        return c0, c1, "mtime"

    sys.exit("provide --dir <path> or both --before <file> --after <file>")


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()


def section(lines: list[str], begin_re: str,
            end_re: str = r'^MemReport: End command') -> list[str]:
    start = None
    for i, line in enumerate(lines):
        if re.search(begin_re, line):
            start = i
            break
    if start is None:
        return []
    out = []
    for line in lines[start + 1:]:
        if re.search(end_re, line):
            break
        out.append(line)
    return out


# ============================================================================
# Parsers
# ============================================================================
def parse_header(lines: list[str]) -> dict[str, float]:
    """Pull Time Since Boot and platform memory headline from the top of file."""
    out: dict[str, float] = {}
    text = "\n".join(lines[:20])
    m = re.search(r"Time Since Boot:\s*([\d.]+)\s*Seconds", text)
    if m:
        out["TimeSinceBoot_s"] = float(m.group(1))
    return out


def parse_process_mem(lines: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    text = "\n".join(lines[:50])
    for pat, k1, k2 in [
        (r"Process Physical Memory:\s*([\d.]+)\s*MB used,\s*([\d.]+)\s*MB peak",
         "Process Physical (MB)", "Process Physical Peak (MB)"),
        (r"Process Virtual Memory:\s*([\d.]+)\s*MB used,\s*([\d.]+)\s*MB peak",
         "Process Virtual (MB)", "Process Virtual Peak (MB)"),
    ]:
        m = re.search(pat, text)
        if m:
            out[k1] = float(m.group(1))
            out[k2] = float(m.group(2))
    for pat, k in [
        (r"Total allocated from OS:\s*([\d.]+)mb", "FMalloc Total Allocated (MB)"),
        (r"Small Pool Allocations:\s*([\d.]+)mb", "Small Pool Allocations (MB)"),
        (r"Large Pool Requested Allocations:\s*([\d.]+)mb", "Large Pool Requested (MB)"),
    ]:
        m = re.search(pat, text)
        if m:
            out[k] = float(m.group(1))
    return out


# Generic STAT_* line: "       189.412MB  -  Niagara particle data memory - STAT_NiagaraParticleMemory - STATGROUP_Niagara - STATCAT_Niagara"
STAT_RE = re.compile(r"^\s*(-?[\d.]+)MB\s*-\s*[^-]+?\s*-\s*STAT_(\w+)\s*-")

def parse_mem_stats(lines: list[str]) -> dict[str, float]:
    """Grab every 'X.XXMB - Label - STAT_NAME' line in the Mem FromReport section
    into a dict keyed by STAT name (without STAT_ prefix)."""
    out: dict[str, float] = {}
    # Mem FromReport is the big section at the top (~lines 9..610 in practice).
    # Bound to 700 so we don't pick up later sections that recycle stat names.
    for line in lines[:700]:
        m = STAT_RE.match(line)
        if m:
            val = float(m.group(1))
            key = m.group(2)
            # Last write wins; the section has duplicates from different STATGROUP
            # categories that all resolve to the same STAT_ID — values are
            # identical, so overwrite is harmless.
            out[key] = val
    return out


def parse_rhi_summary(lines: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    rhi = section(lines, r'^MemReport: Begin command "rhi.DumpResourceMemory"\s*$')
    text = "\n".join(rhi)
    m = re.search(r"Tracked RHIResources \((\d+) total with info,\s*(\d+) total tracked\)", text)
    if m:
        out["RHIResources With Info"] = float(m.group(1))
        out["RHIResources Total Tracked"] = float(m.group(2))
    return out


TG_RE = re.compile(r"^\s*([\d.]+)MB\s*-\s*TEXTUREGROUP_(\w+)\s*-\s*STAT_TEXTUREGROUP_")

def parse_statgroup_texturegroup(lines: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for line in lines[:610]:
        m = TG_RE.match(line)
        if m:
            mb = float(m.group(1))
            name = m.group(2)
            if mb > 0:
                out[name] = out.get(name, 0.0) + mb
    return out


LT_TOTAL_RE = re.compile(r"Total\s+(TEXTUREGROUP_\w+|PF_\w+)\s+size:\s*InMem=\s*([\d.]+)\s*MB\s*OnDisk=\s*([\d.]+)\s*MB")
LT_GRAND_RE = re.compile(r"^Total size:\s*InMem=\s*([\d.]+)\s*MB\s*OnDisk=\s*([\d.]+)\s*MB\s*Count=(\d+)")

def parse_listtextures(lines: list[str]) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    sec = section(lines, r'^MemReport: Begin command "ListTextures"\s*$')
    groups: dict[str, dict[str, float]] = {}
    grand: dict[str, float] = {}
    for line in sec:
        m = LT_TOTAL_RE.search(line)
        if m:
            groups[m.group(1)] = {"InMem": float(m.group(2)), "OnDisk": float(m.group(3))}
            continue
        m = LT_GRAND_RE.search(line)
        if m:
            grand["InMem"]  = float(m.group(1))
            grand["OnDisk"] = float(m.group(2))
            grand["Count"]  = float(m.group(3))
    return groups, grand


NIAGARA_RE = re.compile(r"^\s*([\d.]+)MB\s*-\s*(Niagara[^-]*?)\s*-\s*STAT_(Niagara\w+)")

def parse_niagara_stats(lines: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for line in lines[:610]:
        m = NIAGARA_RE.match(line)
        if m:
            out[m.group(3)] = float(m.group(1))
    return out


CLASS_ROW_RE = re.compile(
    r"^\s*([A-Za-z_]\w*)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$"
)
# Footer: "225042 Objects (Total: 215.734M / Max: 232.557M / Res: 1154.028M | ResDedSys: ... )"
OBJ_FOOTER_RE = re.compile(
    r"^(\d+)\s+Objects\s+\(Total:\s*([\d.]+)M\s*/\s*Max:\s*([\d.]+)M\s*/\s*Res:\s*([\d.]+)M"
)

def parse_obj_list_classes(lines: list[str]) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    sec = section(lines, r'^MemReport: Begin command "obj list -resourcesizesort"\s*$')
    out: dict[str, dict[str, float]] = {}
    footer: dict[str, float] = {}
    in_table = False
    for line in sec:
        if "Class" in line and "Count" in line and "ResExcKB" in line:
            in_table = True
            continue
        m = OBJ_FOOTER_RE.match(line.strip())
        if m:
            footer["Objects"] = float(m.group(1))
            footer["TotalMB"] = float(m.group(2))
            footer["MaxMB"]   = float(m.group(3))
            footer["ResMB"]   = float(m.group(4))
            continue
        if not in_table or not line.strip():
            continue
        if line.lstrip().startswith(("Sections", "Sub-sections", "Objects:", "Class")):
            continue
        m = CLASS_ROW_RE.match(line)
        if m:
            cls, count, num, mx, res, ressys, resvid, resunk = m.groups()
            out[cls] = {
                "Count": float(count),
                "NumKB": float(num),
                "MaxKB": float(mx),
                "ResExcKB": float(res),
                "ResExcDedSysKB": float(ressys),
                "ResExcDedVidKB": float(resvid),
                "ResExcUnkKB": float(resunk),
            }
    return out, footer


def parse_particle_systems(lines: list[str]) -> tuple[dict[str, float], dict[str, tuple[int, int, int]]]:
    sec = section(lines, r'^MemReport: Begin command "ListParticleSystems -alphasort"\s*$')
    out: dict[str, float] = {}
    per: dict[str, tuple[int, int, int]] = {}
    rows = 0
    for line in sec:
        line = line.strip()
        if not line or line.startswith(("ParticleSystems", "Size,Name")):
            continue
        parts = line.split(",")
        if len(parts) >= 8 and parts[1] == "Total":
            out["TotalSize"]            = float(parts[0])
            out["TotalPSysSize"]        = float(parts[2])
            out["TotalCompResSize"]     = float(parts[6])
            out["TotalCompTrueResSize"] = float(parts[7])
            continue
        if len(parts) >= 8 and parts[0].lstrip("-").replace(".", "").isdigit():
            try:
                size      = int(float(parts[0]))
                comp_cnt  = int(float(parts[5]))
                comp_res  = int(float(parts[6]))
                per[parts[1]] = (size, comp_res, comp_cnt)
                rows += 1
            except ValueError:
                pass
    out["SystemCount"] = float(rows)
    return out, per


# ============================================================================
# Formatting helpers
# ============================================================================
def fmt_mb(v: float) -> str:
    """Format MB value with thousands separator. Handles negative values."""
    return f"{v:,.2f} MB"


def fmt_delta_mb(b: float, a: float, *, bold_threshold: float = 0.0,
                 show_ratio_when: float = 1.5) -> str:
    """Render a Δ cell. Decorates with ratio (×) when growth is large and
    significant; otherwise shows percentage."""
    d = a - b
    abs_d = abs(d)
    out = f"{d:+,.2f} MB"
    if b > 1e-9:
        ratio = a / b
        pct = (d / b) * 100.0
        if ratio >= show_ratio_when and abs_d >= 5.0:
            out = f"{d:+,.1f} MB ({ratio:.1f}×)"
        elif abs(pct) >= 5.0:
            out = f"{d:+,.1f} MB ({pct:+.1f}%)"
    if bold_threshold > 0 and abs_d >= bold_threshold:
        return f"**{out}**"
    return out


def fmt_delta_int(b: int, a: int, *, bold_threshold: int = 0,
                  show_ratio_when: float = 1.5) -> str:
    d = a - b
    abs_d = abs(d)
    out = f"{d:+,}"
    if b > 0:
        ratio = a / b
        if ratio >= show_ratio_when and abs_d >= 5:
            out = f"{d:+,} ({ratio:.1f}×)"
    if bold_threshold > 0 and abs_d >= bold_threshold:
        return f"**{out}**"
    return out


def short_name(p: str, n: int = 70) -> str:
    return p.rsplit("/", 1)[-1][:n]


def md_table(headers: list[str], rows: list[list[str]],
             aligns: list[str] | None = None) -> str:
    """Build a Github-flavored Markdown table. `aligns` is per-column: 'l', 'c', 'r'."""
    if not rows:
        return "_(데이터 없음)_\n"
    aligns = aligns or (["l"] + ["r"] * (len(headers) - 1))
    sep = []
    for a in aligns:
        if a == "r":
            sep.append("---:")
        elif a == "c":
            sep.append(":---:")
        else:
            sep.append("---")
    lines = []
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("|" + "|".join(sep) + "|")
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines) + "\n"


# ============================================================================
# Section 1 — 전체 프로세스 메모리
# ============================================================================
def render_section_1(out: list[str], proc_b, proc_a, hdr_b, hdr_a,
                     obj_footer_b, obj_footer_a, rhi_b, rhi_a,
                     stats_b=None, stats_a=None):
    out.append("## 1. 전체 프로세스 메모리 (Top-Line)\n")
    stats_b = stats_b or {}
    stats_a = stats_a or {}

    rows = []

    def add(label: str, b: float, a: float, unit: str, note: str = "",
            bold_th: float = 0):
        d = a - b
        delta = fmt_delta_mb(b, a, bold_threshold=bold_th) if unit == "MB" else fmt_delta_int(int(b), int(a), bold_threshold=int(bold_th))
        b_str = f"{b:,.2f} {unit}".strip()
        a_str = f"{a:,.2f} {unit}".strip()
        if unit == "":
            b_str = f"{int(b):,}"
            a_str = f"{int(a):,}"
        rows.append([label, b_str, a_str, delta, note])

    # Session duration note
    t_b = hdr_b.get("TimeSinceBoot_s", 0.0)
    t_a = hdr_a.get("TimeSinceBoot_s", 0.0)
    dt_s = t_a - t_b
    dt_note = ""
    if dt_s > 0:
        m, s = divmod(int(dt_s), 60)
        dt_note = f"세션 {m}분 {s}초 동안 누적"

    add("Process Physical",        proc_b.get("Process Physical (MB)", 0),
                                    proc_a.get("Process Physical (MB)", 0), "MB",
                                    dt_note, bold_th=500)
    add("Process Virtual",         proc_b.get("Process Virtual (MB)", 0),
                                    proc_a.get("Process Virtual (MB)", 0), "MB",
                                    "", bold_th=500)
    add("FMalloc Small Pool",      proc_b.get("Small Pool Allocations (MB)", 0),
                                    proc_a.get("Small Pool Allocations (MB)", 0), "MB",
                                    "작은 UObject 할당", bold_th=500)
    add("FMalloc Large Pool",      proc_b.get("Large Pool Requested (MB)", 0),
                                    proc_a.get("Large Pool Requested (MB)", 0), "MB",
                                    "", bold_th=200)
    add("Total allocated from OS", proc_b.get("FMalloc Total Allocated (MB)", 0),
                                    proc_a.get("FMalloc Total Allocated (MB)", 0), "MB",
                                    "", bold_th=500)
    # GPU memory — surface CPU vs GPU split at a glance
    d3d_total_b = stats_b.get("D3D12MemoryCurrentTotal", 0)
    d3d_total_a = stats_a.get("D3D12MemoryCurrentTotal", 0)
    if d3d_total_b or d3d_total_a:
        add("D3D12 Used Video Memory", d3d_total_b, d3d_total_a, "MB",
            "GPU 리소스 총합", bold_th=300)
    used_vid_b = stats_b.get("D3DUsedVideoMemory", 0)
    used_vid_a = stats_a.get("D3DUsedVideoMemory", 0)
    if used_vid_b or used_vid_a:
        add("D3D Used Video (OS view)", used_vid_b, used_vid_a, "MB",
            "Windows API 측정값", bold_th=300)

    # UObject totals from obj list footer
    rows.append([
        "UObject 총량",
        f"{int(obj_footer_b.get('Objects', 0)):,}개 / {obj_footer_b.get('TotalMB', 0):,.1f} MB",
        f"{int(obj_footer_a.get('Objects', 0)):,}개 / {obj_footer_a.get('TotalMB', 0):,.1f} MB",
        (
            fmt_delta_int(int(obj_footer_b.get("Objects", 0)),
                          int(obj_footer_a.get("Objects", 0)), bold_threshold=10000)
            + " 개 / "
            + fmt_delta_mb(obj_footer_b.get("TotalMB", 0),
                           obj_footer_a.get("TotalMB", 0), bold_threshold=50)
        ),
        "",
    ])

    rhi_b_cnt = int(rhi_b.get("RHIResources Total Tracked", 0))
    rhi_a_cnt = int(rhi_a.get("RHIResources Total Tracked", 0))
    if rhi_b_cnt or rhi_a_cnt:
        rows.append([
            "Tracked RHIResources",
            f"{rhi_b_cnt:,}",
            f"{rhi_a_cnt:,}",
            fmt_delta_int(rhi_b_cnt, rhi_a_cnt, bold_threshold=10000),
            "",
        ])

    out.append(md_table(["지표", "Before", "After", "Δ", "비고"], rows,
                        aligns=["l", "r", "r", "r", "l"]))
    out.append("")


# ============================================================================
# Section 2 — Niagara / Particle
# ============================================================================
def render_section_2(out: list[str], ng_b, ng_a, ps_b, ps_a, ps_b_per, ps_a_per):
    out.append("## 2. Niagara / Particle\n")

    # 2a. Memory Stats
    out.append("### Memory Stats\n")
    label_map = [
        ("NiagaraParticleMemory",           "Niagara particle data memory"),
        ("NiagaraGPUParticleMemory",        "Niagara GPU particle memory"),
        ("NiagaraParamStoreMemory",         "Niagara parameter store"),
        ("NiagaraGPUDataInterfaceMemory",   "Niagara GPU data interface"),
        ("NiagaraRenderTargetMemory",       "Niagara render target"),
        ("NiagaraVBMemory",                 "Niagara vertex buffer"),
    ]
    rows = []
    for key, label in label_map:
        b = ng_b.get(key, 0.0); a = ng_a.get(key, 0.0)
        if b < 1e-3 and a < 1e-3:
            continue
        rows.append([label, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=20)])
    out.append(md_table(["항목", "Before", "After", "Δ"], rows,
                       aligns=["l", "r", "r", "r"]))
    out.append("")

    # 2b. ListParticleSystems Aggregate
    out.append("### ListParticleSystems 합계\n")
    agg_rows = []
    total_b = ps_b.get("TotalSize", 0) / 1048576
    total_a = ps_a.get("TotalSize", 0) / 1048576
    agg_rows.append(["Total Size",
                     fmt_mb(total_b), fmt_mb(total_a),
                     fmt_delta_mb(total_b, total_a, bold_threshold=50)])
    cnt_b = int(ps_b.get("SystemCount", 0))
    cnt_a = int(ps_a.get("SystemCount", 0))
    agg_rows.append(["System Count", f"{cnt_b:,}", f"{cnt_a:,}",
                     fmt_delta_int(cnt_b, cnt_a)])
    # Component count: sum from per-system data
    comp_b = sum(v[2] for v in ps_b_per.values())
    comp_a = sum(v[2] for v in ps_a_per.values())
    agg_rows.append(["Component Count",
                     f"{comp_b:,}", f"{comp_a:,}",
                     fmt_delta_int(comp_b, comp_a, bold_threshold=5000)])
    out.append(md_table(["항목", "Before", "After", "Δ"], agg_rows,
                       aligns=["l", "r", "r", "r"]))
    out.append("")

    # 2c. Top 5 single-system contributors by ΔSize
    per_rows = []
    for k in set(ps_b_per) | set(ps_a_per):
        bv = ps_b_per.get(k, (0, 0, 0))
        av = ps_a_per.get(k, (0, 0, 0))
        ds = av[0] - bv[0]
        per_rows.append((k, bv, av, ds))
    per_rows.sort(key=lambda r: -r[3])
    top5 = [r for r in per_rows if r[3] > 1048576 * 1][:5]

    if top5:
        out.append("### 단일 시스템 — Top 5 (ΔSize)\n")
        srows = []
        for k, bv, av, ds in top5:
            srows.append([
                f"`{short_name(k, 60)}`",
                fmt_mb(bv[0] / 1048576),
                fmt_mb(av[0] / 1048576),
                fmt_delta_mb(bv[0] / 1048576, av[0] / 1048576, bold_threshold=20),
                f"{bv[2]:,} → {av[2]:,}",
                fmt_delta_int(bv[2], av[2], bold_threshold=1000),
            ])
        out.append(md_table(["Niagara System", "Before", "After", "ΔSize",
                             "Component", "ΔComponent"], srows,
                            aligns=["l", "r", "r", "r", "r", "r"]))
        out.append("")
        worst = top5[0]
        if worst[3] / 1048576 >= 50:
            out.append(f"⚠️ **`{short_name(worst[0], 60)}`** 한 시스템이 +{worst[3]/1048576:,.1f} MB, "
                       f"컴포넌트 {worst[2][2] - worst[1][2]:+,}개 증가 — 명백한 누수 패턴.")
            out.append("")


# ============================================================================
# Section 3 — UObject Class Instance 변화
# ============================================================================
LEAK_RATIO_MIN = 3.0
LEAK_COUNT_MIN = 1000

def render_section_3(out: list[str], cls_b, cls_a):
    out.append("## 3. UObject Class Instance 변화\n")

    # 3a. Leak-suspect classes
    suspects = []
    for k in set(cls_b) | set(cls_a):
        b_cnt = cls_b.get(k, {}).get("Count", 0.0)
        a_cnt = cls_a.get(k, {}).get("Count", 0.0)
        if a_cnt > LEAK_COUNT_MIN and b_cnt > 0 and a_cnt / b_cnt >= LEAK_RATIO_MIN:
            b_res = cls_b.get(k, {}).get("ResExcKB", 0.0) / 1024.0
            a_res = cls_a.get(k, {}).get("ResExcKB", 0.0) / 1024.0
            suspects.append((k, int(b_cnt), int(a_cnt), a_cnt / b_cnt, b_res, a_res))
    suspects.sort(key=lambda r: -(r[2] - r[1]))

    if suspects:
        out.append(f"### 누수 의심 (Count ≥{LEAK_RATIO_MIN:.0f}× 증가 + After Count >{LEAK_COUNT_MIN:,}) ⚠️\n")
        rows = []
        for k, bc, ac, ratio, br, ar in suspects:
            rows.append([
                f"`{k}`",
                f"{bc:,}",
                f"{ac:,}",
                f"**+{ac-bc:,} ({ratio:.1f}×)**",
                f"{br:,.2f} MB → {ar:,.2f} MB",
                fmt_delta_mb(br, ar, bold_threshold=10),
            ])
        out.append(md_table(["Class", "Before Count", "After Count", "ΔCount",
                             "ResExc", "ΔResExc"], rows,
                            aligns=["l", "r", "r", "r", "r", "r"]))
        out.append("")

    # 3b. Top 15 classes by After ResExc
    out.append("### Top 15 by After ResExc (참고)\n")
    items = []
    for k in set(cls_b) | set(cls_a):
        bv = cls_b.get(k, {}); av = cls_a.get(k, {})
        items.append((k, bv, av))
    items.sort(key=lambda r: -r[2].get("ResExcKB", 0))
    items = [r for r in items if r[2].get("ResExcKB", 0) > 0][:15]
    rows = []
    for k, bv, av in items:
        b_res = bv.get("ResExcKB", 0) / 1024.0
        a_res = av.get("ResExcKB", 0) / 1024.0
        b_cnt = int(bv.get("Count", 0))
        a_cnt = int(av.get("Count", 0))
        rows.append([
            f"`{k}`",
            f"{b_cnt:,} → {a_cnt:,}",
            f"{b_res:,.2f} MB",
            f"{a_res:,.2f} MB",
            fmt_delta_mb(b_res, a_res, bold_threshold=20),
        ])
    out.append(md_table(["Class", "Count B → A", "ResExc Before",
                         "ResExc After", "Δ"], rows,
                        aligns=["l", "r", "r", "r", "r"]))
    out.append("")
    return suspects


# ============================================================================
# Section 4 — Texture / RHI 메모리
# ============================================================================
def render_section_4(out: list[str], stats_b, stats_a, tg_b, tg_a,
                     lt_b_grand, lt_a_grand):
    out.append("## 4. Texture / RHI 메모리\n")

    # 4a. Memory Stats (RHI Texture/RT)
    out.append("### Memory Stats (RHI Texture/RT)\n")
    stat_keys = [
        ("TextureMemory2D",       "Texture 2D Memory"),
        ("TextureMemory3D",       "Texture 3D Memory"),
        ("TextureMemoryCube",     "Texture Cube Memory"),
        ("UAVTextureMemory",      "UAV Texture Memory"),
        ("RenderTargetMemory2D",  "Render Target 2D"),
        ("RenderTargetMemory3D",  "Render Target 3D"),
        ("RenderTargetMemoryCube","Render Target Cube"),
        ("TextureMemory",         "Texture Memory Used (총합)"),
    ]
    rows = []
    for sk, label in stat_keys:
        b = stats_b.get(sk, 0.0); a = stats_a.get(sk, 0.0)
        if b == 0 and a == 0:
            continue
        rows.append([label, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=100)])
    # Texture2D count from listtextures
    cnt_b = int(lt_b_grand.get("Count", 0))
    cnt_a = int(lt_a_grand.get("Count", 0))
    if cnt_b or cnt_a:
        rows.append(["Texture2D 객체 수 (ListTextures)",
                     f"{cnt_b:,}", f"{cnt_a:,}",
                     fmt_delta_int(cnt_b, cnt_a)])
    out.append(md_table(["항목", "Before", "After", "Δ"], rows,
                       aligns=["l", "r", "r", "r"]))
    out.append("")

    # 4b. TEXTUREGROUP_* — sorted by After
    out.append("### TEXTUREGROUP 별\n")
    keys = sorted(set(tg_b) | set(tg_a),
                  key=lambda k: -(tg_a.get(k, 0)))
    rows = []
    for k in keys:
        b = tg_b.get(k, 0.0); a = tg_a.get(k, 0.0)
        if b < 0.5 and a < 0.5:
            continue
        rows.append([k, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=50)])
    if rows:
        out.append(md_table(["Group", "Before", "After", "Δ"], rows,
                           aligns=["l", "r", "r", "r"]))
    else:
        out.append("_(TEXTUREGROUP 데이터 없음)_\n")
    out.append("")

    # 4c. Streaming Pool
    out.append("### Streaming Pool\n")
    pool_keys = [
        ("Streaming03_StreamingPool",                     "Streaming Pool (한도)"),
        ("StreamingOverview01_StreamableRenderAssets",    "Streamable Render Assets"),
        ("Streaming11_CachedMips",                        "Cached Mips"),
        ("Streaming12_WantedMips",                        "Wanted Mips"),
        ("Streaming05_RequiredPool",                      "Required Pool"),
        ("Streaming04_NonStreamingMips",                  "NonStreaming Mips"),
        ("Streaming07_HiddenMips",                        "Hidden Mips"),
        ("StreamingOverview05_UnstreamableRenderAssets",  "Unstreamable Render Assets"),
    ]
    rows = []
    for sk, label in pool_keys:
        b = stats_b.get(sk, 0.0); a = stats_a.get(sk, 0.0)
        if b == 0 and a == 0:
            continue
        rows.append([label, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=100)])
    out.append(md_table(["항목", "Before", "After", "Δ"], rows,
                       aligns=["l", "r", "r", "r"]))

    # Pool usage warning
    pool_max = stats_a.get("Streaming03_StreamingPool", 0)
    streamable_after = stats_a.get("StreamingOverview01_StreamableRenderAssets", 0)
    if pool_max > 0 and streamable_after / pool_max >= 0.95:
        out.append("")
        out.append(f"⚠️ Streamable Render Assets({streamable_after:,.0f} MB)가 "
                   f"Streaming Pool 한도({pool_max:,.0f} MB)에 근접 — 모바일 빌드에서 풀 부족 위험.")
    out.append("")


# ============================================================================
# Section 5 — Mesh
# ============================================================================
def render_section_5(out: list[str], stats_b, stats_a, cls_b, cls_a):
    out.append("## 5. Mesh\n")

    out.append("### Memory Stats\n")
    mesh_keys = [
        ("StaticMeshTotalMemory2",       "StaticMesh Total"),
        ("StaticMeshVertexMemory",       "StaticMesh Vertex"),
        ("StaticMeshIndexMemory",        "StaticMesh Index"),
        ("SkeletalMeshVertexMemory",     "SkeletalMesh Vertex"),
        ("SkeletalMeshIndexMemory",      "SkeletalMesh Index"),
        ("GPUSkinCache_TotalMemUsed",    "GPU Skin Cache"),
        ("RayTracingGeometryResidentMemory", "RayTracing Geometry Resident"),
    ]
    rows = []
    for sk, label in mesh_keys:
        b = stats_b.get(sk, 0.0); a = stats_a.get(sk, 0.0)
        if b == 0 and a == 0:
            continue
        rows.append([label, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=10)])
    out.append(md_table(["항목", "Before", "After", "Δ"], rows,
                       aligns=["l", "r", "r", "r"]))
    out.append("")

    # Mesh-related obj list
    out.append("### obj list — Mesh 관련 클래스\n")
    mesh_classes = [
        "StaticMesh", "SkeletalMesh",
        "StaticMeshComponent", "InstancedStaticMeshComponent",
        "HierarchicalInstancedStaticMeshComponent",
        "FoliageInstancedStaticMeshComponent",
        "GrassInstancedStaticMeshComponent",
        "SkeletalMeshComponent", "SkeletalMeshComponentBudgeted",
    ]
    rows = []
    for cn in mesh_classes:
        bv = cls_b.get(cn, {}); av = cls_a.get(cn, {})
        b_cnt = int(bv.get("Count", 0)); a_cnt = int(av.get("Count", 0))
        if b_cnt == 0 and a_cnt == 0:
            continue
        b_res = bv.get("ResExcKB", 0) / 1024.0
        a_res = av.get("ResExcKB", 0) / 1024.0
        rows.append([
            f"`{cn}`",
            f"{b_cnt:,} → {a_cnt:,}",
            fmt_delta_int(b_cnt, a_cnt),
            f"{b_res:,.2f} MB → {a_res:,.2f} MB",
            fmt_delta_mb(b_res, a_res, bold_threshold=20),
        ])
    out.append(md_table(["Class", "Count B → A", "ΔCount",
                         "ResExc B → A", "ΔResExc"], rows,
                        aligns=["l", "r", "r", "r", "r"]))
    out.append("")

    # Verdict: stable if asset count unchanged and total mesh memory delta < 5MB
    sm_b_cnt = int(cls_b.get("StaticMesh", {}).get("Count", 0))
    sm_a_cnt = int(cls_a.get("StaticMesh", {}).get("Count", 0))
    sk_b_cnt = int(cls_b.get("SkeletalMesh", {}).get("Count", 0))
    sk_a_cnt = int(cls_a.get("SkeletalMesh", {}).get("Count", 0))
    total_d = (stats_a.get("StaticMeshTotalMemory2", 0)
               - stats_b.get("StaticMeshTotalMemory2", 0))
    if sm_b_cnt == sm_a_cnt and sk_b_cnt == sk_a_cnt and abs(total_d) < 5:
        out.append("✅ **메시 자산 자체는 변동 없음. 메시 영역은 문제 없음.**")
        out.append("")


# ============================================================================
# Section 6 — 기타 변화
# ============================================================================
def render_section_6(out: list[str], stats_b, stats_a, cls_b, cls_a):
    out.append("## 6. 기타 변화\n")

    misc_keys = [
        ("RTAccelerationStructureMemory",    "RT Acceleration Structure"),
        ("StructuredBufferMemory",            "Structured Buffer"),
        ("VertexBufferMemory",                "Vertex Buffer (RHI)"),
        ("IndexBufferMemory",                 "Index Buffer (RHI)"),
        ("D3D12BufferPoolMemoryUsed",         "D3D12 BufferPool Used"),
        ("D3D12UploadPoolMemoryUsed",         "D3D12 UploadPool Used"),
        ("D3D12MemoryCurrentTotal",           "D3D12 Current Total"),
        ("Shaders_ShaderMemory",              "Shader Memory"),
        ("Shaders_ShaderPreloadMemory",       "Shader Preload"),
        ("SlateSWidgetAllocSize",             "Slate SWidget Allocated"),
        ("Navigation_RecastMemory",           "Recast Navigation"),
        ("FoliageInstanceBuffers",            "Foliage Instance Buffer"),
        ("RHITransientMemoryUsed",            "RHI Transient Memory Used"),
        ("RenderTargetPoolUsed",              "Render Target Pool Used"),
        ("UniformBufferMemory",               "Uniform Buffer (RHI)"),
    ]
    rows = []
    for sk, label in misc_keys:
        b = stats_b.get(sk, 0.0); a = stats_a.get(sk, 0.0)
        if b == 0 and a == 0:
            continue
        note = ""
        if sk == "UniformBufferMemory" and (b < 0 or a < 0):
            note = "⚠️ 음수 = 통계 underflow"
        rows.append([label, fmt_mb(b), fmt_mb(a),
                     fmt_delta_mb(b, a, bold_threshold=50), note])

    # Add count-only items (audio, anim)
    for cn, label in [("SoundWave", "SoundWave 개수"),
                       ("AnimSequence", "AnimSequence 개수")]:
        bc = int(cls_b.get(cn, {}).get("Count", 0))
        ac = int(cls_a.get(cn, {}).get("Count", 0))
        if bc == 0 and ac == 0:
            continue
        rows.append([label, f"{bc:,}", f"{ac:,}",
                     fmt_delta_int(bc, ac), ""])

    out.append(md_table(["항목", "Before", "After", "Δ", "비고"], rows,
                       aligns=["l", "r", "r", "r", "l"]))
    out.append("")


# ============================================================================
# Section 7 — 메모리 회계 (Process Physical Δ 분해)
# ============================================================================
def render_section_7_accounting(out: list[str], proc_b, proc_a,
                                stats_b, stats_a, cls_b, cls_a):
    """Account for Process Physical Δ across all tracked UE stats and surface
    the unexplained remainder. The gap (Physical Δ − tracked sum) flags memory
    UE stats don't capture (GPU driver caches, heap commit padding, external
    payloads on UObjects, etc.)."""
    out.append("## 7. 메모리 회계 — Process Physical Δ 분해\n")

    phys_b = proc_b.get("Process Physical (MB)", 0.0)
    phys_a = proc_a.get("Process Physical (MB)", 0.0)
    phys_d = phys_a - phys_b
    fmalloc_d = (proc_a.get("FMalloc Total Allocated (MB)", 0.0)
                 - proc_b.get("FMalloc Total Allocated (MB)", 0.0))

    # (category, label, delta, summed_into_total). Slate is shown for context
    # but flagged — its allocations live inside FMalloc, summing would
    # double-count.
    items: list[tuple[str, str, float, bool]] = []
    items.append(("CPU (FMalloc)", "Total allocated from OS", fmalloc_d, True))

    cat_specs = [
        ("GPU Buffer", [
            ("VertexBufferMemory",            "Vertex Buffer (RHI)"),
            ("GPUSkinCache_TotalMemUsed",     "GPU Skin Cache"),
            ("StructuredBufferMemory",        "Structured Buffer"),
            ("IndexBufferMemory",             "Index Buffer (RHI)"),
            ("RTAccelerationStructureMemory", "RT Acceleration Structure"),
            ("UniformBufferMemory",           "Uniform Buffer (RHI)"),
        ]),
        ("GPU Texture", [
            ("TextureMemory2D",        "Texture 2D"),
            ("TextureMemory3D",        "Texture 3D"),
            ("TextureMemoryCube",      "Texture Cube"),
            ("UAVTextureMemory",       "UAV Texture"),
            ("RenderTargetMemory2D",   "Render Target 2D"),
            ("RenderTargetMemory3D",   "Render Target 3D"),
            ("RenderTargetMemoryCube", "Render Target Cube"),
        ]),
        ("기타", [
            ("NiagaraGPUParticleMemory",    "Niagara GPU Particle"),
            ("Shaders_ShaderMemory",        "Shader Memory"),
            ("Shaders_ShaderPreloadMemory", "Shader Preload"),
            ("FoliageInstanceBuffers",      "Foliage Instance Buffer"),
        ]),
    ]
    for cat, keys in cat_specs:
        for sk, label in keys:
            b = stats_b.get(sk, 0.0); a = stats_a.get(sk, 0.0)
            if b == 0 and a == 0:
                continue
            items.append((cat, label, a - b, True))

    slate_d = (stats_a.get("SlateSWidgetAllocSize", 0.0)
               - stats_b.get("SlateSWidgetAllocSize", 0.0))
    if abs(slate_d) >= 0.01:
        items.append(("기타", "Slate SWidget (FMalloc 내부)", slate_d, False))

    tracked = sum(d for _, _, d, summed in items if summed)
    gap = phys_d - tracked
    gap_pct = (gap / phys_d * 100.0) if abs(phys_d) > 1e-9 else 0.0

    rows = []
    for cat, label, d, summed in items:
        delta_str = f"{d:+,.2f}"
        note = ""
        if not summed:
            delta_str = f"({delta_str})"
            note = "FMalloc에 포함, 합산 제외"
        elif label == "Uniform Buffer (RHI)" and d < 0:
            note = "⚠️ 음수 = RHI stat underflow"
        rows.append([cat, label, delta_str, note])

    rows.append(["**추적 합계**", "", f"**{tracked:+,.2f}**", ""])
    rows.append(["**Process Physical Δ**", "", f"**{phys_d:+,.2f}**", "실측값"])
    rows.append(["**미설명 잔여**", "",
                 f"**{gap:+,.2f} ({gap_pct:+.1f}%)**",
                 "UE stat 추적 외"])

    out.append(md_table(["카테고리", "항목", "Δ (MB)", "비고"], rows,
                       aligns=["l", "l", "r", "l"]))
    out.append("")

    # Interpretation only when the gap is materially large. The generic three
    # candidates always fire when triggered; the conditional ⚠️ bullets fire
    # only when the relevant signal is detectable in this report.
    if abs(gap) >= 100 and phys_d > 0:
        out.append(f"### 미설명 잔여 ≈ {gap:+,.0f} MB ({gap_pct:.0f}%) — 추정 출처\n")
        out.append("UE 통계로 추적되지 않는 영역. 일반 후보:\n")
        out.append("- **GPU 드라이버 캐시 (PSO/셰이더 컴파일 결과)** — Metal·Vulkan은 "
                   "런타임 PSO 컴파일/캐시가 드라이버 측에 있어 UE `Shaders_*` stat에 안 잡힘. "
                   "`Tracked RHIResources` 증가가 클수록 이쪽 비중↑.")
        out.append("- **GPU heap commit padding** — RHI는 요청 바이트만 카운트, "
                   "OS는 페이지/heap 단위로 commit. 모바일 unified memory에서 격차가 큼.")
        out.append("- **Async 로딩 / 디코드 워킹셋** — World Partition 셀, 텍스처 mip "
                   "디코딩, 메시 DDC 디시리얼라이즈의 일시 버퍼.")

        sw_d = (int(cls_a.get("SoundWave", {}).get("Count", 0))
                - int(cls_b.get("SoundWave", {}).get("Count", 0)))
        anim_d = (int(cls_a.get("AnimSequence", {}).get("Count", 0))
                  - int(cls_b.get("AnimSequence", {}).get("Count", 0)))
        if sw_d >= 20 or anim_d >= 20:
            out.append(f"- **Audio/Anim 외부 버퍼** ⚠️ — `SoundWave` {sw_d:+,}, "
                       f"`AnimSequence` {anim_d:+,}. ResExc는 UObject 헤더만 잡고 "
                       "PCM/AnimCompression 페이로드는 외부 풀에 존재.")

        skc_d = (int(cls_a.get("SkeletalMeshComponentBudgeted", {}).get("Count", 0))
                 - int(cls_b.get("SkeletalMeshComponentBudgeted", {}).get("Count", 0)))
        if skc_d >= 100:
            out.append(f"- **SkeletalMesh 런타임 풀** ⚠️ — `SkeletalMeshComponentBudgeted` "
                       f"{skc_d:+,}. Chaos body, anim pose, IK constraint 데이터는 "
                       "컴포넌트 ResExc로 거의 안 잡힘.")

        mid_d = (int(cls_a.get("MaterialInstanceDynamic", {}).get("Count", 0))
                 - int(cls_b.get("MaterialInstanceDynamic", {}).get("Count", 0)))
        if mid_d >= 500:
            out.append(f"- **MID Uniform Buffer 간접 비용** — `MaterialInstanceDynamic` "
                       f"{mid_d:+,}. 각 MID는 UB 스크래치를 들고 있어 ResExc 외 "
                       "RHI/heap 양쪽으로 분산됨.")

        out.append("")
        out.append("> **격차 분리 검증**: 같은 위치에서 idle 3~5분 후 추가 memreport 캡처 → "
                   "스트리밍 워킹셋은 사라지고 드라이버 캐시는 남음.")
        out.append("")


# ============================================================================
# Section 8 — 결론
# ============================================================================
def render_section_7(out: list[str], proc_b, proc_a, ng_b, ng_a, stats_b, stats_a,
                     ps_b, ps_a, ps_b_per, ps_a_per,
                     cls_b, cls_a, tg_b, tg_a, suspects):
    out.append("## 8. 결론 — 핵심 문제\n")

    findings = []

    # A. Niagara leak
    ng_part_d = ng_a.get("NiagaraParticleMemory", 0.0) - ng_b.get("NiagaraParticleMemory", 0.0)
    comp_b = sum(v[2] for v in ps_b_per.values())
    comp_a = sum(v[2] for v in ps_a_per.values())
    comp_d = comp_a - comp_b
    top_ns = None
    if ps_a_per or ps_b_per:
        per_rows = []
        for k in set(ps_b_per) | set(ps_a_per):
            bv = ps_b_per.get(k, (0, 0, 0))
            av = ps_a_per.get(k, (0, 0, 0))
            per_rows.append((k, bv, av, av[0] - bv[0]))
        per_rows.sort(key=lambda r: -r[3])
        if per_rows and per_rows[0][3] / 1048576 >= 20:
            top_ns = per_rows[0]

    if ng_part_d > 50 or (top_ns and top_ns[3] / 1048576 >= 50):
        bullet = (f"**A. Niagara 컴포넌트 누수**")
        if top_ns:
            comp_delta = top_ns[2][2] - top_ns[1][2]
            bullet += (f" — `{short_name(top_ns[0], 60)}` 한 자산이 "
                       f"**+{top_ns[3]/1048576:,.1f} MB / +{comp_delta:,} components** "
                       f"(전체 NiagaraComponent 누적의 대부분)")
        else:
            bullet += f" — NiagaraParticleMemory **+{ng_part_d:,.1f} MB** ({comp_d:+,} components)"
        findings.append((bullet, "niagara", top_ns))

    # B. MaterialInstanceDynamic / Class leak
    # Skip NiagaraComponent if present (already surfaced in finding A).
    primary = next((s for s in suspects if s[0] != "NiagaraComponent"), None)
    if primary:
        cls_name = primary[0]
        b_cnt, a_cnt, ratio = primary[1], primary[2], primary[3]
        bullet = (f"**B. `{cls_name}` 인스턴스 누수** — "
                  f"{b_cnt:,} → {a_cnt:,} (**{ratio:.1f}×, +{a_cnt-b_cnt:,}개**), "
                  f"ResExc Δ {fmt_delta_mb(primary[4], primary[5])}")
        # If both Niagara (A) and MID leaks are present, surface the linkage —
        # Dynamic Material Parameters in the leaked NS spawn ~N MIDs per
        # NiagaraComponent. Quantify the ratio so user can verify.
        has_niagara = any(t == "niagara" for _, t, _ in findings)
        nc_b = int(cls_b.get("NiagaraComponent", {}).get("Count", 0))
        nc_a = int(cls_a.get("NiagaraComponent", {}).get("Count", 0))
        nc_d = nc_a - nc_b
        cls_d = a_cnt - b_cnt
        if has_niagara and cls_name == "MaterialInstanceDynamic" and nc_d > 0:
            ratio_mid_per_nc = cls_d / nc_d if nc_d else 0
            bullet += (f". `NiagaraComponent` +{nc_d:,} 대비 MID +{cls_d:,}로 "
                       f"**~{ratio_mid_per_nc:.1f} MID/NS** — A와 동일한 root cause "
                       f"(누수 NS의 Dynamic Material Parameters) 가능성 높음")
        findings.append((bullet, cls_name, None))

    # C. Texture group anomaly
    tg_deltas = sorted(
        ((k, tg_b.get(k, 0), tg_a.get(k, 0), tg_a.get(k, 0) - tg_b.get(k, 0))
         for k in set(tg_b) | set(tg_a)),
        key=lambda r: -r[3],
    )
    big_tex = [r for r in tg_deltas if r[3] >= 100]
    if big_tex:
        k, b, a, d = big_tex[0]
        findings.append((
            f"**C. `TEXTUREGROUP_{k}` 증가** — {b:,.1f} MB → {a:,.1f} MB "
            f"(**{d:+,.1f} MB**)",
            "texture",
            (k, b, a, d),
        ))

    # CPU/GPU split now lives in Section 7 (메모리 회계) — it does the math
    # properly across CPU/Buffer/Texture categories and surfaces the
    # untracked remainder, which the old D3D12-only split missed on
    # iOS/Android.

    if not findings:
        phys_d = proc_a.get("Process Physical (MB)", 0) - proc_b.get("Process Physical (MB)", 0)
        if phys_d < 200:
            out.append(f"✅ 특이 변동 없음 (Process Physical Δ {phys_d:+,.1f} MB).")
        else:
            out.append(f"⚠️ Process Physical은 {phys_d:+,.1f} MB 증가했으나 "
                       "단일 카테고리로 좁히기 어려움. 섹션 1~6 표를 직접 검토 필요.")
        out.append("")
        return findings

    for bullet, _, _ in findings:
        out.append(f"- {bullet}")
    out.append("")
    return findings


# ============================================================================
# Section 9 — 추천 검증 액션
# ============================================================================
def render_section_8(out: list[str], findings):
    out.append("## 9. 추천 검증 액션\n")

    has_niagara = any(tag == "niagara" for _, tag, _ in findings)
    has_class_leak = any(tag not in ("niagara", "texture", "split") and tag
                         for _, tag, _ in findings)
    has_texture = any(tag == "texture" for _, tag, _ in findings)
    mid_leak = any(tag == "MaterialInstanceDynamic" for _, tag, _ in findings)

    if has_niagara:
        ns_data = next(((t[2]) for t in findings if t[1] == "niagara" and t[2]), None)
        ns_name = short_name(ns_data[0], 60) if ns_data else "<누수 시스템>"
        out.append(f"### Niagara 누수 ({ns_name})")
        out.append("")
        out.append(f"1. 소스에서 spawn 호출부 grep: `{ns_name.split('.')[0]}` 또는 관련 BP/C++")
        out.append("2. Niagara Asset 에디터 → System Properties:")
        out.append("   - `bAutoDestroy = true` 여부 (one-shot 이펙트면 필수)")
        out.append("   - `Pool Method` 설정 (`Manual Release` 인 경우 명시적 release 호출 필요)")
        out.append("3. 런타임 모니터링: `stat NiagaraOverview` / `fx.Niagara.ListSystems`")
        out.append(f"4. 참조 추적: `obj refs class=NiagaraComponent name={ns_name.split('.')[0]}_*`")
        out.append("5. 강한 참조(UPROPERTY)로 컴포넌트를 잡고 있는 owner 식별")
        out.append("")

    if mid_leak:
        out.append("### MaterialInstanceDynamic 누수")
        out.append("")
        out.append("1. `UMaterialInstanceDynamic::Create()` 호출부 검색 — outer가 World/GameInstance면 영구 보존")
        out.append("2. Niagara의 Dynamic Material Parameters 모듈이 사용하는 MID 회수 여부 확인")
        out.append("3. BP `Create Dynamic Material Instance` 호출 후 변수에 저장만 하고 해제 안 하는 패턴")
        out.append("4. Niagara 누수와 비율이 일정하면 (예: ~4 MID/NiagaraComponent) 같은 원인 가능성 높음")
        out.append("")

    if has_texture:
        tex_data = next(((t[2]) for t in findings if t[1] == "texture" and t[2]), None)
        tg_name = tex_data[0] if tex_data else "TEXTUREGROUP_*"
        out.append(f"### Texture 증가 (`TEXTUREGROUP_{tg_name}`)")
        out.append("")
        if tg_name == "HierarchicalLOD":
            out.append("1. World Partition HLOD 자연 누적인지 확인 (이동 영역 확장 시 정상)")
            out.append("2. 모바일 타겟이면 HLOD 텍스처 mip bias / 압축 / 해상도 재검토")
            out.append("3. Streaming Pool 한도 대비 점유율 확인")
        else:
            out.append("1. 해당 TextureGroup 에 속한 자산들의 Max LOD/Streaming 설정 검토")
            out.append("2. `r.Streaming.PoolSize` 와 비교해 한도 안에 들어가는지 확인")
        out.append("")

    if has_class_leak and not has_niagara:
        out.append("### Class instance 누수")
        out.append("")
        out.append("1. 의심 클래스의 spawn/Create 호출부 grep")
        out.append("2. 소유자(Outer) 수명 — World/GameInstance가 outer면 GC 안 됨")
        out.append("3. UPROPERTY로 강참조하고 있는 컨테이너(TArray 등)에서 명시적 제거 누락 확인")
        out.append("")

    if not findings or all(t[1] == "split" for t in findings):
        out.append("자동 탐지된 누수 패턴이 없습니다. 섹션 1~6 표를 직접 확인하거나, "
                   "더 긴 세션으로 추가 memreport를 캡처해 비교하세요.")
        out.append("")


# ============================================================================
# Main
# ============================================================================
def main():
    # Force UTF-8 stdout on Windows (default is cp949 which chokes on em-dash, ⚠ etc).
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    ap = argparse.ArgumentParser(description="Diff two Unreal Engine memreport files.")
    ap.add_argument("--dir", help="Directory containing two .memreport files named with 'before'/'after'.")
    ap.add_argument("--before", help="Path to the BEFORE .memreport file.")
    ap.add_argument("--after",  help="Path to the AFTER .memreport file.")
    ap.add_argument("--out", help="Markdown output path. Defaults to 'memory-diff.md' "
                                  "in the input directory (or AFTER file's directory).")
    ap.add_argument("--no-save", action="store_true",
                    help="Skip writing memory-diff.md (stdout only).")
    args = ap.parse_args()

    before, after, method = resolve_pair(args)

    bl = read_lines(before)
    al = read_lines(after)

    # ---- Parse everything once ----
    hdr_b  = parse_header(bl);                 hdr_a  = parse_header(al)
    proc_b = parse_process_mem(bl);            proc_a = parse_process_mem(al)
    stats_b = parse_mem_stats(bl);             stats_a = parse_mem_stats(al)
    rhi_b  = parse_rhi_summary(bl);            rhi_a  = parse_rhi_summary(al)
    tg_b   = parse_statgroup_texturegroup(bl); tg_a   = parse_statgroup_texturegroup(al)
    lt_b_groups, lt_b_grand = parse_listtextures(bl)
    lt_a_groups, lt_a_grand = parse_listtextures(al)
    ng_b   = parse_niagara_stats(bl);          ng_a   = parse_niagara_stats(al)
    cls_b, obj_footer_b = parse_obj_list_classes(bl)
    cls_a, obj_footer_a = parse_obj_list_classes(al)
    ps_b, ps_b_per = parse_particle_systems(bl)
    ps_a, ps_a_per = parse_particle_systems(al)

    # If listtextures-style TEXTUREGROUP totals are present, prefer them
    # (they reflect actual on-disk asset accounting). Fallback to STATGROUP.
    tg_from_lt_b = {k.replace("TEXTUREGROUP_", ""): v["InMem"]
                    for k, v in lt_b_groups.items() if k.startswith("TEXTUREGROUP_")}
    tg_from_lt_a = {k.replace("TEXTUREGROUP_", ""): v["InMem"]
                    for k, v in lt_a_groups.items() if k.startswith("TEXTUREGROUP_")}
    if tg_from_lt_a:
        tg_b = tg_from_lt_b
        tg_a = tg_from_lt_a

    # ---- Render report ----
    out: list[str] = []
    out.append(f"# Memreport 비교: `{before.name}` → `{after.name}`")
    out.append("")
    out.append(f"- **Before**: `{before}`")
    out.append(f"- **After**:  `{after}`")
    method_labels = {
        "time-since-boot": "파일 내 `Time Since Boot` 값 (파일명에 before/after 없음)",
        "mtime": "파일 mtime 순서 (파일명·`Time Since Boot` 모두 사용 불가)",
    }
    if method in method_labels:
        out.append(f"- **before/after 판정**: {method_labels[method]}")
    t_b = hdr_b.get("TimeSinceBoot_s", 0.0)
    t_a = hdr_a.get("TimeSinceBoot_s", 0.0)
    if t_b and t_a:
        dt = int(t_a - t_b)
        m, s = divmod(dt, 60)
        out.append(f"- **세션 길이**: Time Since Boot {t_b:.0f}s → {t_a:.0f}s (Δ **{m}분 {s}초**)")
    out.append("")

    render_section_1(out, proc_b, proc_a, hdr_b, hdr_a,
                     obj_footer_b, obj_footer_a, rhi_b, rhi_a,
                     stats_b, stats_a)
    render_section_2(out, ng_b, ng_a, ps_b, ps_a, ps_b_per, ps_a_per)
    suspects = render_section_3(out, cls_b, cls_a)
    render_section_4(out, stats_b, stats_a, tg_b, tg_a, lt_b_grand, lt_a_grand)
    render_section_5(out, stats_b, stats_a, cls_b, cls_a)
    render_section_6(out, stats_b, stats_a, cls_b, cls_a)
    render_section_7_accounting(out, proc_b, proc_a, stats_b, stats_a, cls_b, cls_a)
    findings = render_section_7(out, proc_b, proc_a, ng_b, ng_a, stats_b, stats_a,
                                ps_b, ps_a, ps_b_per, ps_a_per,
                                cls_b, cls_a, tg_b, tg_a, suspects)
    # Promote MID into findings tag for action templating
    for s in suspects:
        if s[0] == "MaterialInstanceDynamic":
            findings.append((f"_internal_mid_marker_", "MaterialInstanceDynamic", None))
            break
    render_section_8(out, findings)

    report = "\n".join(out)
    print(report)

    if not args.no_save:
        if args.out:
            out_path = Path(args.out)
        elif args.dir:
            out_path = Path(args.dir) / "memory-diff.md"
        else:
            out_path = after.parent / "memory-diff.md"
        out_path.write_text(report, encoding="utf-8")
        print(f"\n_(saved to `{out_path}`)_")


if __name__ == "__main__":
    main()
