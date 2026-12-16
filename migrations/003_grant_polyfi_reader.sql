DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyfi_reader') THEN
        CREATE ROLE polyfi_reader NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA dime TO polyfi_reader;

GRANT SELECT ON ALL TABLES IN SCHEMA dime TO polyfi_reader;

ALTER DEFAULT PRIVILEGES IN SCHEMA dime
    GRANT SELECT ON TABLES TO polyfi_reader;