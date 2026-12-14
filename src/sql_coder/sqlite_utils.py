"""Small SQLite connection helpers shared by workspace and read-only paths."""
import sqlite3


def sqlite_connect(database, **kwargs):
    """Open a SQLite connection that never depends on the OS temp directory.

    SQLite spills large sorts and temporary tables to disk unless
    ``temp_store=MEMORY`` is set. A workspace/history query such as
    ``SELECT ... ORDER BY rowid`` over a grown event table can cross that
    threshold, and on a host where the process cannot write to %TEMP% the
    query fails with the misleading ``unable to open database file`` error.
    Keeping SQLite temp structures in memory makes these metadata queries
    independent of the host's temp-directory permissions.
    """
    connection = sqlite3.connect(database, **kwargs)
    try:
        connection.execute("PRAGMA temp_store=MEMORY")
    except sqlite3.Error:
        # Older/embedded SQLite builds may not expose this pragma. The
        # connection is still usable; the caller's query may fall back to its
        # normal temp-file behavior.
        pass
    return connection
