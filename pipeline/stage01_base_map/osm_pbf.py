"""Legacy-backed OSM PBF building extraction for Stage 1 runtime intake."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable


CommandRunner = Callable[[tuple[str, ...], Path], str]


@dataclass(frozen=True)
class OsmPbfFeatures:
    features: Iterable[dict]
    lineage: dict[str, str]


def subprocess_runner(command: tuple[str, ...], workdir: Path) -> str:
    result = subprocess.run(list(command), cwd=workdir, check=True, capture_output=True, text=True)
    with (workdir / "osmium_runtime.log").open("a", encoding="utf-8") as stream:
        stream.write("argv=" + json.dumps(command) + "\nstdout=" + result.stdout + "\nstderr=" + result.stderr + "\n")
    return result.stdout


def load_osm_pbf_buildings(source: Path, *, workdir: Path, runner: CommandRunner = subprocess_runner,
                           bbox: tuple[float, float, float, float] | None = None,
                           streaming: bool = False) -> OsmPbfFeatures:
    """Reuse the legacy osmium tags-filter/export path; never decode PBF as text."""
    workdir.mkdir(parents=True, exist_ok=True)
    filtered = workdir / "osm_buildings.osm.pbf"
    exported = workdir / "osm_buildings.geojsonseq"
    input_source = source
    if bbox is not None:
        west, south, east, north = bbox
        if west >= east or south >= north:
            raise ValueError("INVALID_OSM_EXTRACTION_BBOX")
        extracted = workdir / "osm_bbox.osm.pbf"
        runner(("osmium", "extract", "-b", f"{west},{south},{east},{north}", str(source), "-o", str(extracted), "--overwrite"), workdir)
        input_source = extracted
    runner(("osmium", "tags-filter", str(input_source), "w/building", "-o", str(filtered), "--overwrite"), workdir)
    runner(("osmium", "export", str(filtered), "-f", "geojsonseq", "--add-unique-id", "type_id", "-o", str(exported), "--overwrite"), workdir)
    def rows() -> Iterable[dict]:
        with exported.open(encoding="utf-8") as stream:
            for line in stream:
                payload = line.lstrip("\x1e").strip()
                if payload:
                    yield json.loads(payload)
    features: Iterable[dict] = rows() if streaming else tuple(rows())
    version = runner(("osmium", "--version"), workdir).splitlines()[0]
    return OsmPbfFeatures(features, {"source_type": "OSM_PBF", "adapter": "osmium_bbox_extract_tags_filter_export" if bbox is not None else "osmium_tags_filter_export", "tool_version": version,
                                     "feature_materialization": "STREAMING_NDJSON" if streaming else "TUPLE"})
