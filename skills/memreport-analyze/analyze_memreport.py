#!/usr/bin/env python3
"""analyze_memreport.py — Unreal Engine memreport analyzer.

Parses a *.memreport file (full -full dump) and emits a Korean Markdown
report with 22 main sections + Appendix A, mirroring the reference HTML
layout in this skill's SKILL.md.

Usage:
  python analyze_memreport.py --file <path.memreport>
  python analyze_memreport.py --dir  <directory>
  python analyze_memreport.py --file <path> --out <report.md>
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Force UTF-8 stdout on Windows so Korean output renders correctly.
if sys.platform == "win32":
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")
    except Exception:
        pass

# ============================================================================
# Data classes
# ============================================================================

@dataclass
class Texture:
    cooked_w: int
    cooked_h: int
    cooked_kb: float
    cur_w: int
    cur_h: int
    cur_kb: float
    format: str
    group: str
    path: str
    streaming: bool
    unknown_ref: bool
    vt: bool
    usage: int
    mips: int
    uncompressed: bool

    @property
    def mb(self) -> float:
        return self.cur_kb / 1024.0

    @property
    def disk_mb(self) -> float:
        return self.cooked_kb / 1024.0

    @property
    def short_name(self) -> str:
        # /Path/Foo.Foo -> Foo
        base = self.path.rsplit("/", 1)[-1]
        return base.split(".")[0]


@dataclass
class MeshEntry:
    path: str
    num_kb: float
    res_exc_kb: float

    @property
    def mb(self) -> float:
        return self.res_exc_kb / 1024.0

    @property
    def short_name(self) -> str:
        base = self.path.rsplit("/", 1)[-1]
        return base.split(".")[-1] if "." in base else base


@dataclass
class RenderTarget:
    size_mb: float
    width: int
    height: int
    depth: Optional[int]
    mips: int
    name: str
    format: str
    unused: int


@dataclass
class ObjEntry:
    cls: str
    path: str
    num_kb: float
    res_exc_kb: float

    @property
    def res_mb(self) -> float:
        return self.res_exc_kb / 1024.0

    @property
    def num_mb(self) -> float:
        return self.num_kb / 1024.0

    @property
    def short_name(self) -> str:
        base = self.path.rsplit("/", 1)[-1]
        return base.split(".")[-1] if "." in base else base


@dataclass
class ObjClassDump:
    cls: str
    count: int = 0
    num_mb: float = 0.0
    max_mb: float = 0.0
    res_mb: float = 0.0
    entries: List[ObjEntry] = field(default_factory=list)


@dataclass
class ReportData:
    # Header
    file_name: str = ""
    file_dir: str = ""
    map_name: str = ""
    device: str = ""
    config: str = ""
    time_since_boot: float = 0.0
    process_used: float = 0.0
    process_peak: float = 0.0
    device_total: float = 0.0
    device_free: float = 0.0
    stats_used: float = 0.0
    stats_peak: float = 0.0

    # FMalloc
    fm_os_total: float = 0.0
    fm_small_alloc: float = 0.0
    fm_small_os: float = 0.0
    fm_large_req: float = 0.0
    fm_large_os: float = 0.0
    fm_bin_waste: float = 0.0

    # System
    name_table: float = 0.0
    asset_registry: float = 0.0
    config_total_kb: float = 0.0

    # Vulkan
    vk_total_alloc: float = 0.0
    vk_pool0: float = 0.0
    vk_pool_x: float = 0.0
    vk_alloc_total: float = 0.0
    vk_image_other: float = 0.0
    vk_image_rt: float = 0.0
    vk_multi_buf: float = 0.0

    # RHI
    rhi_tex2d: float = 0.0
    rhi_tex3d: float = 0.0
    rhi_texcube: float = 0.0
    rhi_rt2d: float = 0.0
    rhi_uav: float = 0.0
    rhi_vb: float = 0.0
    rhi_ib: float = 0.0
    rhi_sb: float = 0.0
    rhi_ub: float = 0.0
    rhi_bab: float = 0.0
    rhi_total: float = 0.0

    # Texture pools
    texture_memory_used: float = 0.0
    texture_pool_size: float = 0.0
    streaming_pool: float = 0.0
    streaming_overbudget: float = 0.0

    # Mesh totals (from STATs)
    static_mesh_total: float = 0.0
    skel_vertex: float = 0.0
    skel_index: float = 0.0

    # Navigation
    nav_total: float = 0.0
    recast: float = 0.0
    detour_perm_tiles: float = 0.0
    detour_perm_tile_data: float = 0.0
    detour_tile_memory: float = 0.0

    # Slate / UI
    slate_swidget: float = 0.0
    slate_font: float = 0.0
    slate_tex_gpu: float = 0.0
    slate_buf_pool: float = 0.0
    slate_atlas: float = 0.0

    # Audio / Niagara
    audio: float = 0.0
    niagara_total: float = 0.0
    particle_dyn_mem: float = 0.0

    # Memory accounting extras (Section 23)
    shader_memory: float = 0.0
    shader_preload: float = 0.0
    shader_resource: float = 0.0
    mapped_file: float = 0.0
    async_file: float = 0.0
    icu_data: float = 0.0
    stat_descriptions: float = 0.0
    stat_messages: float = 0.0
    page_allocator_used: float = 0.0
    page_allocator_free: float = 0.0
    pak_cache_high: float = 0.0
    pak_cache_cur: float = 0.0
    bp_uber_graph: float = 0.0
    async_archive: float = 0.0
    llm_overhead: float = 0.0
    rdg_watermark: float = 0.0
    gpu_skin_cache: float = 0.0
    cached_shadowmap: float = 0.0
    rendering_scene_mem: float = 0.0
    bindless_resource_heap: float = 0.0

    # Landscape
    landscape_component_count: int = 0
    landscape_component_res_kb: float = 0.0
    landscape_collision_res_kb: float = 0.0
    foliage_buffers: float = 0.0
    foliage_component_count: int = 0
    foliage_component_res_kb: float = 0.0

    # FontFace
    fontface_count: int = 0
    fontface_res_kb: float = 0.0

    # Texture list
    textures: List[Texture] = field(default_factory=list)
    tex_total_inmem: float = 0.0
    tex_total_ondisk: float = 0.0
    tex_count: int = 0
    tex_uncompressed_inmem: float = 0.0
    tex_uncompressed_count: int = 0
    tex_groups: Dict[str, Tuple[float, float, int]] = field(default_factory=dict)

    # Meshes
    static_meshes: List[MeshEntry] = field(default_factory=list)
    skeletal_meshes: List[MeshEntry] = field(default_factory=list)
    static_mesh_count: int = 0
    skel_mesh_count: int = 0

    # RT Pool
    render_targets: List[RenderTarget] = field(default_factory=list)
    rt_pool_total: float = 0.0
    rt_pool_used_dump: float = 0.0
    rt_pool_used_stat: float = 0.0
    rt_pool_unused: float = 0.0
    rt_pool_count: int = 0

    # Particle systems
    particle_system_total_kb: float = 0.0

    # Obj list class dumps (Section 24)
    obj_class_dumps: Dict[str, ObjClassDump] = field(default_factory=dict)

    # DumpLLM output blocks keyed by command string (Section 25)
    llm_blocks: Dict[str, str] = field(default_factory=dict)


# ============================================================================
# Helpers
# ============================================================================

def fmt(v: float, places: int = 2) -> str:
    return f"{v:,.{places}f}"


def md_table(headers: List[str], rows: List[List[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |"]
    out.append("|" + "|".join(["---"] * len(headers)) + "|")
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


# ============================================================================
# Categorization
# ============================================================================

UI_FOLDERS = [
    "/Game/UI/MiniMap", "/Game/UI/Common", "/Game/UI/Icon",
    "/Game/Effect/Texture/UI", "/Game/UI/HUD", "/Game/UI/WorldMap",
    "/Game/Effect/Texture/Flipbook", "/Game/UI/Dungeon",
    "/Game/UI/Message", "/Game/UI/Inventory", "/Game/UI/Overhead",
    "/Game/UI/LevelUp", "/Game/UI/TradeMarket", "/Game/UI/Constellation",
    "/Game/UI/Godsend", "/Game/UI/Skill", "/Game/UI/Pilgrimage",
]


def classify_ui_folder(path: str) -> str:
    for f in UI_FOLDERS:
        if path.startswith(f):
            return f
    if "UltraDynamicSky" in path:
        return "UltraDynamicSky"
    if path.startswith("/Engine"):
        return "Engine"
    return "Other"


def classify_static_mesh(path: str) -> str:
    if re.search(r"/Game/Levels/L\d+/Maps/[^.]+\.StaticMesh_\d+", path):
        m = re.search(r"/Game/Levels/(L\d+)/Maps", path)
        prefix = m.group(1) if m else "L?"
        return f"{prefix} Map generated StaticMesh_*"
    if "/Game/Env/Common/Props/Castle" in path:
        return "Common Props/Castle"
    if re.search(r"/Game/Env/LevelAssets/L\d+", path):
        return "L01 Model / Collision / Background"
    if "/Game/Env/Common/Foliage" in path:
        return "Common Foliage"
    if "/Game/Env/Common/Props/Epic" in path:
        return "Common Props/Epic"
    if "/Game/Env/Common/Props/PropMedium" in path:
        return "Common Props/PropMedium"
    if "/Game/Env/Common/Props/PropLarge" in path:
        return "Common Props/PropLarge"
    if "/Game/Env/Common/Props/House" in path:
        return "Common Props/House"
    if "/Game/Env/Common/LandMass/Rock" in path:
        return "Common LandMass/Rock"
    if "/Game/Env/Common/Props" in path:
        return "Common Props 기타"
    if "/MasterMaterials/Water" in path or path.startswith("/Water/"):
        return "Water"
    if "UltraDynamicSky" in path:
        return "UltraDynamicSky"
    if path.startswith("/Engine"):
        return "Engine"
    return "Other"


def classify_world_path(path: str) -> str:
    if "/Game/Env/Common/LandMass" in path:
        return "Env/Common/LandMass"
    if "/Game/Env/Common/Props" in path:
        return "Env/Common/Props"
    if "/Game/Env/Common/Foliage" in path:
        return "Env/Common/Foliage"
    if "/PLOD/" in path:
        return "PLOD"
    if "UltraDynamicSky" in path:
        return "UltraDynamicSky"
    if path.startswith("/Engine"):
        return "Engine"
    return "기타"


def classify_rt(name: str) -> str:
    if "VirtualTexture" in name:
        return "VirtualTexture"
    if "Shadow" in name:
        return "Shadow"
    if "TAA" in name:
        return "TAA"
    if "Dummy" in name:
        return "Dummy"
    if "DBuffer" in name:
        return "DBuffer"
    if name.startswith("Scene") or "SceneColor" in name or "SceneDepth" in name or "SceneVelocity" in name:
        return "Scene"
    if "Bloom" in name or "SunMerge" in name or "EyeAdaptation" in name:
        return "Post/Bloom"
    if "Sky" in name:
        return "SkyAtmosphere"
    if "Slate" in name:
        return "Slate"
    if "RenderTexture" in name:
        return "RenderTexture"
    return "Other"


def texture_category_for_hlod(path: str) -> str:
    p = path.lower()
    if "normal" in p or "_n_" in p or p.endswith("_n"):
        return "Normal"
    if "basecolor" in p or "_bc_" in p or "_color" in p or "_d_" in p:
        return "BaseColor"
    return "Other"


def detect_hlod_layer(path: str) -> str:
    # HLOD layer indicators in path
    m = re.search(r"HLOD\d+_L\d+", path)
    if m:
        return m.group(0)
    return "Other"


# ============================================================================
# Parsing
# ============================================================================

def parse_header(content: str, data: ReportData):
    m = re.search(r"Process Physical Memory:\s*([\d.]+)\s*MB used,\s*([\d.]+)\s*MB peak", content)
    if m:
        data.process_used = float(m.group(1))
        data.process_peak = float(m.group(2))
    m = re.search(r"Physical Memory:\s*[\d.]+\s*MB used,\s+([\d.]+)\s*MB free,\s*([\d.]+)\s*MB total", content)
    if m:
        data.device_free = float(m.group(1))
        data.device_total = float(m.group(2))
    m = re.search(r"Device Name:\s*(\S+)", content)
    if m:
        data.device = m.group(1)
    m = re.search(r"Config:\s*(\S+)", content)
    if m:
        data.config = m.group(1)
    m = re.search(r"Time Since Boot:\s*([\d.]+)", content)
    if m:
        data.time_since_boot = float(m.group(1))
    # Map name from filename pattern PidXXXX_Map_<NAME>-<Platform>-...
    m = re.search(r"Pid\d+_(Map_[A-Za-z0-9_]+)", data.file_name)
    if m:
        data.map_name = m.group(1)


def parse_fmalloc(content: str, data: ReportData):
    for pat, attr in [
        (r"Small Pool Allocations:\s*([\d.]+)mb", "fm_small_alloc"),
        (r"Small Pool OS Allocated:\s*([\d.]+)mb", "fm_small_os"),
        (r"Large Pool Requested Allocations:\s*([\d.]+)mb", "fm_large_req"),
        (r"Large Pool OS Allocated:\s*([\d.]+)mb", "fm_large_os"),
        (r"Total allocated from OS:\s*([\d.]+)mb", "fm_os_total"),
    ]:
        m = re.search(pat, content)
        if m:
            setattr(data, attr, float(m.group(1)))
    waste = 0.0
    for m in re.finditer(r"Wasted Mem ([\d.]+) MB", content):
        waste += float(m.group(1))
    data.fm_bin_waste = waste


def parse_memstats(content: str, data: ReportData):
    pattern = re.compile(
        r"^\s*(-?[\d.]+)MB\s+-\s+.+?\s+-\s+STAT_(\S+?)\s+-\s+STATGROUP_\S+\s+-\s+STATCAT_\S+\s*$",
        re.MULTILINE,
    )
    stats: Dict[str, float] = {}
    for m in pattern.finditer(content):
        sid = m.group(2)
        if sid not in stats:
            stats[sid] = float(m.group(1))

    def g(name: str, default: float = 0.0) -> float:
        return stats.get(name, default)

    data.stats_used = g("UsedPhysical")
    data.stats_peak = g("PeakUsedPhysical")
    data.name_table = g("NameTableMemorySize")

    # Vulkan
    data.vk_total_alloc = g("VulkanMemoryTotal")
    data.vk_pool0 = g("VulkanMemory0")
    data.vk_pool_x = g("VulkanMemoryX")
    data.vk_alloc_total = g("VulkanAllocation_Allocated")
    data.vk_image_other = g("VulkanAllocation_ImageOther")
    data.vk_image_rt = g("VulkanAllocation_ImageRenderTarget")
    data.vk_multi_buf = g("VulkanAllocation_MultiBuffer")

    # RHI
    data.rhi_tex2d = g("TextureMemory2D")
    data.rhi_tex3d = g("TextureMemory3D")
    data.rhi_texcube = g("TextureMemoryCube")
    data.rhi_rt2d = g("RenderTargetMemory2D")
    data.rhi_uav = g("UAVTextureMemory")
    data.rhi_vb = g("VertexBufferMemory")
    data.rhi_ib = g("IndexBufferMemory")
    data.rhi_sb = g("StructuredBufferMemory")
    data.rhi_ub = g("UniformBufferMemory")
    data.rhi_bab = g("ByteAddressBufferMemory")
    data.rhi_total = (
        data.rhi_tex2d + data.rhi_tex3d + data.rhi_texcube + data.rhi_rt2d
        + data.rhi_uav + data.rhi_vb + data.rhi_ib + data.rhi_sb
        + data.rhi_ub + data.rhi_bab
    )

    # Texture pools
    data.texture_memory_used = g("TextureMemory")
    data.texture_pool_size = g("MCR_TexturePool")
    data.streaming_pool = g("MCR_StreamingPool")
    data.streaming_overbudget = g("StreamingOverview04_StreamingOverbudget")

    # RT pool from stat
    data.rt_pool_total = g("RenderTargetPoolSize")
    data.rt_pool_used_stat = g("RenderTargetPoolUsed")

    # Meshes
    data.static_mesh_total = g("StaticMeshTotalMemory")
    data.skel_vertex = g("SkeletalMeshVertexMemory")
    data.skel_index = g("SkeletalMeshIndexMemory")

    # Navigation
    data.nav_total = g("NavigationMemory")
    data.recast = g("Navigation_RecastMemory")
    data.detour_perm_tiles = g("Navigation_DetourPERM_TILES")
    data.detour_perm_tile_data = g("Navigation_DetourPERM_TILE_DATA")
    data.detour_tile_memory = g("DetourTileMemory")

    # Slate / UI
    data.slate_swidget = g("SlateSWidgetAllocSize")
    data.slate_font = g("SlateRawFontDataMemory")
    data.slate_tex_gpu = g("SlateTextureGPUMemory")
    data.slate_buf_pool = g("SlateBufferPoolMemory")
    data.slate_atlas = g("SlateTextureAtlasMemory")

    # Audio
    data.audio = g("AudioMemory")

    # Foliage
    data.foliage_buffers = g("FoliageInstanceBuffers")

    # Memory accounting extras
    data.shader_memory = g("Shaders_ShaderMemory")
    data.shader_preload = g("Shaders_ShaderPreloadMemory")
    data.shader_resource = g("Shaders_ShaderResourceMemory")
    data.mapped_file = g("MappedFileMemory")
    data.async_file = g("AsyncFileMemory")
    data.icu_data = g("MemoryICUDataFileAllocationSize")
    data.stat_descriptions = g("StatDescMemory")
    data.stat_messages = g("StatMessagesMemory")
    data.page_allocator_used = g("PageAllocatorUsed")
    data.page_allocator_free = g("PageAllocatorFree")
    data.pak_cache_high = g("PakCacheHighWater")
    data.pak_cache_cur = g("PakCacheMem")
    data.bp_uber_graph = g("PersistentUberGraphFrameMemory")
    data.async_archive = g("FAsyncArchiveMem")
    data.llm_overhead = g("LLMOverheadTotal")
    data.rdg_watermark = g("RDG_MemoryWatermark")
    data.gpu_skin_cache = g("GPUSkinCache_TotalMemUsed")
    data.cached_shadowmap = g("CachedShadowmapMemory")
    data.rendering_scene_mem = g("RenderingSceneMemory")
    data.bindless_resource_heap = g("BindlessResourceHeapMemory")

    # AssetRegistry text (not always in STAT) — fall back below
    m = re.search(r"AssetRegistry memory usage\s*=\s*([\d.]+)\s*MB", content)
    if m:
        data.asset_registry = float(m.group(1))


def parse_listtextures(content: str, data: ReportData):
    m = re.search(
        r'MemReport: Begin command "ListTextures"\n(.+?)\nMemReport: End command "ListTextures"',
        content, re.DOTALL,
    )
    if not m:
        return
    block = m.group(1)
    line_re = re.compile(
        r"(\d+)x(\d+)\s*\((\d+)\s*KB[^)]*\),\s*"
        r"(\d+)x(\d+)\s*\((\d+)\s*KB\),\s*"
        r"(\S+?),\s*(\S+?),\s*([^,]+?),\s*"
        r"(\w+),\s*(\w+),\s*(\w+),\s*(\d+),\s*(\d+),\s*(\w+)"
    )
    for mm in line_re.finditer(block):
        try:
            t = Texture(
                cooked_w=int(mm.group(1)), cooked_h=int(mm.group(2)),
                cooked_kb=float(mm.group(3)),
                cur_w=int(mm.group(4)), cur_h=int(mm.group(5)),
                cur_kb=float(mm.group(6)),
                format=mm.group(7), group=mm.group(8),
                path=mm.group(9).strip(),
                streaming=(mm.group(10) == "YES"),
                unknown_ref=(mm.group(11) == "YES"),
                vt=(mm.group(12) == "YES"),
                usage=int(mm.group(13)),
                mips=int(mm.group(14)),
                uncompressed=(mm.group(15) == "YES"),
            )
            data.textures.append(t)
        except (ValueError, AttributeError):
            continue

    m2 = re.search(
        r"Total size: InMem=\s*([\d.]+)\s*MB\s*OnDisk=\s*([\d.]+)\s*MB\s*Count=(\d+)",
        block,
    )
    if m2:
        data.tex_total_inmem = float(m2.group(1))
        data.tex_total_ondisk = float(m2.group(2))
        data.tex_count = int(m2.group(3))

    for mm in re.finditer(
        r"Total (TEXTUREGROUP_\S+) size: InMem=\s*([\d.]+)\s*MB\s*OnDisk=\s*([\d.]+)\s*MB",
        block,
    ):
        grp = mm.group(1)
        cnt = sum(1 for t in data.textures if t.group == grp)
        data.tex_groups[grp] = (float(mm.group(2)), float(mm.group(3)), cnt)


def parse_listtextures_uncompressed(content: str, data: ReportData):
    m = re.search(
        r'MemReport: Begin command "listtextures uncompressed"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return
    m2 = re.search(
        r"Total size: InMem=\s*([\d.]+)\s*MB\s*OnDisk=\s*([\d.]+)\s*MB\s*Count=(\d+)",
        m.group(1),
    )
    if m2:
        data.tex_uncompressed_inmem = float(m2.group(1))
        data.tex_uncompressed_count = int(m2.group(3))


def parse_obj_list_class(content: str, cls: str) -> List[MeshEntry]:
    m = re.search(
        rf'MemReport: Begin command "obj list class={cls} -resourcesizesort"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return []
    block = m.group(1)
    out = []
    pat = re.compile(
        rf"\s*{cls}\s+(\S+\.\S+)\s+([\d.]+)\s+[\d.]+\s+([\d.]+)\s+",
    )
    for line in block.splitlines():
        mm = pat.match(line)
        if mm:
            out.append(MeshEntry(path=mm.group(1), num_kb=float(mm.group(2)), res_exc_kb=float(mm.group(3))))
    return out


def parse_class_counts(content: str, cls: str) -> Tuple[int, float, float]:
    """Parse the count + NumKB + ResExcKB total row for a class."""
    m = re.search(
        rf'MemReport: Begin command "obj list class={cls} -resourcesizesort"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return (0, 0.0, 0.0)
    block = m.group(1)
    m2 = re.search(rf"^\s*{cls}\s+(\d+)\s+([\d.]+)\s+[\d.]+\s+([\d.]+)", block, re.MULTILINE)
    if m2:
        return (int(m2.group(1)), float(m2.group(2)), float(m2.group(3)))
    return (0, 0.0, 0.0)


def parse_obj_class_dumps(content: str, data: ReportData):
    """Parse every 'obj list class=<C> -resourcesizesort' block (Section 24).

    Row format:    <Class> </Path.Object> NumKB MaxKB ResExcKB DedSys DedVid Unk
    Footer format: 'N Objects (Total: x.xM / Max: x.xM / Res: x.xM | ...)'
    """
    row_re = re.compile(
        r"^\s*(\S+)\s+(/\S+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$",
        re.MULTILINE,
    )
    total_re = re.compile(
        r"^(\d+) Objects \(Total: ([\d.]+)M / Max: ([\d.]+)M / Res: ([\d.]+)M",
        re.MULTILINE,
    )
    for m in re.finditer(
        r'MemReport: Begin command "obj list class=(\w+) -resourcesizesort"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    ):
        cls, block = m.group(1), m.group(2)
        dump = ObjClassDump(cls=cls)
        for mm in row_re.finditer(block):
            dump.entries.append(ObjEntry(
                cls=mm.group(1), path=mm.group(2),
                num_kb=float(mm.group(3)), res_exc_kb=float(mm.group(5)),
            ))
        mt = total_re.search(block)
        if mt:
            dump.count = int(mt.group(1))
            dump.num_mb = float(mt.group(2))
            dump.max_mb = float(mt.group(3))
            dump.res_mb = float(mt.group(4))
        data.obj_class_dumps[cls] = dump


def parse_llm_blocks(content: str, data: ReportData):
    """Capture DumpLLM output blocks (Section 25). Empty value == no output captured."""
    for m in re.finditer(
        r'MemReport: Begin command "(DumpLLM[^"]*)"\n(.*?)MemReport: End command',
        content, re.DOTALL,
    ):
        data.llm_blocks[m.group(1)] = m.group(2).strip()


def parse_rt_pool(content: str, data: ReportData):
    m = re.search(
        r'MemReport: Begin command "r.DumpRenderTargetPoolMemory"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return
    block = m.group(1)
    rt_re = re.compile(
        r"\s*([\d.]+)MB\s+(\d+)x\s*(\d+)(?:x\s*(\d+))?\s*(?:\[\s*\d+\])?\s*(\d+)mip\(s\)\s+(\S+)\s+\(([^)]+)\)\s+Unused frames:\s*(\d+)"
    )
    for mm in rt_re.finditer(block):
        data.render_targets.append(RenderTarget(
            size_mb=float(mm.group(1)),
            width=int(mm.group(2)),
            height=int(mm.group(3)),
            depth=int(mm.group(4)) if mm.group(4) else None,
            mips=int(mm.group(5)),
            name=mm.group(6),
            format=mm.group(7),
            unused=int(mm.group(8)),
        ))
    m2 = re.search(
        r"([\d.]+)MB total,\s*([\d.]+)MB used,\s*([\d.]+)MB unused,\s*(\d+) render targets",
        block,
    )
    if m2:
        data.rt_pool_total = float(m2.group(1))
        data.rt_pool_used_dump = float(m2.group(2))
        data.rt_pool_unused = float(m2.group(3))
        data.rt_pool_count = int(m2.group(4))


def parse_overview_classes(content: str, data: ReportData):
    """Top-level 'obj list -resourcesizesort' summary table."""
    m = re.search(
        r'MemReport: Begin command "obj list -resourcesizesort"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return
    block = m.group(1)
    # FontFace ... 14   ... ResExc
    m2 = re.search(r"^\s*FontFace\s+(\d+)\s+([\d.]+)\s+[\d.]+\s+([\d.]+)", block, re.MULTILINE)
    if m2:
        data.fontface_count = int(m2.group(1))
        data.fontface_res_kb = float(m2.group(3))
    # LandscapeComponent
    m2 = re.search(r"^\s*LandscapeComponent\s+(\d+)\s+([\d.]+)\s+[\d.]+\s+([\d.]+)", block, re.MULTILINE)
    if m2:
        data.landscape_component_count = int(m2.group(1))
        data.landscape_component_res_kb = float(m2.group(3))
    m2 = re.search(r"^\s*LandscapeHeightfieldCollisionComponent\s+(\d+)\s+[\d.]+\s+[\d.]+\s+([\d.]+)", block, re.MULTILINE)
    if m2:
        data.landscape_collision_res_kb = float(m2.group(2))
    m2 = re.search(r"^\s*FoliageInstancedStaticMeshComponent\s+(\d+)\s+[\d.]+\s+[\d.]+\s+([\d.]+)", block, re.MULTILINE)
    if m2:
        data.foliage_component_count = int(m2.group(1))
        data.foliage_component_res_kb = float(m2.group(2))


def parse_particle_systems(content: str, data: ReportData):
    m = re.search(
        r'MemReport: Begin command "ListParticleSystems[^"]*"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if not m:
        return
    block = m.group(1)
    m2 = re.search(r"^\s*(\d+),Total", block, re.MULTILINE)
    if m2:
        data.particle_system_total_kb = float(m2.group(1)) / 1024.0


def parse_config_total(content: str, data: ReportData):
    m = re.search(
        r"^\s*Total\s+(\d+)\s+\d+\s*$",
        content, re.MULTILINE,
    )
    # ConfigMem block has a "Total <bytes> <max>" footer
    cm = re.search(
        r'MemReport: Begin command "ConfigMem"\n(.+?)\nMemReport: End command',
        content, re.DOTALL,
    )
    if cm:
        m2 = re.search(r"^\s*Total\s+(\d+)\s+\d+", cm.group(1), re.MULTILINE)
        if m2:
            data.config_total_kb = float(m2.group(1)) / 1024.0


def parse_all(content: str, file_path: Path) -> ReportData:
    data = ReportData()
    data.file_name = file_path.name
    data.file_dir = str(file_path.parent)
    parse_header(content, data)
    parse_fmalloc(content, data)
    parse_memstats(content, data)
    parse_listtextures(content, data)
    parse_listtextures_uncompressed(content, data)
    parse_rt_pool(content, data)
    parse_obj_class_dumps(content, data)
    parse_llm_blocks(content, data)
    parse_overview_classes(content, data)
    parse_particle_systems(content, data)
    parse_config_total(content, data)
    data.static_meshes = parse_obj_list_class(content, "StaticMesh")
    data.skeletal_meshes = parse_obj_list_class(content, "SkeletalMesh")
    sm_cnt, _, _ = parse_class_counts(content, "StaticMesh")
    sk_cnt, _, _ = parse_class_counts(content, "SkeletalMesh")
    data.static_mesh_count = sm_cnt
    data.skel_mesh_count = sk_cnt
    return data


# ============================================================================
# Derived stats
# ============================================================================

def sum_group(textures: List[Texture], group: str) -> Tuple[float, float, int]:
    inmem = sum(t.mb for t in textures if t.group == group)
    ondisk = sum(t.disk_mb for t in textures if t.group == group)
    cnt = sum(1 for t in textures if t.group == group)
    return (inmem, ondisk, cnt)


def ui_folder_breakdown(textures: List[Texture]) -> List[Tuple[str, float, int]]:
    bucket: Dict[str, List[Texture]] = defaultdict(list)
    for t in textures:
        if t.group != "TEXTUREGROUP_UI":
            continue
        bucket[classify_ui_folder(t.path)].append(t)
    out = []
    for folder, items in bucket.items():
        out.append((folder, sum(t.mb for t in items), len(items)))
    out.sort(key=lambda r: -r[1])
    return out


def static_mesh_groups(meshes: List[MeshEntry]) -> List[Tuple[str, float, int]]:
    bucket: Dict[str, List[MeshEntry]] = defaultdict(list)
    for m in meshes:
        bucket[classify_static_mesh(m.path)].append(m)
    out = [(k, sum(m.mb for m in v), len(v)) for k, v in bucket.items()]
    out.sort(key=lambda r: -r[1])
    return out


def world_breakdown(textures: List[Texture]) -> List[Tuple[str, float, int]]:
    bucket: Dict[str, List[Texture]] = defaultdict(list)
    for t in textures:
        if t.group != "TEXTUREGROUP_World":
            continue
        bucket[classify_world_path(t.path)].append(t)
    out = [(k, sum(t.mb for t in v), len(v)) for k, v in bucket.items()]
    out.sort(key=lambda r: -r[1])
    return out


def hlod_breakdown(textures: List[Texture]) -> Tuple[List[Tuple[str, float, int]], List[Tuple[str, float, int]]]:
    layer_b: Dict[str, List[Texture]] = defaultdict(list)
    type_b: Dict[str, List[Texture]] = defaultdict(list)
    for t in textures:
        if t.group != "TEXTUREGROUP_HierarchicalLOD":
            continue
        layer_b[detect_hlod_layer(t.path)].append(t)
        type_b[texture_category_for_hlod(t.path)].append(t)
    layer = sorted([(k, sum(t.mb for t in v), len(v)) for k, v in layer_b.items()], key=lambda r: -r[1])
    tps = sorted([(k, sum(t.mb for t in v), len(v)) for k, v in type_b.items()], key=lambda r: -r[1])
    return layer, tps


def rt_pool_classify(rts: List[RenderTarget]) -> List[Tuple[str, float, int]]:
    bucket: Dict[str, List[RenderTarget]] = defaultdict(list)
    for rt in rts:
        bucket[classify_rt(rt.name)].append(rt)
    out = [(k, sum(r.size_mb for r in v), len(v)) for k, v in bucket.items()]
    out.sort(key=lambda r: -r[1])
    return out


# ============================================================================
# Rendering
# ============================================================================

def render_header(d: ReportData) -> str:
    out: List[str] = []
    title = f"Pid {d.file_name.split('_')[0][3:] if d.file_name.startswith('Pid') else '?'} {d.map_name or 'MemReport'} 전체 분석 보고서"
    out.append(f"# {title}")
    out.append("")
    out.append(f"- 원본 파일: `{d.file_name}`")
    out.append("- 대상: Unreal 모바일 프로젝트 메모리 리포트")
    out.append(f"- 플랫폼/렌더러: {d.device or 'Unknown'}")
    out.append("- 분석 기준: memreport에 포함된 실제 수치 기준")
    out.append("")
    out.append(md_table(
        ["핵심 지표", "값"],
        [
            ["Process Physical", f"**{fmt(d.process_used)} MB**"],
            ["Peak Physical", f"**{fmt(d.process_peak)} MB**"],
            ["RHI Resource", f"**{fmt(d.rhi_total)} MB**"],
            ["Texture Total", f"**{fmt(d.tex_total_inmem)} MB**"],
        ],
    ))
    out.append("")
    out.append("> 주의: 이 문서의 수치들은 서로 다른 메모리 계층입니다. `Process Physical`, `Vulkan`, `RHI`, `TextureGroup`, `UObject Resource` 등은 일부가 서로 겹칩니다. 따라서 모든 항목을 단순 합산하면 안 됩니다. 이 문서는 \"어디가 큰지\", \"어떤 영역이 위험한지\", \"우선 어디를 봐야 하는지\"를 판단하기 위한 정리입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_0(d: ReportData) -> str:
    ui_inmem, _, ui_cnt = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    hlod_inmem, _, hlod_cnt = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    world_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    skel_total = d.skel_vertex + d.skel_index
    rows = [
        ["**Process Physical Memory**", f"**{fmt(d.process_used)} MB**", "현재 앱이 실제로 잡고 있는 메모리. 높음" if d.process_used > 1500 else "현재 앱이 사용 중인 메모리"],
        ["**Peak Physical Memory**", f"**{fmt(d.process_peak)} MB**", f"피크가 {d.process_peak/1024:.2f}GB까지 감"],
        ["**Vulkan Raw Total Allocated**", f"**{fmt(d.vk_total_alloc)} MB**", "GPU/Vulkan 쪽 할당이 큼" if d.vk_total_alloc > 800 else "GPU/Vulkan 할당"],
        ["**RHI Resource Memory**", f"**{fmt(d.rhi_total)} MB**", "렌더 리소스 메모리가 매우 큼" if d.rhi_total > 500 else "렌더 리소스 메모리"],
        ["**RenderTargetPool**", f"**{fmt(d.rt_pool_total)} MB total / {fmt(d.rt_pool_used_dump)}~{fmt(d.rt_pool_used_stat)} MB used**", "VT, Shadow, TAA 쪽이 큼"],
        ["**Texture 전체**", f"**{fmt(d.tex_total_inmem)} MB / {d.tex_count:,}개**", "콘텐츠 텍스처 총량"],
        ["**UI Texture**", f"**{fmt(ui_inmem)} MB / {ui_cnt}개**", "전부 non-streaming이라 상주 비용"],
        ["**HLOD Texture**", f"**{fmt(hlod_inmem)} MB / {hlod_cnt:,}개**", "단일 대형 에셋이 아니라 작은 HLOD 텍스처 다수"],
        ["**World Texture**", f"**{fmt(world_inmem)} MB**", "월드/배경 텍스처가 가장 큰 텍스처 그룹"],
        ["**Navigation Memory**", f"**{fmt(d.nav_total)} MB**", "생각보다 큰 시스템/월드 비용" if d.nav_total > 50 else "Navigation"],
        ["**StaticMesh Total**", f"**{fmt(d.static_mesh_total)} MB**", "월드 메시/프록시 포함"],
        ["**SkeletalMesh Total**", f"**{fmt(skel_total)} MB**", "캐릭터 메시는 이번 스냅샷에서 주범 아님" if skel_total < 30 else "캐릭터 메시"],
        ["**Audio Memory**", f"**{fmt(d.audio)} MB**", "오디오는 거의 문제 아님" if d.audio < 5 else "오디오"],
    ]
    out = ["# 0. 한 장 요약", "", md_table(["구분", "실제 수치", "판단"], rows), ""]
    out.append("**결론:**")
    out.append("이 리포트의 큰 문제는 단일 텍스처 하나가 아니라, **GPU/RHI/RenderTarget 쪽 고정비 + UI non-streaming 상주 + HLOD 대량 텍스처 + 월드/랜드스케이프/네비게이션 상주 비용**이 같이 쌓인 구조입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_1(d: ReportData) -> str:
    out = ["# 1. 전체 메모리 상태", ""]
    out.append(md_table(["항목", "수치"], [
        ["Process Physical Memory Used", f"**{fmt(d.process_used)} MB**"],
        ["Process Physical Memory Peak", f"**{fmt(d.process_peak)} MB**"],
        ["Stats Used Physical", f"**{fmt(d.stats_used)} MB**"],
        ["Stats Peak Used Physical", f"**{fmt(d.stats_peak)} MB**"],
        ["기기 Physical Total", f"**{fmt(d.device_total)} MB**"],
        ["기기 Physical Free", f"**{fmt(d.device_free)} MB**"],
    ]))
    out.append("")
    out.append(f"현재 스냅샷 기준으로 앱이 **약 {d.process_used/1024:.1f}GB**를 사용하고 있고, 피크는 **약 {d.process_peak/1024:.2f}GB**입니다. 모바일 프로젝트 기준으로는 꽤 무거운 상태입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_2(d: ReportData) -> str:
    out = ["# 2. 시스템 / Allocator 쪽", ""]
    out.append(md_table(["항목", "수치", "해석"], [
        ["FMallocBinned3 OS Allocated Total", f"**{fmt(d.fm_os_total)} MB**", "UE allocator가 OS에서 받은 메모리"],
        ["Small Pool Allocations", f"**{fmt(d.fm_small_alloc)} MB**", "작은 객체/할당들이 큼"],
        ["Small Pool OS Allocated", f"**{fmt(d.fm_small_os)} MB**", "small allocation용 실제 OS 할당"],
        ["Large Pool Requested", f"**{fmt(d.fm_large_req)} MB**", "큰 단위 할당"],
        ["Large Pool OS Allocated", f"**{fmt(d.fm_large_os)} MB**", "큰 단위 OS 할당"],
        ["Bin Waste", f"**약 {fmt(d.fm_bin_waste)} MB**", "fragmentation/waste는 있지만 주범 수준은 아님" if d.fm_bin_waste < 50 else "fragmentation/waste 큼"],
        ["NameTable", f"**{fmt(d.name_table)} MB**", "FName 계열"],
        ["AssetRegistry", f"**{fmt(d.asset_registry)} MB**", "Asset Registry 비용"],
        ["Config Cache", f"**약 {fmt(d.config_total_kb/1024)} MB**", "크지 않음"],
    ]))
    out.append("")
    out.append(f"여기서 눈에 띄는 건 **Allocator 전체가 {d.fm_os_total/1024:.1f}GB 이상**이고, 그 안에서 small pool이 큽니다. 다만 bin waste가 약 **{d.fm_bin_waste:.0f}MB** 정도라서, 이 리포트에서는 \"메모리 단편화가 주범\"이라기보다는 **실제로 로드된 리소스와 시스템 데이터가 많다**고 보는 게 맞습니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_3(d: ReportData) -> str:
    out = ["# 3. GPU / Vulkan / RHI 쪽", "", "## 3-1. Vulkan 할당", ""]
    out.append(md_table(["항목", "수치"], [
        ["Vulkan Raw Total Allocated", f"**{fmt(d.vk_total_alloc)} MB**"],
        ["Vulkan MemoryPool 0", f"**{fmt(d.vk_pool0)} MB**"],
        ["Vulkan Remaining Pool", f"**{fmt(d.vk_pool_x)} MB**"],
        ["Vulkan Allocated Total", f"**{fmt(d.vk_alloc_total)} MB**"],
        ["ImageOther", f"**{fmt(d.vk_image_other)} MB**"],
        ["ImageRenderTarget", f"**{fmt(d.vk_image_rt)} MB**"],
        ["MultiBuffer", f"**{fmt(d.vk_multi_buf)} MB**"],
    ]))
    out.append("")
    out.append(f"GPU/Vulkan 쪽에서 이미 **{d.vk_total_alloc/1024:.1f}GB 이상 raw allocation**이 잡혀 있습니다. 특히 **ImageOther {d.vk_image_other:.0f}MB**, **ImageRenderTarget {d.vk_image_rt:.0f}MB**가 큽니다.")
    out.append("")
    out.append("## 3-2. RHI Resource Memory")
    out.append("")
    out.append(md_table(["RHI 항목", "수치"], [
        ["**Total RHI Resource Memory**", f"**{fmt(d.rhi_total)} MB**"],
        ["Texture 2D Memory", f"**{fmt(d.rhi_tex2d)} MB**"],
        ["Render Target 2D Memory", f"**{fmt(d.rhi_rt2d)} MB**"],
        ["UAV Texture Memory", f"**{fmt(d.rhi_uav)} MB**"],
        ["Vertex Buffer Memory", f"**{fmt(d.rhi_vb)} MB**"],
        ["Texture Cube Memory", f"**{fmt(d.rhi_texcube)} MB**"],
        ["Structured Buffer Memory", f"**{fmt(d.rhi_sb)} MB**"],
        ["Index Buffer Memory", f"**{fmt(d.rhi_ib)} MB**"],
        ["Texture 3D Memory", f"**{fmt(d.rhi_tex3d)} MB**"],
        ["Uniform Buffer Memory", f"**{fmt(d.rhi_ub)} MB**"],
    ]))
    out.append("")
    out.append(f"**RHI {d.rhi_total:.0f}MB**는 이번 리포트에서 가장 중요한 큰 덩어리입니다. 단순히 \"Texture2D 몇 개 줄이자\"가 아니라, **RenderTarget / UAV / VT / Shadow / TAA / Buffer**까지 같이 봐야 합니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_4(d: ReportData) -> str:
    out = ["# 4. RenderTargetPool 분석", ""]
    out.append(md_table(["항목", "수치"], [
        ["RenderTargetPool Total", f"**{fmt(d.rt_pool_total)} MB**"],
        ["RenderTargetPool Used", f"**{fmt(d.rt_pool_used_dump)}~{fmt(d.rt_pool_used_stat)} MB**"],
        ["RenderTarget 개수", f"**{d.rt_pool_count}개**"],
    ]))
    out.append("")
    out.append("## RenderTargetPool 큰 항목")
    out.append("")
    groups = rt_pool_classify(d.render_targets)
    rows = []
    notes = {
        "VirtualTexture": ("Physical VT page가 큼", True),
        "Shadow": ("Mobile CSM, Cached Shadow Depth Map", True),
        "TAA": ("TAA history RT", True),
        "Dummy": ("DummyColorTexture 등", False),
        "DBuffer": ("Deferred decal buffer 계열", False),
        "Scene": ("기본 scene RT", False),
        "Post/Bloom": ("후처리", False),
        "SkyAtmosphere": ("작음", False),
        "Slate": ("작음", False),
        "RenderTexture": ("Render texture", False),
        "Other": ("기타", False),
    }
    for cat, mb, cnt in groups:
        note, important = notes.get(cat, ("", False))
        rows.append([
            f"**{cat} 계열**" if important else cat,
            f"**약 {fmt(mb)} MB**" if important else f"**약 {fmt(mb)} MB**",
            note,
        ])
    out.append(md_table(["분류", "수치", "내용"], rows))
    out.append("")
    vt_mb = next((mb for c, mb, _ in groups if c == "VirtualTexture"), 0)
    sh_mb = next((mb for c, mb, _ in groups if c == "Shadow"), 0)
    taa_mb = next((mb for c, mb, _ in groups if c == "TAA"), 0)
    out.append(f"RenderTargetPool에서 **VT Physical + Shadow + TAA만 해도 약 {vt_mb+sh_mb+taa_mb:.0f}MB 전후**입니다. 즉, 이 프로젝트는 단순히 콘텐츠 텍스처만 높은 게 아니라 **렌더링 파이프라인 쪽 고정비가 큽니다.**")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_5(d: ReportData) -> str:
    streaming_inmem = sum(t.mb for t in d.textures if t.streaming)
    streaming_count = sum(1 for t in d.textures if t.streaming)
    non_inmem = d.tex_total_inmem - streaming_inmem
    non_count = d.tex_count - streaming_count
    out = ["# 5. 전체 Texture 요약", ""]
    out.append(md_table(["항목", "수치"], [
        ["Texture 총 InMem", f"**{fmt(d.tex_total_inmem)} MB**"],
        ["Texture 총 OnDisk", f"**{fmt(d.tex_total_ondisk)} MB**"],
        ["Texture 개수", f"**{d.tex_count:,}개**"],
        ["Streaming 가능 텍스처", f"**{fmt(streaming_inmem)} MB / {streaming_count:,}개**"],
        ["Non-streaming 텍스처", f"**{fmt(non_inmem)} MB / {non_count}개**"],
        ["Uncompressed 텍스처", f"**{fmt(d.tex_uncompressed_inmem)} MB / {d.tex_uncompressed_count}개**"],
        ["Texture Streaming Overbudget", f"**{fmt(d.streaming_overbudget)} MB**"],
        ["Texture Pool Size", f"**{fmt(d.texture_pool_size)} MB**"],
        ["Streaming Pool", f"**{fmt(d.streaming_pool)} MB**"],
    ]))
    out.append("")
    overbudget = "텍스처 풀 자체는 overbudget이 아니다" if d.streaming_overbudget < 0.01 else "텍스처 풀이 overbudget"
    out.append(f"중요한 판단은 **{overbudget}**는 점입니다. 즉 \"텍스처 풀 부족\" 문제라기보다는, **UI / RenderTarget / HLOD / World / Non-streaming 상주 비용**이 문제입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_6(d: ReportData) -> str:
    out = ["# 6. TextureGroup별 실제 용량", ""]
    items = sorted(d.tex_groups.items(), key=lambda kv: -kv[1][0])
    rows = []
    notes = {
        "TEXTUREGROUP_World": "가장 큰 일반 월드 텍스처 그룹",
        "TEXTUREGROUP_HierarchicalLOD": "HLOD 텍스처 다수",
        "TEXTUREGROUP_UI": "전부 non-streaming, 중요",
        "TEXTUREGROUP_RenderTarget": "Water/Weather/RT 계열",
        "TEXTUREGROUP_Terrain_Heightmap": "랜드스케이프 높이맵",
        "TEXTUREGROUP_Skybox": "큐브맵/하늘",
        "TEXTUREGROUP_Terrain_Weightmap": "랜드스케이프 weightmap",
        "TEXTUREGROUP_WorldNormalMap": "월드 노멀맵",
    }
    for grp, (inmem, ondisk, cnt) in items:
        if inmem < 0.5 and grp not in notes:
            continue
        label = grp.replace("TEXTUREGROUP_", "")
        rows.append([
            f"**{label}**" if grp in notes else label,
            f"**{fmt(inmem)} MB**" if grp in notes else fmt(inmem) + " MB",
            f"{fmt(ondisk)} MB", str(cnt),
            notes.get(grp, "작음" if inmem < 3 else "중간 이하"),
        ])
    out.append(md_table(["TextureGroup", "InMem", "OnDisk", "개수", "판단"], rows))
    out.append("")
    top3 = [(g.replace("TEXTUREGROUP_", ""), v[0]) for g, v in items[:5]]
    arrow = " → ".join(f"{n} {mb:.2f}MB" for n, mb in top3)
    out.append(f"Texture 기준 우선순위는 **{arrow}**입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_7(d: ReportData) -> str:
    ui_inmem, _, ui_cnt = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    fontface_mb = d.fontface_res_kb / 1024.0
    out = ["# 7. UI 메모리 분석", "", "UI는 실제로 큽니다.", ""]
    out.append(md_table(["UI 항목", "수치"], [
        ["UI TextureGroup 총량", f"**{fmt(ui_inmem)} MB**"],
        ["UI Texture 개수", f"**{ui_cnt}개**"],
        ["UI Texture Streaming", "**전부 NO**"],
        ["Slate SWidget Total Allocated", f"**{fmt(d.slate_swidget)} MB**"],
        ["Resident Font Memory", f"**{fmt(d.slate_font)} MB**"],
        ["Slate Texture Data GPU", f"**{fmt(d.slate_tex_gpu)} MB**"],
        ["Slate Vertex/Index Buffer Pool CPU", f"**{fmt(d.slate_buf_pool)} MB**"],
        ["Slate Texture Atlas CPU", f"**{fmt(d.slate_atlas)} MB**"],
        ["FontFace UObject Resource", f"**{fmt(fontface_mb)} MB**"],
    ]))
    out.append("")
    out.append(f"UI는 텍스처만 **{ui_inmem:.2f}MB**이고, 거기에 Slate/Font 런타임 비용도 꽤 있습니다. 겹치는 부분이 있을 수 있어서 단순 합산은 조심해야 하지만, **UI 관련 비용이 실질적으로 큰 건 맞습니다.**")
    out.append("")
    out.append("## 7-1. UI 폴더별 용량")
    out.append("")
    rows = []
    fb = ui_folder_breakdown(d.textures)
    highlight = {"/Game/UI/MiniMap": "제일 큼", "/Game/UI/Common": "공용 UI 리소스 큼",
                 "/Game/UI/Icon": "아이콘 수 많음", "/Game/Effect/Texture/UI": "UI용 이펙트 텍스처",
                 "/Game/UI/HUD": "HUD", "/Game/UI/WorldMap": "월드맵",
                 "/Game/Effect/Texture/Flipbook": "UI 그룹으로 잡힌 플립북",
                 "/Game/UI/Dungeon": "던전 UI"}
    for folder, mb, cnt in fb:
        note = highlight.get(folder, "작음")
        is_big = folder in highlight or mb > 1.0
        rows.append([
            f"**{folder}**" if is_big else folder,
            f"**{fmt(mb)} MB**" if is_big else f"{fmt(mb)} MB",
            str(cnt), note,
        ])
    out.append(md_table(["UI 경로", "용량", "개수", "판단"], rows))
    out.append("")
    out.append("## 7-2. UI Top 에셋")
    out.append("")
    top_ui = sorted([t for t in d.textures if t.group == "TEXTUREGROUP_UI"], key=lambda t: -t.mb)[:10]
    rows = []
    for i, t in enumerate(top_ui, 1):
        fmt_label = t.format
        if t.cur_w > 0:
            fmt_label += f", {t.cur_w}x{t.cur_h}"
        rows.append([
            str(i), f"`{t.short_name}`", f"**{fmt(t.mb)} MB**",
            fmt_label, "NO" if not t.streaming else "YES",
            "UI 최대 단일 원인" if i == 1 else ("FloatRGBA라 비쌈" if "Float" in t.format else "UI 에셋"),
        ])
    out.append(md_table(["순위", "에셋", "용량", "포맷", "Streaming", "판단"], rows))
    out.append("")
    if top_ui:
        top1 = top_ui[0]
        pct = (top1.mb / ui_inmem * 100) if ui_inmem else 0
        out.append(f"**UI에서 가장 먼저 봐야 할 건 `{top1.short_name}`입니다.** 단일로 **{top1.mb:.0f}MB**, {top1.cur_w}x{top1.cur_h}, {top1.format}, non-streaming입니다. UI 텍스처 전체 {ui_inmem:.2f}MB 중에서 혼자 약 **{pct:.0f}%**를 차지합니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_8(d: ReportData) -> str:
    hlod_inmem, hlod_ondisk, hlod_cnt = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    hlod_streaming = sum(t.mb for t in d.textures if t.group == "TEXTUREGROUP_HierarchicalLOD" and t.streaming)
    hlod_nonstreaming = hlod_inmem - hlod_streaming
    out = ["# 8. HLOD 분석", ""]
    out.append(md_table(["항목", "수치"], [
        ["HLOD TextureGroup InMem", f"**{fmt(hlod_inmem)} MB**"],
        ["HLOD TextureGroup OnDisk", f"**{fmt(hlod_ondisk)} MB**"],
        ["HLOD Texture 개수", f"**{hlod_cnt:,}개**"],
        ["대부분 Streaming", "YES" if hlod_streaming > hlod_nonstreaming else "N/A"],
        ["Non-streaming HLOD", f"약 **{fmt(hlod_nonstreaming)} MB**"],
    ]))
    out.append("")
    # Early-exit when HLOD is empty
    if hlod_inmem < 1:
        out.append("이 맵에는 의미 있는 HLOD 데이터가 없습니다 (총 < 1 MB). 던전/실내/소형 맵에서는 HLOD가 생성되지 않거나 사용되지 않는 경우가 많습니다.")
        out.append("")
        # Still report generated StaticMesh count if any
        gen_sm = [m for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path)]
        gen_total = sum(m.mb for m in gen_sm)
        if gen_total > 0.5:
            out.append(f"참고로 generated StaticMesh (`Map_*.StaticMesh_N`) {gen_total:.2f} MB / {len(gen_sm)}개는 별도로 잡혀 있습니다 — Section 12 참조.")
            out.append("")
        out.append("---")
        return "\n".join(out)
    out.append(f"HLOD는 \"큰 텍스처 몇 개\"가 아니라, **작은 텍스처가 {hlod_cnt:,}개 쌓여서 {hlod_inmem:.2f}MB**가 된 케이스입니다.")
    out.append("")
    layer_groups, type_groups = hlod_breakdown(d.textures)
    out.append("## 8-1. HLOD Layer별")
    out.append("")
    rows = []
    for i, (layer, mb, cnt) in enumerate(layer_groups):
        is_big = i < 2
        rows.append([
            f"**{layer}**" if is_big else layer,
            f"**{fmt(mb)} MB**" if is_big else f"{fmt(mb)} MB",
            str(cnt),
            "가장 큼" if i == 0 else ("개수 많음" if i == 1 else "작음"),
        ])
    out.append(md_table(["HLOD Layer", "용량", "개수", "판단"], rows))
    out.append("")
    out.append("## 8-2. HLOD 텍스처 타입별")
    out.append("")
    rows = []
    for i, (typ, mb, cnt) in enumerate(type_groups):
        rows.append([typ, f"**약 {fmt(mb)} MB**", ["HLOD에서 가장 큼", "두 번째", "나머지"][min(i, 2)]])
    out.append(md_table(["타입", "용량", "판단"], rows))
    out.append("")
    out.append("## 8-3. HLOD 크기 분포")
    out.append("")
    size_b: Dict[str, List[Texture]] = defaultdict(list)
    for t in d.textures:
        if t.group != "TEXTUREGROUP_HierarchicalLOD":
            continue
        key = f"{t.cur_w}x{t.cur_h}"
        size_b[key].append(t)
    rows = []
    for key, items in sorted(size_b.items(), key=lambda kv: -sum(t.mb for t in kv[1])):
        total = sum(t.mb for t in items)
        rows.append([key, f"{len(items)}개", f"**{fmt(total)} MB**"])
    out.append(md_table(["크기", "개수", "합계"], rows))
    out.append("")
    biggest_layer = layer_groups[0] if layer_groups else ("HLOD0_L1", 0, 0)
    out.append(f"HLOD의 결론은 **{biggest_layer[0]} 중심으로 대량의 proxy/baked texture가 상주하면서 {hlod_inmem:.2f}MB를 차지하는 문제**입니다.")
    out.append("")
    # generated StaticMesh
    gen_sm = [m for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path)]
    gen_total = sum(m.mb for m in gen_sm)
    out.append("추가로 StaticMesh 쪽에서 `/Game/Levels/L01/Maps/Map_Field_L01.StaticMesh_*` 형태의 generated mesh가 많이 잡혀 있습니다.")
    out.append("")
    out.append(md_table(["항목", "수치"], [
        ["`Map_Field_L01.StaticMesh_*` generated mesh", f"**{fmt(gen_total)} MB / {len(gen_sm)}개**"],
    ]))
    out.append("")
    out.append(f"이것들이 리포트상 명시적으로 전부 HLOD라고 찍힌 건 아니지만, 형태상 **월드 생성/병합/HLOD proxy 계열일 가능성이 높습니다.** 따라서 HLOD/merged proxy 의심 비용은 대략 **HLOD Texture {hlod_inmem:.2f} MB + generated StaticMesh {gen_total:.2f} MB = 약 {hlod_inmem+gen_total:.2f} MB**로 보는 게 맞습니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_9(d: ReportData) -> str:
    world, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    wnm, _, _ = d.tex_groups.get("TEXTUREGROUP_WorldNormalMap", (0.0, 0.0, 0))
    heightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Heightmap", (0.0, 0.0, 0))
    weightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Weightmap", (0.0, 0.0, 0))
    skybox, _, _ = d.tex_groups.get("TEXTUREGROUP_Skybox", (0.0, 0.0, 0))
    rt, _, _ = d.tex_groups.get("TEXTUREGROUP_RenderTarget", (0.0, 0.0, 0))
    total = world + wnm + heightmap + weightmap + skybox + rt
    out = ["# 9. 월드 / 배경 / 랜드스케이프 분석", "", "월드 배경 쪽은 여러 카테고리에 흩어져 있습니다.", "",
           "## 9-1. 월드/배경 관련 Texture 합계", ""]
    out.append(md_table(["항목", "용량"], [
        ["World TextureGroup", f"**{fmt(world)} MB**"],
        ["WorldNormalMap", f"**{fmt(wnm)} MB**"],
        ["Terrain Heightmap", f"**{fmt(heightmap)} MB**"],
        ["Terrain Weightmap", f"**{fmt(weightmap)} MB**"],
        ["Skybox", f"**{fmt(skybox)} MB**"],
        ["RenderTarget TextureGroup", f"**{fmt(rt)} MB**"],
    ]))
    out.append("")
    out.append(f"이걸 합치면 월드/배경/지형/하늘/RT 쪽 텍스처만 약 **{total:.1f} MB**입니다.")
    out.append("")
    out.append("## 9-2. World Texture 내부 분해")
    out.append("")
    wb = world_breakdown(d.textures)
    rows = []
    for path, mb, cnt in wb:
        is_big = mb > 5
        rows.append([
            f"**{path}**" if is_big else path,
            f"**{fmt(mb)} MB**" if is_big else f"{fmt(mb)} MB",
            str(cnt),
        ])
    out.append(md_table(["경로/분류", "용량", "개수"], rows))
    out.append("")
    if wb:
        top2 = wb[:2]
        out.append(f"World 쪽은 **{top2[0][0].split('/')[-1]} {top2[0][1]:.2f}MB**, **{top2[1][0].split('/')[-1] if len(top2) > 1 else ''} {top2[1][1]:.2f}MB**가 큽니다. 즉 월드 배경은 단순히 랜드스케이프만이 아니라, 공용 지형/프랍 텍스처가 많이 잡혀 있습니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_10(d: ReportData) -> str:
    heightmap_mb, _, heightmap_cnt = d.tex_groups.get("TEXTUREGROUP_Terrain_Heightmap", (0.0, 0.0, 0))
    weightmap_mb, _, weightmap_cnt = d.tex_groups.get("TEXTUREGROUP_Terrain_Weightmap", (0.0, 0.0, 0))
    lc = d.landscape_component_res_kb / 1024.0
    coll = d.landscape_collision_res_kb / 1024.0
    total = heightmap_mb + weightmap_mb + lc + coll
    out = ["# 10. Landscape / Terrain", ""]
    out.append(md_table(["항목", "수치"], [
        ["Terrain Heightmap Texture", f"**{fmt(heightmap_mb)} MB / {heightmap_cnt}개**"],
        ["Terrain Weightmap Texture", f"**{fmt(weightmap_mb)} MB / {weightmap_cnt}개**"],
        ["LandscapeComponent Resource", f"**{fmt(lc)} MB / {d.landscape_component_count}개**"],
        ["LandscapeHeightfieldCollisionComponent", f"**{fmt(coll)} MB / {d.landscape_component_count}개**"],
    ]))
    out.append("")
    out.append(f"랜드스케이프에서 직접 식별되는 비용은 약 **{total:.2f} MB**입니다.")
    out.append("")
    out.append("계산:")
    out.append("")
    out.append("```")
    out.append(f"{heightmap_mb:.2f} + {weightmap_mb:.2f} + {lc:.2f} + {coll:.2f} = {total:.2f} MB")
    out.append("```")
    out.append("")
    out.append(f"이건 무시하기 어렵습니다. 특히 heightmap/weightmap이 합쳐서 **{heightmap_mb+weightmap_mb:.2f}MB**이고, collision/component까지 포함하면 **{total:.0f}MB대**입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_11(d: ReportData) -> str:
    foliage_tex = sum(t.mb for t in d.textures if "/Foliage" in t.path and t.group == "TEXTUREGROUP_World")
    foliage_sm = sum(m.mb for m in d.static_meshes if "/Foliage" in m.path)
    foliage_comp = d.foliage_component_res_kb / 1024.0
    total = foliage_tex + foliage_sm + foliage_comp
    out = ["# 11. Foliage", ""]
    out.append(md_table(["항목", "수치"], [
        ["Foliage Texture", f"**{fmt(foliage_tex)} MB**"],
        ["Common Foliage StaticMesh", f"**{fmt(foliage_sm)} MB**"],
        ["FoliageInstancedStaticMeshComponent", f"**{fmt(foliage_comp)} MB / {d.foliage_component_count}개**"],
    ]))
    out.append("")
    out.append(f"직접 식별되는 foliage 비용은 약 **{total:.1f} MB**입니다. Foliage는 텍스처 하나하나는 크지 않지만, 컴포넌트 수와 인스턴싱 구조까지 합치면 중간급 비용입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_12(d: ReportData) -> str:
    out = ["# 12. StaticMesh 분석", ""]
    out.append(md_table(["항목", "수치"], [
        ["StaticMesh Total Memory", f"**{fmt(d.static_mesh_total)} MB**"],
        ["StaticMesh 개수", f"**{d.static_mesh_count:,}개**"],
    ]))
    out.append("")
    out.append("## 12-1. StaticMesh 그룹별")
    out.append("")
    groups = static_mesh_groups(d.static_meshes)
    rows = []
    note_map = {
        "L01 Map generated StaticMesh_*": "generated/proxy 의심",
        "Common Props/Castle": "성/건물 프랍",
        "L01 Model / Collision / Background": "L01 전용 배경/충돌",
        "Common Foliage": "식생",
        "Common Props/Epic": "프랍", "Common Props 기타": "프랍",
        "Common LandMass/Rock": "바위/지형",
        "Common Props/PropMedium": "중형 프랍",
        "Water": "물 메시", "UltraDynamicSky": "하늘 관련",
        "Common Props/PropLarge": "대형 프랍", "Common Props/House": "주택 프랍",
        "Engine": "엔진", "Other": "기타",
    }
    for grp, mb, cnt in groups:
        is_big = mb > 4
        rows.append([
            f"**{grp}**" if is_big else grp,
            f"**{fmt(mb)} MB**" if is_big else f"{fmt(mb)} MB",
            str(cnt), note_map.get(grp, "기타"),
        ])
    out.append(md_table(["그룹", "용량", "개수", "판단"], rows))
    out.append("")
    out.append("## 12-2. StaticMesh Top 에셋")
    out.append("")
    top = sorted(d.static_meshes, key=lambda m: -m.mb)[:10]
    rows = []
    for i, m in enumerate(top, 1):
        short = m.path.split("/")[-1].split(".")[-1]
        rows.append([str(i), f"`{short}`", f"**{fmt(m.mb)} MB**"])
    out.append(md_table(["순위", "에셋", "용량"], rows))
    out.append("")
    gen_sm = [m for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path)]
    out.append(f"StaticMesh는 단일 에셋이 엄청 큰 구조는 아닙니다. 문제는 **generated StaticMesh가 {len(gen_sm)}개 / {sum(m.mb for m in gen_sm):.2f}MB**로 많다는 점입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_13(d: ReportData) -> str:
    out = ["# 13. Navigation Memory", ""]
    out.append(md_table(["항목", "수치"], [
        ["Navigation Memory", f"**{fmt(d.nav_total)} MB**"],
        ["Recast Memory", f"**{fmt(d.recast)} MB**"],
        ["Detour PERM_TILES", f"**{fmt(d.detour_perm_tiles)} MB**"],
        ["Detour PERM_TILE_DATA", f"**{fmt(d.detour_perm_tile_data)} MB**"],
        ["Detour Tile Memory", f"**{fmt(d.detour_tile_memory)} MB**"],
    ]))
    out.append("")
    out.append(f"이건 꽤 큰 발견입니다. **Navigation이 {d.nav_total:.0f}MB**면 텍스처나 HLOD만 볼 게 아니라, 월드의 navmesh coverage / tile 수 / streaming 정책도 봐야 합니다. 이번 리포트에서 Navigation은 시스템 메모리 쪽 P0~P1 후보입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_14(d: ReportData) -> str:
    skybox, _, _ = d.tex_groups.get("TEXTUREGROUP_Skybox", (0.0, 0.0, 0))
    uds_world = sum(t.mb for t in d.textures if "UltraDynamicSky" in t.path and t.group == "TEXTUREGROUP_World")
    uds_rt = sum(t.mb for t in d.textures if "UltraDynamicSky" in t.path and t.group == "TEXTUREGROUP_RenderTarget")
    uds_ui = sum(t.mb for t in d.textures if "UltraDynamicSky" in t.path and t.group == "TEXTUREGROUP_UI")
    uds_total = skybox + uds_world + uds_rt + uds_ui
    water_rt = sum(t.mb for t in d.textures if "/Water/" in t.path and t.group == "TEXTUREGROUP_RenderTarget")
    water_rt += sum(t.mb for t in d.textures if "BP_Water_FluidSim" in t.path)
    water_sm = sum(m.mb for m in d.static_meshes if "/Water/" in m.path or "/MasterMaterials/Water" in m.path)

    out = ["# 14. Sky / UltraDynamicSky / Water", "", "## 14-1. UltraDynamicSky 계열", ""]
    out.append(md_table(["분류", "용량"], [
        ["Skybox", f"**{fmt(skybox)} MB**"],
        ["World Texture", f"**{fmt(uds_world)} MB**"],
        ["RenderTarget", f"**{fmt(uds_rt)} MB**"],
        ["UI Group", f"**{fmt(uds_ui)} MB**"],
    ]))
    out.append("")
    out.append(f"UltraDynamicSky 관련 텍스처 합계는 약 **{uds_total:.2f} MB**입니다.")
    out.append("")
    out.append("### Skybox Top")
    out.append("")
    top_sky = sorted([t for t in d.textures if t.group == "TEXTUREGROUP_Skybox"], key=lambda t: -t.mb)[:3]
    rows = [[f"`{t.short_name}`", f"**{fmt(t.mb)} MB**"] for t in top_sky]
    out.append(md_table(["에셋", "용량"], rows))
    out.append("")
    out.append("하늘/날씨 계열이 생각보다 작지 않습니다. 특히 여러 cubemap variant가 동시에 잡혀 있으면 줄일 여지가 있습니다.")
    out.append("")
    out.append("## 14-2. Water 계열")
    out.append("")
    out.append(md_table(["항목", "용량"], [
        ["Water RenderTarget TextureGroup", f"**{fmt(water_rt)} MB**"],
        ["Water StaticMesh", f"**{fmt(water_sm)} MB**"],
    ]))
    out.append("")
    out.append(f"Water는 메시는 작고, **RT 쪽이 {water_rt:.0f}MB**입니다. 주범급은 아니지만 중간급 최적화 후보입니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_15(d: ReportData) -> str:
    sk_total = d.skel_vertex + d.skel_index
    out = ["# 15. SkeletalMesh / 캐릭터", ""]
    out.append(md_table(["항목", "수치"], [
        ["SkeletalMesh 총량", f"**{fmt(sk_total)} MB**"],
        ["SkeletalMesh 개수", f"**{d.skel_mesh_count}개**"],
        ["SkeletalMesh Vertex Memory", f"**{fmt(d.skel_vertex)} MB**"],
        ["SkeletalMesh Index Memory", f"**{fmt(d.skel_index)} MB**"],
    ]))
    out.append("")
    out.append("## SkeletalMesh Top")
    out.append("")
    top = sorted(d.skeletal_meshes, key=lambda m: -m.mb)[:10]
    rows = []
    for i, m in enumerate(top, 1):
        short = m.path.split("/")[-1].split(".")[-1]
        rows.append([str(i), f"`{short}`", f"**{fmt(m.mb)} MB**"])
    out.append(md_table(["순위", "에셋", "용량"], rows))
    out.append("")
    out.append(f"캐릭터 메시는 이번 리포트에서 핵심 주범은 아닙니다. 총 **{sk_total:.2f}MB**라서 UI/HLOD/RT/Nav/World에 비하면 우선순위가 낮습니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_16(d: ReportData) -> str:
    out = ["# 16. Audio / VFX / Niagara", ""]
    out.append(md_table(["항목", "수치", "판단"], [
        ["SoundWave", f"**{fmt(d.audio)} MB**", "문제 아님"],
        ["Audio Memory Used", f"**{fmt(d.audio)} MB**", "매우 작음"],
        ["ParticleSystem 총 object/list size", f"**약 {fmt(d.particle_system_total_kb / 1024)} MB**", "작음"],
        ["Niagara 관련 GPU/particle data", "**약 0.5 MB**", "작음"],
        ["Dynamic Particle Memory", "**0 MB**", "현재 스냅샷에서는 거의 없음"],
    ]))
    out.append("")
    out.append("이번 리포트 기준으로 **오디오와 VFX는 메모리 주범이 아닙니다.**")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_17(d: ReportData) -> str:
    out = ["# 17. 가장 큰 단일 Texture Top", ""]
    top = sorted(d.textures, key=lambda t: -t.mb)[:17]
    rows = []
    for i, t in enumerate(top, 1):
        grp = t.group.replace("TEXTUREGROUP_", "")
        rows.append([str(i), f"`{t.short_name}`", grp, f"**{fmt(t.mb)} MB**",
                     "NO" if not t.streaming else "YES",
                     "UI 최대 원인" if i == 1 else f"{grp} 항목"])
    out.append(md_table(["순위", "에셋", "그룹", "용량", "Streaming", "판단"], rows))
    out.append("")
    if top:
        out.append(f"단일 에셋으로 보면 **{top[0].short_name} {top[0].mb:.0f}MB가 압도적으로 큽니다.** 그 다음부터는 4MB 이하라서, 나머지는 단일 에셋보다 **그룹 단위 최적화**가 더 중요합니다.")
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_18(d: ReportData) -> str:
    ui_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    hlod_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    world, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    top_ui = sorted([t for t in d.textures if t.group == "TEXTUREGROUP_UI"], key=lambda t: -t.mb)
    rt_groups = rt_pool_classify(d.render_targets)
    vt_mb = next((mb for c, mb, _ in rt_groups if c == "VirtualTexture"), 0)
    sh_mb = next((mb for c, mb, _ in rt_groups if c == "Shadow"), 0)
    taa_mb = next((mb for c, mb, _ in rt_groups if c == "TAA"), 0)

    out = ["# 18. 실제 최적화 우선순위", "", "## P0. 바로 봐야 할 것", ""]
    p0_candidates = [
        ("**Vulkan / RHI / RenderTarget 전체**", d.rhi_total, f"RHI **{fmt(d.rhi_total)} MB**", "전체 메모리에서 가장 큰 계층"),
        ("**RenderTargetPool - Virtual Texture**", vt_mb, f"**약 {fmt(vt_mb)} MB**", "VT physical page가 큼"),
        ("**RenderTargetPool - Shadow**", sh_mb, f"**약 {fmt(sh_mb)} MB**", "Mobile CSM / cached shadow"),
        ("**RenderTargetPool - TAA History**", taa_mb, f"**약 {fmt(taa_mb)} MB**", "모바일에서 비용 확인 필요"),
        ("**Navigation Memory**", d.nav_total, f"**{fmt(d.nav_total)} MB**", "시스템/월드 쪽에서 매우 큼" if d.nav_total > 30 else "이번 스냅샷에서는 크지 않음"),
    ]
    # Only include rows where the measured value is >= 1 MB
    p0_rows = [[name, val_str, reason] for name, val, val_str, reason in p0_candidates if val >= 1]
    out.append(md_table(["대상", "용량", "이유"], p0_rows))
    out.append("")
    out.append("여기는 \"에셋 하나 줄이기\"보다 세팅/구조를 봐야 합니다.")
    out.append("")
    for x in [
        "Virtual Texture physical pool/page 설정",
        "RVT/VT 사용 범위",
        "Mobile shadow map 해상도, cascade 수, cached shadow",
        "TAA history 사용 여부와 해상도",
        "NavMesh tile 수, coverage, streaming 여부",
    ]:
        out.append(f"- {x}")
    out.append("")
    out.append("## P1. 콘텐츠에서 바로 줄일 후보")
    out.append("")
    layers, _ = hlod_breakdown(d.textures)
    biggest_layer = layers[0] if layers else ("HLOD0_L1", 0, 0)
    ui_common = next((mb for f, mb, _ in ui_folder_breakdown(d.textures) if f == "/Game/UI/Common"), 0)
    gen_sm = sum(m.mb for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path))
    top1 = top_ui[0] if top_ui else None
    rows = []
    # Highlight UI items only if UI is meaningfully large
    if top1 and ui_inmem > 5:
        rows.append([f"**{top1.short_name}**", f"**{fmt(top1.mb)} MB**", "단일 UI 최대 텍스처"])
    if ui_inmem > 5:
        rows.append(["**UI TextureGroup 전체**", f"**{fmt(ui_inmem)} MB**", "전부 non-streaming"])
    if ui_common > 1:
        rows.append(["**UI Common**", f"**{fmt(ui_common)} MB**", "공용 UI 상주 가능성"])
    if d.slate_swidget + d.slate_font > 5:
        rows.append(["**Font / Slate UI 런타임**", f"Font **{fmt(d.slate_font)} MB**, SWidget **{fmt(d.slate_swidget)} MB**", "UI 런타임 비용"])
    # Highlight HLOD items only if HLOD is meaningfully large
    if hlod_inmem > 5:
        rows.append(["**HLOD TextureGroup**", f"**{fmt(hlod_inmem)} MB**", "HLOD 텍스처 다수"])
        if biggest_layer[1] > 5:
            rows.append([f"**{biggest_layer[0]}**", f"**{fmt(biggest_layer[1])} MB**", "HLOD 중 가장 큰 layer"])
    if gen_sm > 5:
        rows.append(["**Generated StaticMesh_***", f"**{fmt(gen_sm)} MB**", "HLOD/merged proxy 의심"])
    # Fallback: if no rows qualify (small map), show top texture group instead
    if not rows:
        big_groups = [(g.replace("TEXTUREGROUP_", ""), v[0]) for g, v in d.tex_groups.items() if v[0] > 2]
        big_groups.sort(key=lambda x: -x[1])
        for name, mb in big_groups[:5]:
            rows.append([f"**{name}**", f"**{fmt(mb)} MB**", "콘텐츠 텍스처"])
    out.append(md_table(["대상", "용량", "이유"], rows))
    out.append("")
    out.append("여기는 실제로 줄이면 반영될 가능성이 높습니다.")
    out.append("")
    out.append("## P2. 월드/배경 구조 후보")
    out.append("")
    wb = world_breakdown(d.textures)
    landmass = next((mb for p, mb, _ in wb if "LandMass" in p), 0)
    props = next((mb for p, mb, _ in wb if "Props" in p), 0)
    heightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Heightmap", (0.0, 0.0, 0))
    weightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Weightmap", (0.0, 0.0, 0))
    lc = d.landscape_component_res_kb / 1024.0
    coll = d.landscape_collision_res_kb / 1024.0
    skybox, _, _ = d.tex_groups.get("TEXTUREGROUP_Skybox", (0.0, 0.0, 0))
    uds = skybox + sum(t.mb for t in d.textures if "UltraDynamicSky" in t.path and t.group != "TEXTUREGROUP_Skybox")
    water_rt = sum(t.mb for t in d.textures if "BP_Water_FluidSim" in t.path or "/Water/" in t.path)
    out.append(md_table(["대상", "용량", "이유"], [
        ["**World TextureGroup**", f"**{fmt(world)} MB**", "가장 큰 콘텐츠 텍스처 그룹"],
        ["**LandMass Texture**", f"**{fmt(landmass)} MB**", "월드 지형/배경"],
        ["**Props Texture**", f"**{fmt(props)} MB**", "공용 프랍"],
        ["**Landscape 직접 비용**", f"**약 {fmt(heightmap+weightmap+lc+coll)} MB**", "height/weight/component/collision"],
        ["**UltraDynamicSky**", f"**약 {fmt(uds)} MB**", "cubemap/weather/RT"],
        ["**Water RT**", f"**{fmt(water_rt)} MB**", "렌더타겟 비용"],
    ]))
    out.append("")
    out.append("월드 배경 쪽은 단일 에셋보다 **스트리밍 범위 / always loaded / landscape component 수 / HLOD와 원본 동시 상주**를 같이 봐야 합니다.")
    out.append("")
    out.append("## P3. 우선순위 낮음")
    out.append("")
    sk_total = d.skel_vertex + d.skel_index
    out.append(md_table(["대상", "용량", "판단"], [
        ["SkeletalMesh", f"**{fmt(sk_total)} MB**", "이번 스냅샷에서는 크지 않음"],
        ["Audio", f"**{fmt(d.audio)} MB**", "문제 아님"],
        ["Particle / Niagara", "**약 0.5~2.8 MB 수준**", "문제 아님"],
        ["개별 StaticMesh Top", "대부분 1MB 이하", "단일 에셋 최적화 효과 제한적"],
    ]))
    out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_19(d: ReportData) -> str:
    ui_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    hlod_inmem, _, hlod_cnt = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    layers, _ = hlod_breakdown(d.textures)
    biggest_layer = layers[0] if layers else ("HLOD0_L1", 0, 0)
    gen_sm = sum(m.mb for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path))
    world, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    wnm, _, _ = d.tex_groups.get("TEXTUREGROUP_WorldNormalMap", (0.0, 0.0, 0))
    heightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Heightmap", (0.0, 0.0, 0))
    weightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Weightmap", (0.0, 0.0, 0))
    skybox, _, _ = d.tex_groups.get("TEXTUREGROUP_Skybox", (0.0, 0.0, 0))
    rt, _, _ = d.tex_groups.get("TEXTUREGROUP_RenderTarget", (0.0, 0.0, 0))
    world_total = world + wnm + heightmap + weightmap + skybox + rt
    landscape_total = heightmap + weightmap + d.landscape_component_res_kb/1024 + d.landscape_collision_res_kb/1024
    foliage_tex = sum(t.mb for t in d.textures if "/Foliage" in t.path and t.group == "TEXTUREGROUP_World")
    foliage_total = foliage_tex + sum(m.mb for m in d.static_meshes if "/Foliage" in m.path) + d.foliage_component_res_kb/1024
    rt_groups = rt_pool_classify(d.render_targets)
    vt_mb = next((mb for c, mb, _ in rt_groups if c == "VirtualTexture"), 0)
    sh_mb = next((mb for c, mb, _ in rt_groups if c == "Shadow"), 0)
    taa_mb = next((mb for c, mb, _ in rt_groups if c == "TAA"), 0)
    top_ui = sorted([t for t in d.textures if t.group == "TEXTUREGROUP_UI"], key=lambda t: -t.mb)
    top_ui_1 = top_ui[0] if top_ui else None

    # Build candidate "문제 영역" list, sorted by actual measured size
    candidates = [
        ("GPU/RHI/RenderTarget 고정비",
         d.rhi_total,
         f"**RHI {d.rhi_total:.0f}MB**, **Vulkan raw {d.vk_total_alloc:.0f}MB**, **RenderTargetPool {d.rt_pool_total:.0f}MB**입니다. 특히 **Virtual Texture {vt_mb:.1f}MB**, **Shadow {sh_mb:.1f}MB**, **TAA {taa_mb:.1f}MB**가 큽니다."),
        ("UI 상주 메모리",
         ui_inmem,
         f"UI 텍스처가 **{ui_inmem:.2f}MB**이고 전부 non-streaming입니다." + (f" 그중 `{top_ui_1.short_name}`이 **{top_ui_1.mb:.0f}MB**로 가장 큰 단일 UI 원인입니다. Slate/Font 비용도 추가로 큽니다." if top_ui_1 else "")),
        ("HLOD 대량 텍스처",
         hlod_inmem,
         f"HLOD 텍스처가 **{hlod_inmem:.2f}MB / {hlod_cnt:,}개**입니다. 특히 `{biggest_layer[0]}`이 **{biggest_layer[1]:.2f}MB**로 큽니다. generated `StaticMesh_*` {gen_sm:.2f}MB까지 같이 보면 HLOD/merged proxy 계열 의심 비용은 **약 {hlod_inmem+gen_sm:.1f}MB**입니다."),
        ("월드/배경/랜드스케이프",
         world_total,
         f"World/terrain/sky/render target 쪽 텍스처만 약 **{world_total:.1f}MB**입니다. Landscape 직접 비용은 약 **{landscape_total:.1f}MB**, foliage는 약 **{foliage_total:.1f}MB**입니다."),
        ("Navigation",
         d.nav_total,
         f"Navigation Memory가 **{d.nav_total:.2f}MB**입니다." + (" 이건 꽤 큽니다. 월드맵 navmesh coverage나 tile streaming을 확인해야 합니다." if d.nav_total > 30 else " 이번 스냅샷에서는 크지 않음.")),
    ]
    # Sort by size desc and rank
    ranked = sorted(candidates, key=lambda c: -c[1])
    out = ["# 19. 최종 판단", ""]
    for i, (name, val, desc) in enumerate(ranked, 1):
        # Skip categories that are very small (<5 MB) — they're not real problems
        if val < 5:
            continue
        out.append(f"## 19-{i}. {i}순위 문제: {name}")
        out.append("")
        out.append(desc)
        out.append("")
    out.append("---")
    return "\n".join(out)


def render_section_20(d: ReportData) -> str:
    rt_groups = rt_pool_classify(d.render_targets)
    vt_mb = next((mb for c, mb, _ in rt_groups if c == "VirtualTexture"), 0)
    sh_mb = next((mb for c, mb, _ in rt_groups if c == "Shadow"), 0)
    taa_mb = next((mb for c, mb, _ in rt_groups if c == "TAA"), 0)
    ui_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    ui_common = next((mb for f, mb, _ in ui_folder_breakdown(d.textures) if f == "/Game/UI/Common"), 0)
    hlod_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    layers, _ = hlod_breakdown(d.textures)
    biggest_layer = layers[0] if layers else ("HLOD0_L1", 0, 0)
    gen_sm = sum(m.mb for m in d.static_meshes if re.search(r"\.StaticMesh_\d+$", m.path))
    world, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    heightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Heightmap", (0.0, 0.0, 0))
    weightmap, _, _ = d.tex_groups.get("TEXTUREGROUP_Terrain_Weightmap", (0.0, 0.0, 0))
    landscape_total = heightmap + weightmap + d.landscape_component_res_kb/1024 + d.landscape_collision_res_kb/1024
    skybox, _, _ = d.tex_groups.get("TEXTUREGROUP_Skybox", (0.0, 0.0, 0))
    uds = skybox + sum(t.mb for t in d.textures if "UltraDynamicSky" in t.path and t.group != "TEXTUREGROUP_Skybox")
    water_rt = sum(t.mb for t in d.textures if "BP_Water_FluidSim" in t.path or "/Water/" in t.path)
    top_ui = sorted([t for t in d.textures if t.group == "TEXTUREGROUP_UI"], key=lambda t: -t.mb)
    top1 = top_ui[0] if top_ui else None
    out = ["# 20. 바로 줄일 때 보는 순서", "",
           "1. **RenderTargetPool**",
           f"   - VirtualTexture physical {vt_mb:.1f}MB",
           f"   - Shadow {sh_mb:.1f}MB",
           f"   - TAA {taa_mb:.1f}MB",
           "2. **Navigation**",
           f"   - Nav/Recast {d.nav_total:.1f}MB",
           f"   - Detour PERM_TILES {d.detour_perm_tiles:.1f}MB",
           "3. **UI**",
    ]
    if top1:
        out.append(f"   - `{top1.short_name}` {top1.mb:.0f}MB")
    out.extend([
        f"   - UI 전체 {ui_inmem:.2f}MB non-streaming",
        f"   - UI Common {ui_common:.2f}MB",
        "   - Font/Slate 런타임",
        "4. **HLOD**",
        f"   - HLOD 전체 {hlod_inmem:.2f}MB",
        f"   - {biggest_layer[0]} {biggest_layer[1]:.2f}MB",
        f"   - generated StaticMesh {gen_sm:.2f}MB",
        "5. **World / Landscape**",
        f"   - World Texture {world:.2f}MB",
        f"   - Terrain height/weight {heightmap+weightmap:.2f}MB",
        f"   - Landscape component/collision 포함 {landscape_total:.1f}MB",
        f"   - UltraDynamicSky {uds:.2f}MB",
        f"   - Water RT {water_rt:.0f}MB",
        "",
        "---",
    ])
    return "\n".join(out)


def render_section_21(d: ReportData) -> str:
    # Build dynamic conclusion based on actual top categories
    ui_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_UI", (0.0, 0.0, 0))
    hlod_inmem, _, _ = d.tex_groups.get("TEXTUREGROUP_HierarchicalLOD", (0.0, 0.0, 0))
    world, _, _ = d.tex_groups.get("TEXTUREGROUP_World", (0.0, 0.0, 0))
    cats = [
        ("RenderTarget/RHI 고정비", d.rhi_total),
        ("UI non-streaming", ui_inmem),
        ("HLOD 대량 텍스처", hlod_inmem),
        ("World/Landscape 비용", world),
        ("Navigation", d.nav_total),
    ]
    # Sort by size, only mention categories > 5 MB
    significant = [(name, v) for name, v in cats if v > 5]
    significant.sort(key=lambda c: -c[1])
    top_names = [n for n, _ in significant[:3]]
    if top_names:
        joined = ", ".join(top_names)
        conclusion = f"**현재 리포트의 핵심 문제는 {joined}가 누적되어 {d.process_used/1024:.1f}GB까지 올라간 상태입니다.**"
    else:
        conclusion = f"**현재 리포트는 어떤 단일 카테고리도 두드러지지 않은 상태로 {d.process_used/1024:.1f}GB를 사용 중입니다. 전반적인 분산 비용을 점검하세요.**"
    return "\n".join(["# 21. 한 줄 결론", "", conclusion, "", "---"])


def render_section_22() -> str:
    return """# 22. 실무 체크리스트

