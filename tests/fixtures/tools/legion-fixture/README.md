# Fourth-tool rehearsal

Sample Studio runs as `sample-cli` and uses an INI account profile. Its fixture payloads describe the `workspaceOpened` event, an opaque `room` ID and nested `workspace.extensions` and `workspace.marketplaces` listings. The shared CLI fake emits those listings without a real account.

The rehearsal checks member arguments and the account command. It follows the saved format choice into those arguments and regenerates the catalog, native hooks and options schema in a temporary plugin copy. The fixture declares its own rules file and import prefix, which setup reads offline.
