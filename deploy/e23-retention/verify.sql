-- Run as DBA, with the same explicit database selector as provision.sql.
BEGIN READ ONLY;
\ir target.sql
\ir boundary.sql
COMMIT;
