"""One owner for YAML duplicate-mapping-key detection.

`check_dependabot.py` and `check_pins.py` both need it, and two copies had
already drifted in shape. Returns duplicate key names in document order.
"""

from __future__ import annotations

import yaml


def duplicate_keys(document: str | yaml.Node) -> list[str]:
    """Duplicate mapping keys anywhere in a YAML document or composed node."""
    if isinstance(document, str):
        try:
            node = yaml.compose(document)
        except yaml.YAMLError:
            return []
    else:
        node = document
    dupes: list[str] = []
    if node is None:
        return dupes

    def walk(current: yaml.Node) -> None:
        if isinstance(current, yaml.MappingNode):
            seen: set[str] = set()
            for key_node, value_node in current.value:
                key = key_node.value if hasattr(key_node, "value") else str(key_node)
                if key in seen:
                    dupes.append(key)
                seen.add(key)
                walk(value_node)
                walk(key_node)
        elif isinstance(current, yaml.SequenceNode):
            for item in current.value:
                walk(item)

    walk(node)
    return dupes
