# Setups that work

These are real setups people run with Legion, each one short. For how to build them, see the [Windows worker guide](remote-windows.md), the [Linux worker guide](remote-linux.md) and the [technical reference](reference.md).
To add yours, tell us in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251) or use the "Share your setup" issue form.

## One Windows desktop, with test workers on Linux and Windows

- **Machines:** a Windows 11 desktop runs the overseer and the members. Two test workers check Legion itself: a Linux container on the desktop and a Windows laptop over SSH, prepared with one `remote.ps1` run.
- **Subscriptions and tools:** two Claude, two Codex and one Copilot subscription. The overseer prefers Claude Code with Opus. Builds and reviews go to different providers, so every change gets a second opinion from another vendor's model; Copilot adds Google's Gemini and xAI's Grok. Mostly driven from a phone over Telegram, sometimes by voice, transcribed offline.
- **What it solved:** work keeps moving when one subscription runs low, and independent tasks run side by side. The owner steers from the phone while away.
- **Watch out for:** keep the overseer's own subscription for the overseer and send builds and reviews to the others, or the session that leads the work runs dry first. Several accounts signed in to one subscription share one quota; `legion limits` shows them as one pool.
- **Legion version:** 0.43.1
- **Source:** [comment in #251](https://github.com/BlackGad/ps-legion-marketplace/issues/251#issuecomment-7630919700)

## A local model on a GPU worker

Pending the author's own story in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).

- **Machines:** a DGX Spark (ARM64 Linux) enrolled as a Linux SSH worker.
- **Subscriptions and tools:** NVIDIA Nemotron served by vLLM on the worker's loopback, and a Codex account pointed at that local provider.
- **What it solved:** a read-only Legion review gave the same report as a cloud-backed worker.
- **Watch out for:** the model has no quota, so `legion limits` shows it as unknown for now (a fix is planned).
- **Legion version:** to be added by the author
- **Source:** [#250](https://github.com/BlackGad/ps-legion-marketplace/issues/250)
