---
name: gauge
description: Token snapshot for the current Gemini CLI session
---

Run a token snapshot for the current Gemini CLI session.

## Steps

1. Run the CLI:
```bash
python "<path-to>/ai-token-dashboard/delivery/cli.py" --agent gemini
```
   Replace `<path-to>` with the folder you cloned ai-token-dashboard into.

2. If successful, report context %, cost, and message count.

3. If permission error: Gemini CLI history files are locked on Windows. Tell the user:
   > "Gemini history files are permission-restricted on Windows. Run from an elevated terminal or use the /usage command in Gemini CLI directly."

## Gemini-Specific Notes
- History files are in `~/.gemini/history/` — hash-named, no extension
- Gemini context windows are much larger (1M-2M tokens) — context % will read low
- Pricing is far cheaper than Claude per token (see the Pricing Reference in the README)
- Token data format: `usageMetadata.promptTokenCount` / `candidatesTokenCount`
