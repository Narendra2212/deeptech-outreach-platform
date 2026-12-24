# Backup and recovery

Nightly backups are ready but **not switched on yet**: see
[HTTPS_AND_BACKUPS.md](HTTPS_AND_BACKUPS.md). Until they are, a lost server loses the data.

Once on, the bucket keeps each night for 35 days and the first of each month for 400, the server
keeps its last five dumps, and AWS keeps seven nightly copies of the whole disk. The server
can add to the bucket but not read or delete, so whoever breaks into it cannot destroy
the backups there. At most one day of work can be lost.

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

On the server, with a dump from its `backups` folder, or one downloaded from the bucket by
someone with AWS access and copied there:

```bash
sudo /opt/deeptech-outreach/backup.sh restore backups/platform-DATE.dump --yes
```

It loads the file beside the live database first, so a bad file changes nothing, and
keeps the replaced database under another name. Drop that once you are sure.

On a **new server**, also use the same `SECRET_ENCRYPTION_KEY`; it is in Secrets Manager, not in
the backups.

By hand: stop the API, worker and beat, then restore into an empty database:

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
