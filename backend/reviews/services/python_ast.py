"""Safe structural Python parser using the built-in ast module.

Never executes, evaluates, or imports repository source code.
"""
import ast

from .file_filter import MAX_AST_NODES

MAX_RECORDED_CALLS = 1000


def _unparse_safe(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _format_arguments(args: ast.arguments) -> tuple[str, list[str]]:
    parts = []
    names = []

    def fmt_arg(arg_node, default_node=None):
        names.append(arg_node.arg)
        text = arg_node.arg
        if arg_node.annotation:
            ann = _unparse_safe(arg_node.annotation)
            if ann:
                text += f": {ann}"
        if default_node is not None:
            dflt = _unparse_safe(default_node)
            if dflt:
                text += f" = {dflt}"
        return text

    pos_all = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(pos_all) - len(args.defaults)) + list(args.defaults)
    for idx, (arg_node, default_node) in enumerate(zip(pos_all, defaults)):
        parts.append(fmt_arg(arg_node, default_node))
        if args.posonlyargs and idx == len(args.posonlyargs) - 1:
            parts.append("/")

    if args.vararg:
        parts.append("*" + fmt_arg(args.vararg))
    elif args.kwonlyargs:
        parts.append("*")

    for kw_arg, kw_default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(fmt_arg(kw_arg, kw_default))

    if args.kwarg:
        parts.append("**" + fmt_arg(args.kwarg))

    return f"({', '.join(parts)})", names


class _PythonStructureVisitor(ast.NodeVisitor):
    def __init__(self):
        self.symbols = []
        self.imports = []
        self.calls = []
        self._scope_stack = []  # list of (name, kind, symbol_index)

    def _current_parent_idx(self):
        return self._scope_stack[-1][2] if self._scope_stack else None

    def _current_parent_kind(self):
        return self._scope_stack[-1][1] if self._scope_stack else None

    def _qualname(self, name: str) -> str:
        if not self._scope_stack:
            return name
        return ".".join(item[0] for item in self._scope_stack) + "." + name

    def visit_ClassDef(self, node: ast.ClassDef):
        bases = [_unparse_safe(b) for b in node.bases if _unparse_safe(b)]
        decorators = [_unparse_safe(d) for d in node.decorator_list if _unparse_safe(d)]
        idx = len(self.symbols)
        self.symbols.append(
            {
                "name": node.name,
                "qualified_name": self._qualname(node.name),
                "symbol_type": "class",
                "start_line": node.lineno,
                "end_line": node.end_lineno or node.lineno,
                "parent_idx": self._current_parent_idx(),
                "signature": f"({', '.join(bases)})" if bases else "",
                "metadata": {
                    "bases": bases,
                    "decorators": decorators,
                    "is_nested": bool(self._scope_stack),
                },
            }
        )
        self._scope_stack.append((node.name, "class", idx))
        self.generic_visit(node)
        self._scope_stack.pop()

    def _visit_func(self, node, is_async: bool):
        parent_kind = self._current_parent_kind()
        if parent_kind == "class":
            sym_type = "async_method" if is_async else "method"
        else:
            sym_type = "async_function" if is_async else "function"

        sig, arg_names = _format_arguments(node.args)
        if node.returns:
            ret = _unparse_safe(node.returns)
            if ret:
                sig += f" -> {ret}"
        decorators = [_unparse_safe(d) for d in node.decorator_list if _unparse_safe(d)]
        idx = len(self.symbols)
        self.symbols.append(
            {
                "name": node.name,
                "qualified_name": self._qualname(node.name),
                "symbol_type": sym_type,
                "start_line": node.lineno,
                "end_line": node.end_lineno or node.lineno,
                "parent_idx": self._current_parent_idx(),
                "signature": sig,
                "metadata": {
                    "args": arg_names,
                    "decorators": decorators,
                    "is_async": is_async,
                    "is_nested": parent_kind in ("function", "async_function", "method", "async_method"),
                },
            }
        )
        self._scope_stack.append((node.name, sym_type, idx))
        self.generic_visit(node)
        self._scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef):
        self._visit_func(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        self._visit_func(node, is_async=True)

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            self.imports.append(
                {
                    "kind": "import",
                    "module": alias.name,
                    "alias": alias.asname,
                    "line": node.lineno,
                }
            )

    def visit_ImportFrom(self, node: ast.ImportFrom):
        self.imports.append(
            {
                "kind": "from",
                "level": node.level or 0,
                "module": node.module or "",
                "names": [{"name": a.name, "alias": a.asname} for a in node.names],
                "line": node.lineno,
            }
        )

    def visit_Call(self, node: ast.Call):
        if len(self.calls) < MAX_RECORDED_CALLS:
            callee = _unparse_safe(node.func)
            if callee:
                self.calls.append({"callee": callee, "line": node.lineno})
        self.generic_visit(node)


def parse_python_source(source: str, max_nodes: int = MAX_AST_NODES) -> dict:
    """Parse Python source into structured syntax symbols, imports, and call sites."""
    if not source or not source.strip():
        return {"status": "parsed", "error": "", "symbols": [], "imports": [], "calls": []}

    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return {
            "status": "error",
            "error": f"SyntaxError at line {exc.lineno or 0}: {exc.msg}",
            "symbols": [],
            "imports": [],
            "calls": [],
        }
    except (ValueError, RecursionError, MemoryError) as exc:
        return {
            "status": "error",
            "error": f"Parser error ({type(exc).__name__})",
            "symbols": [],
            "imports": [],
            "calls": [],
        }

    node_count = 0
    for _ in ast.walk(tree):
        node_count += 1
        if node_count > max_nodes:
            return {
                "status": "error",
                "error": f"AST node limit exceeded ({max_nodes})",
                "symbols": [],
                "imports": [],
                "calls": [],
            }

    visitor = _PythonStructureVisitor()
    visitor.visit(tree)
    return {
        "status": "parsed",
        "error": "",
        "symbols": visitor.symbols,
        "imports": visitor.imports,
        "calls": visitor.calls,
    }
