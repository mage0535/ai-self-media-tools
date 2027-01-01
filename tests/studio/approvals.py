"""A stand-in for the private approval database, holding exactly the given cards."""
import json
import sqlite3
from contextlib import closing


def approve(path, *records):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TABLE IF EXISTS selfmedia_topic_cards")
        db.execute("""CREATE TABLE selfmedia_topic_cards(id INTEGER PRIMARY KEY, title TEXT, status TEXT, date_cn TEXT,
            approved_at_cst TEXT, production_authorized INTEGER, source_verified INTEGER, evidence_urls TEXT,
            topic_version TEXT, verified_excerpts TEXT)""")
        for r in records:
            db.execute("INSERT INTO selfmedia_topic_cards VALUES (?,?,?,'',?,?,?,?,?,?)", (
                r["id"], r["title"], r["status"], r["approved_at_cst"], r["production_authorized"], r["source_verified"],
                json.dumps(r["evidence_urls"]), r["topic_version"],
                json.dumps(r["verified_excerpts"]) if r.get("verified_excerpts") else None))
