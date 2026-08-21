"""Legacy-backed OSM PBF building extraction for Stage 1 runtime intake."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


CommandRunner = Callable[[tuple[str, ...], Path], str]


@dataclass(frozen=True)
class OsmPbfFeatures:
    features: tuple[dict, ...]
    lineage: dict[str, str]


def subprocess_runner(command: tuple[str, ...], workdir: Path) -> str:
    result = subprocess.run(list(command), cwd=workdir, check=True, capture_output=True, text=True)
    with (workdir / "osmium_runtime.log").open("a", encoding="utf-8") as stream:
        stream.write("argv=" + json.dumps(command) + "\nstdout=" + result.stdout + "\nstderr=" + result.stderr + "\n")
    return result.stdout


def load_osm_pbf_buildings(source: Path, *, workdir: Path, runner: CommandRunner = subprocess_runner) -> OsmPbfFeatures:
    """Reuse the legacy osmium tags-filter/export path; never decode PBF as text."""
    workdir.mkdir(parents=True, exist_ok=True)
    filtered = workdir / "osm_buildings.osm.pbf"
    exported = workdir / "osm_buildings.geojsonseq"
    runner(("osmium", "tags-filter", str(source), "w/building", "-o", str(filtered), "--overwrite"), workdir)
    runner(("osmium", "export", str(filtered), "-f", "geojsonseq", "--add-unique-id", "type_id", "-o", str(exported), "--overwrite"), workdir)
    rows = [json.loads(line) for line in exported.read_text(encoding="utf-8").splitlines() if line.strip()]
    version = runner(("osmium", "--version"), workdir).splitlines()[0]
    return OsmPbfFeatures(tuple(rows), {"source_type": "OSM_PBF", "adapter": "osmium_tags_filter_export", "tool_version": version})
