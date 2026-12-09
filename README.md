# geotech-hub
Marimohub + PostGIS for managing geotechnical data: boreholes, CPTs, ground models, geotech design models, etc.

```
geotech-hub/
├── README.md
├── compose.yaml         # marimohub + postgis
├── .env.example
├── db/
│   ├── schema.sql       # generated
│   ├── migrations/      # 001_init.sql, 002_sonderingen.sql …
│   └── seed/            # script that populates a dev database from a publicly published dataset. DuckLake for now.
├── docs/
│   ├── agents/          # agent-specific notes
│   └── site/            # GitHub Pages: overview, schema & notebook docs
├── notebooks/           # git-synced into marimohub
└── ops/
    └── backup.sh        # pg_dump → R2
```
