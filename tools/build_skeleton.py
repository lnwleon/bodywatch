"""Builds the compact skeleton pack for the 3D body.

The BodyParts3D 4.0 atlas shipped with the human-atlas viewer (CC BY 4.0,
see models/ATTRIBUTION.md) already describes the skin and the heart in two
chunks; its skeleton lives in seven other chunks. This tool reads the
manifest, downloads only the chunks that contain skeletal parts (cached
outside the project), extracts every skeletal mesh, merges them into one
indexed mesh and writes:

    web/models/skeleton.json     one-part manifest (same shape as atlas.json)
    web/models/skeleton-0.bin    float32 positions, int16 normals, uint32 indices

Run from anywhere:

    python tools/build_skeleton.py

Nothing is downloaded by the app at runtime, and the full atlas is never
shipped. Re-running reuses the cache unless the source chunks are missing.
"""

from __future__ import annotations

import array
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(errors="replace")

PROJECT = Path(__file__).resolve().parent.parent
MODELS = PROJECT / "web" / "models"
CACHE = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
         / "BodyWatch" / "build-cache" / "atlas")
SOURCE = "https://raw.githubusercontent.com/ashemag/human-atlas/main/public/models/"
SOURCE_LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def download_chunk(index: int, expected: int) -> Path:
    """Return a local path holding chunk `index` of the upstream atlas."""
    local = MODELS / f"body-{index}.bin"
    if local.exists() and local.stat().st_size == expected:
        return local
    cached = CACHE / f"body-{index}.bin"
    if cached.exists() and cached.stat().st_size == expected:
        return cached
    CACHE.mkdir(parents=True, exist_ok=True)
    url = SOURCE + f"body-{index}.bin"
    print(f"  downloading chunk {index} ({expected / 1048576:.1f} MB) …", flush=True)
    tmp = cached.with_suffix(".part")
    req = urllib.request.Request(url, headers={"User-Agent": "BodyWatch-build/1.0"})
    with urllib.request.urlopen(req, timeout=180) as res, open(tmp, "wb") as out:
        while True:
            block = res.read(1 << 20)
            if not block:
                break
            out.write(block)
    if tmp.stat().st_size != expected:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"chunk {index}: got {tmp.stat().st_size if tmp.exists() else 0} bytes, expected {expected}")
    tmp.replace(cached)
    return cached


def read_arrays(buf: bytes, part: dict) -> tuple[array.array, array.array, array.array]:
    vc, ic = part["vertexCount"], part["indexCount"]
    pos_at, nrm_at, idx_at = part["positions"], part["normals"], part["indices"]
    if pos_at % 4 or nrm_at % 2 or idx_at % 4:
        raise SystemExit(f"{part['id']}: unaligned offsets")
    if pos_at + vc * 12 > len(buf) or nrm_at + vc * 6 > len(buf) or idx_at + ic * 4 > len(buf):
        raise SystemExit(f"{part['id']}: offsets outside chunk {part['chunk']}")
    pos = array.array("f")
    pos.frombytes(buf[pos_at:pos_at + vc * 12])
    nrm = array.array("h")
    nrm.frombytes(buf[nrm_at:nrm_at + vc * 6])
    idx = array.array("I")
    idx.frombytes(buf[idx_at:idx_at + ic * 4])
    if sys.byteorder != "little":          # the pack is little-endian
        pos.byteswap(); nrm.byteswap(); idx.byteswap()
    return pos, nrm, idx


def lower_end(part: dict) -> list[float]:
    """Midpoint of a bone's lower (toward the hand) end."""
    lo, hi = part["bounds"]
    return [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2]


def main() -> None:
    atlas_path = MODELS / "atlas.json"
    if not atlas_path.exists():
        raise SystemExit("web/models/atlas.json is missing")
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    parts = [p for p in atlas["parts"] if p.get("system") == "skeletal"]
    if not parts:
        raise SystemExit("the atlas manifest has no skeletal parts")
    chunks = atlas["chunks"]

    # wrist anchor: the lower ends of the left radius and ulna (model metres)
    wrist_parts = [p for p in parts if p.get("name") in ("Left radius", "Left ulna")]
    if wrist_parts:
        ends = [lower_end(p) for p in wrist_parts]
        wrist = [round(sum(e[k] for e in ends) / len(ends), 4) for k in range(3)]
    else:
        wrist = [0.25, 0.885, -0.01]

    indices = sorted({p["chunk"] for p in parts})
    print(f"skeleton: {len(parts)} parts in chunks {indices}")
    buffers: dict[int, bytes] = {}
    for index in indices:
        buffers[index] = download_chunk(index, chunks[index]["bytes"]).read_bytes()

    pos_all = array.array("f")
    nrm_all = array.array("h")
    idx_all = array.array("I")
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    voffset = 0
    for part in sorted(parts, key=lambda p: p["id"]):
        pos, nrm, idx = read_arrays(buffers[part["chunk"]], part)
        if len(pos) != part["vertexCount"] * 3 or len(nrm) != part["vertexCount"] * 3 or len(idx) != part["indexCount"]:
            raise SystemExit(f"{part['id']}: array length mismatch")
        plo, phi = part["bounds"]
        for k in range(3):
            lo[k] = min(lo[k], plo[k])
            hi[k] = max(hi[k], phi[k])
        pos_all.extend(pos)
        nrm_all.extend(nrm)
        idx_all.extend(i + voffset for i in idx)
        voffset += part["vertexCount"]

    # same layout as the upstream chunks: positions, normals, indices, 4-byte aligned
    blob = pos_all.tobytes()
    normals_at = len(blob)
    blob += nrm_all.tobytes()
    blob += b"\0" * ((-len(blob)) % 4)
    indices_at = len(blob)
    blob += idx_all.tobytes()
    blob += b"\0" * ((-len(blob)) % 4)

    out_bin = MODELS / "skeleton-0.bin"
    out_bin.write_bytes(blob)
    manifest = {
        "version": 1,
        "name": "skeleton",
        "source": "BodyParts3D 4.0",
        "license": "CC BY 4.0",
        "licenseUrl": SOURCE_LICENSE,
        "attribution": ("BodyParts3D, (c) The Database Center for Life Science, CC BY 4.0. "
                        "Skeletal subset of the human-atlas packed chunks; see models/ATTRIBUTION.md."),
        "derivedFrom": "human-atlas public/models body-*.bin (chunks " + ", ".join(map(str, indices)) + ")",
        "partCount": len(parts),
        "triangles": len(idx_all) // 3,
        "parts": [{
            "id": "skeleton", "name": "skeleton", "chunk": 0,
            "positions": 0, "normals": normals_at, "indices": indices_at,
            "vertexCount": voffset, "indexCount": len(idx_all),
            "bounds": [lo, hi],
        }],
        "chunks": [{"url": "/models/skeleton-0.bin", "bytes": len(blob)}],
        "anchors": {"leftWrist": wrist},
    }
    out_json = MODELS / "skeleton.json"
    out_json.write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    print(f"wrote {out_bin.relative_to(PROJECT)}: {len(blob) / 1048576:.2f} MB, "
          f"{voffset:,} vertices, {len(idx_all) // 3:,} triangles")
    print(f"wrote {out_json.relative_to(PROJECT)}: {len(parts)} parts, wrist anchor {wrist}")
    print(f"bounds y {lo[1]:.3f}..{hi[1]:.3f}, x {lo[0]:.3f}..{hi[0]:.3f}")


if __name__ == "__main__":
    main()
