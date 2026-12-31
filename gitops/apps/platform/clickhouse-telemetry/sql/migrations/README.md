# ClickHouse migrations

`sql/init` builds a fresh volume. Changes for an existing volume go here as
`NNN_name.sql`; the `migrate` Job applies each file once, in name order, before
the setup Job. Do not edit an applied file: the Job fails when its checksum
changes. ClickHouse DDL is not transactional, so every statement must be safe
to repeat (`IF NOT EXISTS`, `OR REPLACE`). `__SCOPE_UUID__` and
`__DATASET_UUID__` are replaced with `scopeId` and `datasetId`, and
`'kafka:9092'` with `kafkaBroker`, as in `sql/init`.

Mirror each change in `sql/init`, so that fresh volumes get the same schema.
