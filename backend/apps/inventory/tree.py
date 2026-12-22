"""Host tree of a group: building the nested structure and moving items around."""

from django.db import transaction

from .models import Group, Host, Node


class MoveError(ValueError):
    """The requested move is not allowed."""


def build_tree(group: Group) -> dict:
    """Nested ``{nodes: [{..., children, hosts}], hosts: [...]}`` (hosts at the group root)."""
    children: dict[int | None, list[dict]] = {}
    by_id: dict[int, dict] = {}
    for node in Node.objects.filter(group=group):
        item = {"id": node.id, "name": node.name, "children": [], "hosts": []}
        by_id[node.id] = item
        children.setdefault(node.parent_id, []).append(item)
    for parent_id, items in children.items():
        if parent_id is not None and parent_id in by_id:
            by_id[parent_id]["children"] = items
    root_hosts = []
    for host in Host.objects.filter(group=group):
        entry = {
            "id": host.id, "name": host.name, "hostname": host.hostname,
            "port": host.port, "web": host.extra.get("web", []),
        }
        (by_id[host.node_id]["hosts"] if host.node_id else root_hosts).append(entry)
    return {"nodes": children.get(None, []), "hosts": root_hosts}


def descendant_node_ids(node: Node) -> list[int]:
    """Ids of ``node`` and every folder below it."""
    ids, frontier = [node.id], [node.id]
    while frontier:
        frontier = list(
            Node.objects.filter(parent_id__in=frontier).values_list("id", flat=True)
        )
        ids.extend(frontier)
    return ids


def path_names(node: Node | None) -> list[str]:
    """Folder names from the group root down to ``node`` (empty for the root)."""
    names: list[str] = []
    while node is not None:
        names.append(node.name)
        node = node.parent
    return names[::-1]


def next_position(model: type[Node] | type[Host], **siblings) -> int:
    last = model.objects.filter(**siblings).order_by("-position").first()
    return last.position + 1 if last else 0


def _change_group(obj: Node | Host, group_id: int) -> None:
    """Point ``obj`` (saved by the caller) and everything inside a folder at the other group."""
    if isinstance(obj, Node):
        node_ids = descendant_node_ids(obj)
        hosts = Host.objects.filter(node_id__in=node_ids)
    else:
        node_ids = []
        hosts = Host.objects.filter(pk=obj.pk)
    taken = Host.objects.filter(
        group_id=group_id, name__in=list(hosts.values_list("name", flat=True))
    ).values_list("name", flat=True)
    if taken:
        raise MoveError(f"The group already has hosts with these names: {', '.join(taken)}.")
    if node_ids:
        Node.objects.filter(pk__in=node_ids).exclude(pk=obj.pk).update(group_id=group_id)
        hosts.update(group_id=group_id)
    obj.group_id = group_id


@transaction.atomic
def move(
    kind: str, obj_id: int, parent_id: int | None, before_id: int | None,
    group_id: int | None = None,
) -> Node | Host:
    """
    Put a folder/host under ``parent_id`` (None = group root), before ``before_id``.
    ``group_id`` moves it to another group (None = it stays in its own), a folder with
    everything inside.
    """
    model = {"node": Node, "host": Host}.get(kind)
    if model is None:
        raise MoveError("type must be 'node' or 'host'.")
    try:
        obj = model.objects.select_for_update(of=("self",)).get(pk=obj_id)
    except model.DoesNotExist:
        raise MoveError(f"{kind} {obj_id} not found.") from None

    if group_id is None:
        group_id = obj.group_id
    elif not Group.objects.filter(pk=group_id).exists():
        raise MoveError(f"Group {group_id} not found.")

    parent = None
    if parent_id is not None:
        try:
            parent = Node.objects.get(pk=parent_id)
        except Node.DoesNotExist:
            raise MoveError(f"Folder {parent_id} not found.") from None
        if parent.group_id != group_id:
            raise MoveError("The folder belongs to another group.")
        if kind == "node" and parent.id in descendant_node_ids(obj):
            raise MoveError("Cannot move a folder into itself or its subfolder.")

    if group_id != obj.group_id:
        _change_group(obj, group_id)

    if kind == "node":
        clash = Node.objects.filter(
            group_id=group_id, parent=parent, name=obj.name
        ).exclude(pk=obj.pk)
        if clash.exists():
            raise MoveError(f"A folder named '{obj.name}' already exists there.")
        siblings = list(Node.objects.filter(group_id=group_id, parent=parent).exclude(pk=obj.pk))
        obj.parent = parent
    else:
        siblings = list(Host.objects.filter(group_id=group_id, node=parent).exclude(pk=obj.pk))
        obj.node = parent

    index = len(siblings)
    if before_id is not None:
        index = next((i for i, s in enumerate(siblings) if s.pk == before_id), None)
        if index is None:
            raise MoveError("before_id is not a sibling in the target folder.")
    siblings.insert(index, obj)
    for pos, item in enumerate(siblings):
        if item is obj or item.position != pos:
            item.position = pos
            item.save(update_fields=["position", "group", "parent" if kind == "node" else "node"]
                      if item is obj else ["position"])
    return obj
