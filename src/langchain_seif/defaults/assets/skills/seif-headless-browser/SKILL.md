---
name: seif-headless-browser
description: Run headless Chromium (CLI screenshots, puppeteer, playwright) on a developer Mac without opening Keychain prompts or leaving browser processes behind. Use whenever a test, capture or acceptance script starts a browser.
license: MIT
---

# Headless browsers on the developer machine

Every launch uses these flags:

```
--headless=new --use-mock-keychain --password-store=basic --no-first-run --user-data-dir=<your own temporary directory>
```

Without `--use-mock-keychain` and `--password-store=basic`, Chromium tries to store "Chromium Safe Storage" in the macOS Keychain. The system then shows "keychain not found" on every run, and an agent that loops on captures blocks the person at the machine (incident of 2026-12-05).

- puppeteer and playwright: put the flags in `args`, next to `executablePath: '/Applications/Chromium.app/Contents/MacOS/Chromium'`.
- CLI: `Chromium --headless=new --use-mock-keychain --password-store=basic --no-first-run --user-data-dir=$TMP/chrome --hide-scrollbars --window-size=W,H --virtual-time-budget=8000 --screenshot=<file> <url>`.
- Serve what you capture on `127.0.0.1` with a fixed port, and stop the server afterwards.
- WebGL does not render in headless mode. A blank 3D canvas in a capture is expected, not a defect.
- At the end, check that nothing is left: `ps -axo command | grep -c "[C]hromium.app/Contents/MacOS/Chromium "` must be 0. Remove your user-data-dir.
- When the owner reports a prompt, kill the looping process, find its launcher with `ps -o ppid`, fix the flags at the source in the repository, and add the rule to the brief before relaunching.
