# Backup and recovery

Nothing is scheduled yet. Until it is, a lost server loses the data.

## What to keep

| Data | How |
|---|---|
| Platform database | `pg_dump` |
| ERPNext database and files | `bench backup --with-files` |
| `SECRET_ENCRYPTION_KEY` | Separately from the backups; without it stored credentials are unreadable |

Take both backups close together. Documents in one refer to records in the other.

```bash
docker compose -f docker/docker-compose.prod.yml exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > platform.dump
```

```bash
docker compose -f docker/docker-compose.erp.yml exec backend bench --site all backup --with-files
```

The ERPNext files are written inside the `erp-sites` volume. Copy them, and the
platform dump, to another machine.

## Restoring

Stop the API, worker and beat, then restore into an empty database:

```bash
pg_restore --exit-on-error -d "$DATABASE_URL" platform.dump
```

Start the API; it applies any newer migrations. If the platform backup is older
than ERPNext, record numbers can be issued twice. The platform refuses to link
such a pair, so compare recent ERPNext orders with the platform before creating new ones.

## Going back to the previous version

A deploy keeps the version it replaces, if that one was healthy. On the server:

```bash
cd /opt/deeptech-outreach && sudo ./deploy.sh rollback
```

The database stays as it is. If the newer version changed its structure, restore the
backup taken before the deploy as well.

## Rehearsed

On 2026-12-23 a platform database was dumped and restored; row counts, order
totals, indexes and schema version matched. An ERPNext backup with files
completed. Restoring ERPNext, and restoring on a new server, have not been tried.
