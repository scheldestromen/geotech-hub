#!/usr/bin/env python3
"""Draw a bedrock-schema-diagram from SQL DDL: the schema as indented trees of tables.

Writes two files, named after the title:

    docs/geotech-database-schema.md         the shorthand and the verbose ASCII diagram
    docs/site/geotech-database-schema.html  one tree whose tables open to show their columns

Run, with the standard library only (defaults are this repo's db/schema.sql, docs/ and docs/site/):

    python docs/scripts/bedrock_schema_diagram.py [SCHEMA_SQL] [--out DIR] [--html-out DIR] [--grains TOML]

Everything comes from the DDL. With --grains, a TOML file of "schema.table" = "one per …",
each table also says what one row of it is.

How the tree is read from the DDL:
- A table sits under the table that a NOT NULL or primary-key foreign key in the same
  schema points to: the table it depends on. Nullable foreign keys and links to
  another schema are written on the column instead (`→ gi.cpt`).
- A table that schema.sql fills with INSERTs, and that only links to other such
  tables, is a lookup table. Lookup tables get their own section per schema, with a
  `rows` line, and a link into one is `FK ▾`.
- A view sits under the table it reads that is highest in the tree.
- A schema gets a section, after the schemas it refers to, labeled with its
  COMMENT ON SCHEMA up to the first comma.

The DDL can be hand-written or pg_dump output, which adds keys in ALTER TABLE statements.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ASCII_MAX_WIDTH = 70  # Claude Desktop wraps code blocks at around 75 characters.
KEY_WIDTH = 8  # "PK FK ▾ " is the widest key


# ===========================================================================
# Read the DDL
# ===========================================================================

@dataclass
class Column:
    name: str
    primary_key: bool = False
    not_null: bool = False
    unique: bool = False
    references: str | None = None  # the parent table, schema.table


@dataclass
class Table:
    name: str  # schema.table
    columns: list[Column] = field(default_factory=list)
    view_reads: list[str] | None = None  # the tables a view reads; None for a table
    rows: list[str] = field(default_factory=list)  # first value of each INSERTed row

    @property
    def schema(self) -> str:
        return self.name.split(".")[0]

    @property
    def short_name(self) -> str:
        return self.name.split(".", 1)[1]

    @property
    def is_view(self) -> bool:
        return self.view_reads is not None

    def column(self, name: str) -> Column:
        for column in self.columns:
            if column.name == name:
                return column
        raise KeyError(f"{self.name} has no column {name}")


@dataclass
class Database:
    schemas: list[str]
    descriptions: dict[str, str]
    tables: dict[str, Table]


def strip_sql_comments(sql: str) -> str:
    out, i, in_quote = [], 0, False
    while i < len(sql):
        char = sql[i]
        if in_quote:
            in_quote = char != "'"
        elif char == "'":
            in_quote = True
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            i = len(sql) if end == -1 else end
            continue
        out.append(char)
        i += 1
    return "".join(out)


def bracket_depths(text: str) -> list[int]:
    """Depth of ( and [ nesting at each character, outside quotes."""
    depths, depth, in_quote = [], 0, False
    for char in text:
        if char == "'":
            in_quote = not in_quote
        if not in_quote and char in "([":
            depth += 1
        depths.append(depth)
        if not in_quote and char in ")]":
            depth -= 1
    return depths


def split_top_level(text: str, separator: str) -> list[str]:
    depths = bracket_depths(text)
    parts, start, in_quote = [], 0, False
    for i, char in enumerate(text):
        if char == "'":
            in_quote = not in_quote
        elif char == separator and not in_quote and depths[i] == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def names_in(text: str) -> list[str]:
    return [name.strip() for name in text.split(",")]


COLUMN_CONSTRAINT_START = re.compile(
    r"\b(GENERATED|NOT\s+NULL|NULL|PRIMARY\s+KEY|UNIQUE|REFERENCES|DEFAULT|CHECK|CONSTRAINT|COLLATE)\b",
    re.IGNORECASE,
)
TABLE_CONSTRAINT_START = re.compile(r"^(CONSTRAINT|PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY|CHECK|EXCLUDE)\b", re.IGNORECASE)


def parse_column(item: str) -> Column:
    name, rest = item.split(None, 1)
    match = COLUMN_CONSTRAINT_START.search(rest)
    constraints = rest[match.start():] if match else ""
    column = Column(name=name)
    column.primary_key = bool(re.search(r"\bPRIMARY\s+KEY\b", constraints, re.IGNORECASE))
    column.not_null = column.primary_key or bool(re.search(r"\bNOT\s+NULL\b", constraints, re.IGNORECASE))
    column.unique = bool(re.search(r"\bUNIQUE\b", constraints, re.IGNORECASE))
    reference = re.search(r"\bREFERENCES\s+([\w.]+)", constraints, re.IGNORECASE)
    if reference:
        column.references = reference[1]
    return column


def apply_table_constraint(table: Table, item: str) -> None:
    item = re.sub(r"^CONSTRAINT\s+\w+\s+", "", item, flags=re.IGNORECASE)
    if match := re.match(r"PRIMARY\s+KEY\s*\(([^)]*)\)", item, re.IGNORECASE):
        for name in names_in(match[1]):
            table.column(name).primary_key = True
            table.column(name).not_null = True
    elif match := re.match(r"UNIQUE\s*(?:NULLS\s+(?:NOT\s+)?DISTINCT\s*)?\(([^)]*)\)", item, re.IGNORECASE):
        names = names_in(match[1])
        if len(names) == 1:
            table.column(names[0]).unique = True
    elif match := re.match(r"FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+([\w.]+)", item, re.IGNORECASE):
        names = names_in(match[1])
        if len(names) != 1:
            raise SystemExit(f"{table.name}: a foreign key of several columns is not drawn yet: {item}")
        table.column(names[0]).references = match[2]
    elif not re.match(r"(CHECK|EXCLUDE)\b", item, re.IGNORECASE):
        raise SystemExit(f"{table.name}: unknown table constraint: {item}")


def parse_view(name: str, select_sql: str, tables: dict[str, Table]) -> Table:
    depths = bracket_depths(select_sql)
    selects = [m for m in re.finditer(r"\bSELECT\b", select_sql, re.IGNORECASE) if depths[m.start()] == 0]
    if not selects:
        raise SystemExit(f"view {name}: no SELECT found")
    froms = [
        m for m in re.finditer(r"\bFROM\b", select_sql, re.IGNORECASE)
        if depths[m.start()] == 0 and m.start() > selects[-1].end()
    ]
    select_list = select_sql[selects[-1].end(): froms[0].start() if froms else len(select_sql)]
    reads = []
    for read in re.findall(r"\b(?:FROM|JOIN)\s+([\w.]+)", select_sql, re.IGNORECASE):
        if read in tables and read not in reads:
            reads.append(read)
    view = Table(name=name, view_reads=reads)
    for item in split_top_level(select_list, ","):
        alias = re.search(r"\bAS\s+(\w+)\s*$", item, re.IGNORECASE) or re.search(r"(\w+)\s*$", item)
        view.columns.append(Column(name=alias[1]))
    return view


def parse_insert(table: Table, values_sql: str) -> None:
    for row in split_top_level(values_sql, ","):
        first = re.match(r"\(\s*('(?:[^']|'')*'|[^,)]+)", row)
        if first:
            table.rows.append(first[1].strip().strip("'").replace("''", "'"))


def order_by_references(schemas: list[str], tables: dict[str, Table]) -> list[str]:
    """A schema after the schemas its tables refer to, as source before gi before egm;
    otherwise in the order the DDL creates them."""
    refers_to = {schema: set() for schema in schemas}
    for table in tables.values():
        for column in table.columns:
            if column.references and column.references.split(".")[0] != table.schema:
                refers_to[table.schema].add(column.references.split(".")[0])
    ordered: list[str] = []
    while len(ordered) < len(schemas):
        remaining = [schema for schema in schemas if schema not in ordered]
        ready = [schema for schema in remaining if refers_to[schema] <= set(ordered)]
        ordered.append((ready or remaining)[0])  # a cycle: keep the DDL's order
    return ordered


def read_database(sql: str) -> Database:
    schemas: list[str] = []
    descriptions: dict[str, str] = {}
    tables: dict[str, Table] = {}
    for statement in split_top_level(strip_sql_comments(sql), ";"):
        statement = " ".join(statement.split())
        if match := re.match(r"CREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)$", statement, re.IGNORECASE):
            schemas.append(match[1])
        elif match := re.match(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.]+)\s*\((.*)\)$", statement, re.IGNORECASE
        ):
            table = Table(name=match[1])
            items = split_top_level(match[2], ",")
            table.columns = [parse_column(item) for item in items if not TABLE_CONSTRAINT_START.match(item)]
            for item in items:
                if TABLE_CONSTRAINT_START.match(item):
                    apply_table_constraint(table, item)
            tables[table.name] = table
        elif match := re.match(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+([\w.]+)\s+AS\s+(.*)$", statement, re.IGNORECASE):
            tables[match[1]] = parse_view(match[1], match[2], tables)
        elif match := re.match(r"ALTER\s+TABLE\s+(?:ONLY\s+)?([\w.]+)\s+ADD\s+(CONSTRAINT\s+.*)$", statement, re.IGNORECASE):
            # pg_dump writes keys after the tables, as ALTER TABLE ONLY … ADD CONSTRAINT.
            if match[1] in tables:
                apply_table_constraint(tables[match[1]], match[2])
        elif match := re.match(r"COMMENT\s+ON\s+SCHEMA\s+(\w+)\s+IS\s+'((?:[^']|'')*)'$", statement, re.IGNORECASE):
            # Up to the first comma: a section label stays short.
            descriptions[match[1]] = re.split(r"[,;:]", match[2].replace("''", "'"))[0].strip()
        elif match := re.match(r"INSERT\s+INTO\s+([\w.]+)\s*(?:\([^)]*\)\s*)?VALUES\s+(.*)$", statement, re.IGNORECASE):
            if match[1] in tables:
                parse_insert(tables[match[1]], match[2])

    for table in tables.values():
        for column in table.columns:
            if column.references and column.references not in tables:
                raise SystemExit(f"{table.name}.{column.name} points to {column.references}, which schema.sql lacks")
        if "." not in table.name:
            raise SystemExit(f"name the schema of {table.name}: schema.table")
    for table in tables.values():
        if table.schema not in schemas:
            schemas.append(table.schema)
    return Database(order_by_references(schemas, tables), descriptions, tables)


# ===========================================================================
# The tree
# ===========================================================================

@dataclass
class Node:
    table: Table
    grain: str
    children: list[Node] = field(default_factory=list)
    rows: list[tuple[str, str]] = field(default_factory=list)  # (key, text) lines of the verbose level


@dataclass
class Section:
    label: str
    roots: list[Node]
    is_lookup: bool = False
    schema: str = ""


def lookup_tables(database: Database) -> set[str]:
    lookups = {name for name, table in database.tables.items() if table.rows and not table.is_view}
    changed = True
    while changed:  # a lookup table links only to other lookup tables
        changed = False
        for name in list(lookups):
            if any(c.references and c.references not in lookups for c in database.tables[name].columns):
                lookups.discard(name)
                changed = True
    return lookups


def tree_parent(table: Table, lookups: set[str]) -> str | None:
    for column in table.columns:
        target = column.references
        if (target and target != table.name and target.split(".")[0] == table.schema
                and (column.primary_key or column.not_null)
                and (target in lookups) == (table.name in lookups)):
            return target
    return None


def target_label(table: Table, target: str) -> str:
    return target.split(".", 1)[1] if target.split(".")[0] == table.schema else target


def pack(words: list[str], width: int, separator: str = " · ") -> list[str]:
    lines: list[str] = []
    for word in words:
        if lines and len(lines[-1]) + len(separator) + len(word) <= width:
            lines[-1] += separator + word
        else:
            lines.append(word)
    return lines


def column_rows(table: Table, lookups: set[str], tables: dict[str, Table], width: int) -> list[tuple[str, str]]:
    """The verbose lines under a table: keyed columns one per line, the rest packed."""
    rows: list[tuple[str, str]] = []
    if table.is_view:
        reads = [target_label(table, read) for read in table.view_reads]
        rows += [("from" if i == 0 else "", line) for i, line in enumerate(pack(reads, width))]
    keyed: list[tuple[int, str, str]] = []
    plain: list[str] = []
    for column in table.columns:
        key = []
        if column.primary_key:
            key.append("PK")
        if column.references:
            key.append("FK ▾" if column.references in lookups else "FK")
        if column.unique and not column.primary_key:
            key.append("UQ")
        if not key:
            plain.append(column.name)
            continue
        order = 0 if column.primary_key else 1 if not column.references else 2
        text = column.name
        if column.references:
            text += f" → {target_label(table, column.references)}"
        keyed.append((order, " ".join(key), text))
    for _, key, text in sorted(keyed, key=lambda k: k[0]):
        if len(text) > width and " → " in text:
            column, target = text.split(" → ", 1)
            rows += [(key, column), ("", f"→ {target}")]
        else:
            rows.append((key, text))
    rows += [("", line) for line in pack(plain, width)]
    if table.rows:
        shown, values = [], table.rows
        for i, value in enumerate(values):
            rest = len(values) - i - 1
            tail = f" · … ({len(values)})" if rest else ""
            if len(" · ".join(shown + [value])) + len(tail) > width:
                shown.append(f"… ({len(values)})")
                break
            shown.append(value)
        rows.append(("rows", " · ".join(shown)))
    return rows


def ascii_prefix_width(depth: int) -> int:
    """Characters before the key field of a column line of a table at this depth."""
    return 4 * depth + 1 + 5


def build_sections(database: Database, grains: dict[str, str] | None) -> tuple[list[Section], list[str]]:
    lookups = lookup_tables(database)
    missing_grains: list[str] = []

    def grain(table: Table) -> str:
        if grains is None:
            return ""
        if table.name in grains:
            return grains[table.name]
        missing_grains.append(table.name)
        words = ["CPT" if word == "cpt" else word for word in table.short_name.split("_")]
        return "one per " + " ".join(words)

    nodes = {name: Node(table, grain(table)) for name, table in database.tables.items()}
    parents = {name: tree_parent(t, lookups) for name, t in database.tables.items() if not t.is_view}

    def depth(name: str) -> int:
        return 0 if parents.get(name) is None else 1 + depth(parents[name])

    for name, table in database.tables.items():
        if table.is_view:
            same_schema = [read for read in table.view_reads if read.split(".")[0] == table.schema]
            parents[name] = min(same_schema, key=depth) if same_schema else None
    for name in database.tables:  # DDL order, so children keep it too
        if parents.get(name):
            nodes[parents[name]].children.append(nodes[name])

    def fill_rows(node: Node, level: int) -> None:
        width = ASCII_MAX_WIDTH - ascii_prefix_width(level) - KEY_WIDTH
        node.rows = column_rows(node.table, lookups, database.tables, width)
        for child in node.children:
            fill_rows(child, level + 1)

    sections = []
    for is_lookup in (False, True):
        for schema in database.schemas:
            roots = [
                nodes[name] for name, table in database.tables.items()
                if table.schema == schema and parents.get(name) is None and (name in lookups) == is_lookup
            ]
            if not roots:
                continue
            for root in roots:
                fill_rows(root, 1)
            description = database.descriptions.get(schema, "")
            label = f"{schema} · lookup tables" if is_lookup else f"{schema} · {description}" if description else schema
            sections.append(Section(label, roots, is_lookup, schema))
    return sections, missing_grains


def iter_nodes(nodes: list[Node], depth: int = 1):
    for node in nodes:
        yield node, depth
        yield from iter_nodes(node.children, depth + 1)


# ===========================================================================
# ASCII
# ===========================================================================

def node_head(node: Node) -> str:
    table = node.table
    return f"{'□' if table.is_view else '■'} {table.short_name}" + (" (view)" if table.is_view else "")


def grain_column(sections: list[Section], minimum: int) -> int:
    longest = max(4 * depth + len(node_head(node)) for s in sections for node, depth in iter_nodes(s.roots))
    return max(minimum, longest + 2)


def ascii_nodes(nodes: list[Node], prefix: str, verbose: bool, grain_at: int) -> list[str]:
    lines: list[str] = []
    for index, node in enumerate(nodes):
        is_last = index == len(nodes) - 1
        child_prefix = prefix + ("    " if is_last else "│   ")
        head = prefix + ("└── " if is_last else "├── ") + node_head(node)
        lines.append(head.ljust(grain_at - 1) + " " + node.grain if node.grain else head)
        if verbose:
            # The table's own bar carries the tree past its columns down to its first child.
            bar = "│" if node.children else " "
            for key, text in node.rows:
                lines.append(f"{child_prefix}{bar}     {key:<{KEY_WIDTH}}{text}".rstrip())
            if node.children:
                lines.append(child_prefix + bar)
        lines += ascii_nodes(node.children, child_prefix, verbose, grain_at)
        if verbose and not is_last:
            lines.append(prefix + "│")
    return lines


LEGEND_SHORTHAND = "■ table   □ view   indented = child"


def legend_verbose(sections: list[Section]) -> list[tuple[str, str]]:
    used = {key for s in sections for node, _ in iter_nodes(s.roots) for key, _ in node.rows}
    used_keys = {part for key in used for part in key.replace("FK ▾", "FK▾").split()}
    texts = [text for s in sections for node, _ in iter_nodes(s.roots) for _, text in node.rows]
    other_schemas = Counter(
        t.split("→ ", 1)[1].split(".")[0] for t in texts if "→ " in t and "." in t.split("→ ", 1)[1]
    )
    other_schema = other_schemas.most_common(1)[0][0] if other_schemas else None
    entries = [
        ("■", "a table; its columns are listed under its name"),
        ("□", "a view: a saved query with no rows of its own"),
    ]
    if "PK" in used_keys:
        entries.append(("PK", "primary key: together these columns identify a row"))
    if "UQ" in used_keys:
        entries.append(("UQ", "this column never repeats (not the row's identity)"))
    if "FK" in used_keys:
        entries.append(("FK  →", "foreign key to the named table"))
    if "FK▾" in used_keys:
        entries.append(("FK ▾ →", "foreign key to a lookup table"))
    if other_schema:
        entries.append((f"→ {other_schema}.x", f"the table is in another schema (here {other_schema})"))
    if "from" in used:
        entries.append(("from", "what a view reads"))
    if "rows" in used:
        entries.append(("rows", "what a lookup table holds"))
    return entries


def render_ascii(sections: list[Section], verbose: bool) -> tuple[str, list[str]]:
    grain_at = grain_column(sections, 38 if verbose else 34)
    blocks: list[str] = []
    for section in sections:
        if section.is_lookup and not verbose:
            continue
        lines = [section.label]
        if verbose:
            lines.append("│")
        lines += ascii_nodes(section.roots, "", verbose, grain_at)
        blocks.append("\n".join(lines))
    if verbose:
        entries = legend_verbose(sections)
        width = max(len(key) for key, _ in entries) + 3
        blocks.append("\n".join(f"{key:<{width}}{text}" for key, text in entries))
    else:
        lookup_lines = ["lookup tables"]
        for section in sections:
            if section.is_lookup:
                names = [node.table.short_name for node, _ in iter_nodes(section.roots)]
                packed = pack(names, ASCII_MAX_WIDTH - 10)
                lookup_lines.append(f"    {section.schema:<6}" + packed[0])
                lookup_lines += [" " * 10 + line for line in packed[1:]]
        if len(lookup_lines) > 1:
            blocks.append("\n".join(lookup_lines))
        blocks.append(LEGEND_SHORTHAND)
    diagram = "\n\n".join(blocks)
    too_wide = [line for line in diagram.splitlines() if len(line) > ASCII_MAX_WIDTH]
    return diagram, too_wide


def render_markdown(title: str, schema_path: str, script_path: str, html_path: str, shorthand: str, verbose: str) -> str:
    return f"""# {title}

Generated from `{schema_path}` by `{script_path}`. Run that script again after changing the schema; don't edit this file by hand. The same diagram, with tables that open to show their columns, is in `{html_path}`.

Each table sits under the table it depends on. The shorthand has only the tables; the verbose diagram adds every column.

## Shorthand

```
{shorthand}
```

## Verbose

```
{verbose}
```
"""


# ===========================================================================
# HTML: one tree whose tables open
# ===========================================================================

LIGHT = {
    "paper": "#fcfefb", "ink": "#1c211b", "muted": "#5d635d", "soft": "#6b706a",
    "rule-solid": "#c9ccc9", "link": "#35717b", "hairline": "rgba(28,33,27,0.10)",
}
DARK = {
    "paper": "#121211", "ink": "#edeeed", "muted": "#b1b5b0", "soft": "#828881",
    "rule-solid": "#464946", "link": "#89c1ca", "hairline": "rgba(237,238,237,0.10)",
}
ROW = 18
INDENT = 16
MONO_11 = 11 * 0.62


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def html_column_text(text: str) -> str:
    if "→ " not in text:
        return f'<span class="col">{esc(text)}</span>'
    column, target = text.split("→ ", 1)
    css_class = "other-schema" if "." in target else "target"
    return f'<span class="col">{esc(column)}</span><span class="{css_class}">→ {esc(target)}</span>'


def html_node(node: Node, depth: int) -> str:
    marker = "view" if node.table.is_view else "table"
    head = (
        f'<span class="marker {marker}"></span><span class="name">{esc(node_head(node)[2:])}</span>'
        + (f'<span class="grain">{esc(node.grain)}</span>' if node.grain else "")
    )
    columns = "".join(
        f'<span class="key">{esc(key)}</span><span class="text">{html_column_text(text)}</span>'
        for key, text in node.rows
    )
    details = (
        f'<details class="table"><summary class="row">{head}<span class="toggle" aria-hidden="true"></span></summary>'
        f'<div class="columns">{columns}</div></details>'
    )
    children = ""
    if node.children:
        children = '<ul class="children">' + "".join(html_node(c, depth + 1) for c in node.children) + "</ul>"
    has_children = " has-children" if node.children else ""
    return f'<li class="node{has_children}" style="--d:{depth}">{details}{children}</li>'


def html_section(section: Section) -> str:
    tree = '<ul class="children">' + "".join(html_node(root, 1) for root in section.roots) + "</ul>"
    if section.is_lookup:
        names = " · ".join(node.table.short_name for node, _ in iter_nodes(section.roots))
        return (
            f'<li class="node section has-children lookup" style="--d:0"><details class="lookups">'
            f'<summary class="row heading"><span class="label">{esc(section.label)}</span>'
            f'<span class="names">{esc(names)}</span><span class="toggle" aria-hidden="true"></span></summary>'
            f'{tree}</details></li>'
        )
    return (
        f'<li class="node section has-children" style="--d:0"><div class="row heading"><span class="label">'
        f'{esc(section.label)}</span></div>{tree}</li>'
    )


def css_vars(palette: dict[str, str], indent: str) -> str:
    return "\n".join(f"{indent}--{key}: {value};" for key, value in palette.items())


GITHUB_MARK = (
    '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path fill="currentColor" d="M8 0C3.58 0 0 '
    "3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23"
    "-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07"
    "-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 "
    "2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 "
    "3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58"
    '-8-8-8z"/></svg>'
)


FILE_ICON = (
    '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path fill="none" stroke="currentColor" '
    'stroke-width="1.2" stroke-linejoin="round" d="M3.5 1.5h6l3 3v10h-9z M9.5 1.5v3h3 M5.5 8h5 M5.5 10.5h5 M5.5 13h3"/></svg>'
)


def render_html(
    title: str, sections: list[Section], generated_by: str,
    repo_url: str | None = None, schema_url: str | None = None, schema_name: str = "schema.sql",
) -> str:
    repo_link = ""
    if schema_url:
        repo_link += (
            f'<a class="repo" href="{esc(schema_url)}" aria-label="{esc(schema_name)}, the DDL this diagram is drawn from">'
            f'{FILE_ICON}<span>{esc(schema_name)}</span></a>'
        )
    if repo_url:
        repo_name = repo_url.rstrip("/").rsplit("/", 1)[-1]
        repo_link += (
            f'<a class="repo" href="{esc(repo_url)}" aria-label="{esc(repo_name)} on GitHub">'
            f'{GITHUB_MARK}<span>{esc(repo_name)}</span></a>'
        )
    if repo_link:
        repo_link = f'<div class="links">{repo_link}</div>'
    longest = max(depth * INDENT + 10 + len(node.table.short_name) * MONO_11
                  for s in sections for node, depth in iter_nodes(s.roots))
    grain_x = int(-(-(longest + 24) // 4) * 4)
    keys = "".join(f'<span class="k">{esc(k)}</span><span>{esc(t)}</span>' for k, t in legend_verbose(sections)[2:])
    body = "\n".join(html_section(s) for s in sections)
    schemas = ", ".join(s.label.split(" · ")[0] for s in sections if not s.is_lookup)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <!-- {esc(generated_by)} -->
  <title>{esc(title)}</title>
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Condensed:wght@400&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    :root {{
      color-scheme: light dark;
{css_vars(LIGHT, "      ")}
      --sans: 'IBM Plex Sans', system-ui, sans-serif;
      --mono: 'IBM Plex Mono', ui-monospace, monospace;
      --title: 'IBM Plex Sans Condensed', 'IBM Plex Sans', system-ui, sans-serif;
      --row: {ROW}px; --indent: {INDENT}px; --grain-x: {grain_x}px; --key-width: 52px;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
{css_vars(DARK, "        ")}
      }}
    }}
    body {{ font-family: var(--sans); background: var(--paper); color: var(--ink); padding: 3rem 16px; }}
    .frame {{ max-width: 760px; margin: 0 auto; }}
    .top {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; margin-bottom: 1.25rem; }}
    .links {{ display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }}
    .repo {{ display: inline-flex; align-items: center; gap: 6px; font-family: var(--mono); font-size: 0.7rem;
      color: var(--muted); text-decoration: none; border: 1px solid var(--rule-solid); border-radius: 4px;
      padding: 5px 9px; }}
    .repo:hover {{ color: var(--ink); border-color: var(--ink); }}
    .repo:focus-visible {{ outline: 2px solid var(--link); outline-offset: 1px; }}
    h1 {{ font-family: var(--title); font-size: 1.75rem; font-weight: 400; letter-spacing: -0.01em;
      line-height: 1.15; }}
    .controls {{ display: flex; gap: 8px; margin-bottom: 1.5rem; }}
    .controls button {{ font-family: var(--mono); font-size: 0.7rem; letter-spacing: 0.08em; text-transform: uppercase;
      color: var(--muted); background: var(--paper); border: 1px solid var(--rule-solid); border-radius: 4px;
      padding: 6px 10px; cursor: pointer; }}
    .controls button:hover {{ color: var(--ink); border-color: var(--ink); }}
    .diagram {{ overflow-x: auto; overflow-y: hidden; padding: 0 0 4px 4px; }}
    ul {{ list-style: none; }}
    .tree {{ min-width: max-content; }}
    .tree > li + li {{ margin-top: var(--row); }}

    /* A row: marker on the tree line, the name, and "one per" in one aligned column. */
    .row {{ position: relative; display: block; height: var(--row); line-height: var(--row);
      padding-left: 10px; font-family: var(--mono); font-size: 11px; white-space: nowrap;
      min-width: calc(var(--grain-x) - var(--d) * var(--indent) + 200px); }}
    summary.row {{ list-style: none; cursor: pointer; }}
    summary.row::-webkit-details-marker {{ display: none; }}
    summary.row:hover .name {{ text-decoration: underline; text-decoration-color: var(--rule-solid); text-underline-offset: 3px; }}
    summary.row:focus-visible {{ outline: 2px solid var(--link); outline-offset: 1px; border-radius: 2px; }}
    .name {{ font-weight: 500; }}
    .grain {{ position: absolute; left: calc(var(--grain-x) - var(--d) * var(--indent)); color: var(--muted); font-size: 10px; }}
    .toggle::after {{ content: "+"; margin-left: 6px; color: var(--soft); font-size: 10px; }}
    details[open] > summary .toggle::after {{ content: "−"; }}
    .heading {{ padding-left: 0; font-family: var(--sans); font-size: 12px; font-weight: 600; margin-left: -4px; }}
    .heading .names {{ font-family: var(--mono); font-weight: 400; font-size: 10px; color: var(--ink); margin-left: 12px; }}
    details.lookups[open] > summary .names {{ display: none; }}
    details.lookups > summary {{ list-style: none; cursor: pointer; }}
    details.lookups > summary::-webkit-details-marker {{ display: none; }}

    .marker {{ position: absolute; left: -3.5px; top: calc(var(--row) / 2 - 3.5px); width: 7px; height: 7px; }}
    .marker.table {{ background: var(--ink); }}
    .marker.view {{ background: var(--paper); border: 1px solid var(--muted); }}

    /* Columns open under the row, keys in their own column. */
    .columns {{ position: relative; display: grid; grid-template-columns: var(--key-width) max-content;
      padding: 0 0 4px calc(var(--indent)); font-family: var(--mono); font-size: 10px; line-height: var(--row); }}
    .columns .key {{ color: var(--muted); font-size: 9px; font-weight: 500; }}
    .columns .text {{ white-space: pre; }}
    .target {{ color: var(--muted); }}
    .other-schema {{ color: var(--link); }}

    /* Tree lines: each child gets an elbow from its parent's trunk; the trunk runs on past
       every child but the last, and through the parent's own open columns. */
    .children {{ padding-left: var(--indent); }}
    .children > li {{ position: relative; }}
    .children > li::before {{ content: ""; position: absolute; left: calc(-1 * var(--indent)); top: 0;
      width: calc(var(--indent) - 4px); height: calc(var(--row) / 2);
      border-left: 1px solid var(--muted); border-bottom: 1px solid var(--muted); }}
    .children > li:last-child::before {{ border-bottom-left-radius: 6px; }}
    .children > li:not(:last-child)::after {{ content: ""; position: absolute; left: calc(-1 * var(--indent));
      top: 0; bottom: 0; border-left: 1px solid var(--muted); }}
    .has-children > .row::after, .has-children > details > summary.row::after {{ content: ""; position: absolute;
      left: 0; top: calc(var(--row) / 2 + 4px); bottom: 0; border-left: 1px solid var(--muted); }}
    .has-children.section > .row::after, .has-children.section > details > summary.row::after {{ left: 4px; top: var(--row); }}
    .has-children > details > .columns::before {{ content: ""; position: absolute;
      left: 0; top: 0; bottom: 0; border-left: 1px solid var(--muted); }}
    .section > .children, .section > details > .children {{ padding-left: calc(var(--indent) + 4px); }}
    .section > .children > li::before, .section > details > .children > li::before,
    .section > .children > li::after, .section > details > .children > li::after {{ left: calc(4px - var(--indent)); }}
    .section > .children > li::before, .section > details > .children > li::before {{ width: calc(var(--indent) - 8px); }}

    .legend {{ border-top: 1px solid var(--hairline); margin-top: 24px; padding-top: 12px; font-size: 0.72rem; }}
    .legend .line {{ display: flex; gap: 24px; flex-wrap: wrap; font-family: var(--mono); font-size: 10px;
      color: var(--muted); margin-bottom: 10px; align-items: center; }}
    .legend .line span {{ display: inline-flex; align-items: center; gap: 6px; }}
    .legend .swatch {{ display: inline-block; width: 7px; height: 7px; }}
    .legend .keys {{ display: grid; grid-template-columns: 72px 1fr; row-gap: 2px; }}
    .legend .keys .k {{ font-family: var(--mono); font-size: 9px; font-weight: 500; color: var(--muted); }}
  </style>
</head>
<body>
  <div class="frame">
    <div class="top"><h1>{esc(title)}</h1>{repo_link}</div>
    <div class="controls">
      <button type="button" data-open="true">Expand all</button>
      <button type="button" data-open="false">Collapse all</button>
    </div>
    <div class="diagram" role="figure" aria-label="{esc(title)}: the schemas {esc(schemas)} as indented trees of tables; open a table to see its columns">
      <ul class="tree">
{body}
      </ul>
    </div>
    <div class="legend">
      <div class="line">
        <span><i class="swatch" style="background:var(--ink)"></i>table</span>
        <span><i class="swatch" style="border:1px solid var(--muted)"></i>view</span>
        <span>indented = child</span>
        <span>click a table for its columns</span>
      </div>
      <div class="keys">{keys}</div>
    </div>
  </div>
  <script>
    document.querySelectorAll(".controls button").forEach((button) => {{
      button.addEventListener("click", () => {{
        const open = button.dataset.open === "true";
        document.querySelectorAll(".diagram details").forEach((d) => {{ d.open = open; }});
      }});
    }});
  </script>
</body>
</html>
"""


# ===========================================================================

def shown_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return path.name


def github_url(folder: Path) -> str | None:
    """The https URL of the git remote origin, when it is on GitHub."""
    try:
        remote = subprocess.run(
            ["git", "-C", str(folder), "remote", "get-url", "origin"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    match = re.match(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?$", remote)
    return f"https://github.com/{match[1]}" if match else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("schema_sql", nargs="?", type=Path, default=REPO / "db" / "schema.sql")
    parser.add_argument("--out", type=Path, default=REPO / "docs", help="folder to write the ASCII diagrams to")
    parser.add_argument("--html-out", type=Path, default=REPO / "docs" / "site",
                        help="folder to write the HTML diagram to")
    parser.add_argument("--grains", type=Path,
                        help='TOML of "schema.table" = "one per …", to show what one row of each table is')
    parser.add_argument("--title", default="geotech database schema",
                        help="the diagrams' title, which also names the two files")
    parser.add_argument("--repo-url", help="GitHub link in the HTML; defaults to the git remote origin")
    args = parser.parse_args()
    repo_url = args.repo_url or github_url(args.schema_sql.resolve().parent)
    schema_url = None
    if repo_url and args.schema_sql.resolve().is_relative_to(REPO):
        schema_url = f"{repo_url}/blob/main/{args.schema_sql.resolve().relative_to(REPO).as_posix()}"

    database = read_database(args.schema_sql.read_text(encoding="utf-8"))
    grains = tomllib.loads(args.grains.read_text(encoding="utf-8")) if args.grains else None
    sections, missing_grains = build_sections(database, grains)
    title = args.title
    file_stem = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    schema_shown, script_shown = shown_path(args.schema_sql), shown_path(Path(__file__))
    generated_by = f"Generated from {schema_shown} by {script_shown}. Edit those, not this file."

    shorthand, wide_shorthand = render_ascii(sections, verbose=False)
    verbose, wide_verbose = render_ascii(sections, verbose=True)
    markdown_path = args.out / f"{file_stem}.md"
    html_path = args.html_out / f"{file_stem}.html"
    html_shown = Path(os.path.relpath(html_path, args.out)).as_posix()
    markdown = render_markdown(title, schema_shown, script_shown, html_shown, shorthand, verbose)
    for path, text in [(markdown_path, markdown), (html_path, render_html(title, sections, generated_by, repo_url, schema_url, args.schema_sql.name))]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        print(f"wrote {path}")

    if missing_grains:
        print(f"no grain in {args.grains.name} for: {', '.join(missing_grains)}", file=sys.stderr)
    for line in wide_shorthand + wide_verbose:
        print(f"over {ASCII_MAX_WIDTH} characters: {line}", file=sys.stderr)


if __name__ == "__main__":
    main()
