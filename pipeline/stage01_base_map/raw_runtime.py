"""Generic raw-OSM runtime inputs for Stage 1 production."""
from __future__ import annotations
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

CommandRunner = Callable[[tuple[str, ...], Path], str]

@dataclass(frozen=True)
class Stage1RuntimeInputs:
    roads: Path
    water: Path
    parks: Path
    labels: Path
    bilingual_mapping: Path | None

def build_osm_runtime_inputs(*, osm_pbf: Path, bbox: tuple[float,float,float,float], workdir: Path,
                             runner: CommandRunner) -> Stage1RuntimeInputs:
    """Derive renderer inputs from raw OSM; no city-specific artifacts."""
    west,south,east,north=bbox
    if west>=east or south>=north: raise ValueError("INVALID_OSM_EXTRACTION_BBOX")
    workdir.mkdir(parents=True, exist_ok=True)
    clipped=workdir/'city.osm.pbf'
    runner(('osmium','extract','-b',f'{west},{south},{east},{north}',str(osm_pbf),'-o',str(clipped),'--overwrite'),workdir)
    outputs={}
    specs={
        'roads':('w/highway','--geometry-types=linestring'),
        # Keep every water representation accepted by ``normalize_water``;
        # otherwise a source depth on a landuse/water feature would be lost
        # before generic depth finalization can inspect it.
        'water':(('wr/natural=water','wr/landuse=water','wr/landuse=reservoir','wr/water'),'--geometry-types=polygon'),
        'parks':('wr/leisure=park','--geometry-types=polygon'),
        'labels':('n/place=city,borough,county,town,suburb,quarter,village,neighbourhood,hamlet','--geometry-types=point'),
    }
    for name,(selector,geometry) in specs.items():
        filtered=workdir/f'{name}.osm.pbf'; output=workdir/f'{name}.json'
        selectors = (selector,) if isinstance(selector, str) else selector
        runner(('osmium','tags-filter',str(clipped),*selectors,'-o',str(filtered),'--overwrite'),workdir)
        runner(('osmium','export',str(filtered),'-f','geojson','--add-unique-id','type_id',geometry,'-o',str(output),'--overwrite'),workdir)
        data=json.loads(output.read_text(encoding='utf-8'))
        for feature in data.get('features',[]):
            props=feature.setdefault('properties',{})
            props.setdefault('stable_id',str(feature.get('id',props.get('@id',''))))
            if name=='roads':
                highway=str(props.get('highway',''))
                props['roadClass']='highway' if highway in {'motorway','trunk'} else 'major' if highway in {'primary','secondary'} else 'minor'
                props['structure']='bridge' if props.get('bridge') else 'tunnel' if props.get('tunnel') else 'normal'
        output.write_text(json.dumps(data,ensure_ascii=False,sort_keys=True),encoding='utf-8')
        outputs[name]=output
    return Stage1RuntimeInputs(outputs['roads'],outputs['water'],outputs['parks'],outputs['labels'],None)
