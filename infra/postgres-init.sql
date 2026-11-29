-- Create the test database alongside the main one.
-- Postgres init scripts run as the superuser, so this is safe.
SELECT 'CREATE DATABASE catalogue_test'
  WHERE NOT EXISTS (
    SELECT FROM pg_database WHERE datname = 'catalogue_test'
  )\gexec

GRANT ALL PRIVILEGES ON DATABASE catalogue_test TO catalogue;
