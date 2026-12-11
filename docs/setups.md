# Setups that work

These are real setups people run with Legion, each one short. For how to build them, see the [Windows worker guide](remote-windows.md), the [Linux worker guide](remote-linux.md) and the [technical reference](reference.md).
To add yours, tell us in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251) or use the "Share your setup" issue form.

## One Windows desktop, a container and a laptop worker

- **Machines:** a Windows 11 desktop runs the overseer. Members run locally, in a Linux container on the same desktop reached over SSH, and on a Windows laptop worker over SSH, prepared with `remote.ps1`.
- **Subscriptions and tools:** two Claude subscriptions (one keeps the overseer, one does builds and reviews), two Codex subscriptions (one of them signed in on three accounts: local, the container and the laptop, so they share one pool) and one Copilot subscription. The overseer is reached from a phone over Telegram, including offline voice messages.
- **What it solved:** work keeps going when one subscription runs low. Independent tasks run in parallel lanes. Every change gets a review from a second provider. The owner steers from the phone while away. Testing on a real second Windows machine and on Linux happens without leaving the desk.
- **Watch out for:** several accounts on one subscription share one quota, and `legion limits` shows them as one pool. In Git Bash on Windows, an argument that starts with `/` is turned into a path; set `MSYS_NO_PATHCONV=1` for such commands. A fresh Windows worker needed Legion 0.43.1 or newer to prepare Python by itself.
- **Legion version:** 0.43.1
- **Source:** the author

## A local model on a GPU worker

Pending the author's own story in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).

- **Machines:** a DGX Spark (ARM64 Linux) enrolled as a Linux SSH worker.
- **Subscriptions and tools:** NVIDIA Nemotron served by vLLM on the worker's loopback, and a Codex account pointed at that local provider.
- **What it solved:** a read-only Legion review gave the same report as a cloud-backed worker.
- **Watch out for:** the model has no quota, so `legion limits` shows it as unknown for now (a fix is planned).
- **Legion version:** to be added by the author
- **Source:** [#250](https://github.com/BlackGad/ps-legion-marketplace/issues/250)
