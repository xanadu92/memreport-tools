---
name: memreport-diff
description: >-
  Compare two Unreal Engine .memreport files (before/after snapshots) and
  produce a Korean Markdown report with 9 sections: (1) 전체 프로세스 메모리
  Top-Line, (2) Niagara/Particle, (3) UObject Class Instance 변화 with
  leak suspects, (4) Texture/RHI 메모리 + Streaming Pool, (5) Mesh,
  (6) 기타 변화 (RT/Buffer/Slate/Audio/Anim), (7) 메모리 회계 — Process
  Physical Δ 분해 (CPU/Buffer/Texture/기타 + 미설명 잔여 + 추정 출처),
  (8) 결론 핵심 문제 (A/B/C prioritized), (9) 추천 검증 액션 (template per
  leak type). Output is
  ready-to-paste Markdown with tables, no LLM rewriting needed. Use whenever
  the user mentions comparing/diffing/analyzing two Unreal Engine
  memreports, finding what grew in memory over a play session, or hunting
  memory leaks in UE. Trigger on "/memreport-diff", "memreport diff",
  "memreport 비교", "memreport 분석", "메모리 리포트 비교", "before/after
  memreport", or any request to compare two .memreport files. Accepts
  either a single directory containing files named with "before"/"after",
  or two explicit file paths.
---

# memreport-diff

Compare two Unreal Engine memreport files. The script emits a complete
8-section Korean Markdown report — **print it as-is**; do not paraphrase.

## Inputs

The user provides one of:
1. **A directory** containing two `.memreport` files. Pair-ordering tries,
   in order:
   1. **Filename substring** — `before` / `after` (case-insensitive).
   2. **In-file `Time Since Boot`** — read from the header of each file;
      smaller TSB = earlier snapshot. Reliable when both snapshots are
      from the same play session.
   3. **File mtime** — older mtime = before. Last-resort fallback when
      the header is missing on either file.
   When fallback (2) or (3) is used, the report header includes a
   `before/after 판정` line so the user can verify the choice.
2. **Two explicit file paths** — one before, one after.

If the user gives only one file or an ambiguous pair, ask which is the
"before" snapshot.

## How to run

The bundled `compare_memreport.py` is a self-contained CLI. Invoke via the
user's shell (Windows PowerShell shown; quote paths with spaces):

```
python "<skill_dir>\compare_memreport.py" --dir "<directory>"
# or
python "<skill_dir>\compare_memreport.py" --before "<before>.memreport" --after "<after>.memreport"
```

`<skill_dir>` is the directory containing this SKILL.md. When installed as
a plugin, that is `${CLAUDE_PLUGIN_ROOT}/skills/memreport-diff/`.

The script forces UTF-8 stdout, so Windows cp949 consoles handle Korean
and emoji output correctly.

