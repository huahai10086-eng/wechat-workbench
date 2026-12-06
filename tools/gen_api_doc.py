#!/usr/bin/env python3
"""Generate the API inventory from source without importing the servers."""

import argparse
import ast
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODE_LABELS = {"management": "管理", "readonly": "只读", "scoped_readonly": "范围受限只读"}
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def _parse(root, relative_path):
    return ast.parse((root / relative_path).read_text(encoding="utf-8"), filename=relative_path)


def _assignment(statements, name):
    for statement in statements:
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign):
            targets = [statement.target]
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return statement.value
    raise ValueError(f"未找到声明 {name}")


def _class_methods(tree, class_name):
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}


def _tool_value(node, flags):
    if isinstance(node, ast.IfExp):
        branch = node.body if _tool_value(node.test, flags) else node.orelse
        return _tool_value(branch, flags)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _tool_value(node.operand, flags)
    if isinstance(node, (ast.Name, ast.Attribute)):
        return flags[ast.unparse(node)]
    if isinstance(node, ast.Dict):
        return {
            ast.literal_eval(key): _tool_value(value, flags)
            for key, value in zip(node.keys, node.values)
        }
    return ast.literal_eval(node)


def _tool_extensions(statements, flags):
    for statement in statements:
        if isinstance(statement, ast.If):
            branch = statement.body if _tool_value(statement.test, flags) else statement.orelse
            yield from _tool_extensions(branch, flags)
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            call = statement.value
            if ast.unparse(call.func) == "tools.extend":
                yield from call.args[0].elts


def _mcp_tools(tree):
    methods = _class_methods(tree, "WeChatMCPServer")
    query_body = methods["_build_query_tools"].body
    manifest_body = methods["get_tools_manifest"].body
    initial_tools = _assignment(query_body, "tools")
    account = ast.literal_eval(_assignment(tree.body, "_ACCOUNT_PARAMETER"))
    tools = {}
    for mode in MODE_LABELS:
        flags = {"scoped": mode == "scoped_readonly", "self.read_only": mode != "management"}
        definitions = [
            *initial_tools.elts,
            *_tool_extensions(query_body, flags),
            *_tool_extensions(manifest_body, flags),
        ]
        for definition in definitions:
            tool = _tool_value(definition, flags)
            name = tool["name"]
            schema = tool["inputSchema"]
            props = schema["properties"]
            if schema.get("additionalProperties") is not False:
                props.setdefault("account", account)
            required = schema.get("required", [])
            read_only = tool["annotations"]["readOnlyHint"]
            result = tools.setdefault(name, {
                "name": name,
                "description": tool["description"],
                "return_structure": tool["_returns"],
                "read_only": True,
                "modes": {},
            })
            result["read_only"] &= read_only
            result["modes"][mode] = {
                "read_only": read_only,
                "parameters": [
                    {"name": key, **props[key], "required": key in required}
                    for key in sorted(props)
                ],
            }
    return [tools[name] for name in sorted(tools)]


def _matched_paths(test):
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return [path for value in test.values for path in _matched_paths(value)]
    if not (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name) and test.left.id == "path"
        and len(test.ops) == 1
    ):
        return []
    value = test.comparators[0]
    if isinstance(test.ops[0], ast.Eq):
        candidates = [value]
    elif isinstance(test.ops[0], ast.In) and isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        candidates = value.elts
    else:
        return []
    return [
        candidate.value for candidate in candidates
        if isinstance(candidate, ast.Constant)
        and isinstance(candidate.value, str) and candidate.value.startswith("/api/")
    ]


def _route_nodes(node, path):
    yield node
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        for value in node.values:
            yield from _route_nodes(value, path)
            if path in _matched_paths(value):
                break
    else:
        for child in ast.iter_child_nodes(node):
            yield from _route_nodes(child, path)


def _parameter_key(node, container):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if ast.unparse(node.func.value) == container and node.func.attr == "get" and node.args:
            return node.args[0]
    if isinstance(node, ast.Subscript) and ast.unparse(node.value) == container:
        return node.slice
    return None


def _parameter_names(nodes, container):
    for node in nodes:
        key = _parameter_key(node, container)
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            yield key.value


def _settings_fields(root):
    tree = _parse(root, "modules/workbench_settings.py")
    defaults = ast.literal_eval(_assignment(tree.body, "DEFAULT_SETTINGS"))
    methods = _class_methods(tree, "WorkbenchStateStore")
    allowed = _assignment(methods["update_settings"].body, "allowed_keys")
    return {*defaults, *ast.literal_eval(allowed.right)}


def _http_handlers(methods, verb):
    """Follow handler calls and callbacks reachable from BaseHTTPRequestHandler's entrypoint."""
    pending = [f"do_{verb}"]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen or name not in methods:
            continue
        seen.add(name)
        method = methods[name]
        yield method
        for call in (node for node in ast.walk(method) if isinstance(node, ast.Call)):
            references = [call.func, *call.args, *(keyword.value for keyword in call.keywords)]
            for reference in references:
                if (
                    isinstance(reference, ast.Attribute)
                    and isinstance(reference.value, ast.Name) and reference.value.id == "self"
                ):
                    pending.append(reference.attr)


