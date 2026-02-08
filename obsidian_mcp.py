#!/usr/bin/env python3
"""
Obsidian MCP Server - Save Claude conversations to your Obsidian vault
"""

import logging
import os
import re
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

log = logging.getLogger("obsidian-mcp")

# Initialize MCP server
mcp = FastMCP("obsidian-vault")

# Configure your vault path (can also use env var)
VAULT_PATH = Path(os.getenv("OBSIDIAN_VAULT_PATH", "~/Documents/ObsidianVault")).expanduser()
DEFAULT_FOLDER = "Claude Conversations"
DAILY_NOTES_FOLDER = "Daily Notes"
DAILY_NOTE_FORMAT = "%Y-%m-%d"  # e.g., 2025-01-30.md

# Regex for valid date format (YYYY-MM-DD)
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

 
class VaultPathError(ValueError):
    """Raised when a path escapes the vault boundary."""

    pass


def validate_vault_path(path: str) -> Path:
    """
    Validate that a path resolves within the vault.

    Args:
        path: Relative path within the vault

    Returns:
        Resolved Path object

    Raises:
        VaultPathError: If the path escapes the vault boundary
    """
    # Resolve both paths to handle .. and symlinks
    vault_resolved = VAULT_PATH.resolve()
    filepath = (VAULT_PATH / path).resolve()

    if not filepath.is_relative_to(vault_resolved):
        raise VaultPathError(f"Path escapes vault boundary: {path}")

    return filepath


def escape_yaml_string(value: str) -> str:
    """Escape a string for safe YAML inclusion."""
    # If it contains special characters, quote and escape
    if any(c in value for c in ':"\'\\#\n\r'):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
        return f'"{escaped}"'
    return value


