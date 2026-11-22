from pathlib import Path
from .errors import ContractError
from .segments import (scan_sql_segments, resolve_debug_target, _cte_dependency_closure,
                       _build_with_sql, _find_cte_references)


def build_targets(sql, *, ctes=None, branches=None, selection=None, main=False, results="last"):
    if sum(bool(v) for v in (ctes, branches, selection, main)) != 1:
        raise ContractError("Choose exactly one of cte, branch, range or main")
    segments = scan_sql_segments(sql)
    mapping = {}
    for cte in segments["cte_segments"]:
        if cte["name"] in mapping:
            raise ContractError("Ambiguous CTE name", name=cte["name"])
        mapping[cte["name"]] = cte
    if selection:
        lines = sql.splitlines(keepends=True)
        start, end = selection.split("-")
        def offset(value):
            line, column = map(int, value.split(":"))
            if not 1 <= line <= len(lines) or not 1 <= column <= len(lines[line-1].rstrip("\r\n")) + 1:
                raise ContractError("Selection is outside the SQL snapshot")
            return sum(map(len, lines[:line-1])) + column - 1
        first, last = offset(start), offset(end)
        if not first < last:
            raise ContractError("Selection must have a positive length")
        target = resolve_debug_target(segments, first, last, len(sql))
        if target["target_type"] == "cte":
            ctes = target["target_names"]
        elif target["target_type"] == "union_branch":
            branches = [n+1 for n in target["target_indexes"]]
        elif target["target_type"] == "main_query":
            main = True
        else:
            return [{"name": "selection", "sql": sql[first:last]}]
    if ctes:
        unknown = set(ctes)-set(mapping)
        if unknown:
            raise ContractError("Unknown CTE", names=sorted(unknown))
        names = ctes if results == "all" else ctes[-1:]
        return [{"name": name, "sql": _build_with_sql(mapping, _cte_dependency_closure(mapping, [name]), name,
                 recursive=segments.get("is_recursive", False))} for name in names]
    if branches:
        output = []
        for index in branches:
            if not 1 <= index <= len(segments["union_segments"]):
                raise ContractError("UNION branch out of range")
            branch = segments["union_segments"][index-1]["sql"]
            refs = _find_cte_references(branch, mapping)
            output.append({"name": f"branch_{index}", "sql": _build_with_sql(mapping,
                _cte_dependency_closure(mapping, refs), None, select_sql=branch,
                recursive=segments.get("is_recursive", False)) if refs else branch})
        return output
    return [{"name": "main", "sql": sql}]
