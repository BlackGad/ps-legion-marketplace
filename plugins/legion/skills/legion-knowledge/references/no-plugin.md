# Markdown fallback

Follow the lookup order in [consult.md](consult.md). Use the hub and topic `_index.md` files to find and read owner notes and active baseline articles as Markdown. Import waits for an overseer session with the wiki plugin.

For a new note, pick a relevant owner topic, place a sanitised raw Markdown note in that topic's `inbox/`, and leave it for the next llm-wiki compile. Do not put a content `inbox/` at the hub root. If no topic or inbox exists, report that filing is pending setup; do not invent a wiki structure. Re-read the raw note and apply [file.md](file.md) before considering it filed. Then commit the note in the configured hub as [file.md](file.md) says (the hub named by the pointer in [consult.md](consult.md), not a fixed default).
