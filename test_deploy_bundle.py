"""deploy.sh copies a fixed list of modules into the Lambda bundle; a module
the handler imports but the list misses only fails at runtime in AWS."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
# Gitignored or bundled separately by deploy.sh.
SEPARATE = {"sync_configs", "sync_configs_example"}


def _local_imports(module: str) -> set[str]:
    tree = ast.parse((ROOT / f"{module}.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return {n for n in names if (ROOT / f"{n}.py").is_file()} - SEPARATE


def _import_graph(start: str) -> set[str]:
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m not in seen:
            seen.add(m)
            todo.extend(_local_imports(m))
    return seen


class DeployBundleTest(unittest.TestCase):
    def test_bundle_lists_every_module_the_handler_imports(self):
        script = (ROOT / "deploy.sh").read_text()
        loop = re.search(r"for f in (.*?); do", script, re.S).group(1)
        bundled = {Path(f).stem for f in loop.replace("\\", " ").split()}
        self.assertEqual(_import_graph("lambda_function") - bundled, set())


if __name__ == "__main__":
    unittest.main()
