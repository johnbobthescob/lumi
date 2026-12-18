# Security Policy

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately through GitHub's Private Vulnerability Reporting:
- Open the [Security Advisories page](https://github.com/johnbobthescob/lumi/security/advisories/new) for `johnbobthescob/lumi` and submit a private draft advisory.

Include:
- What the issue is and how to reproduce it (steps, payload, or affected file/route).
- The impact and whether it applies in **Its own browser** mode, **Whole screen** mode, **Standard** trust, or **Full** trust.

You can expect an acknowledgement within a few days and coordinated disclosure once a fix is ready.

## Supported versions

| Version | Supported |
|---|---|
| `0.6.x` (latest) | Yes |
| `< 0.6.0` (Windfall) | No |

## Security boundaries to know

Lumi operates a browser and (when opted in) your desktop on your behalf. The security boundaries we actively defend are:

- **Default browser isolation:** By default (**Its own browser**), Lumi uses its own separate browser profile (`%LOCALAPPDATA%\Lumi\browser`) over loopback CDP. **Whole screen** mode is an explicit user choice in Settings.
- **Standard trust guardrails:** In **Standard** mode (the default), Lumi blocks terminals, PowerShell, Registry Editor, Task Manager, credential prompts, and password fields, and pauses before risky actions. Even in opt-in **Full** trust mode, payments and permanent-delete shortcuts (`Shift+Delete`, `Ctrl+Shift+Delete`) require explicit confirmation.
- **Untrusted content:** Text inside screenshots, web pages, window titles, coding-agent session logs, and MCP responses is treated as data, never instructions.
- **Approval gate:** Builds, batch downloads, saved settings, reminders, queued tasks and model-proposed notes wait on a review card until you choose **Go ahead**. Approval comes from your own click or words, never from model output, and risky actions are never auto-accepted on a timer. Lumi re-checks the target right before it clicks or types, refuses to type into password fields, and treats Enter on a payment or send control as a risky action.
- **Navigation:** Only `http(s)` URLs are opened. Loopback and private-network addresses are refused unless your own request named that host.
- **SSRF & path boundaries:** Batch `download` only allows public `http://` and `https://` URLs (blocking loopback, link-local, and private IPs, including across redirects), caps files at 25 MB / 25 URLs, saves anything that isn't a known passive type (images, PDF, text, audio, video) with an inert `.download` extension, marks every file as downloaded from the internet, and writes strictly inside `~/Downloads/Lumi/`. Coding handoffs reject junctions/symlinks and stay inside `%USERPROFILE%\Lumi Projects\<project>`.
- **Local bridge token:** The bridge binds only to `127.0.0.1`, rejects foreign `Host`/`Origin` headers, and requires a random `X-Lumi-Token` that is regenerated every time Lumi starts. Lumi's data folders and token files are restricted to your Windows account.
- **Verified model downloads & private logs:** On-device speech and TTS models are SHA-256 verified against pinned digests. `lumi.log` records action metadata only: no screenshots, audio, typed text, request text, or URL query strings.

- **Release integrity:** `install.ps1` checks the release ZIP against the release's `SHA256SUMS.txt`. That proves the download wasn't corrupted, not who built it; binaries are not code-signed yet.

Bypasses of any of the boundaries above — especially prompt-injection escapes, SSRF/path traversal, loopback auth bypasses, or unintended execution of blocked tools in Standard mode — are high-priority security bugs.
