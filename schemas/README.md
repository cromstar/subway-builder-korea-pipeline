# Schemas

`city.schema.json` defines the Stage 0 city-config shape. Cross-field geographic and path checks are enforced by `pipeline.stage00_config.validate`.

`stage01_production_build.schema.json` records the Stage 1 production-build
declaration envelope. Cross-field strategy, source-role, portability, and
manual-override checks are enforced by `pipeline.stage01_base_map.validate`.
