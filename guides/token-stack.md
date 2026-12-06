# The Token-Saving Stack

The tools from the [claude-token-operator-kit](https://github.com/albatrossflyon-coder/claude-token-operator-kit),
in three groups: what compresses tool output, what reads files smartly, and what keeps the
agent itself lean. Install commands below come from each tool's own README (checked December 2026).

---

## 1. RTK — Rust Token Killer

Repo: https://github.com/rtk-ai/rtk

A hook that rewrites shell commands so the agent reads compressed output: up to 90% less
command output, per its README. That's a cut in one part of input tokens, not 90% off the bill.
Built-in tools such as Read, Grep and Glob pass through untouched unless you turn on an RTK pipeline.

**Install:**
```bash
brew install rtk                 # macOS / Linux
winget install rtk-ai.rtk        # Windows
curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh
```

**Wire into Claude Code:**
```bash
rtk init -g
```

**Verify:**
```bash
rtk init --show    # all items should show [ok]
rtk gain           # token savings so far
```

---

## 2. jMunch family — read only what's needed

All by [jgravelle](https://github.com/jgravelle). Free for personal use; their READMEs say
commercial use needs a paid license.

| Tool | Repo | For | Install |
|------|------|-----|---------|
| jCodeMunch | [jcodemunch-mcp](https://github.com/jgravelle/jcodemunch-mcp) | Code: retrieves symbols, not whole files | `uv tool install jcodemunch-mcp` then `jcodemunch-mcp init` |
| jDocMunch | [jdocmunch-mcp](https://github.com/jgravelle/jdocmunch-mcp) | Docs: one section, not the whole file | `uv tool install jdocmunch-mcp` then `jdocmunch-mcp init` |
| jDataMunch | [jdatamunch-mcp](https://github.com/jgravelle/jdatamunch-mcp) | CSV, Excel, Parquet, JSONL: profiles and filtered rows | `claude mcp add jdatamunch -- uvx jdatamunch-mcp` |
| jmunch-mcp | [jmunch-mcp](https://github.com/jgravelle/jmunch-mcp) | Proxy that wraps one MCP server and shrinks its big responses | `pip install jmunch-mcp` |
| jragmunch | [jragmunch-cli](https://github.com/jgravelle/jragmunch-cli) | RAG CLI for headless `claude -p`, uses jCodeMunch retrieval | `pip install jragmunch` |

`init` writes each client's MCP config for you (Claude Code keeps it in `~/.claude.json`).
Each jmunch-mcp instance wraps a single upstream server, so wrap each one you want compressed.
Anything started with `uvx` needs `uvx` on PATH.

---

## 3. fff — Fast File Finder

Repo: https://github.com/dmtrKovalenko/fff (formerly fff.nvim)

Frecency-ranked file and content search with a resident index. MCP tools: `find_files`,
`grep`, `multi_grep`.

**Install:**
```bash
curl -L https://dmtrkovalenko.dev/install-fff-mcp.sh | bash                          # Linux / macOS
irm https://raw.githubusercontent.com/dmtrKovalenko/fff/main/install-mcp.ps1 | iex   # Windows PowerShell
```

The binary is `fff-mcp`. Register it with its absolute path so PATH doesn't matter:
```bash
claude mcp add --scope user fff -- /absolute/path/to/fff-mcp
```

**Use in CLAUDE.md:**
```
## File Search
- Find files by name → fff (mcp__fff__find_files)
- Search file contents → fff grep (mcp__fff__grep)
- NEVER use Bash grep or find
```

---

## 4. Keep the agent lean

| Tool | Repo | What it saves | Install |
|------|------|---------------|---------|
| caveman | [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) | Shorter answers and smaller tool output | `claude plugin marketplace add JuliusBrussee/caveman && claude plugin install caveman@caveman` |
| ponytail | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) | Shortest correct diff, less code to write and re-read | `/plugin marketplace add DietrichGebert/ponytail` then `/plugin install ponytail@ponytail` |
| cto | [nadimtuhin/claude-token-optimizer](https://github.com/nadimtuhin/claude-token-optimizer) | Smaller CLAUDE.md, so less loads at session start | `npx -y claude-token-optimizer measure` |

cto rewrites CLAUDE.md (it keeps a `.bak`), so copy yours first. Ponytail's own README says to
install it only from DietrichGebert/ponytail.

---

## Combined CLAUDE.md Block

Copy this into your project's CLAUDE.md to wire the file tools at once:

```markdown
## Token-Efficient Navigation

### Tool Priority
1. Code files (.py/.ts/.tsx) → jCodeMunch (`mcp__jcodemunch__*`)
2. Doc files (.md/.mdx/.rst) → jDocMunch (`mcp__jdocmunch__*`)
3. Data files (.json/.html) → jDataMunch (`mcp__jdatamunch__*`)
4. File search by name → fff (`mcp__fff__find_files`)
5. File content search → fff grep (`mcp__fff__grep`)

### Bash: allowed ONLY for
- git commands
- Package installs (npm install, pip install)
- CLI execution and build runners

### RTK hook active
All Bash output is compressed by RTK before hitting context.
Run `rtk gain` to see savings.
```

---

## MCP vs CLI token cost

Every connected MCP server loads its tool definitions into every turn, even when you
never call it. A CLI costs nothing until you run it. If a tool has a CLI equivalent,
prefer the CLI, and keep only the MCPs you actually use connected.

---

## Troubleshooting: tools silently stop working

If savings drop to zero with no error, check PATH first:

- RTK installs to `~/.cargo/bin`. If that folder is missing from PATH, the `rtk hook claude`
  PreToolUse hook fails silently.
- jDocMunch and jDataMunch need `uvx` on PATH.
- Register fff-mcp with an absolute path so PATH doesn't matter.
- Run `claude mcp list` to confirm each server shows as connected, and `rtk init --show`
  to confirm the hook.

---

Built by [Albatross AI](https://github.com/albatrossflyon-coder) — tools for contractors and builders who don't want to burn money on tokens.
