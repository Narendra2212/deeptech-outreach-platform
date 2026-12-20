"""Emit Alembic create_table/create_index calls from SQLAlchemy metadata.

A helper for authoring a migration when no live database is available for
``alembic revision --autogenerate``. Output is written to stdout and pasted into
a revision file, then verified by generating the migration's SQL offline.

Usage:
    python scripts/gen_migration.py table_one table_two ...
"""

import sys

from sqlalchemy import Enum as SQLEnum

from src.database.connection import Base
import src.database.models  # noqa: F401  (registers the tables)


def render_type(col) -> str:
    t = col.type
    if isinstance(t, SQLEnum):
        return (
            f'postgresql.ENUM(name="{t.name}", create_type=False)'
        )
    mod = type(t).__name__
    if mod == "Numeric":
        return f"sa.Numeric({t.precision}, {t.scale})"
    if mod == "String":
        return f"sa.String(length={t.length})" if t.length else "sa.String()"
    if mod in ("Text", "Integer", "Boolean", "DateTime", "Date", "JSON"):
        return f"sa.{mod}()"
    return f"sa.{mod}()"


def main(names: list[str]) -> None:
    for name in names:
        table = Base.metadata.tables[name]
        print(f'    op.create_table(\n        "{name}",')
        for col in table.columns:
            parts = [f'sa.Column("{col.name}"', render_type(col)]
            print(f"        {', '.join(parts)}, nullable={col.nullable}),")
        for fk in table.foreign_key_constraints:
            cols = ", ".join(f'"{c.name}"' for c in fk.columns)
            refs = ", ".join(f'"{e.target_fullname}"' for e in fk.elements)
            ondelete = f', ondelete="{fk.ondelete}"' if fk.ondelete else ""
            print(f"        sa.ForeignKeyConstraint([{cols}], [{refs}]{ondelete}),")
        pk = ", ".join(f'"{c.name}"' for c in table.primary_key.columns)
        print(f"        sa.PrimaryKeyConstraint({pk}),")
        for con in table.constraints:
            if con.__class__.__name__ == "UniqueConstraint":
                cols = ", ".join(f'"{c.name}"' for c in con.columns)
                print(f'        sa.UniqueConstraint({cols}, name="{con.name}"),')
        print("    )")
        # `index=True` on a column already registers an entry in table.indexes,
        # so iterating both would emit each index twice.
        for idx in sorted(table.indexes, key=lambda i: i.name):
            cols = ", ".join(f'"{c.name}"' for c in idx.columns)
            print(
                f'    op.create_index("{idx.name}", "{name}", [{cols}], '
                f"unique={idx.unique})"
            )
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
