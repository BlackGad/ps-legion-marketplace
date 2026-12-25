TOPIC_SCHEMA = (
    """CREATE TABLE channels (
        id TEXT PRIMARY KEY, data TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0,
        dropped INTEGER NOT NULL DEFAULT 0,
        program_key_hash TEXT, key_issued REAL, key_connected INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE topics (
        channel TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
        revision TEXT NOT NULL, epoch TEXT NOT NULL, changed_at REAL NOT NULL,
        text_id TEXT, provider_id TEXT, last_session TEXT, established INTEGER NOT NULL DEFAULT 0, removed INTEGER NOT NULL DEFAULT 0,
        orders_id TEXT, orders_at REAL,
        PRIMARY KEY (channel, id)
    )""",
    """CREATE TABLE outgoing_packs (
        id TEXT PRIMARY KEY, digest TEXT NOT NULL
    )""",
    """CREATE TABLE entries (
        id TEXT PRIMARY KEY, channel TEXT NOT NULL, topic TEXT NOT NULL, pack TEXT,
        kind TEXT NOT NULL CHECK(kind IN ('message', 'reply', 'test', 'answer', 'reaction', 'command')),
        outcome TEXT NOT NULL DEFAULT 'pending' CHECK(outcome IN ('pending', 'retry', 'done', 'arrived', 'unconfirmed', 'failed')),
        superseded TEXT CHECK(superseded IN ('replaced', 'resent')),
        guardian TEXT, session TEXT, repository TEXT, purpose TEXT, text_id TEXT, message_id TEXT,
        epoch TEXT, needs_text INTEGER NOT NULL, needs_files INTEGER NOT NULL, command TEXT, emoji TEXT, reacts_to TEXT, provider_id TEXT, created REAL NOT NULL,
        due REAL NOT NULL, settled REAL, result_data TEXT,
        failure_code TEXT CHECK(failure_code IN ('expired', 'command_unsupported', 'topic_stopped', 'topic_changed',
            'message_unsupported', 'interrupted', 'pairing_changed', 'discarded')), handed INTEGER NOT NULL DEFAULT 0,
        menu INTEGER GENERATED ALWAYS AS (json_extract(command, '$.kind') IS 'menu_update') VIRTUAL,
        CHECK((kind = 'command') = (command IS NOT NULL)),
        CHECK((kind = 'reaction') = (emoji IS NOT NULL AND reacts_to IS NOT NULL)),
        CHECK((kind IN ('command', 'reaction')) = (pack IS NULL)),
        CHECK((outcome IN ('pending', 'retry')) = (settled IS NULL)),
        CHECK(superseded IS NULL OR settled IS NOT NULL),
        CHECK(failure_code IS NULL OR outcome IN ('failed', 'unconfirmed'))
    )""",
    "CREATE INDEX due_entries ON entries(channel, due) WHERE settled IS NULL",
    "CREATE INDEX entry_age ON entries(settled)",
    "CREATE INDEX entry_counts ON entries(guardian) WHERE settled IS NOT NULL",
    "CREATE INDEX entries_by_pack ON entries(pack)",
    """CREATE TABLE message_ids (
        channel TEXT NOT NULL, topic TEXT NOT NULL, id TEXT NOT NULL, entry TEXT NOT NULL,
        PRIMARY KEY(channel, topic, id)
    )""",
    "CREATE INDEX message_entry ON message_ids(entry)",
)
