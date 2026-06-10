---
name: memreport-analyze
description: >-
  Analyze a single Unreal Engine .memreport file (from `memreport -full`) and
  produce a Korean Markdown report (`report.md`) with 25 main sections plus
  Appendix A. The report matches the exact structure of the reference HTML
  layout: (0) 한 장 요약, (1) 전체 메모리 상태, (2) 시스템/Allocator,
  (3) GPU/Vulkan/RHI, (4) RenderTargetPool, (5) 전체 Texture 요약,
  (6) TextureGroup별 용량, (7) UI 메모리 (folder/top), (8) HLOD,
  (9) 월드/배경/랜드스케이프, (10) Landscape/Terrain, (11) Foliage,
  (12) StaticMesh, (13) Navigation, (14) Sky/Water, (15) SkeletalMesh,
  (16) Audio/VFX/Niagara, (17) 가장 큰 단일 Texture Top,
  (18) 실제 최적화 우선순위 (P0~P3), (19) 최종 판단,
  (20) 바로 줄일 때 보는 순서, (21) 한 줄 결론, (22) 실무 체크리스트,
  (23) 메모리 회계 / 미분류 영역 분석 (Process Physical 분해 — GPU/CPU
  추적 항목 vs 미분류 잔여), (24) Obj List 클래스별 분석 (obj list class=*
  덤프를 분야별로 — 머티리얼/컴포넌트/텍스처/메시/애니/오디오/Niagara/UI/월드),
  (25) LLM 분석 (DumpLLM 태그 테이블, 빈 블록이면 활성화 가이드),
  Appendix A (원본 추출 상세 목록). Input is one .memreport file (explicit
  path) OR a directory (most recent .memreport is auto-picked). Output is
  ready-to-paste Markdown — print it as-is. Trigger on "/memreport-analyze",
  "memreport 분석", "memreport 리포트", "메모리 리포트 분석", or any request
  to analyze/summarize a single Unreal memreport file. Use this when only ONE
  memreport file is involved (use memreport-diff instead when comparing two
  snapshots).
---

# memreport-analyze

Analyze a single Unreal Engine memreport snapshot and emit a complete Korean
Markdown report. The bundled `analyze_memreport.py` is a self-contained CLI
parser/renderer — **print its output as-is**; do not paraphrase.

## Inputs

The user provides one of:

1. **A file path** — the `.memreport` to analyze.
2. **A directory** — the script picks the most recently modified
   `*.memreport` inside it. If multiple files exist, the chosen filename is
   echoed to stderr so the user can verify.

If the path is ambiguous (e.g. directory with many files of similar mtime),
ask the user which file to analyze.

## How to run

The bundled `analyze_memreport.py` is a self-contained CLI. Invoke via the
user's shell (Windows PowerShell shown; quote paths with spaces):

```
python "<skill_dir>\analyze_memreport.py" --file "<path>.memreport"
# or
python "<skill_dir>\analyze_memreport.py" --dir "<directory>"
```

`<skill_dir>` is the directory containing this SKILL.md. When installed as
a plugin, that is `${CLAUDE_PLUGIN_ROOT}/skills/memreport-analyze/`.

Optional flags:

- `--out <path>` — write the report to a specific path. Default is
  `<memreport_dir>/report.md` (next to the source file).
- `--stdout` — also print the report to stdout (default writes to file only).
- `--no-write` — skip writing; print to stdout only.

The script forces UTF-8 stdout, so Windows cp949 consoles handle Korean
output correctly.

## Output (what the script produces)

A single Markdown document with this exact structure (HTML mirror):