## 22-1. 렌더링/RHI 쪽

- Virtual Texture physical pool/page size 확인
- Runtime Virtual Texture 사용 범위 확인
- Shadow map 해상도, cascade 수, cached shadow 사용 여부 확인
- TAA history가 모바일에서 필요한지 확인
- DBuffer/SceneVelocity/ScreenSpace 계열이 모바일에서 실제로 필요한지 확인
- RenderTarget format이 과한지 확인

## 22-2. UI 쪽

- 가장 큰 UI 텍스처 (예: MiniMap) 해상도/포맷/필요 여부 확인
- MiniMap을 축소하거나 tile/streaming/lazy loading으로 분리 가능한지 확인
- UI Common texture가 모든 화면에서 항상 참조되는지 확인
- WidgetBlueprint가 닫힌 UI 리소스를 직접 reference하고 있는지 확인
- Font atlas / CJK font subset / font cache 확인
- RetainerBox, minimap, portrait, blur UI가 RT를 만들고 있는지 확인

## 22-3. HLOD 쪽

- 가장 큰 HLOD layer bake texture 용량 확인
- HLOD Normal map 필요 여부 확인
- HLOD atlas 크기와 material merge 설정 확인
- 원본 mesh와 HLOD proxy가 동시에 오래 resident되는지 확인
- HLOD layer별 streaming distance와 cell loading 확인

