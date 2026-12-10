-- PostgreSQL 12+. Metadata only; no application rows or function bodies.
WITH relations AS (
    SELECT c.*, n.nspname
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname !~ '^pg_toast' AND n.nspname !~ '^pg_temp'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
)
SELECT json_build_object(
    'captured_at', CURRENT_TIMESTAMP,
    'identity', json_build_object(
        'database', current_database(),
        'database_oid', (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database()),
        'user', current_user, 'server_address', inet_server_addr(),
        'server_port', inet_server_port(),
        'server_version_num', current_setting('server_version_num'),
        'in_recovery', pg_is_in_recovery()),
    'coverage', 'Visible catalog metadata for non-system schemas; permissions and RLS still apply',
    'schemas', COALESCE((SELECT json_agg(json_build_object(
        'name', n.nspname, 'usage', has_schema_privilege(n.oid, 'USAGE'),
        'comment', obj_description(n.oid, 'pg_namespace')) ORDER BY n.nspname)
        FROM pg_catalog.pg_namespace n
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname !~ '^pg_toast' AND n.nspname !~ '^pg_temp'), '[]'::json),
    'relations', COALESCE((SELECT json_agg(json_build_object(
        'schema', c.nspname, 'name', c.relname, 'kind', c.relkind,
        'comment', obj_description(c.oid, 'pg_class'),
        'estimated_rows', c.reltuples, 'select_privilege',
            CASE WHEN c.relkind <> 'S' THEN has_table_privilege(c.oid, 'SELECT') ELSE NULL END,
        'rls_enabled', c.relrowsecurity, 'rls_forced', c.relforcerowsecurity,
        'is_partition', c.relispartition,
        'partition_key', CASE WHEN c.relkind = 'p' THEN pg_get_partkeydef(c.oid) END,
        'partition_bound', pg_get_expr(c.relpartbound, c.oid),
        'parents', COALESCE((SELECT json_agg(json_build_object('schema', pn.nspname, 'name', pc.relname))
            FROM pg_catalog.pg_inherits inh
            JOIN pg_catalog.pg_class pc ON pc.oid = inh.inhparent
            JOIN pg_catalog.pg_namespace pn ON pn.oid = pc.relnamespace
            WHERE inh.inhrelid = c.oid), '[]'::json),
        'view_definition', CASE WHEN c.relkind IN ('v', 'm') THEN pg_get_viewdef(c.oid, true) END,
        'columns', COALESCE((SELECT json_agg(json_build_object(
            'name', a.attname, 'position', a.attnum,
            'type', format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull,
            'default', pg_get_expr(d.adbin, d.adrelid),
            'identity', a.attidentity, 'generated', a.attgenerated,
            'comment', col_description(c.oid, a.attnum)) ORDER BY a.attnum)
            FROM pg_catalog.pg_attribute a
            LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '[]'::json),
        'constraints', COALESCE((SELECT json_agg(json_build_object(
            'name', con.conname, 'kind', con.contype, 'definition', pg_get_constraintdef(con.oid, true),
            'validated', con.convalidated, 'deferrable', con.condeferrable,
            'referenced_schema', rn.nspname, 'referenced_table', rc.relname)
            ORDER BY con.conname)
            FROM pg_catalog.pg_constraint con
            LEFT JOIN pg_catalog.pg_class rc ON rc.oid = con.confrelid
            LEFT JOIN pg_catalog.pg_namespace rn ON rn.oid = rc.relnamespace
            WHERE con.conrelid = c.oid), '[]'::json),
        'indexes', COALESCE((SELECT json_agg(json_build_object(
            'name', ic.relname, 'definition', pg_get_indexdef(i.indexrelid),
            'unique', i.indisunique, 'primary', i.indisprimary,
            'valid', i.indisvalid, 'ready', i.indisready,
            'predicate', pg_get_expr(i.indpred, i.indrelid)) ORDER BY ic.relname)
            FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class ic ON ic.oid = i.indexrelid
            WHERE i.indrelid = c.oid), '[]'::json),
        'triggers', COALESCE((SELECT json_agg(json_build_object(
            'name', t.tgname, 'enabled', t.tgenabled, 'definition', pg_get_triggerdef(t.oid)) ORDER BY t.tgname)
            FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), '[]'::json)
        ) ORDER BY c.nspname, c.relname) FROM relations c), '[]'::json),
    'enums', COALESCE((SELECT json_agg(json_build_object(
        'schema', n.nspname, 'type', t.typname, 'value', e.enumlabel)
        ORDER BY n.nspname, t.typname, e.enumsortorder)
        FROM pg_catalog.pg_enum e JOIN pg_catalog.pg_type t ON t.oid = e.enumtypid
        JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace), '[]'::json),
    'routines', COALESCE((SELECT json_agg(json_build_object(
        'schema', n.nspname, 'name', p.proname, 'kind', p.prokind,
        'arguments', pg_get_function_identity_arguments(p.oid),
        'result', pg_get_function_result(p.oid), 'volatility', p.provolatile,
        'security_definer', p.prosecdef) ORDER BY n.nspname, p.proname, p.oid)
        FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname !~ '^pg_'), '[]'::json),
    'extensions', COALESCE((SELECT json_agg(json_build_object('name', extname, 'version', extversion)
        ORDER BY extname) FROM pg_catalog.pg_extension), '[]'::json)
)
