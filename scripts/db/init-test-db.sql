-- Run by the postgis image the first time the local volume is created
-- (docker-compose.yml). The tests use their own database so they can empty
-- tables freely without touching your local working data.
CREATE DATABASE pbra_test;
