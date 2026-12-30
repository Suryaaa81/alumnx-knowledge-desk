"""Persistent, workspace-scoped conversations."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS conversations_owner ON conversations(owner, updated);
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    question TEXT NOT NULL, answer TEXT NOT NULL,
                    sources TEXT NOT NULL, usage TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation_id, id);
                CREATE TABLE IF NOT EXISTS turn_details (
                    turn_id INTEGER PRIMARY KEY REFERENCES turns(id),
                    category TEXT NOT NULL, jobs TEXT NOT NULL,
                    sentiment TEXT,
                    feedback TEXT CHECK(feedback IN ('Happy', 'Neutral', 'Not happy'))
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def conversations(self, owner):
        with self.connect() as db:
            return db.execute(
                "SELECT id, title FROM conversations WHERE owner = ? ORDER BY updated DESC, rowid DESC",
                (owner,),
            ).fetchall()

    def turns(self, owner, conversation):
        with self.connect() as db:
            rows = db.execute("""
                SELECT turns.id, question, answer, sources, usage, category, jobs, sentiment, feedback
                FROM turns
                JOIN conversations ON conversations.id = turns.conversation_id
                LEFT JOIN turn_details ON turn_details.turn_id = turns.id
                WHERE owner = ? AND conversation_id = ? ORDER BY turns.id
            """, (owner, conversation)).fetchall()
        return [dict(id=row["id"], question=row["question"], answer=row["answer"],
                     sources=json.loads(row["sources"]), usage=json.loads(row["usage"]),
                     category=row["category"], jobs=json.loads(row["jobs"] or "[]"),
                     sentiment=row["sentiment"], feedback=row["feedback"]) for row in rows]

    def save(self, owner, conversation, question, answer, sources, usage, *,
             category="Knowledge Base", jobs=(), sentiment=None):
        with self.connect() as db:
            if conversation is None:
                conversation = uuid4().hex
                db.execute("INSERT INTO conversations (id, owner, title) VALUES (?, ?, ?)",
                           (conversation, owner, question[:64]))
            updated = db.execute("""
                UPDATE conversations SET updated = CURRENT_TIMESTAMP WHERE id = ? AND owner = ?
            """, (conversation, owner))
            if updated.rowcount != 1:
                raise PermissionError("Conversation does not belong to this workspace")
            turn = db.execute("""
                INSERT INTO turns (conversation_id, question, answer, sources, usage)
                VALUES (?, ?, ?, ?, ?)
            """, (conversation, question, answer, json.dumps(sources), json.dumps(usage)))
            db.execute("""
                INSERT INTO turn_details (turn_id, category, jobs, sentiment)
                VALUES (?, ?, ?, ?)
            """, (turn.lastrowid, category, json.dumps(jobs), sentiment))
        return conversation

    def rate(self, owner, turn, feedback):
        with self.connect() as db:
            allowed = db.execute("""
                SELECT 1 FROM turns JOIN conversations ON conversations.id = turns.conversation_id
                WHERE turns.id = ? AND owner = ?
            """, (turn, owner)).fetchone()
            if not allowed:
                raise PermissionError("Turn does not belong to this workspace")
            db.execute("""
                INSERT INTO turn_details (turn_id, category, jobs, feedback)
                VALUES (?, 'Knowledge Base', '[]', ?)
                ON CONFLICT(turn_id) DO UPDATE SET feedback = excluded.feedback
            """, (turn, feedback))
