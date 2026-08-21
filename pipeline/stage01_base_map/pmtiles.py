"""Legacy tippecanoe/pmtiles command contracts; commands are externally executed."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping


def tippecanoe_command(*, output: Path, layers: Mapping[str, Path], name: str, minimum_zoom: int = 0, maximum_zoom: int = 15) -> tuple[str, ...]:
    command = ["tippecanoe", "-o", str(output), f"-Z{minimum_zoom}", f"-z{maximum_zoom}", "--force", "--no-tile-size-limit", "--name", name]
    for layer, path in sorted(layers.items()):
        command.extend(["-L", f"{layer}:{path}"])
    return tuple(command)


def pmtiles_convert_command(source: Path, output: Path) -> tuple[str, ...]:
    return ("pmtiles", "convert", str(source), str(output))


def foundation_command(*, output: Path, source: Path, name: str, minimum_zoom: int, maximum_zoom: int = 15) -> tuple[str, ...]:
    return tippecanoe_command(output=output, layers={"foundations": source}, name=name, minimum_zoom=minimum_zoom, maximum_zoom=maximum_zoom)
