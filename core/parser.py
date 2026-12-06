"""
parser.py — AI Token Dashboard
Detects and reads session data for each supported AI agent.

Supported:
  - Claude Code (CC)         ~/.claude/projects/**/*.jsonl
  - Claude Code Desktop      same path as CC (same session format)
  - GitHub Copilot CLI       ~/.copilot/logs/process-*.log
  - Hermes Agent             ~/.hermes/state.db  (SQLite)
  - Claw Code                ~/.claw/sessions/**/*.jsonl  (ultraworkers/claw-code)
  - Gemini CLI               ~/.gemini/history/* (permission-restricted — limited support)
  - Goose                    not yet available — session format TBD
"""

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

# ── Model context limits ──────────────────────────────────────────────────────
# Keys are matched by prefix after normalising the model id (see _norm_model),
# so dated ids like "claude-haiku-4-5-20251001" and "claude-opus-4-6[1m]" work.
# Claude values: Anthropic model table, checked 2026-12-06.
MODEL_LIMITS = {
    # Claude 5 family: 1M context
    "claude-fable-5-2":  1_000_000,
    "claude-fable-5-1":  1_000_000,
    "claude-fable-5":    1_000_000,
    "claude-opus-5-5":   1_000_000,
    "claude-opus-5":     1_000_000,
    "claude-sonnet-5-5": 1_000_000,
    "claude-sonnet-5":   1_000_000,
    "claude-haiku-5-5":  1_000_000,
    # Claude 4.x still served
    "claude-opus-4-8":   1_000_000,
    "claude-opus-4-7":   1_000_000,
    "claude-opus-4-6":   1_000_000,
    "claude-sonnet-4-6": 1_000_000,
    "claude-haiku-4-5":  200_000,
    # Other agents' models
    "gpt-5.4":           272_000,
    "gemini-2.0-flash":  1_000_000,
    "gemini-1.5-pro":    2_000_000,
    "gemini-1.5-flash":  1_000_000,
}
DEFAULT_LIMIT = 200_000

COPILOT_MODEL_RE = re.compile(r"Using default model:\s+(.+)$")
COPILOT_SESSION_NAME_RE = re.compile(r'Session named:\s+"(.+)"')
COPILOT_WORKSPACE_RE = re.compile(r"Workspace initialized:\s+([0-9a-f-]+)")
COPILOT_UTILIZATION_RE = re.compile(
    r"CompactionProcessor: Utilization\s+([\d.]+)%\s+\((\d+)/(\d+)\s+tokens\)"
)

