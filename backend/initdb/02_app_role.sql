-- The role the app connects as: not a superuser and not the table owner, so row-level security applies to it.
-- Migrations run as the owner (campus). Production: set its own password and use it in DATABASE_URL.
CREATE ROLE campus_app LOGIN PASSWORD 'campus-app-dev-only';
GRANT CONNECT ON DATABASE campus TO campus_app;
GRANT CONNECT ON DATABASE campus_test TO campus_app;
