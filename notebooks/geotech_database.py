# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "marimo",
#     "polars",
#     "psycopg2-binary>=2.9",
#     "sqlalchemy>=2",
# ]
# ///

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import sqlalchemy

    return mo, sqlalchemy


@app.cell
def _(mo):
    mo.md("""
    # The geotech database

    The tables in the `source`, `gi` and `egm` schemas, and the PostGIS version they run on.
    """)
    return


@app.cell
def _(sqlalchemy):
    # marimohub's Postgres integration sets PGHOST, PGPORT, PGDATABASE, PGUSER
    # and PGPASSWORD in the session, and libpq reads them.
    geotech_database = sqlalchemy.create_engine("postgresql+psycopg2://")
    return (geotech_database,)


@app.cell
def _(geotech_database, mo):
    _df = mo.sql(
        """
        SELECT postgis_full_version() AS postgis_version
        """,
        engine=geotech_database,
    )
    return


@app.cell
def _(geotech_database, mo):
    _df = mo.sql(
        """
        SELECT table_schema, table_name, table_type
        FROM information_schema.tables
        WHERE table_schema IN ('source', 'gi', 'egm')
        ORDER BY table_schema, table_name
        """,
        engine=geotech_database,
    )
    return


if __name__ == "__main__":
    app.run()