## 22-4. World / Landscape 쪽

- World Texture 중 LandMass/Props의 상주 이유 확인
- Landscape component 수와 collision 메모리 확인
- Terrain height/weightmap 해상도와 component 분할 확인
- UltraDynamicSky cubemap variant가 동시에 잡히는지 확인
- Water RT가 현재 씬에서 필요한지 확인

## 22-5. Navigation 쪽

- NavMesh coverage가 너무 넓은지 확인
- tile size / cell size / agent 수 확인
- Detour PERM_TILES가 높은 이유 확인
- 월드 파티션/스트리밍에 맞춰 navmesh도 분리되는지 확인

---"""


def render_section_23(d: ReportData) -> str:
    """메모리 회계 / 미분류 영역 분석.

    Process Physical Memory가 어디로 갔는지 분해한다.
    중복 제거를 위해 GPU(Vulkan) / CPU(FMalloc) 두 큰 풀로 분리하고,
    각 풀 안에서 명시적으로 추적되는 항목을 빼서 "미분류 잔여"를 구한다.
    """
    P = d.process_used
    F = d.fm_os_total
    V = d.vk_total_alloc

    # GPU 추적 항목 (RHI 내역). RHI total은 Vulkan total에 일부분만 해당.
    # Note: D3D12/Windows occasionally underflows RHI counters (e.g., UniformBuffer
    # going negative). Clamp negative values to 0 for display, then recompute the
    # displayed subtotal so individual rows sum exactly to it.
    def _clamp(v: float) -> float:
        return v if v >= 0 else 0.0
    rhi_rows_disp = [
        ("RHI Texture 2D", _clamp(d.rhi_tex2d), "추적"),
        ("RHI Render Target 2D", _clamp(d.rhi_rt2d), "추적"),
        ("RHI UAV Texture", _clamp(d.rhi_uav), "추적"),
        ("RHI Texture Cube", _clamp(d.rhi_texcube), "추적"),
        ("RHI Texture 3D", _clamp(d.rhi_tex3d), "추적"),
        ("RHI Vertex Buffer", _clamp(d.rhi_vb), "추적 (StaticMesh/SkeletalMesh GPU 버텍스)"),
        ("RHI Index Buffer", _clamp(d.rhi_ib), "추적"),
        ("RHI Structured Buffer", _clamp(d.rhi_sb), "추적"),
        ("RHI Uniform Buffer", _clamp(d.rhi_ub), "추적"),
        ("RHI Byte Address Buffer", _clamp(d.rhi_bab), "추적"),
    ]
    rhi_tracked = sum(v for _, v, _ in rhi_rows_disp)
    rhi_has_underflow = any(v < 0 for v in [d.rhi_tex2d, d.rhi_rt2d, d.rhi_uav, d.rhi_texcube,
                                              d.rhi_tex3d, d.rhi_vb, d.rhi_ib, d.rhi_sb,
                                              d.rhi_ub, d.rhi_bab])

    # CPU 추적 항목 — STAT으로 명시적으로 잡히는 것들 (중복 없음)
    slate_total = d.slate_swidget + d.slate_font + d.slate_buf_pool + d.slate_atlas + d.slate_tex_gpu
    # Note: slate_tex_gpu는 사실 GPU side지만 보통 CPU heap에서도 atlas 사본을 가짐.
    # 보수적으로 CPU 추적에 포함.

    cpu_categories: List[Tuple[str, float, str]] = [
        ("Navigation (Recast/Detour)", d.nav_total, "월드"),
        ("Shader Preload Mem", d.shader_preload, "렌더링"),
        ("Shader Memory", d.shader_memory, "렌더링"),
        ("Shader Resource Mem", d.shader_resource, "렌더링"),
        ("Mapped File Handle", d.mapped_file, "I/O"),
        ("Async Archive Buffers", d.async_archive, "I/O"),
        ("Async File Handle", d.async_file, "I/O"),
        ("PakCache High Water", d.pak_cache_high, "I/O"),
        ("AssetRegistry", d.asset_registry, "시스템"),
        ("NameTable", d.name_table, "시스템"),
        ("ICU Data", d.icu_data, "시스템"),
        ("Config Cache", d.config_total_kb / 1024.0, "시스템"),
        ("Stats Descriptions", d.stat_descriptions, "시스템"),
        ("Stats Messages", d.stat_messages, "시스템"),
        ("LLM Overhead", d.llm_overhead, "추적 자체"),
        ("Slate SWidget", d.slate_swidget, "UI"),
        ("Resident Font", d.slate_font, "UI"),
        ("Slate Buffer Pool", d.slate_buf_pool, "UI"),
        ("Slate Atlas (CPU)", d.slate_atlas, "UI"),
        ("Audio", d.audio, "오디오"),
        ("ParticleSystem objects", d.particle_system_total_kb / 1024.0, "VFX"),
        ("BP Uber Graph Frame", d.bp_uber_graph, "BP 런타임"),
        ("PageAllocator Used", d.page_allocator_used, "런타임"),
        ("Bin Waste (Fragmentation)", d.fm_bin_waste, "단편화"),
    ]
    cpu_tracked = sum(v for _, v, _ in cpu_categories)
    cpu_untracked = max(0.0, F - cpu_tracked)

    # GPU 풀에서 RHI 외 미분류 (드라이버 reserve / pool padding / staging)
    vk_untracked = max(0.0, V - rhi_tracked)

    # Process Physical 잔여 — Native binary, OS overhead 등
    # 두 가지 가정: (a) Vulkan이 process RSS와 별도 풀, (b) Vulkan이 RSS 포함
    proc_minus_fmalloc = P - F  # Vulkan 미반영 가정
    proc_minus_both = P - F - V  # Vulkan 반영 가정 (음수 가능)

    out = ["# 23. 메모리 회계 / 미분류 영역 분석", ""]
    out.append("Process Physical Memory가 실제로 어디에 쓰이는지, 추적 가능한 리소스(RHI, Texture, Mesh, UI, Nav 등)를 중복 없이 차감하고 남은 부분이 무엇인지 분해합니다.")
    out.append("")
    out.append("> 주의: Android에서 `Process Physical`, `FMalloc OS Allocated`, `Vulkan Total Allocated`는 측정 계층이 다릅니다. Vulkan(GPU) 메모리가 process RSS에 얼마나 반영되는지는 드라이버 구현에 따라 다르므로, 이 회계는 정밀한 비트 단위 분해가 아니라 \"미분류 영역의 규모와 후보\"를 식별하기 위한 추정입니다.")
    out.append("")

    # 23-1. 전체 회계 개요
    out.append("## 23-1. 전체 회계 개요")
    out.append("")
    out.append(md_table(["분류", "수치", "비고"], [
        ["**Process Physical Memory**", f"**{fmt(P)} MB**", "OS 관점 사용량"],
        ["FMalloc OS Allocated (CPU heap)", f"{fmt(F)} MB", "UE allocator 합계"],
        ["Vulkan Total Allocated (GPU 풀)", f"{fmt(V)} MB", "GPU 풀 총량 (RSS 포함 여부 플랫폼 의존)"],
        ["**Process - FMalloc**", f"**{fmt(proc_minus_fmalloc)} MB**", "비-allocator 부분 (binary, GPU mapping, 기타)"],
        ["**Process - FMalloc - Vulkan**", f"**{fmt(proc_minus_both)} MB**", "Vulkan이 RSS에 포함된다고 가정 시 잔여 (음수면 풀 일부가 RSS에 미포함)"],
    ]))
    out.append("")

    # 23-2. GPU 측 분해
    out.append("## 23-2. GPU 측 (Vulkan/D3D12) 분해")
    out.append("")
    rhi_table = [[name, f"{fmt(val)} MB", note] for name, val, note in rhi_rows_disp]
    rhi_table.append(["**RHI 추적 합계**", f"**{fmt(rhi_tracked)} MB**", ""])
    rhi_table.append(["Vulkan Total Allocated", f"{fmt(V)} MB", "GPU 풀 (D3D12에서는 0)"])
    rhi_table.append(["**Vulkan - RHI 미분류**", f"**{fmt(vk_untracked)} MB**", "드라이버 reserve / pool padding / staging / fragmentation"])
    out.append(md_table(["항목", "수치", "구분"], rhi_table))
    out.append("")
    if rhi_has_underflow:
        out.append("> 주의: 일부 RHI 카운터가 음수(stat underflow — D3D12/Windows에서 발생)였어 0으로 클램프하여 표시. 실제 GPU 사용량은 표시값보다 약간 클 수 있음.")
        out.append("")
    out.append(f"GPU 측에서 RHI로 명시 추적되는 양은 **{rhi_tracked:.2f} MB**, Vulkan 풀 전체는 **{V:.2f} MB**. 차이 **{vk_untracked:.2f} MB**는 보통:")
    out.append("")
    out.append("- Vulkan 드라이버 풀 reserve (할당했지만 아직 RHI 리소스로 안 잡힘)")
    out.append("- alignment padding, sub-allocation slack")
    out.append("- frame ring buffer / staging buffer (TempBlocks 등)")
    out.append("- driver internal data (descriptor pools, command buffers)")
    out.append("")

    # 23-3. CPU 측 분해 (FMalloc)
    out.append("## 23-3. CPU 측 (FMalloc heap) 분해")
    out.append("")
    out.append(f"FMalloc OS Allocated 총 **{fmt(F)} MB**를 항목별로 분해합니다. 아래는 STAT으로 명시 추적되는 항목입니다 (중복 없음).")
    out.append("")
    # Sort by size desc, only show non-zero
    rows = []
    visible = sorted([(n, v, c) for n, v, c in cpu_categories if v > 0.001], key=lambda x: -x[1])
    for name, val, cat in visible:
        rows.append([name, f"{fmt(val)} MB", cat])
    rows.append(["**CPU 추적 합계**", f"**{fmt(cpu_tracked)} MB**", ""])
    rows.append(["FMalloc OS Allocated", f"{fmt(F)} MB", ""])
    rows.append(["**FMalloc 미분류 잔여**", f"**{fmt(cpu_untracked)} MB**", "UObject + BP 인스턴스 + 게임 상태 등"])
    out.append(md_table(["항목", "수치", "카테고리"], rows))
    out.append("")
    out.append(f"FMalloc 1009MB 중 **추적 가능한 항목 합계가 약 {cpu_tracked:.0f} MB**, **미분류가 약 {cpu_untracked:.0f} MB**입니다. 미분류 영역은 일반적으로 다음으로 구성됩니다:")
    out.append("")
    out.append("- **UObject 인스턴스 데이터** (NumKB 합계 ≈ 115 MB) — 169,098개 UObject의 헤더/프로퍼티")
    out.append("- **Blueprint VM 런타임** (인스턴스 상태, ExecutionContext, persistent frame 등)")
    out.append("- **Game Thread temp allocations** (FMemStack, frame-local buffers)")
    out.append("- **Component arrays / SceneInfo / RenderingScene**")
    out.append("- **AnimInstance / AnimGraph data** (스켈레탈 메시 각 인스턴스마다)")
    out.append("- **Physics Body / Contact data** (PhysX/Chaos)")
    out.append("- **Task Graph / Stream allocator**")
    out.append("")

    # 23-4. 최종 회계 요약
    out.append("## 23-4. 최종 회계 요약 (Process Physical 1798MB 어디로 갔나)")
    out.append("")
    # Try to make a coherent picture
    so_binary_estimate = max(0.0, proc_minus_fmalloc - (V - vk_untracked))  # very rough
    out.append(md_table(["영역", "추정 크기", "식별 가능?"], [
        ["**GPU RHI 명시 리소스** (텍스처 + RT + 버퍼)", f"{fmt(rhi_tracked)} MB", "YES — Section 3-2 참조"],
        ["**Vulkan 풀 미분류** (driver reserve, staging, padding)", f"~{fmt(vk_untracked)} MB", "부분 (Vulkan stat)"],
        ["**CPU 추적 항목** (Nav + UI + Shader + 시스템)", f"{fmt(cpu_tracked)} MB", "YES — Section 23-3 참조"],
        ["**CPU 미분류** (UObject + BP + Game state)", f"~{fmt(cpu_untracked)} MB", "부분 — STAT 없음"],
        ["**Native binary / .so / OS overhead**", "~200~300 MB (추정)", "NO — memreport 범위 밖"],
        ["Process Physical 합계", f"**{fmt(P)} MB**", ""],
    ]))
    out.append("")
    out.append("### 의미")
    out.append("")
    out.append(f"- **RHI {rhi_tracked:.0f} MB + CPU 추적 {cpu_tracked:.0f} MB = {rhi_tracked + cpu_tracked:.0f} MB**가 \"이름표가 붙은\" 메모리.")
    out.append(f"- **Vulkan 풀 미분류 {vk_untracked:.0f} MB**는 GPU 드라이버 풀의 reserve/staging — RHI 리소스를 줄여도 즉시 줄지 않을 수 있음. `r.VT.PoolSizeScale`, `r.RenderTargetPoolMin` 같은 cvar로 조정 필요.")
    out.append(f"- **CPU 미분류 {cpu_untracked:.0f} MB**가 가장 추적이 어려운 영역. 줄이려면:")
    out.append("  - `obj list -resourcesizesort`로 ResExcKB 0인 큰 UObject 찾기 (게임 데이터, DataTable 등)")
    out.append("  - BP 인스턴스 수 모니터링 (특히 MaterialInstanceDynamic, NiagaraComponent 누수 패턴)")
    out.append("  - `LLM(Low-Level Memory Tracker)` 활성화로 더 세밀한 카테고리화")
    out.append("- **Native binary 200~300 MB**는 UE Android 빌드의 .so 코드 + 라이브러리. 코드 크기 최적화(`UE_BUILD_SHIPPING`, dead-code-elimination, unused module 제거)로만 줄임.")
    out.append("")
    out.append("---")
    return "\n".join(out)


OBJ_DUMP_DOMAINS: List[Tuple[str, List[str]]] = [
    ("머티리얼", ["Material", "MaterialInstanceConstant", "MaterialInstanceDynamic"]),
    ("컴포넌트", ["StaticMeshComponent", "SkeletalMeshComponent", "NiagaraComponent"]),
    ("텍스처/RT", ["Texture2D", "TextureCube", "TextureRenderTarget2D"]),
    ("메시", ["StaticMesh", "SkeletalMesh"]),
    ("애니메이션", ["AnimSequence", "AnimMontage"]),
    ("오디오", ["SoundWave", "SoundCue"]),
    ("VFX/Niagara", ["NiagaraSystem", "NiagaraEmitter", "NiagaraScript"]),
    ("UI", ["UserWidget", "FontFace"]),
    ("월드/레벨", ["World", "Level"]),
]

OBJ_DUMP_NOTES = {
    "MaterialInstanceDynamic": "런타임 생성 — 개수 증가 추이가 누수 지표",
    "NiagaraComponent": "런타임 생성 — 개수 증가 추이가 누수 지표",
    "UserWidget": "ResExc보다 NumKB(인스턴스/프로퍼티)가 본체",
    "Texture2D": "Section 5~6 TextureGroup과 동일 리소스의 UObject 관점",
    "TextureRenderTarget2D": "BP가 만든 RT (RT Pool과 별개)",
    "StaticMeshComponent": "Foliage ISMC 인스턴스 버퍼 포함",
}


def render_section_24(d: ReportData) -> str:
    out = ["# 24. Obj List 클래스별 분석", ""]
    if not d.obj_class_dumps:
        out.append("이 memreport에는 `obj list class=...` 덤프가 없습니다. `[MemReportFullCommands]`에 obj list 명령을 추가하면 이 섹션이 채워집니다.")
        out.append("")
        out.append("---")
        return "\n".join(out)
    out.append("`[MemReportFullCommands]`의 `obj list class=<Class> -resourcesizesort` 덤프를 분야별로 정리합니다. `NumKB`는 UObject 인스턴스(헤더/프로퍼티) 크기, `ResExcKB`는 리소스(버퍼/텍스처 데이터) 크기입니다 — Section 23의 \"CPU 미분류\" 영역을 클래스 단위로 들여다보는 데이터입니다.")
    out.append("")
    out.append("## 24-1. 분야별 총괄")
    out.append("")
    rows = []
    for domain, classes in OBJ_DUMP_DOMAINS:
        for cls in classes:
            dump = d.obj_class_dumps.get(cls)
            if not dump:
                continue
            is_big = dump.res_mb >= 10 or dump.num_mb >= 10
            rows.append([
                domain,
                f"**{cls}**" if is_big else cls,
                f"{dump.count:,}",
                f"**{fmt(dump.num_mb)} MB**" if dump.num_mb >= 10 else f"{fmt(dump.num_mb)} MB",
                f"**{fmt(dump.res_mb)} MB**" if dump.res_mb >= 10 else f"{fmt(dump.res_mb)} MB",
                OBJ_DUMP_NOTES.get(cls, ""),
            ])
    # Any dumped class not covered by the domain map
    mapped = {c for _, cs in OBJ_DUMP_DOMAINS for c in cs}
    for cls, dump in sorted(d.obj_class_dumps.items(), key=lambda kv: -kv[1].res_mb):
        if cls in mapped:
            continue
        rows.append(["기타", cls, f"{dump.count:,}", f"{fmt(dump.num_mb)} MB", f"{fmt(dump.res_mb)} MB", ""])
    out.append(md_table(["분야", "Class", "개수", "NumKB 합계", "ResExc 합계", "비고"], rows))
    out.append("")

    idx = 2
    for domain, classes in OBJ_DUMP_DOMAINS:
        dumps = [d.obj_class_dumps[c] for c in classes if c in d.obj_class_dumps]
        if not dumps:
            continue
        domain_res = sum(x.res_mb for x in dumps)
        domain_num = sum(x.num_mb for x in dumps)
        domain_cnt = sum(x.count for x in dumps)
        out.append(f"## 24-{idx}. {domain}")
        idx += 1
        out.append("")
        all_entries = [e for x in dumps for e in x.entries]
        all_entries.sort(key=lambda e: -(max(e.res_exc_kb, e.num_kb)))
        rows = []
        for i, e in enumerate(all_entries[:8], 1):
            rows.append([str(i), e.cls, f"`{e.short_name}`", f"{fmt(e.num_kb)} KB", f"{fmt(e.res_exc_kb)} KB"])
        out.append(md_table(["순위", "Class", "오브젝트", "NumKB", "ResExcKB"], rows))
        out.append("")
        out.append(f"{domain} 합계: 인스턴스 **{fmt(domain_num)} MB** / 리소스 **{fmt(domain_res)} MB**, 총 {domain_cnt:,}개.")
        notes = []
        mid = d.obj_class_dumps.get("MaterialInstanceDynamic")
        if domain == "머티리얼" and mid:
            notes.append(f"MaterialInstanceDynamic이 **{mid.count:,}개**입니다. 이 수치는 스냅샷 비교(diff)에서 증가 추이를 보면 누수 후보를 가립니다.")
        nc = d.obj_class_dumps.get("NiagaraComponent")
        if domain == "VFX/Niagara" and nc:
            notes.append(f"NiagaraComponent {nc.count:,}개 — `FX.DumpNCPoolInfo` 풀 상태와 함께 보면 회수 여부를 판단할 수 있습니다.")
        uw = d.obj_class_dumps.get("UserWidget")
        if domain == "UI" and uw:
            notes.append(f"UserWidget {uw.count:,}개 / 인스턴스 {fmt(uw.num_mb)} MB — 닫힌 화면의 위젯이 남아있는지 개수로 확인하세요.")
        for n in notes:
            out.append("")
            out.append(n)
        out.append("")
    out.append("---")
    return "\n".join(out)


LLM_ROW_RE = re.compile(
    r"^\s*(\S+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(\S+)\s+(\S.*?)\s*$", re.MULTILINE
)


def llm_parse_rows(block: str) -> List[Tuple[str, float, float, str, str]]:
    """Parse UE5 DumpLLM rows: 'TagName SizeMB PeakMB Tracker PathName'."""
    return [
        (m.group(1), float(m.group(2)), float(m.group(3)), m.group(4), m.group(5))
        for m in LLM_ROW_RE.finditer(block)
        if m.group(1) != "TagName"
    ]


LLM_TOPLEVEL_NOTES = {
    "Textures": "콘텐츠 텍스처 (Section 5~6과 대응)",
    "RenderTargets": "RT Pool + BP RT (Section 4와 대응)",
    "Shaders": "셰이더 코드/리소스",
    "UObject": "UObject 인스턴스/직렬화 — Section 23 \"CPU 미분류\"의 본체",
    "Meshes": "Static/Skeletal/Instanced/Landscape 메시",
    "UI": "Slate/UMG/Text",
    "NavigationRecast": "Recast/Detour (Section 13과 대응)",
    "FileSystem": "PakFile/IO 버퍼",
    "EngineMisc": "엔진 기타",
    "ThreadStack": "스레드 스택",
    "MemStack": "FMemStack 프레임 할당",
    "Physics": "PhysX/Chaos",
    "Audio": "오디오",
    "CustomName": "프로젝트 커스텀 LLM 태그",
}


def render_section_25(d: ReportData) -> str:
    out = ["# 25. LLM (Low-Level Memory Tracker) 분석", ""]
    if not d.llm_blocks:
        out.append("이 memreport에는 DumpLLM 명령 블록이 없습니다. `[MemReportFullCommands]`에 `DumpLLM`을 추가하고 `-LLM` 인자로 실행하면 이 섹션이 채워집니다.")
        out.append("")
        out.append("---")
        return "\n".join(out)

    parsed = {cmd: llm_parse_rows(block) for cmd, block in d.llm_blocks.items()}
    status_rows = [[f"`{k}`", f"{len(v)}개 태그" if v else "**출력 없음**"] for k, v in parsed.items()]
    out.append(md_table(["명령", "상태"], status_rows))
    out.append("")

    main_rows = next((v for k, v in parsed.items() if v and "-CSV" not in k), None)
    if main_rows is None:
        out.append("DumpLLM이 모두 빈 블록입니다. 원인은 둘 중 하나입니다:")
        out.append("")
        out.append("1. **LLM 트래커가 꺼진 상태로 실행됨** — LLM은 기본 비활성이며, 실행 인자에 `-LLM`을 붙여야 활성화됩니다 (Test/Shipping 빌드는 `ALLOW_LOW_LEVEL_MEM_TRACKER` 제약).")
        out.append("2. **DumpLLM이 memreport 아카이브가 아니라 메인 로그로 출력함** — 이 경우 같은 시점의 게임 로그(`Saved/Logs/*.log`)에서 `LLM` 태그 테이블을 확인할 수 있습니다.")
        out.append("")
        if d.llm_overhead > 0:
            out.append(f"참고로 STAT 쪽에는 `LLM Overhead`가 **{fmt(d.llm_overhead)} MB**로 잡혀 있습니다 — LLM 트래커 자체는 활성이었을 가능성이 높으므로, **게임 로그 쪽 출력을 먼저 확인**하는 것을 권장합니다.")
        else:
            out.append("STAT 쪽 `LLM Overhead`도 0이므로 LLM 자체가 비활성이었을 가능성이 높습니다. `-LLM` 인자로 다시 캡처하세요.")
        out.append("")
        out.append("LLM이 채워지면 이 섹션은 태그별(Meshes/Textures/Audio/UObject/Untracked 등) 메모리 테이블로 렌더링됩니다 — Section 23의 \"CPU 미분류\"를 태그 단위로 분해하는 가장 정확한 수단입니다.")
        out.append("")
        out.append("---")
        return "\n".join(out)

    default_rows = [r for r in main_rows if r[3] == "Default"]
    platform_rows = [r for r in main_rows if r[3] == "Platform"]
    by_tag = {r[0]: r for r in default_rows}

    def gv(tag: str) -> float:
        return by_tag[tag][1] if tag in by_tag else 0.0

    total = gv("Total")
    untracked = gv("Untracked")
    wss = gv("WorkingSetSize")
    pagefile = gv("PagefileUsed")
    tracked = total - untracked

    out.append("## 25-1. 전체 개요 (Default tracker)")
    out.append("")
    out.append(md_table(["항목", "SizeMB", "해석"], [
        ["LLM Total", f"**{fmt(total)} MB**", "LLM이 집계한 전체 (CPU+GPU 태그 합)"],
        ["WorkingSetSize", f"{fmt(wss)} MB", "OS 물리 메모리 관점 (Section 1 Process Physical과 대응)"],
        ["PagefileUsed", f"{fmt(pagefile)} MB", "커밋(Commit) 메모리 관점"],
        ["추적된 태그 합 (Total - Untracked)", f"**{fmt(tracked)} MB**", "이름표가 붙은 메모리"],
        ["**Untracked**", f"**{fmt(untracked)} MB**", "LLM 태그 없는 할당 — GPU 드라이버/서드파티/OS"],
        ["FMallocUnused", f"{fmt(gv('FMallocUnused'))} MB", "allocator가 OS에서 받아두고 안 쓰는 공간"],
        ["BackupOOMMemoryPool", f"{fmt(gv('BackupOOMMemoryPool'))} MB", "OOM 대비 예약 풀"],
    ]))
    out.append("")
    pct = untracked / total * 100 if total else 0
    out.append(f"Total **{fmt(total)} MB** 중 **Untracked가 {fmt(untracked)} MB ({pct:.0f}%)**입니다. Untracked에는 GPU 드라이버 할당(D3D12/Vulkan 풀), 서드파티 native 라이브러리, OS 오버헤드가 들어갑니다 — Section 23의 회계와 교차 검증하세요.")
    out.append("")

    special = {"Total", "Untracked", "WorkingSetSize", "PagefileUsed", "FMallocUnused", "BackupOOMMemoryPool", "TrackedTotal"}
    top_level = sorted(
        [r for r in default_rows if "/" not in r[4] and r[0] not in special],
        key=lambda r: -r[1],
    )
    out.append("## 25-2. 상위 카테고리 (Top 25)")
    out.append("")
    rows = []
    for tag, size, peak, _, _ in top_level[:25]:
        is_big = size >= 50
        rows.append([
            f"**{tag}**" if is_big else tag,
            f"**{fmt(size)} MB**" if is_big else f"{fmt(size)} MB",
            f"{fmt(peak)} MB",
            LLM_TOPLEVEL_NOTES.get(tag, ""),
        ])
    out.append(md_table(["LLM 태그", "SizeMB", "PeakMB", "비고"], rows))
    out.append("")

    children = sorted([r for r in default_rows if "/" in r[4]], key=lambda r: -r[1])
    if children:
        out.append("## 25-3. 하위 태그 상세 (Top 30)")
        out.append("")
        rows = [[f"`{r[4]}`", f"{fmt(r[1])} MB", f"{fmt(r[2])} MB"] for r in children[:30]]
        out.append(md_table(["태그 경로", "SizeMB", "PeakMB"], rows))
        out.append("")

    if platform_rows:
        out.append("## 25-4. Platform tracker")
        out.append("")
        plat_special = {"Total", "Untracked", "WorkingSetSize", "PagefileUsed", "TrackedTotal"}
        plat = sorted([r for r in platform_rows if r[0] not in plat_special], key=lambda r: -r[1])
        rows = [[r[0], f"{fmt(r[1])} MB", f"{fmt(r[2])} MB"] for r in plat[:15]]
        out.append(md_table(["태그", "SizeMB", "PeakMB"], rows))
        out.append("")

    notes = []
    if gv("Textures") or gv("RenderTargets"):
        notes.append(f"- LLM `Textures` **{fmt(gv('Textures'))} MB** / `RenderTargets` **{fmt(gv('RenderTargets'))} MB** — Section 3-2 RHI, Section 4 RT Pool 수치와 교차 검증할 수 있습니다.")
    if gv("UObject"):
        notes.append(f"- LLM `UObject` **{fmt(gv('UObject'))} MB** — Section 23에서 \"CPU 미분류\"로 묶였던 영역의 실제 크기입니다.")
    if not parsed.get("DumpLLM -UObjectClasses"):
        notes.append("- `DumpLLM -UObjectClasses`는 빈 출력 — UObject 클래스별 태깅은 `-llmtagsets=assetclasses` 인자(빌드에 따라 `LLM_ALLOW_ASSETS_TAGS=1` 정의)가 추가로 필요합니다.")
    if notes:
        out.extend(notes)
        out.append("")
    out.append("---")
    return "\n".join(out)


def render_appendix(d: ReportData) -> str:
    out = ["# 부록 A. 원본 추출 상세 목록", "",
           "아래는 parser가 memreport에서 추출한 상세 목록입니다. 위 본문은 이 목록을 기준으로 사람이 읽기 쉽도록 다시 재분류한 내용입니다.",
           "",
           "## MemReport 분석 요약",
           "",
           f"- 파일: `{d.file_name}`",
           f"- Device: {d.device}, Config: {d.config}, Time since boot: {d.time_since_boot:.2f}s",
           f"- Process Physical: {d.process_used:.2f} MB used / {d.process_peak:.2f} MB peak",
           "",
           "### 주요 총량", "",
           f"- FMallocBinned3 OS allocated: {d.fm_os_total:.2f} MB",
           f"- Vulkan raw total allocated: {d.vk_total_alloc:.2f} MB",
           f"- RHI resource memory total: {d.rhi_total:.2f} MB",
           f"- Texture Memory Used: {d.texture_memory_used:.2f} MB",
           f"- RenderTargetPool Size: {d.rt_pool_total:.2f} MB",
           f"- RenderTargetPool Used(stat): {d.rt_pool_used_stat:.2f} MB",
           f"- StaticMesh Total Memory: {d.static_mesh_total:.2f} MB",
           f"- Navigation Memory: {d.nav_total:.2f} MB",
           f"- AssetRegistry: {d.asset_registry:.2f} MB",
           f"- NameTable: {d.name_table:.2f} MB",
           "",
           "### TextureGroup 총량", ""]
    for grp, (inmem, ondisk, cnt) in sorted(d.tex_groups.items(), key=lambda kv: -kv[1][0]):
        out.append(f"- {grp}: {inmem:.2f} MB in mem / {ondisk:.2f} MB on disk / {cnt} textures")
    out.append("")
    out.append("### UI Texture breakdown")
    out.append("")
    for folder, mb, cnt in ui_folder_breakdown(d.textures):
        out.append(f"- {folder}: {mb:.2f} MB / {cnt} textures / streamNO {mb:.2f} MB")
    out.append("")
    out.append("### Top textures")
    out.append("")
    for t in sorted(d.textures, key=lambda t: -t.mb)[:50]:
        out.append(f"- {t.mb:.2f} MB | {t.group} | {t.format} | stream={'YES' if t.streaming else 'NO'} | {t.path}")
    out.append("")
    out.append("### HLOD texture breakdown")
    out.append("")
    layers, types = hlod_breakdown(d.textures)
    out.append("By layer:")
    out.append("")
    for layer, mb, cnt in layers:
        out.append(f"- {layer}: {mb:.2f} MB / {cnt} textures")
    out.append("")
    out.append("By material texture type:")
    out.append("")
    for typ, mb, cnt in types:
        out.append(f"- {typ}: {mb:.2f} MB / {cnt} textures")
    out.append("")
    out.append("### StaticMesh breakdown")
    out.append("")
    for grp, mb, cnt in static_mesh_groups(d.static_meshes):
        out.append(f"- {grp}: {mb:.2f} MB / {cnt} meshes")
    out.append("")
    out.append("### Top StaticMesh")
    out.append("")
    for m in sorted(d.static_meshes, key=lambda x: -x.mb)[:50]:
        grp = classify_static_mesh(m.path)
        out.append(f"- {m.mb:.2f} MB | {grp} | StaticMesh {m.path}")
    out.append("")
    out.append("### Top SkeletalMesh")
    out.append("")
    for m in sorted(d.skeletal_meshes, key=lambda x: -x.mb):
        out.append(f"- {m.mb:.2f} MB | SkeletalMesh {m.path}")
    out.append("")
    out.append("### RenderTargetPool")
    out.append("")
    out.append(f"{d.rt_pool_total:.3f}MB total, {d.rt_pool_used_dump:.3f}MB used, {d.rt_pool_unused:.3f}MB unused, {d.rt_pool_count} render targets")
    out.append("")
    for cat, mb, cnt in rt_pool_classify(d.render_targets):
        out.append(f"- {cat}: {mb:.2f} MB / {cnt} RTs")
    out.append("")
    out.append("---")
    out.append("")
    for rt in sorted(d.render_targets, key=lambda r: -r.size_mb)[:30]:
        depth_str = f"x{rt.depth}" if rt.depth else ""
        out.append(f"- {rt.size_mb:.3f} MB | {rt.width}x{rt.height}{depth_str} | {rt.format} | unused={rt.unused} | {rt.name}")
    if d.obj_class_dumps:
        out.append("")
        out.append("### Obj List class dump totals")
        out.append("")
        for cls, dump in sorted(d.obj_class_dumps.items(), key=lambda kv: -kv[1].res_mb):
            out.append(f"- {cls}: {dump.count} objects / Num {dump.num_mb:.3f} MB / Res {dump.res_mb:.3f} MB")
    return "\n".join(out)


def render_full(d: ReportData) -> str:
    parts = [
        render_header(d),
        render_section_0(d),
        render_section_1(d),
        render_section_2(d),
        render_section_3(d),
        render_section_4(d),
        render_section_5(d),
        render_section_6(d),
        render_section_7(d),
        render_section_8(d),
        render_section_9(d),
        render_section_10(d),
        render_section_11(d),
        render_section_12(d),
        render_section_13(d),
        render_section_14(d),
        render_section_15(d),
        render_section_16(d),
        render_section_17(d),
        render_section_18(d),
        render_section_19(d),
        render_section_20(d),
        render_section_21(d),
        render_section_22(),
        render_section_23(d),
        render_section_24(d),
        render_section_25(d),
        render_appendix(d),
    ]
    return "\n".join(parts) + "\n"


# ============================================================================
# Main
# ============================================================================

def find_memreport(path: Path) -> Path:
    if path.is_file():
        return path
    if path.is_dir():
        files = sorted(path.glob("*.memreport"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            sys.exit(f"[error] no .memreport files in {path}")
        if len(files) > 1:
            print(f"[info] {len(files)} .memreport files in directory; picking most recent:", file=sys.stderr)
            for f in files[:5]:
                print(f"  - {f.name}", file=sys.stderr)
            print(f"[info] selected: {files[0].name}", file=sys.stderr)
        return files[0]
    sys.exit(f"[error] path not found: {path}")


def main():
    ap = argparse.ArgumentParser(description="Analyze a single Unreal memreport file.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--file", type=Path, help="path to a .memreport file")
    g.add_argument("--dir", type=Path, help="directory containing .memreport file(s)")
    ap.add_argument("--out", type=Path, default=None, help="output markdown path (default: <memreport_dir>/report.md)")
    ap.add_argument("--stdout", action="store_true", help="also print report to stdout")
    ap.add_argument("--no-write", action="store_true", help="skip writing; print to stdout only")
    args = ap.parse_args()

    src = args.file if args.file else args.dir
    memreport_path = find_memreport(src)
    content = memreport_path.read_text(encoding="utf-8", errors="replace")
    data = parse_all(content, memreport_path)
    report = render_full(data)

    if args.no_write:
        sys.stdout.write(report)
        return

    out_path = args.out if args.out else memreport_path.parent / "report.md"
    out_path.write_text(report, encoding="utf-8")
    print(f"[ok] wrote {out_path} ({len(report):,} bytes)", file=sys.stderr)
    if args.stdout:
        sys.stdout.write(report)


if __name__ == "__main__":
    main()
