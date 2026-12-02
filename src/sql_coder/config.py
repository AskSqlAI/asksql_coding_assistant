from dataclasses import dataclass, field
from pathlib import Path
import os
import yaml
from .errors import ContractError


@dataclass
class RuntimeConfig:
    data: dict = field(repr=False)
    base: Path = field(default_factory=Path.cwd)

    def __post_init__(self):
        self.base = Path(self.base).resolve()
        if not isinstance(self.data,dict) or self.data.get("version") != 1:
            raise ContractError("runtime config version must be 1")

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")), path.parent)

    def path(self, value):
        value = Path(value)
        return (value if value.is_absolute() else self.base / value).resolve()

    @property
    def workspace(self):
        return self.path(self.require("runtime","workspace")["workspace"])

    def section(self, name):
        value=self.data.get(name)
        if not isinstance(value,dict):
            raise ContractError(f"Missing or invalid configuration section: {name}")
        return value

    def require(self, name, *keys):
        value=self.section(name)
        missing=[key for key in keys if key not in value]
        if missing:
            raise ContractError(f"Missing {name} configuration fields", fields=missing)
        return value

    def secrets(self, values, name, section="database"):
        keys = [key for key in (name, name+"_env", name+"_file") if key in values]
        if len(keys) != 1:
            raise ContractError(f"configure exactly one {section}.{name}, _env or _file")
        key = keys[0]
        if key.endswith("_env"):
            return os.environ[values[key]]
        if key.endswith("_file"):
            return self.path(values[key]).read_text(encoding="utf-8").removesuffix("\n").removesuffix("\r")
        return values[key]

    def secret(self, section, name):
        return self.secrets(self.section(section), name, section)

    #: Memory is off unless a configuration asks for it: the web interface starts with no
    #: configuration at all, and an unconfigured install must not accumulate memory it never shows.
    MEMORY_DEFAULTS = {"enabled": False, "project_id": "default", "actor_id": "local",
                       "timezone": "Asia/Shanghai"}

    @property
    def memory(self):
        value = self.data.get("memory")
        return {**self.MEMORY_DEFAULTS, **(value if isinstance(value, dict) else {})}

    @property
    def databases(self):
        """Every configured database, keyed by source_id; `database:` stays a one-entry shorthand."""
        if "database" not in self.data and "databases" not in self.data:
            # Nothing configured yet: the settings page fills this in later.
            return {}
        if "databases" in self.data:
            databases = {}
            for name, spec in self.section("databases").items():
                if not isinstance(spec, dict):
                    raise ContractError("Each databases entry must be a mapping", database=name)
                declared = spec.get("source_id", name)
                if declared != name:
                    raise ContractError("Database key must equal its source_id", database=name, source_id=declared)
                databases[name] = {**spec, "source_id": name}
            return databases
        db = self.section("database")
        return {db["source_id"]: db}

    def database(self, name=None):
        databases = self.databases
        if name is None:
            if len(databases) != 1:
                raise ContractError("Choose a database", databases=sorted(databases))
            name = next(iter(databases))
        if name not in databases:
            raise ContractError("Unknown database", database=name, known=sorted(databases))
        return databases[name]

    def binding(self, name=None):
        db = self.database(name)
        return {key: str(self.path(db[key])) if key == "path" else db[key]
                for key in ("source_id", "dialect", "driver", "host", "port", "database", "path", "schemas") if key in db}

    def scope(self, name=None):
        memory = self.memory
        return {"project_id": memory["project_id"], "actor_id": memory["actor_id"],
                "source_id": self.database(name)["source_id"]}