def _http_routes(root):
    tree = _parse(root, "web/server.py")
    methods = _class_methods(tree, "WeChatRequestHandler")
    helpers = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    routes = {}
    for verb in sorted(HTTP_METHODS):
        branches = (
            node for method in _http_handlers(methods, verb)
            for node in ast.walk(method) if isinstance(node, ast.If)
        )
        for branch in branches:
            for path in _matched_paths(branch.test):
                nodes = [node for stmt in branch.body for node in _route_nodes(stmt, path)]
                params = {
                    (location, key)
                    for container, location in (("params", "query"), ("payload", "body"))
                    for key in _parameter_names(nodes, container)
                }
                for call in (node for node in nodes if isinstance(node, ast.Call)):
                    helper = helpers.get(call.func.id) if isinstance(call.func, ast.Name) else None
                    if helper is not None:
                        for arg, formal in zip(call.args, helper.args.args):
                            if isinstance(arg, ast.Name) and arg.id in ("params", "payload"):
                                location = "query" if arg.id == "params" else "body"
                                params.update((location, key) for key in _parameter_names(ast.walk(helper), formal.arg))
                    if (
                        isinstance(call.func, ast.Attribute) and call.func.attr == "update_settings"
                        and call.args and isinstance(call.args[0], ast.Name) and call.args[0].id == "payload"
                    ):
                        params.update(("body", key) for key in _settings_fields(root))
                routes.setdefault((path, verb), set()).update(params)
    return [
        {"method": verb, "path": path, "parameters": [
            {"name": name, "in": location} for location, name in sorted(params)
        ]}
        for (path, verb), params in sorted(routes.items())
    ]


def build_manifest(root=PROJECT_ROOT):
    return {
        "mcp_tools": _mcp_tools(_parse(root, "modules/mcp_server.py")),
        "http_routes": _http_routes(root),
    }


def _markdown(manifest):
    lines = [
        "# 微信数据工作台接口",
        "",
        "运行 `python3 tools/gen_api_doc.py` 从当前源码重新生成本页和 `docs/api_manifest.json`。",
        "",
        f"## MCP 工具（{len(manifest['mcp_tools'])}）",
        "",
        '工具出错时返回 `{"error":{"code":"…","title":"…"}}`。stdio 将结果放在 MCP 文本块，图片工具另附原生图片块。',
        "",
        "只读标记按该运行模式下的一次调用是否可能写入本地数据或缓存填写。",
        "",
    ]
    for tool in manifest["mcp_tools"]:
        lines.extend([f"### `{tool['name']}`", "", tool["description"], "", tool["return_structure"], ""])
        variants = []
        for mode, schema in tool["modes"].items():
            for modes, previous in variants:
                if previous == schema:
                    modes.append(MODE_LABELS[mode])
                    break
            else:
                variants.append(([MODE_LABELS[mode]], schema))
        for modes, schema in variants:
            read_only = "是" if schema["read_only"] else "否"
            lines.extend([f"适用模式为{'、'.join(modes)}。只读标记为{read_only}。", ""])
            parameters = schema["parameters"]
            if not parameters:
                lines.extend(["无参数。", ""])
                continue
            lines.extend(["| 参数 | 类型 | 必填 | 默认值 | 说明 |", "| --- | --- | --- | --- | --- |"])
            for param in parameters:
                required = "是" if param["required"] else "否"
                default = _cell(json.dumps(param["default"], ensure_ascii=False)) if "default" in param else "—"
                if "default" in param:
                    default = f"`{default}`"
                lines.append(
                    f"| `{param['name']}` | `{param['type']}` | {required} | {default} | "
                    f"{_cell(param.get('description', ''))} |"
                )
            lines.append("")
    lines.extend([
        f"## HTTP 路由（{len(manifest['http_routes'])}）",
        "",
        "下表列出 URL 查询和 JSON 请求体使用的字段。",
        "",
        "| 方法 | 路径 | 查询参数 | JSON 字段 |",
        "| --- | --- | --- | --- |",
    ])
    for route in manifest["http_routes"]:
        query, body = [
            ", ".join(f"`{param['name']}`" for param in route["parameters"] if param["in"] == location) or "—"
            for location in ("query", "body")
        ]
        lines.append(f"| `{route['method']}` | `{route['path']}` | {query} | {body} |")
    return "\n".join(lines) + "\n"


def _cell(text):
    return text.replace("|", r"\|").replace("\n", " ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    manifest = build_manifest(args.source_root)
    output = args.output_dir if args.output_dir is not None else args.source_root / "docs"
    output.mkdir(parents=True, exist_ok=True)
    (output / "API.md").write_text(_markdown(manifest), encoding="utf-8")
    (output / "api_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
