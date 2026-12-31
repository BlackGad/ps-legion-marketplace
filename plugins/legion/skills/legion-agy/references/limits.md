# Quota by model group

Use `legion limits --id agy-a --details` to see the five-hour and weekly percentages left for each group. Models within a group share both windows. The compact table takes the first matching window for the known groups. Use details to compare groups.

Legion reads `agy usage --json`. A missing reset time leaves the percentage visible. A group without buckets contributes no rows. A signed-out reply gives `not signed in`. Ask the owner to [sign in](accounts.md).

The reply gives no verified login identity or mapping from model flags to buckets. A spent group does not block the account. Choose a model with capacity under the owner's routing rules.
