"""A KépMűhely tesztcsomagja (`python -m unittest discover -s tests -t .`)."""

import os

# A tesztek alatt ne árassza el a kimenetet a strukturált napló; a naplózás
# helyességét külön teszt ellenőrzi.
os.environ.setdefault("KEPMUHELY_LOG_LEVEL", "error")
