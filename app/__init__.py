"""KépMűhely – képfeltöltés, WebP-feldolgozás és letöltés.

Egy folyamat, egy SQLite adatbázis, egy blobkönyvtár. A feldolgozás egy háttér-
szálon fut, a HTTP API ugyanabban a folyamatban szolgálja ki a kéréseket.
"""

__version__ = "1.0.0"