```
# <title>
- 원본 파일, 대상, 플랫폼, 분석 기준
- 핵심 지표 table (Process Physical, Peak, RHI, Texture Total)
- 주의 blockquote

## 0. 한 장 요약
   13-row summary table + 결론 paragraph

## 1. 전체 메모리 상태
   6-row Process/Stats/Device table + 1-line verdict

## 2. 시스템 / Allocator 쪽
   9-row FMalloc/NameTable/AssetRegistry table + 1-line verdict

## 3. GPU / Vulkan / RHI 쪽
   3-1 Vulkan 7-row table + 1-line verdict
   3-2 RHI 10-row table + 1-line verdict

## 4. RenderTargetPool 분석
   3-row pool summary + classification breakdown table

## 5. 전체 Texture 요약
   9-row texture totals/pool table + verdict

## 6. TextureGroup별 실제 용량
   ~12-row group table (sorted by InMem desc) + priority order line

## 7. UI 메모리 분석
   9-row UI totals table + verdict
   7-1 UI folder breakdown table
   7-2 UI top assets (top 10) with format/streaming/judgment

## 8. HLOD 분석
   5-row HLOD totals
   8-1 layer breakdown
   8-2 texture type breakdown (Normal/BaseColor/Other)
   8-3 size distribution
   + generated StaticMesh count + combined HLOD/merged proxy estimate

## 9. 월드 / 배경 / 랜드스케이프 분석
   9-1 month world-texture sum
   9-2 World Texture path breakdown

## 10. Landscape / Terrain
   4-row terrain table + 40MB sum

## 11. Foliage
   3-row foliage table + ~17.5MB sum

## 12. StaticMesh 분석
   2-row totals
   12-1 group breakdown
   12-2 top 10 SM assets

## 13. Navigation Memory
   5-row nav table + verdict

## 14. Sky / UltraDynamicSky / Water
   14-1 UltraDynamicSky breakdown + Skybox top 3 cubemaps
   14-2 Water table

## 15. SkeletalMesh / 캐릭터
   4-row totals + Top 10 SK

## 16. Audio / VFX / Niagara
   5-row table + verdict

## 17. 가장 큰 단일 Texture Top
   Top 17 textures across all groups

## 18. 실제 최적화 우선순위
   P0 / P1 / P2 / P3 tables with rationale

## 19. 최종 판단
   19-1 ~ 19-5 prioritized findings

## 20. 바로 줄일 때 보는 순서
   ordered list of action priorities

## 21. 한 줄 결론
   one-line summary

## 22. 실무 체크리스트
   22-1 ~ 22-5 actionable checklists per area

## 24. Obj List 클래스별 분석
   24-1 분야별 총괄 (Class / 개수 / NumKB / ResExc) +
   24-2~ 분야별 top 8 오브젝트 표. `obj list class=* -resourcesizesort`
   덤프 기반 — MaterialInstanceDynamic/NiagaraComponent 개수는 누수 지표 노트

## 25. LLM (Low-Level Memory Tracker) 분석
   DumpLLM 명령별 출력 상태 table. 출력이 있으면 태그별 메모리 테이블,
   빈 블록이면 원인(-LLM 비활성 / 메인 로그로 출력)과 활성화 가이드

## 부록 A. 원본 추출 상세 목록
   parser-extracted raw numbers (TextureGroup totals, UI breakdown,
   Top textures 50, HLOD breakdown, StaticMesh breakdown,
   Top StaticMesh 49, Top SkeletalMesh 22, RenderTargetPool 30 entries,
   Obj List class dump totals)
```

## After running

**Do not rewrite the report.** The script's output is final Markdown
intended to be the message you send to the user. Acceptable follow-ups:

- If the user asks for project-specific investigation, grep `Source/Sol/`
  for the called-out asset names or systems (e.g., MiniMap_L01 references,
  HLOD layer assignments) and report findings.
- If a finding looks ambiguous, briefly note that the parser's
  categorization may need tuning (especially HLOD layer detection and
  StaticMesh group classification — these use path-based heuristics).
- If the user explicitly requests a TL;DR or different language, summarize
  in your own message — but include the script output unmodified for the
  raw numbers.

Don't:

- Translate the Markdown to English unless asked.
- Re-order or re-format tables.
- Drop sections — even when a section is mostly zero, the structure should
  remain so reports stay comparable across snapshots.

## Interpretation cues (for your own reasoning, not for output)

- **`Process Physical Memory` > 1500 MB** on mobile is a red flag.
- **`RHI Resource Memory` > 500 MB** indicates the renderer pipeline (RT
  pool, VT physical, shadow maps, TAA history) is the dominant cost, not
  individual texture assets.
- **`UI TextureGroup` items are all non-streaming** — every MB is permanent
  resident cost. A single 16 MB `MiniMap_L01` is the classic single-asset
  outlier worth flagging first.
- **`HierarchicalLOD` count > 1000** is normal on World Partition projects;
  flag the breakdown by layer (HLOD0_L1 typically dominates).
- **`Navigation Memory` > 50 MB** on a Field-style open map indicates
  navmesh streaming is not enabled — same as the diff-skill heuristic.
- **`Map_Field_L01.StaticMesh_*` generated meshes** are World Partition
  merge proxies; their bytes should be counted alongside HLOD textures for
  the "HLOD/merged proxy" combined estimate.

## Extending the script

To add a new section/category:

1. Add a `parse_*` helper for the data source. Reuse `parse_memstats`
   if it's a `STAT_*` line — the dict is keyed by STAT_ID minus `STAT_`.
2. Add a `render_section_X` function that emits Markdown via `md_table`.
3. Wire it into `main()` between existing sections.
4. Update the SKILL.md output schema if the section is structurally new.

The renderers are deliberately small and copy-friendly — there is no
hidden state between sections.
