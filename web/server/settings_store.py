"""Connection and model settings for the local bridge.

Everything here edits the one runtime YAML the bridge was started with: `databases:` grows from
one entry to many, and `llm:` stays a single section. Secrets never leave this module in clear:
the browser only ever sees `has_password` / `has_key` plus the last four characters.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

import yaml
from sqlalchemy import text

from sql_coder.providers import (canonical_provider, infer_provider, provider_options,
                                 resolve_base_url)
from sql_coder.sqlite_utils import sqlite_connect

DIALECTS = ("mysql", "postgresql", "sqlite", "mssql")
DRIVERS = {"mysql": "pymysql", "postgresql": "psycopg2", "sqlite": "sqlite3", "mssql": "pyodbc"}
VERSION_SQL = {
    "mysql": "SELECT VERSION()",
    "postgresql": "SELECT version()",
    "sqlite": "SELECT sqlite_version()",
    "mssql": "SELECT @@VERSION",
}
CONNECTION_FIELDS = ("source_id", "dialect", "driver", "host", "port", "database",
                     "username", "path", "charset", "connect_timeout_seconds")


class SettingsError(Exception):
    def __init__(self, message, code="SETTINGS_INVALID", status=400):
        super().__init__(message)
        self.code, self.status = code, status


# ── document ────────────────────────────────────────────────────────────────

def read_document(path):
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(document, dict) or document.get("version") != 1:
        raise SettingsError("Invalid configuration file format", code="CONFIG_INVALID")
    return document


def write_document(path, document):
    """Replace the file atomically, keep one backup, and keep the secrets unreadable to others."""
    path = Path(path)
    text_dump = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text_dump)
        os.chmod(temporary, 0o600)
        if path.exists():
            shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
        os.replace(temporary, path)
    except OSError as error:
        raise SettingsError(f"Failed to write the configuration file: {error}", code="CONFIG_WRITE_FAILED", status=403)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def upgrade_databases(document):
    """`database:` is a one-entry shorthand; multi-connection editing needs the map form."""
    if "databases" not in document:
        single = document.get("database")
        if isinstance(single, dict) and single.get("source_id"):
            document["databases"] = {single["source_id"]: single}
            document.pop("database", None)
    return document


# ── connections ─────────────────────────────────────────────────────────────

def memory_view(document):
    memory = document.get("memory") or {}
    # Off unless the file says otherwise, so a fresh install stores nothing.
    return {"enabled": bool(memory.get("enabled", False))}


def update_memory(document, payload):
    memory = document.setdefault("memory", {})
    if "enabled" in payload:
        memory["enabled"] = bool(payload["enabled"])
    # Older files may still carry write_mode; it no longer means anything, so drop it on save
    # rather than leave a field the running code ignores.
    memory.pop("write_mode", None)
    return memory_view(document)


def connection_entries(document):
    if "databases" in document:
        entries = document.get("databases") or {}
        return {name: {**spec, "source_id": spec.get("source_id", name)} for name, spec in entries.items()
                if isinstance(spec, dict)}
    single = document.get("database")
    return {single["source_id"]: single} if isinstance(single, dict) and single.get("source_id") else {}


def connection_view(entry, semantic=None):
    """What the browser may see: credentials reduced to a flag, never a value."""
    view = {
        "source_id": entry.get("source_id"),
        "dialect": entry.get("dialect"),
        "driver": entry.get("driver"),
        "host": entry.get("host"),
        "port": entry.get("port"),
        "database": entry.get("database"),
        "path": entry.get("path"),
        "username": entry.get("username"),
        "has_password": bool(entry.get("password") or entry.get("password_env") or entry.get("password_file")),
        "disabled": bool(entry.get("disabled")),
    }
    if semantic is not None:
        view["semantic"] = semantic
    return view


def normalize_connection(payload, existing=None):
    dialect = str(payload.get("dialect") or (existing or {}).get("dialect") or "mysql").strip().lower()
    if dialect not in DIALECTS:
        raise SettingsError("Unsupported database dialect", code="INVALID_DIALECT")
    entry = dict(existing or {})
    for field in CONNECTION_FIELDS:
        if field in payload and payload[field] is not None:
            entry[field] = payload[field]
    entry["dialect"] = dialect
    entry["driver"] = str(payload.get("driver") or (existing or {}).get("driver") or DRIVERS[dialect])
    if entry.get("port") in ("", None):
        entry.pop("port", None)
    elif not isinstance(entry["port"], int):
        try:
            entry["port"] = int(entry["port"])
        except (TypeError, ValueError):
            raise SettingsError("Port must be a number", code="INVALID_PORT")
    # `null` means "keep the stored one"; an empty string clears it on purpose.
    if "password" in payload:
        password = payload["password"]
        if password is None:
            pass
        elif password == "":
            entry.pop("password", None)
        else:
            entry["password"] = password
    if dialect == "sqlite":
        if not entry.get("path"):
            raise SettingsError("SQLite requires a file path", code="PATH_REQUIRED")
        for field in ("host", "port", "username", "database", "charset", "password"):
            entry.pop(field, None)
    else:
        # `secrets()` requires exactly one of password/_env/_file. A connection with no password
        # is legal (trusted local MySQL), so keep the key and let the server answer with its real
        # authentication error instead of a configuration one.
        entry.setdefault("password", "")
    return entry


def upsert_connection(document, payload, source_id=None):
    upgrade_databases(document)
    databases = document.setdefault("databases", {})
    creating = source_id is None
    key = str(source_id or payload.get("source_id") or "").strip()
    if not key:
        raise SettingsError("Connection name is required", code="SOURCE_ID_REQUIRED")
    if creating and key in databases:
        raise SettingsError("A connection with this name already exists", code="DUPLICATE_SOURCE_ID", status=409)
    entry = normalize_connection(payload, None if creating else databases.get(key, {}))
    entry["source_id"] = key
    databases[key] = entry
    return connection_view(entry), creating


def remove_connection(document, source_id):
    upgrade_databases(document)
    databases = document.get("databases") or {}
    if source_id not in databases:
        raise SettingsError("Connection not found", code="CONNECTION_NOT_FOUND", status=404)
    entry = databases.pop(source_id)
    return connection_view(entry)


# ── model service ───────────────────────────────────────────────────────────

def llm_view(document):
    llm = document.get("llm") or {}
    key = str(llm.get("api_key") or "")
    provider = canonical_provider(llm.get("provider")) or infer_provider(
        llm.get("base_url"), llm.get("model"))
    return {
        "provider": provider,
        "model": llm.get("model"),
        # What the client will actually call: the preset URL unless this is a custom gateway.
        "base_url": resolve_base_url(provider, llm.get("base_url")),
        "has_key": bool(key or llm.get("api_key_env") or llm.get("api_key_file")),
        "key_hint": key[-4:] if len(key) >= 8 else "",
        "presets": provider_options(),
    }


def update_llm(document, payload):
    llm = document.setdefault("llm", {})
    requested = str(payload.get("provider") or "").strip()
    provider = canonical_provider(requested)
    if requested and not provider:
        raise SettingsError("Unsupported model provider", code="INVALID_PROVIDER")
    if provider:
        llm["provider"] = provider
        if provider == "generic":
            if "base_url" in payload:
                value = str(payload.get("base_url") or "").strip()
                if value:
                    llm["base_url"] = value
                else:
                    llm.pop("base_url", None)
        else:
            # The preset owns the URL. Leaving an explicit one behind would override it silently
            # the next time the provider is changed.
            llm.pop("base_url", None)
    if payload.get("model"):
        llm["model"] = str(payload["model"]).strip()
    if "api_key" in payload:
        api_key = payload["api_key"]
        if api_key is None:
            pass
        elif api_key == "":
            llm.pop("api_key", None)
        else:
            llm["api_key"] = api_key
    return llm_view(document)


# ── tests ───────────────────────────────────────────────────────────────────

def test_database(entry, base):
    """Connect with the same driver the scan uses, but nothing else.

    Reflection is what costs: building an Inspector takes one round trip and enumerating schemas
    another, which on a remote server is most of the wait. A connection test should answer
    "do these credentials work", so it connects and reads the version, nothing more.
    """
    from sql_coder.config import RuntimeConfig

    started = time.monotonic()
    config = RuntimeConfig({"version": 1, "database": dict(entry)}, base=Path(base))
    dialect = entry.get("dialect")
    connection = None
    try:
        if dialect == "mysql":
            import pymysql
            connection = pymysql.connect(
                host=entry["host"], port=entry.get("port", 3306), database=entry["database"],
                user=entry["username"], password=config.secrets(entry, "password"),
                charset=entry.get("charset", "utf8mb4"),
                connect_timeout=entry.get("connect_timeout_seconds", 10))
            query = "SELECT VERSION()"
        elif dialect == "postgresql":
            import psycopg2
            connection = psycopg2.connect(
                host=entry["host"], port=entry.get("port", 5432), dbname=entry["database"],
                user=entry["username"], password=config.secrets(entry, "password"),
                connect_timeout=entry.get("connect_timeout_seconds", 10))
            query = "SELECT version()"
        elif dialect == "sqlite":
            connection = sqlite_connect(str(config.path(entry["path"])))
            query = "SELECT sqlite_version()"
        else:
            raise SettingsError("Unsupported database dialect", code="INVALID_DIALECT")
        cursor = connection.cursor()
        cursor.execute(query)
        version = cursor.fetchone()
        cursor.close()
        return {"ok": True, "latency_ms": int((time.monotonic() - started) * 1000),
                "version": str((version or [""])[0])[:120]}
    except Exception as error:  # noqa: BLE001 — the reason is the message shown to the user
        message = str(error)
        lowered = message.lower()
        if "access denied" in lowered or "password authentication" in lowered or "authentication failed" in lowered:
            code = "DB_AUTH_FAILED"
        elif "unknown database" in lowered or "does not exist" in lowered:
            code = "DB_NOT_FOUND"
        else:
            code = "DB_CONNECT_FAILED"
        return {"ok": False, "error_code": code, "message": message[:4000]}
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001 — a failed close must not mask the test result
                pass


def test_llm(llm, base):
    """Ping the endpoint through the same client every real call uses.

    Building the client already validates the required `llm` fields and the provider, and the
    ping therefore carries the vendor-specific parameters (DeepSeek's thinking switch, OpenAI's
    `developer` role) that a hand-written request would miss.
    """
    from sql_coder.config import RuntimeConfig
    from sql_coder.errors import ContractError, ModelError
    from sql_coder.model import ModelClient

    try:
        client = ModelClient(RuntimeConfig({"version": 1, "llm": dict(llm)}, base=Path(base)))
    except ContractError as error:
        return {"ok": False, "error_code": "LLM_CONFIG_INCOMPLETE", "message": str(error)[:4000]}
    started = time.monotonic()
    try:
        "".join(client.stream("ping", {"ping": True}, tag="test"))
        return {"ok": True, "latency_ms": int((time.monotonic() - started) * 1000)}
    except ModelError as error:
        status = getattr(error.__cause__, "status_code", None)
        if status in (401, 403):
            code = "LLM_AUTH_FAILED"
        elif status is None:
            code = "LLM_UNREACHABLE"
        else:
            code = "LLM_REQUEST_FAILED"
        return {"ok": False, "error_code": code, "message": str(error)[:4000]}