By default the script also writes the report to `memory-diff.md` next to
the source `.memreport` files (the `--dir` value when used, otherwise the
AFTER file's directory). Override with `--out <path>`, or suppress with
`--no-save` for stdout-only.

## Output (what the script produces)

A single Markdown document with this exact structure:

```
# Memreport 비교: <before> → <after>
- Before / After paths
- 세션 길이 (Time Since Boot Δ)

## 1. 전체 프로세스 메모리 (Top-Line)
   Table: Process Physical/Virtual, FMalloc Small/Large/Total, UObject
   총량, Tracked RHIResources

## 2. Niagara / Particle
   - Memory Stats table (Niagara particle data, GPU particle, param store …)
   - ListParticleSystems 합계 (Total Size, System Count, Component Count)
   - 단일 시스템 Top 5 by ΔSize, with ⚠️ flag when one system dominates

## 3. UObject Class Instance 변화
   - 누수 의심 table (count ≥3× AND >1000 instances)
   - Top 15 by After ResExc (참고)

## 4. Texture / RHI 메모리
   - Memory Stats (Texture 2D/3D/Cube/RT, UAV, Texture Memory Used)
   - TEXTUREGROUP 별 (sorted by After value)
   - Streaming Pool (with ⚠️ when Streamable ≥95% of pool size)

## 5. Mesh
   - Memory Stats (StaticMesh/SkeletalMesh, GPU Skin Cache, RT Geometry)
   - obj list mesh classes
   - ✅ verdict when asset counts unchanged AND mesh memory Δ <5 MB

## 6. 기타 변화
   - RT Accel, Structured/Vertex/Index Buffer, D3D12 pools, Shader,
     Slate, Recast, Foliage, RHI Transient, RT Pool, Uniform Buffer
     (with ⚠️ note on negative-value underflow), Sound/Anim counts

## 7. 메모리 회계 — Process Physical Δ 분해
   - Single table summing every tracked delta by category
     (CPU FMalloc / GPU Buffer / GPU Texture / 기타) plus subset items
     (Slate, marked as inside FMalloc and excluded from the sum)
   - **추적 합계 / Process Physical Δ / 미설명 잔여** rows make the gap
     explicit (실측 Process Physical Δ − 추적 가능한 stat 합)
   - When 미설명 잔여 ≥100 MB, lists generic candidates (driver PSO
     cache, GPU heap commit padding, async loading working set) and
     conditional ⚠️ bullets that fire only when the matching signal
     is present (Audio/Anim count growth, SkeletalMesh runtime pool
     growth, MID Uniform Buffer indirect cost)
   - Replaces the old "CPU FMalloc vs GPU D3D12" line from §7, which
     reported 0 on iOS/Android because D3D12 is a Windows-only stat

## 8. 결론 — 핵심 문제
   Prioritized findings A/B/C:
     A. Niagara component leak (with top culprit asset)
     B. Class instance leak (typically MaterialInstanceDynamic)
     C. Texture group anomaly (typically HierarchicalLOD on World
        Partition projects)

## 9. 추천 검증 액션
   Template per detected leak type:
   - Niagara: spawn site grep, bAutoDestroy, Pool Method, obj refs
   - MaterialInstanceDynamic: Create() outer audit, BP pattern check
   - Texture (HLOD-specific): mip bias / pool size review
   - Generic class leak: spawn site / Outer / strong references
```

## Auto-detection thresholds

Tunable constants near the top of `compare_memreport.py`:

| Constant            | Default | Meaning                                          |
|---------------------|--------:|--------------------------------------------------|
| `LEAK_RATIO_MIN`    |     3.0 | Count growth multiplier to flag a class          |
| `LEAK_COUNT_MIN`    |    1000 | Minimum After-count to flag                      |
| `bold_threshold`    |  varies | MB-level Δ that bolds the cell (per render fn)   |

## After running

**Do not rewrite the report.** The script's output is final Markdown
intended to be the message you send to the user. Acceptable follow-ups:

- If the user asks for project-specific investigation, run the suggested
  greps (`Source/Sol/` for the leaked Niagara system name or
  `UMaterialInstanceDynamic::Create` call sites) and report findings.
- If a finding looks ambiguous (e.g. `Uniform Buffer Memory` negative
  value), briefly note that it's an RHI counter underflow and not the
  leak source.
- If a user explicitly requests a TL;DR or different language, summarize
  in your own message — but include the script output unmodified for the
  raw numbers.

Don't:
- Translate the Markdown to English unless asked.
- Re-order or re-format tables.
- Add new analytical sections — extend the script instead.

## Interpretation cues (for your own reasoning, not for output)

- **`Small Pool` ballooning + `NiagaraComponent` / `MaterialInstanceDynamic`
  count exploding** = classic UE leak from missing `SetAutoDestroy(true)`
  or manual `DestroyComponent()`.
- **`MaterialInstanceDynamic` count tracking a Niagara component leak
  (~4 MID per NS instance)** is almost always the same root cause —
  Dynamic Material Parameters in the leaked Niagara system.
- **`HierarchicalLOD` texture growth alone** on a World Partition map is
  usually natural HLOD streaming as the player traverses; flag only if
  Streaming Pool is near its limit (script already does this).
- **`RHI Transient` value matching Non-Transient** is a parser artifact;
  trust `RHI Total Tracked`.
- **`ListParticleSystems` Size** is bytes in the source file; the script
  converts to MB.
- **Negative `Uniform Buffer Memory`** is an RHI stat underflow — not a
  leak, just a stat-system bug. The script annotates this row.

## Extending the script

To add a new section/category (e.g. Sound memory detail):

1. Add a `parse_*` function for the data source. Reuse `parse_mem_stats`
   if it's a `STAT_*` line in the Mem FromReport block — the dict is
   keyed by STAT_ID minus the `STAT_` prefix.
2. Add a `render_section_X` function that emits Markdown via `md_table`
   and `fmt_delta_mb` / `fmt_delta_int`.
3. Wire it into `main()` between existing sections.
4. Optionally extend `render_section_7` / `render_section_8` heuristics
   if the new data should drive conclusions or action templates.

The renderers are deliberately small and copy-friendly — there is no
hidden state between sections.
