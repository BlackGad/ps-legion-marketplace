# Register one local account

Check the [installed version](install.md). Preview `legion account add agy agy-a` with closed input and apply the printed command after approval. Repeating the same ID skips completed work. A second account is refused.

The owner runs `agy login` in their terminal. The printed `legion account signin agy-a` opens that login. Ask the owner to confirm the intended account. [Quota](limits.md) can show a missing login but cannot confirm who signed in.

The CLI uses its usual profile for this computer login, even across different Legion homes. Legion keeps `HOME` and uses the recorded `configDir` only to identify the registration. It creates no folder there. No Legion or knowledge plugin is installed in Antigravity.

Use `legion account remove agy-a` to forget the registration. The installation and login stay in place.
