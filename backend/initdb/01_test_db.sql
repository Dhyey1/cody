-- Runs once when the dev Postgres volume is first created: a separate database for pytest.
CREATE DATABASE campus_test OWNER campus;
