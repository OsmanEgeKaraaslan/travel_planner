# Ingestion fixtures

`wikidata-london.json` contains selected fields captured automatically from the public Wikidata scope entity response on the recorded timestamp. Wikidata structured data is CC0-1.0: https://creativecommons.org/publicdomain/zero/1.0/ . Retain its recorded source and revision metadata. It is a test fixture, never a production seed.

`ingestion_fixtures.py` defines original synthetic entities, pages and an explicitly fake encoder for ordinary offline tests. None of its cultural descriptions or embeddings represents real live data. Production ingestion always uses the source adapters and the pinned local encoder.