# ── Pricing per million tokens (USD) ─────────────────────────────────────────
# Anthropic first-party API rates, checked 2026-12-06. Update when rates change.
# cache_creation = 5-minute cache write (1.25x input). 1-hour writes cost 2x
# input and are priced separately when the usage record breaks them out.
# cache_read is NOT always 0.1x input on the newest models, so it is listed.
CLAUDE_PRICING = {
    #                    input  output  cache_read
    "claude-fable-5-2":  (8.00, 40.00, 0.20),
    "claude-fable-5-1":  (10.00, 50.00, 0.25),
    "claude-fable-5":    (10.00, 50.00, 1.00),
    "claude-opus-5-5":   (4.00, 20.00, 0.20),
    "claude-opus-5":     (5.00, 25.00, 0.50),
    "claude-opus-4-8":   (5.00, 25.00, 0.50),
    "claude-opus-4-7":   (5.00, 25.00, 0.50),
    "claude-opus-4-6":   (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5":   (2.00, 10.00, 0.20),
    "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    # Haiku 5.5 is tiered: these rates apply up to 100K prompt tokens,
    # HAIKU_5_5_LONG applies above that (see claude_rates()).
    "claude-haiku-5-5":  (0.10, 0.50, 0.01),  # cache read assumed 0.1x input
    "claude-haiku-4-5":  (1.00, 5.00, 0.10),
}
HAIKU_5_5_LONG = (0.50, 2.50, 0.05)  # cache read assumed 0.1x input
# Unknown Claude models fall back to Sonnet-tier rates so cost is never zero.
CLAUDE_FALLBACK = "claude-sonnet-4-6"

PRICING = {
    "gemini": {
        "input":  0.075,
        "output": 0.30,
    },
}


def _norm_model(model: str) -> str:
    """Lower-case, drop a provider prefix ("anthropic/...") and a "[1m]" tag."""
    m = (model or "").strip().lower()
    m = m.split("/")[-1]
    m = re.sub(r"\[.*?\]$", "", m)
    return m


def _lookup(table: dict, model: str):
    """Longest-prefix match of a normalised model id against a table's keys."""
    m = _norm_model(model)
    for key in sorted(table, key=len, reverse=True):
        if m == key or m.startswith(key + "-") or m.startswith(key + "@"):
            return table[key]
    return None


def context_limit_for(model: str) -> int:
    return _lookup(MODEL_LIMITS, model) or DEFAULT_LIMIT


def claude_rates(model: str, prompt_tokens: int = 0) -> dict:
    """Per-million USD rates for a Claude model id (any dated/tagged form)."""
    rates = _lookup(CLAUDE_PRICING, model)
    if rates is None:
        rates = CLAUDE_PRICING[CLAUDE_FALLBACK]
    if _norm_model(model).startswith("claude-haiku-5-5") and prompt_tokens > 100_000:
        rates = HAIKU_5_5_LONG
    inp, out, cache_read = rates
    return {
        "input":             inp,
        "cache_creation":    inp * 1.25,   # 5-minute write
        "cache_creation_1h": inp * 2.0,    # 1-hour write
        "cache_read":        cache_read,
        "output":            out,
    }


def claude_message_cost(model: str, usage: dict) -> float:
    """Cost in USD of one assistant message's usage record."""
    fresh = usage.get("input_tokens", 0) or 0
    read = usage.get("cache_read_input_tokens", 0) or 0
    write = usage.get("cache_creation_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    p = claude_rates(model, fresh + read + write)

    # Newer usage records split cache writes by TTL; price each at its rate.
    split = usage.get("cache_creation") or {}
    w5 = split.get("ephemeral_5m_input_tokens")
    w1h = split.get("ephemeral_1h_input_tokens")
    if isinstance(w5, int) or isinstance(w1h, int):
        write_cost = (w5 or 0) / 1e6 * p["cache_creation"] + (w1h or 0) / 1e6 * p["cache_creation_1h"]
    else:
        write_cost = write / 1e6 * p["cache_creation"]

    return (
        fresh / 1e6 * p["input"]
        + write_cost
        + read / 1e6 * p["cache_read"]
        + out / 1e6 * p["output"]
    )


@dataclass
class SessionData:
    agent:         str   = "unknown"
    model:         str   = "unknown"
    session_file:  str   = ""
    input_tokens:  int   = 0
    output_tokens: int   = 0
    cache_read:    int   = 0
    cache_write:   int   = 0
    total_context: int   = 0
    context_limit: int   = DEFAULT_LIMIT
    context_pct:   float = 0.0
    messages:      int   = 0
    tool_calls:    int   = 0
    cost_usd:      float = 0.0
    compacted:     bool  = False
    output_total:  int   = 0
    error:         str   = ""
    extra:         dict  = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# Claude Code / Claude Code Desktop
# ─────────────────────────────────────────────────────────────────────────────

def find_cc_session() -> Path | None:
    """Most-recently-modified *.jsonl under ~/.claude/projects/."""
    base = Path.home() / ".claude" / "projects"
    if not base.exists():
        return None
    files = list(base.rglob("*.jsonl"))
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def parse_cc(path: Path | None = None) -> SessionData:
    """Parse a Claude Code JSONL session file."""
    data = SessionData(agent="Claude Code")

    if path is None:
        path = find_cc_session()
    if path is None or not path.exists():
        data.error = "No CC session found. Start Claude Code first."
        return data

    data.session_file = path.name
    latest_usage: dict = {}
    total_cost = 0.0

    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg = entry.get("message", {})
                if msg.get("role") == "assistant" and "usage" in msg:
                    u = msg["usage"]
                    latest_usage = u
                    data.model = msg.get("model", data.model)
                    data.messages += 1
                    data.output_total += u.get("output_tokens", 0)

                    total_cost += claude_message_cost(data.model, u)

                if entry.get("type") in ("tool_use", "create") or (
                    isinstance(msg.get("content"), list)
                    and any(c.get("type") == "tool_use" for c in msg.get("content", []))
                ):
                    data.tool_calls += 1

                if entry.get("type") == "system" and "compact" in str(entry).lower():
                    data.compacted = True

    except (IOError, OSError) as e:
        data.error = str(e)
        return data

    data.input_tokens  = latest_usage.get("input_tokens", 0)
    data.output_tokens = latest_usage.get("output_tokens", 0)
    data.cache_read    = latest_usage.get("cache_read_input_tokens", 0)
    data.cache_write   = latest_usage.get("cache_creation_input_tokens", 0)
    data.cost_usd      = total_cost
    data.extra["rates"] = claude_rates(data.model, data.input_tokens + data.cache_read + data.cache_write)
    data.total_context = data.input_tokens + data.cache_read + data.cache_write
    data.context_limit = context_limit_for(data.model)
    data.context_pct   = min(100.0, data.total_context / data.context_limit * 100)
    return data


# ─────────────────────────────────────────────────────────────────────────────
# GitHub Copilot CLI
# ─────────────────────────────────────────────────────────────────────────────

def find_copilot_log() -> Path | None:
    """Most-recently-modified Copilot process log under ~/.copilot/logs/."""
    base = Path.home() / ".copilot" / "logs"
    if not base.exists():
        return None
    files = list(base.glob("process-*.log"))
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def parse_copilot(path: Path | None = None) -> SessionData:
    """
    Parse Copilot CLI process logs.

    Current Copilot logs expose session identity, active model, and compaction
    utilization. They do not expose a per-turn input/output/cache breakdown, so
    the dashboard reports total context accurately and marks the detailed token
    breakdown as unavailable.
    """
    data = SessionData(agent="GitHub Copilot CLI")

    if path is None:
        path = find_copilot_log()
    if path is None or not path.exists():
        data.error = "No Copilot log found. Start GitHub Copilot CLI first."
        return data

    data.session_file = path.name
    latest_total_context = 0
    latest_context_limit = context_limit_for(data.model)
    latest_context_pct = 0.0

    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue

                if "Sending request to the AI model" in line:
                    data.messages += 1

                model_match = COPILOT_MODEL_RE.search(line)
                if model_match:
                    data.model = model_match.group(1).strip()

                session_match = COPILOT_SESSION_NAME_RE.search(line)
                if session_match:
                    data.session_file = session_match.group(1).strip()
                    data.extra["title"] = data.session_file

                workspace_match = COPILOT_WORKSPACE_RE.search(line)
                if workspace_match:
                    data.extra["workspace_id"] = workspace_match.group(1)

                utilization_match = COPILOT_UTILIZATION_RE.search(line)
                if utilization_match:
                    latest_context_pct = float(utilization_match.group(1))
                    latest_total_context = int(utilization_match.group(2))
                    latest_context_limit = int(utilization_match.group(3))

                lower_line = line.lower()
                if "compact" in lower_line and "below threshold" not in lower_line:
                    data.compacted = True

    except (IOError, OSError) as e:
        data.error = str(e)
        return data

    if data.model == "unknown":
        data.model = "gpt-5.4"

    data.total_context = latest_total_context
    data.context_limit = latest_context_limit or context_limit_for(data.model)
    data.context_pct = (
        latest_context_pct
        if latest_context_pct
        else min(100.0, data.total_context / max(data.context_limit, 1) * 100)
    )
    data.input_tokens = 0
    data.output_tokens = 0
    data.cache_read = 0
    data.cache_write = 0
    data.output_total = 0
    data.extra["cost_unavailable"] = True
    data.extra["usage_source"] = "copilot-log-utilization"
    data.extra["token_breakdown_unavailable"] = True
    data.extra["log_file"] = path.name
    return data


# ─────────────────────────────────────────────────────────────────────────────
# Hermes Agent
# ─────────────────────────────────────────────────────────────────────────────

def find_hermes_db() -> Path | None:
    return Path.home() / ".hermes" / "state.db"


def parse_hermes(session_id: str | None = None) -> SessionData:
    """Read latest (or specified) session from Hermes state.db."""
    data = SessionData(agent="Hermes")

    db_path = find_hermes_db()
    if db_path is None or not db_path.exists():
        data.error = "Hermes state.db not found. Is Hermes installed?"
        return data

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row

        if session_id:
            row = conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC LIMIT 1"
            ).fetchone()

        if not row:
            data.error = "No Hermes sessions found."
            conn.close()
            return data

        data.session_file  = row["id"]
        data.model         = row["model"] or "unknown"
        data.messages      = row["message_count"] or 0
        data.tool_calls    = row["tool_call_count"] or 0
        data.input_tokens  = row["input_tokens"] or 0
        data.output_tokens = row["output_tokens"] or 0
        data.cache_read    = row["cache_read_tokens"] or 0
        data.cache_write   = row["cache_write_tokens"] or 0
        data.cost_usd      = row["estimated_cost_usd"] or 0.0
        data.extra["actual_cost_usd"]  = row["actual_cost_usd"]
        data.extra["reasoning_tokens"] = row["reasoning_tokens"] or 0
        data.extra["title"]            = row["title"] or ""

        data.total_context = data.input_tokens + data.cache_read + data.cache_write
        data.context_limit = context_limit_for(data.model)
        data.context_pct   = min(100.0, data.total_context / data.context_limit * 100)
        # output_total for velocity calc
        data.output_total  = data.output_tokens

        conn.close()

    except (sqlite3.Error, KeyError) as e:
        data.error = f"Hermes DB error: {e}"

    return data


# ─────────────────────────────────────────────────────────────────────────────
# Gemini CLI  (limited — history files are permission-restricted on Windows)
# ─────────────────────────────────────────────────────────────────────────────

def parse_gemini() -> SessionData:
    data = SessionData(agent="Gemini CLI")
    history_dir = Path.home() / ".gemini" / "history"

    if not history_dir.exists():
        data.error = "Gemini history not found. Is Gemini CLI installed?"
        return data

    files = sorted(history_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        data.error = "No Gemini history files found."
        return data

    try:
        raw = files[0].read_text(encoding="utf-8", errors="ignore")
        entry = json.loads(raw)
        usage = entry.get("usageMetadata", {})
        data.session_file  = files[0].name[:16]
        data.model         = entry.get("model", "gemini-2.0-flash")
        data.input_tokens  = usage.get("promptTokenCount", 0)
        data.output_tokens = usage.get("candidatesTokenCount", 0)
        data.messages      = entry.get("turnCount", 0)
        data.total_context = data.input_tokens
        data.context_limit = _lookup(MODEL_LIMITS, data.model) or 1_000_000
        data.context_pct   = min(100.0, data.total_context / data.context_limit * 100)

        p = PRICING["gemini"]
        data.cost_usd = (
            (data.input_tokens  / 1e6) * p["input"] +
            (data.output_tokens / 1e6) * p["output"]
        )
        data.output_total = data.output_tokens

    except PermissionError:
        data.error = "Gemini history files are permission-restricted on this system."
    except (json.JSONDecodeError, OSError, KeyError) as e:
        data.error = f"Gemini parse error: {e}"

    return data


# ─────────────────────────────────────────────────────────────────────────────
# Claw Code  (ultraworkers/claw-code — open-source Rust Claude Code parity)
# Session path: ~/.claw/sessions/**/*.jsonl  OR  ./.claw/sessions/**/*.jsonl
# JSONL format mirrors CC exactly: same usage fields per assistant message.
# ─────────────────────────────────────────────────────────────────────────────

def find_claw_session() -> Path | None:
    """Most-recently-modified *.jsonl under ~/.claw/sessions/ or ./.claw/sessions/."""
    candidates: list[Path] = []
    for base in (Path.home() / ".claw" / "sessions", Path(".claw") / "sessions"):
        if base.exists():
            candidates.extend(base.rglob("*.jsonl"))
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def parse_claw(path: Path | None = None) -> SessionData:
    """Parse a Claw Code JSONL session file (same format as Claude Code)."""
    data = SessionData(agent="Claw Code")

    if path is None:
        path = find_claw_session()
    if path is None or not path.exists():
        data.error = "No Claw Code session found. Run `claw` first."
        return data

    data.session_file = path.name
    latest_usage: dict = {}
    total_cost = 0.0

    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg = entry.get("message", {})
                if msg.get("role") == "assistant" and "usage" in msg:
                    u = msg["usage"]
                    latest_usage = u
                    data.model = msg.get("model", data.model)
                    data.messages += 1
                    data.output_total += u.get("output_tokens", 0)

                    total_cost += claude_message_cost(data.model, u)

                if isinstance(msg.get("content"), list) and any(
                    c.get("type") == "tool_use" for c in msg.get("content", [])
                ):
                    data.tool_calls += 1

    except (IOError, OSError) as e:
        data.error = str(e)
        return data

    data.input_tokens  = latest_usage.get("input_tokens", 0)
    data.output_tokens = latest_usage.get("output_tokens", 0)
    data.cache_read    = latest_usage.get("cache_read_input_tokens", 0)
    data.cache_write   = latest_usage.get("cache_creation_input_tokens", 0)
    data.cost_usd      = total_cost
    data.extra["rates"] = claude_rates(data.model, data.input_tokens + data.cache_read + data.cache_write)
    data.total_context = data.input_tokens + data.cache_read + data.cache_write
    data.context_limit = context_limit_for(data.model)
    data.context_pct   = min(100.0, data.total_context / data.context_limit * 100)
    return data


# ─────────────────────────────────────────────────────────────────────────────
# Goose  (placeholder — session format not yet available)
# ─────────────────────────────────────────────────────────────────────────────

def parse_goose() -> SessionData:
    data = SessionData(agent="Goose")
    data.error = "Goose support coming soon."
    return data


# ─────────────────────────────────────────────────────────────────────────────
# Auto-detect
# ─────────────────────────────────────────────────────────────────────────────

AGENTS = {
    "cc":      parse_cc,
    "claude":  parse_cc,
    "desktop": parse_cc,
    "copilot": parse_copilot,
    "hermes":  parse_hermes,
    "claw":    parse_claw,
    "gemini":  parse_gemini,
    "goose":   parse_goose,
}


def parse_agent(agent: str = "cc", **kwargs) -> SessionData:
    fn = AGENTS.get(agent.lower())
    if fn is None:
        d = SessionData()
        d.error = f"Unknown agent '{agent}'. Choose: {', '.join(AGENTS)}"
        return d
    return fn(**kwargs)
