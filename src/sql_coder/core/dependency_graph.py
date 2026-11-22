"""Ordered dependency checks shared by analysis and SQL Coder, without business state."""


class GraphError(ValueError):
    def __init__(self, kind, node=None):
        self.kind, self.node = kind, node
        super().__init__(kind)


def dependency_order(nodes):
    by_id = {node["id"]: node for node in nodes}
    if len(by_id) != len(nodes):
        raise GraphError("duplicate")
    ordered, visiting, visited = [], set(), set()

    def visit(node_id):
        if node_id in visiting:
            raise GraphError("cycle", node_id)
        if node_id in visited:
            return
        if node_id not in by_id:
            raise GraphError("unknown", node_id)
        visiting.add(node_id)
        for dependency in by_id[node_id].get("depends_on", []):
            visit(dependency)
        visiting.remove(node_id)
        visited.add(node_id)
        ordered.append(node_id)

    for node in nodes:
        visit(node["id"])
    return ordered
