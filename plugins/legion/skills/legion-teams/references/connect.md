# Check a Teams connection

Run `legion channel check --kind teams --account <id>` to check the verified binding and vault. Passive status checks the binding and dependencies and leaves the vault unchecked.

The receiver uses outbound Teams sockets and accepts text from the verified sender in the bound personal chat. Legion records readiness after the sockets connect. A disconnect record remains until recovery, and a stopped receiver has no live PID claim.

If a launch says Teams is unavailable, follow the reason it gives and retry. An attached launch can continue on the console. A detached wake or conduct attempt records the reason in the wake log and can be retried.
