"""Project check: a model whose _inherit is a list or a tuple but that has no _name.

Odoo then names the model itself. From 19.0 it builds the name from the class name
(MrpProduction -> mrp.production) and logs "Class X has no _name, please make it
explicit"; up to 18.0 it takes the only inherited model, or the bare class name when
the list has several. Either way the model depends on the class name: renaming the
class, or adding a mixin to the list before 19.0, silently creates a new model and the
fields leave the model they were meant for. Odoo's own code always writes _name next
to a list _inherit (pos_hr, mrp_workorder).
"""

import re

import hlib

ID = "model-name-explicit"
WHY = ("Without _name, Odoo names the model after the class (and logs a WARNING from 19.0): "
       "renaming the class silently creates a new model.")
FIX = "Add _name = '<the model being extended>' to the class."

MODEL_RE = re.compile(
    r"^class \w+\(\s*models\.(?:Model|TransientModel|AbstractModel)\s*\)\s*:(?P<body>(?:\n(?:[ \t]+.*|[ \t]*))*)",
    re.M)
NAME_RE = re.compile(r"^\s+_name\s*=", re.M)
INHERIT_LIST_RE = re.compile(r"^\s+_inherit\s*=\s*[\[(]([^\])]*)[\])]", re.M)
QUOTED_RE = re.compile(r"['\"]([\w.]+)['\"]")


def detect(files):
    # Up to 18.0 a one-model list still names the model after that model.
    from_19 = hlib.version_tuple(hlib.load_env().get("ODOO_VERSION")) >= (19, 0)
    found = []
    for path in files:
        if path.suffix != ".py" or "tests" in path.parts:
            continue
        text = path.read_text(errors="replace")
        for match in MODEL_RE.finditer(text):
            body = match.group("body")
            inherit = INHERIT_LIST_RE.search(body)
            if not inherit or NAME_RE.search(body):
                continue
            parents = QUOTED_RE.findall(inherit.group(1))
            if not parents or (len(parents) == 1 and not from_19):
                continue
            line = text.count("\n", 0, match.start()) + 1
            fix = (f"Add _name = '<the model being extended>' to the class: the one of "
                   f"{', '.join(parents)} that it extends (not a mixin).")
            found.append((path, line, f"_inherit = [{', '.join(parents)}] without _name",
                           WHY, fix))
    return found
