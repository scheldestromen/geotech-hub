# geotech database schema

Generated from `db/schema.sql` by `docs/scripts/bedrock_schema_diagram.py`. Run that script again after changing the schema; don't edit this file by hand. The same diagram, with tables that open to show their columns, is in `site/geotech-database-schema.html`.

Each table sits under the table it depends on. The shorthand has only the tables; the verbose diagram adds every column.

## Shorthand

```
source · original files: ingested, API requests & responses
└── ■ file

gi · ground investigation
├── ■ dike_chainage
└── ■ location
    └── ■ cpt
        ├── ■ cpt_measurement
        └── □ cpt_sensors (view)

egm · engineering geological model
├── ■ cpt_groundwater_level
│   └── ■ cpt_groundwater_level_adoption
└── ■ cpt_soil_classification
    ├── ■ cpt_soil_classification_adoption
    └── ■ cpt_soil_classification_layer

lookup tables
    egm   cpt_groundwater_level_method
          cpt_soil_classification_method · soil_name

■ table   □ view   indented = child
```

## Verbose

```
source · original files: ingested, API requests & responses
│
└── ■ file
          PK      sha256
                  content · media_type · format · name · stored_at

gi · ground investigation
│
├── ■ dike_chainage
│         PK      dike_chainage_id
│                 reference_line_id · dijkpaal · distance_to_ref
│
└── ■ location
    │     PK      location_id
    │     UQ      bro_id
    │     FK      source_sha256 → source.file
    │     FK      dike_chainage_id → dike_chainage
    │             object_id_accountable_party · x · y · z
    │             final_depth · lon · lat
    │
    └── ■ cpt
        │     PK      cpt_id
        │     FK UQ   location_id → location
        │             predrilled_depth
        │
        ├── ■ cpt_measurement
        │         PK FK   cpt_id → cpt
        │         PK      elevation
        │                 penetration_length · elapsed_time
        │                 inclination_resultant · inclination_x
        │                 inclination_y · inclination_ew
        │                 inclination_ns · cone_resistance
        │                 local_friction · pore_pressure_u1
        │                 pore_pressure_u2 · magnetic_field_strength_x
        │                 magnetic_field_strength_y
        │                 magnetic_field_strength_z · friction_ratio
        │                 pore_ratio · corrected_cone_resistance
        │                 net_cone_resistance
        │
        └── □ cpt_sensors (view)
                  from    cpt_measurement · cpt
                          cpt_id · location_id · sensors

egm · engineering geological model
│
├── ■ cpt_groundwater_level
│   │     PK      cpt_groundwater_level_id
│   │     FK      cpt_id → gi.cpt
│   │     FK ▾    method → cpt_groundwater_level_method
│   │     FK      based_on_id → cpt_groundwater_level
│   │             tool · tool_version · responsible · interpreted_by
│   │             interpreted_at · method_record · note
│   │             groundwater_level
│   │
│   └── ■ cpt_groundwater_level_adoption
│             PK FK   cpt_groundwater_level_id → cpt_groundwater_level
│             PK      adopted_at
│                     responsible · adopted_by · note
│
└── ■ cpt_soil_classification
    │     PK      cpt_soil_classification_id
    │     FK      cpt_id → gi.cpt
    │     FK ▾    method → cpt_soil_classification_method
    │     FK      based_on_id → cpt_soil_classification
    │             tool · tool_version · responsible · interpreted_by
    │             interpreted_at · method_record · note
    │
    ├── ■ cpt_soil_classification_adoption
    │         PK FK   cpt_soil_classification_id
    │                 → cpt_soil_classification
    │         PK      adopted_at
    │                 responsible · adopted_by · note
    │
    └── ■ cpt_soil_classification_layer
              PK FK   cpt_soil_classification_id
                      → cpt_soil_classification
              PK      top_elevation
              FK ▾    soil_name → soil_name
                      bottom_elevation

egm · lookup tables
│
├── ■ cpt_groundwater_level_method
│         PK      method
│                 label
│         rows    cptu_hydrostatic_fit · manual
│
├── ■ cpt_soil_classification_method
│         PK      method
│                 label
│         rows    robertson · machineLearning · manual
│
└── ■ soil_name
          PK      soil_name
                  label
          rows    grind · zand · silt · klei · veen · … (14)

■        a table; its columns are listed under its name
□        a view: a saved query with no rows of its own
PK       primary key: together these columns identify a row
UQ       this column never repeats (not the row's identity)
FK  →    foreign key to the named table
FK ▾ →   foreign key to a lookup table
→ gi.x   the table is in another schema (here gi)
from     what a view reads
rows     what a lookup table holds
```
