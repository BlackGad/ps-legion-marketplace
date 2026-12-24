TOPIC_SCHEMA = (
    """CREATE TABLE channels (
        id TEXT PRIMARY KEY, data TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0,
        dropped INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE topics (
        channel TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
        revision TEXT NOT NULL, epoch TEXT NOT NULL, changed_at REAL NOT NULL,
        text_id TEXT, provider_id TEXT, last_session TEXT, established INTEGER NOT NULL DEFAULT 0, removed INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (channel, id)
    )""",
    "CREATE TABLE text_ids (id TEXT PRIMARY KEY)",
    """CREATE TABLE sends (
        guardian TEXT NOT NULL, message_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
        receipt TEXT NOT NULL, PRIMARY KEY (guardian, message_id)
    )""",
    """CREATE TABLE outside_receipts (
        channel TEXT NOT NULL, message_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
        receipt TEXT NOT NULL, saved_at REAL NOT NULL, PRIMARY KEY (channel, message_id)
    )""",
    """CREATE TABLE outgoing_packs (
        id TEXT PRIMARY KEY, digest TEXT NOT NULL
    )""",
    """CREATE TABLE entries (
        id TEXT PRIMARY KEY, channel TEXT NOT NULL, topic TEXT NOT NULL, pack TEXT,
        guardian TEXT, session TEXT, repository TEXT, purpose TEXT, text_id TEXT,
        way_back TEXT, epoch TEXT, needs_text INTEGER, needs_files INTEGER, command TEXT, replace_key TEXT, created REAL NOT NULL,
        due REAL NOT NULL, settled REAL, result TEXT, failure TEXT
    )""",
    "CREATE INDEX due_entries ON entries(channel, due) WHERE settled IS NULL",
    "CREATE INDEX entries_by_pack ON entries(pack)",
    """CREATE TABLE message_ids (
        channel TEXT NOT NULL, topic TEXT NOT NULL, id TEXT NOT NULL, entry TEXT NOT NULL,
        epoch TEXT NOT NULL, PRIMARY KEY(channel, topic, id)
    )""",
)