def validate_date_format(date: str) -> bool:
    """Validate date string is in YYYY-MM-DD format."""
    if not DATE_PATTERN.match(date):
        return False
    # Also validate it's a real date
    try:
        datetime.strptime(date, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def get_frontmatter(title: str, tags: list[str] | None = None, source: str = "claude-code") -> str:
    """Generate YAML frontmatter for the note."""
    tags = tags or []
    safe_title = escape_yaml_string(title)
    return f"""---
title: {safe_title}
date: {datetime.now().strftime("%Y-%m-%d %H:%M")}
source: {source}
tags: [{", ".join(tags)}]
---

"""


def get_daily_note_path() -> Path:
    """Get path to today's daily note."""
    today = datetime.now().strftime(DAILY_NOTE_FORMAT)
    daily_dir = VAULT_PATH / DAILY_NOTES_FOLDER
    daily_dir.mkdir(parents=True, exist_ok=True)
    return daily_dir / f"{today}.md"


def ensure_daily_note_exists() -> Path:
    """Create today's daily note if it doesn't exist."""
    filepath = get_daily_note_path()
    if not filepath.exists():
        today = datetime.now()
        content = f"""---
title: {today.strftime("%A, %B %d, %Y")}
date: {today.strftime("%Y-%m-%d")}
type: daily-note
---

# {today.strftime("%A, %B %d, %Y")}

## Notes

"""
        filepath.write_text(content, encoding="utf-8")
    return filepath


def find_backlink_candidates(content: str, vault_path: Path) -> list[str]:
    """Scan vault for existing notes that might be relevant to link."""
    candidates = []
    existing_notes = {}
    for md_file in vault_path.rglob("*.md"):
        note_name = md_file.stem.lower()
        existing_notes[note_name] = md_file.stem
    
    content_lower = content.lower()
    for note_lower, note_original in existing_notes.items():
        if len(note_lower) >= 3 and note_lower in content_lower:
            candidates.append(note_original)
    
    return candidates[:10]


def insert_backlinks(content: str, backlinks: list[str]) -> str:
    """Insert [[backlinks]] into content where relevant terms appear.

    Skips code blocks (``` ... ```) and inline code (` ... `) to avoid
    breaking markdown formatting.
    """
    remaining = list(backlinks)

    code_pattern = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")
    parts = code_pattern.split(content)
    result_parts = []

    for i, part in enumerate(parts):
        if i % 2 == 1:
            result_parts.append(part)
        else:
            modified = part
            for link in list(remaining):
                pattern = re.compile(rf"\b({re.escape(link)})\b", re.IGNORECASE)
                if pattern.search(modified):
                    modified = pattern.sub(rf"[[\1]]", modified, count=1)
                    remaining.remove(link)
            result_parts.append(modified)

    return "".join(result_parts)


def sanitize_filename(title: str) -> str:
    """Convert title to valid filename."""
    sanitized = re.sub(r'[<>:"/\\|?*]', '', title)
    return sanitized.strip()[:100]


@mcp.tool()
def save_note(
    title: str,
    content: str,
    tags: list[str] | None = None,
    folder: str | None = None,
    auto_backlinks: bool = True
) -> str:
    """
    Save a new note to your Obsidian vault.
    
    Args:
        title: Note title (will become filename)
        content: Markdown content of the note
        tags: Optional list of tags for frontmatter
        folder: Subfolder in vault (default: "Claude Conversations")
        auto_backlinks: Whether to auto-detect and insert [[backlinks]]
    
    Returns:
        Path to the created note
    """
    folder = folder or DEFAULT_FOLDER
    try:
        target_dir = validate_vault_path(folder)
    except VaultPathError as e:
        return f"Error: {e}"
    target_dir.mkdir(parents=True, exist_ok=True)

    if auto_backlinks:
        backlinks = find_backlink_candidates(content, VAULT_PATH)
        if backlinks:
            content = insert_backlinks(content, backlinks)
    
    full_content = get_frontmatter(title, tags) + content
    
    filename = sanitize_filename(title) + ".md"
    filepath = target_dir / filename
    
    if filepath.exists():
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{sanitize_filename(title)}_{timestamp}.md"
        filepath = target_dir / filename
    
    filepath.write_text(full_content, encoding="utf-8")
    return f"✓ Saved to: {filepath.relative_to(VAULT_PATH)}"


@mcp.tool()
def append_to_note(
    path: str,
    content: str,
    heading: str | None = None,
    auto_backlinks: bool = True
) -> str:
    """
    Append content to an existing note.

    Args:
        path: Relative path to note (e.g., "Projects/my-note.md")
        content: Markdown content to append
        heading: Optional heading to add before content (e.g., "## New Section")
        auto_backlinks: Whether to auto-detect and insert [[backlinks]]

    Returns:
        Confirmation message
    """
    try:
        filepath = validate_vault_path(path)
    except VaultPathError as e:
        return f"Error: {e}"
    if not filepath.exists():
        return f"Error: Note not found at {path}"
    
    if auto_backlinks:
        backlinks = find_backlink_candidates(content, VAULT_PATH)
        if backlinks:
            content = insert_backlinks(content, backlinks)
    
    existing = filepath.read_text(encoding="utf-8")
    
    # Build append block
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    append_block = f"\n\n---\n*Added: {timestamp}*\n\n"
    if heading:
        append_block += f"{heading}\n\n"
    append_block += content
    
    filepath.write_text(existing + append_block, encoding="utf-8")
    return f"✓ Appended to: {path}"


@mcp.tool()
def append_to_daily(
    content: str,
    heading: str | None = None,
    auto_backlinks: bool = True
) -> str:
    """
    Append content to today's daily note. Creates the daily note if it doesn't exist.
    
    Args:
        content: Markdown content to append
        heading: Optional heading (e.g., "## Meeting Notes", "### Claude Chat")
        auto_backlinks: Whether to auto-detect and insert [[backlinks]]
    
    Returns:
        Confirmation message
    """
    filepath = ensure_daily_note_exists()
    
    if auto_backlinks:
        backlinks = find_backlink_candidates(content, VAULT_PATH)
        if backlinks:
            content = insert_backlinks(content, backlinks)
    
    existing = filepath.read_text(encoding="utf-8")
    
    # Build append block with timestamp
    timestamp = datetime.now().strftime("%H:%M")
    append_block = f"\n\n"
    if heading:
        append_block += f"{heading}\n"
    append_block += f"*{timestamp}*\n\n"
    append_block += content
    
    filepath.write_text(existing + append_block, encoding="utf-8")
    return f"✓ Added to daily note: {DAILY_NOTES_FOLDER}/{filepath.name}"


@mcp.tool()
def get_daily_note(date: str | None = None) -> str:
    """
    Get the content of a daily note.

    Args:
        date: Date in YYYY-MM-DD format (default: today)

    Returns:
        Content of the daily note, or error if not found
    """
    if date:
        if not validate_date_format(date):
            return f"Error: Invalid date format '{date}'. Use YYYY-MM-DD."
        filepath = VAULT_PATH / DAILY_NOTES_FOLDER / f"{date}.md"
    else:
        filepath = get_daily_note_path()

    if not filepath.exists():
        if date:
            return f"No daily note found for {date}"
        # Create today's note if it doesn't exist
        filepath = ensure_daily_note_exists()

    return filepath.read_text(encoding="utf-8")


@mcp.tool()
def list_daily_notes(limit: int = 10) -> list[dict]:
    """
    List recent daily notes.

    Args:
        limit: Maximum number of notes to return (1-100)

    Returns:
        List of daily notes with date and preview
    """
    # Validate limit
    limit = max(1, min(100, limit))

    daily_dir = VAULT_PATH / DAILY_NOTES_FOLDER
    if not daily_dir.exists():
        return []

    notes = []
    for md_file in sorted(daily_dir.glob("*.md"), reverse=True)[:limit]:
        try:
            content = md_file.read_text(encoding="utf-8")
            # Get first non-frontmatter, non-empty line as preview
            lines = content.split("---", 2)[-1].strip().split("\n")
            preview = next((l for l in lines if l.strip() and not l.startswith("#")), "")
            notes.append({
                "date": md_file.stem,
                "preview": preview[:100] + "..." if len(preview) > 100 else preview
            })
        except Exception as e:
            log.debug("Failed to read daily note %s: %s", md_file, e)
            continue
    
    return notes


@mcp.tool()
def search_vault(query: str, limit: int = 10) -> list[dict]:
    """
    Search your Obsidian vault for notes matching a query.

    Args:
        query: Search term (searches titles and content)
        limit: Max results to return (1-100)

    Returns:
        List of matching notes with title, path, and snippet
    """
    # Validate limit
    limit = max(1, min(100, limit))

    results = []
    query_lower = query.lower()
    
    for md_file in VAULT_PATH.rglob("*.md"):
        try:
            content = md_file.read_text(encoding="utf-8")
            title = md_file.stem
            
            if query_lower in title.lower() or query_lower in content.lower():
                idx = content.lower().find(query_lower)
                if idx != -1:
                    start, end = max(0, idx - 50), min(len(content), idx + 100)
                    snippet = "..." + content[start:end].replace("\n", " ") + "..."
                else:
                    snippet = content[:150].replace("\n", " ") + "..."
                
                results.append({
                    "title": title,
                    "path": str(md_file.relative_to(VAULT_PATH)),
                    "snippet": snippet
                })
                
                if len(results) >= limit:
                    break
        except Exception as e:
            log.debug("Failed to search %s: %s", md_file, e)
            continue
    
    return results


@mcp.tool()
def list_folders() -> list[str]:
    """List all folders in your Obsidian vault."""
    folders = set()
    for item in VAULT_PATH.rglob("*"):
        if item.is_dir() and not item.name.startswith("."):
            folders.add(str(item.relative_to(VAULT_PATH)))
    return sorted(folders)


@mcp.tool()
def list_tags() -> list[str]:
    """Extract all unique tags used across your vault."""
    tags = set()
    # Match #tag but not ## headings (require non-space after #, preceded by whitespace or start-of-line)
    tag_pattern = re.compile(r'(?:^|(?<=\s))#([a-zA-Z][a-zA-Z0-9_/-]*)')
    code_block_pattern = re.compile(r"```[\s\S]*?```")

    for md_file in VAULT_PATH.rglob("*.md"):
        try:
            content = md_file.read_text(encoding="utf-8")
            # Strip code blocks before extracting tags
            stripped = code_block_pattern.sub("", content)
            tags.update(tag_pattern.findall(stripped))
        except Exception as e:
            log.debug("Failed to read %s: %s", md_file, e)
            continue

    return sorted(tags)


@mcp.tool()
def get_note(path: str) -> str:
    """
    Read the content of a specific note.

    Args:
        path: Relative path to note in vault (e.g., "Projects/my-note.md")

    Returns:
        Full content of the note
    """
    try:
        filepath = validate_vault_path(path)
    except VaultPathError as e:
        return f"Error: {e}"
    if not filepath.exists():
        return f"Error: Note not found at {path}"
    return filepath.read_text(encoding="utf-8")


@mcp.tool()
def save_conversation_summary(
    title: str,
    summary: str,
    what_we_did: list[str],
    key_decisions: list[str] | None = None,
    files_modified: list[str] | None = None,
    code_snippets: list[dict] | None = None,
    open_questions: list[str] | None = None,
    next_steps: list[str] | None = None,
    tags: list[str] | None = None,
    project: str | None = None,
    auto_backlinks: bool = True
) -> str:
    """
    Save a structured summary of a Claude Code conversation to Obsidian.
    
    Args:
        title: Short descriptive title (e.g., "Building Obsidian MCP Server")
        summary: 2-3 sentence overview of the conversation
        what_we_did: List of main accomplishments/topics covered
        key_decisions: Important decisions or choices made
        files_modified: List of files created/edited (paths)
        code_snippets: List of {"language": "python", "description": "...", "code": "..."} 
        open_questions: Unresolved questions or uncertainties
        next_steps: Action items or future work
        tags: Tags for categorization
        project: Project name (creates subfolder under Conversations)
        auto_backlinks: Whether to auto-detect and insert [[backlinks]]
    
    Returns:
        Path to the created summary note
    """
    # Determine folder
    base_folder = "Claude Conversations"
    if project:
        folder = f"{base_folder}/{sanitize_filename(project)}"
    else:
        folder = base_folder
    
    target_dir = VAULT_PATH / folder
    target_dir.mkdir(parents=True, exist_ok=True)
    
    # Build the note content
    now = datetime.now()
    date_str = now.strftime("%Y-%m-%d")
    time_str = now.strftime("%H:%M")

    # Frontmatter with proper YAML escaping
    all_tags = ["claude-conversation"] + (tags or [])
    safe_title = escape_yaml_string(title)
    safe_project = escape_yaml_string(project or "general")
    content = f"""---
title: {safe_title}
date: {date_str}
time: {time_str}
type: conversation-summary
project: {safe_project}
tags: [{", ".join(all_tags)}]
---

# {title}

> [!info] Conversation Summary
> **Date:** {now.strftime("%A, %B %d, %Y")} at {time_str}
> **Project:** {project or "General"}

## Summary

{summary}

## What We Did

"""
    for item in what_we_did:
        content += f"- {item}\n"
    
    if key_decisions:
        content += "\n## Key Decisions\n\n"
        for decision in key_decisions:
            content += f"- {decision}\n"
    
    if files_modified:
        content += "\n## Files Modified\n\n"
        for f in files_modified:
            content += f"- `{f}`\n"
    
    if code_snippets:
        content += "\n## Code Snippets\n\n"
        for snippet in code_snippets:
            desc = snippet.get("description", "")
            lang = snippet.get("language", "")
            code = snippet.get("code", "")
            if desc:
                content += f"### {desc}\n\n"
            content += f"```{lang}\n{code}\n```\n\n"
    
    if open_questions:
        content += "\n## Open Questions\n\n"
        for q in open_questions:
            content += f"- [ ] {q}\n"
    
    if next_steps:
        content += "\n## Next Steps\n\n"
        for step in next_steps:
            content += f"- [ ] {step}\n"
    
    # Add link to daily note
    content += f"\n---\n*Linked from: [[{date_str}]]*\n"
    
    # Auto-backlinks
    if auto_backlinks:
        backlinks = find_backlink_candidates(content, VAULT_PATH)
        if backlinks:
            content = insert_backlinks(content, backlinks)
    
    # Save file
    filename = f"{date_str} - {sanitize_filename(title)}.md"
    filepath = target_dir / filename
    
    if filepath.exists():
        timestamp = now.strftime("%H%M%S")
        filename = f"{date_str} - {sanitize_filename(title)} ({timestamp}).md"
        filepath = target_dir / filename
    
    filepath.write_text(content, encoding="utf-8")
    
    # Also add reference to today's daily note
    try:
        daily_path = ensure_daily_note_exists()
        daily_content = daily_path.read_text(encoding="utf-8")
        link = f"- {time_str} - [[{filepath.stem}]] - {summary[:100]}..."

        # Try to append under a "## Conversations" heading
        if "## Conversations" in daily_content:
            daily_content = daily_content.replace(
                "## Conversations",
                f"## Conversations\n{link}"
            )
        else:
            daily_content += f"\n\n## Conversations\n{link}"

        daily_path.write_text(daily_content, encoding="utf-8")
    except Exception as e:
        log.warning("Failed to link conversation to daily note: %s", e)
    
    return f"✓ Saved conversation summary: {filepath.relative_to(VAULT_PATH)}"


def main():
    if not VAULT_PATH.exists():
        log.error(
            "Vault path does not exist: %s  "
            "Set OBSIDIAN_VAULT_PATH to your Obsidian vault directory.",
            VAULT_PATH,
        )
        raise SystemExit(1)
    mcp.run()


if __name__ == "__main__":
    main()