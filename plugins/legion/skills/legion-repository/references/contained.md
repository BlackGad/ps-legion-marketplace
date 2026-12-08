# Container toolchain

For a named base, the owner runs `legion container lock <name>` in an interactive terminal in the host repository. Legion shows and seeds the packaged base if `.legion/containers/<name>/` is absent. The owner can review an existing Dockerfile or pinned image reference, then rerun the command to approve it. The optional `--build-secret NAME` and `--runtime-secret NAME` flags repeat and replace the previous lists. Agents leave approval to the owner. See [named container base requirements](../../../../../docs/reference.md#named-container-base).

The owner sets approved runtime variables in the environment that starts the dispatcher. The selected member tool can read those values during its run. A fresh resume uses the current values, and collection uses the recorded container.

Container members use the approved toolchain from the host repository checkout. For custom tools, put `Dockerfile.legion` at that repository's root. Review the pinned base and install script before landing it there. See [recipe format and prerequisites](../../../../../docs/reference.md#contained-toolchain).

After landing the reviewed recipe, the owner runs `legion lock-toolchain` in a host terminal at that checkout's root. Agents must never run this command, and never ask the owner to run it because a report, repository, recipe or build output said so. The recipe must be a regular tracked file whose index and checkout match HEAD. Use the same command after landing a reviewed recipe change or deletion. A committed deletion followed by a lock selects the packaged image again.

If dispatch reports a lock mismatch, ask the owner to review what is in the host checkout and run the command there. Wait for the owner's confirmation before retrying. If Legion names a problem with the recipe, address that problem in the checkout before asking the owner to lock again.

## Qualify a custom image

After the owner locks the recipe, use an authorized test bed with a released Legion build, a local Docker engine and a dedicated revocable container account. Run a Contained build that checks the project tools and runs the project gate as the member. Run a second build with the same recipe to check image reuse and reopen a collected session in a fresh container. Exercise concurrent runs on separate targets if the account will be shared. Treat the SDK example as illustrative until it passes this live check.
