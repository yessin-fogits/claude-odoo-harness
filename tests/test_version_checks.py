import sys

import pytest

from conftest import CLI, ODOO_VERSION
from test_static_and_errors import write


def check(repo, rel, text, version):
    path = write(repo, rel, text)
    result = repo.run(CLI, "static", str(path), odoo_version=version)
    return result.stderr


PY = "extra-addons/client/demo_mod/models/other.py"
XML = "extra-addons/client/demo_mod/views/other.xml"
JS = "extra-addons/client/demo_mod/static/src/other.js"
ROOT_JS = "eslint.config.js"


@pytest.mark.parametrize("rel,text,flagged_in,clean_in", [
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><tree/></field>'
          '</record></odoo>', ["18.0", "20.0"], ["17.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><list/></field>'
          '</record></odoo>', ["17.0"], ["18.0", "20.0"]),
    (XML, '<odoo><record id="a" model="ir.actions.act_window"><field name="view_mode">tree,form'
          '</field></record></odoo>', ["18.0"], ["17.0"]),
    (PY, "class A:\n    _sql_constraints = [('u', 'unique(name)', 'x')]\n", ["19.0", "20.0"],
     ["17.0", "18.0"]),
    (PY, "class A:\n    _name_uniq = models.Constraint('UNIQUE(name)')\n", ["17.0", "18.0"],
     ["19.0"]),
    (PY, "@http.route('/x', type='json', auth='user')\ndef x(self):\n    pass\n", ["19.0"],
     ["17.0", "18.0"]),
    (PY, "@http.route('/x', type='jsonrpc', auth='user')\ndef x(self):\n    pass\n", ["18.0"],
     ["19.0", "20.0"]),
    (PY, "def f(self):\n    self._cr.execute('select 1')\n", ["19.0"], ["18.0"]),
    (PY, "def f(self):\n    self.check_access_rights('read')\n", ["18.0"], ["17.0"]),
    (PY, "class A:\n    def name_get(self):\n        return []\n", ["17.0", "20.0"], []),
    (PY, "from odoo.tests import SingleTransactionCase\n", ["20.0"], ["19.0"]),
    (PY, "from odoo.tools import ormcache\n", ["20.0"], ["19.0"]),
    (PY, "class A:\n    _rec_names_search = ['name']\n", ["20.0"], ["19.0"]),
    (XML, '<odoo><record id="a" model="ir.attachment"><field name="datas" type="base64" '
          'file="demo_mod/static/x.png"/></record></odoo>', ["20.0"], ["19.0"]),
    (XML, '<odoo><template id="t"><span t-esc="x"/></template></odoo>', ["20.0"], ["19.0"]),
    (JS, '/** @odoo-module **/\nimport { Component, useState } from "@odoo/owl";\n', ["20.0"],
     ["19.0", "17.0"]),
    (PY, "class A:\n    rate = fields.Float(group_operator='avg')\n", ["18.0", "20.0"], ["17.0"]),
    (PY, "class A:\n    rate = fields.Float(aggregator='avg')\n", ["17.0"], ["18.0"]),
    (PY, "def f(self):\n    return self.env._('Hello')\n", ["17.0"], ["18.0"]),
    (PY, "def f(self):\n    return self.env.user.groups_id\n", ["19.0"], ["18.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><form>'
          '<field name="a" invisible="state != \'draft\'"/></form></field></record></odoo>',
     ["16.0"], ["17.0", "20.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><tree>'
          '<field name="a" column_invisible="True"/></tree></field></record></odoo>', ["16.0"],
     ["17.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><form>'
          '<field name="a" invisible="1" readonly="context.get(\'x\')"/></form></field></record>'
          '<template id="t"><input name="b" required="required"/></template></odoo>', [],
     ["16.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><form>'
          '<field name="a" attrs="{\'invisible\': [(\'b\', \'=\', 1)]}"/></form></field>'
          '</record></odoo>', ["17.0", "20.0"], ["16.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml"><form>'
          '<button name="x" type="object" states="draft"/></form></field></record></odoo>',
     ["17.0"], ["16.0"]),
    (PY, "from odoo.tools import SQL, ormcache\n", ["16.0"], ["17.0"]),
    (PY, "def f(self):\n    return self.search_fetch([], ['name'])\n", ["16.0"], ["17.0"]),
    (PY, "class A:\n    def _compute_display_name(self):\n        pass\n", ["16.0"], ["17.0"]),
    (PY, "class A:\n    def _compute_display_name(self):\n        pass\n\n"
         "    def name_get(self):\n        return []\n", [], ["16.0"]),
    (JS, '/** @odoo-module **/\nregistry.category("fields").add("x", {\n'
         '    component: X,\n    supportedTypes: ["char"],\n});\n', ["16.0"], ["17.0"]),
    (JS, '/** @odoo-module **/\nX.supportedTypes = ["char"];\n'
         'registry.category("fields").add("x", X);\n', [], ["16.0"]),
    (JS, 'import { Component } from "@odoo/owl";\n', ["16.0", "17.0"], ["18.0", "20.0"]),
    (JS, '/* @odoo-module */\nexport const x = 1;\n', [], ["16.0", "17.0"]),
    (ROOT_JS, 'export default [];\n', [], ["16.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml">'
          '<field name="a" position="attributes"><attribute name="invisible">state != \'draft\''
          '</attribute></field></field></record></odoo>', ["16.0"], ["17.0"]),
    (XML, '<odoo><record id="v" model="ir.ui.view"><field name="arch" type="xml">'
          '<field name="a" position="attributes"><attribute name="attrs">{}</attribute></field>'
          '</field></record></odoo>', ["17.0"], ["16.0"]),
])
def test_version_rules(hrepo, rel, text, flagged_in, clean_in):
    for version in flagged_in:
        assert "[odoo-version-api]" in check(hrepo, rel, text, version), version
    for version in clean_in:
        assert "[odoo-version-api]" not in check(hrepo, rel, text, version), version


def test_owl3_message_names_the_replacement(hrepo):
    out = check(hrepo, JS, 'import { Component, useState, useRef as r } from "@odoo/owl";\n',
                "20.0")
    assert "OWL 3 (Odoo 20.0) does not export useState" in out
    assert "Use proxy() (or signal())" in out
    assert "does not export useRef" in out and "signal.ref()" in out


def test_owl3_allowed_imports(hrepo):
    out = check(hrepo, JS, 'import { Component, proxy, signal, useProps } from "@odoo/owl";\n',
                "20.0")
    assert "[odoo-version-api]" not in out


# --- model access ----------------------------------------------------------------

MODEL = '''from odoo import fields, models


class Gadget(models.Model):
    _name = "demo.gadget"
    _description = "Gadget"

    name = fields.Char()


class Partner(models.Model):
    _name = "res.partner"
    _inherit = "res.partner"


class Mixin(models.AbstractModel):
    _name = "demo.mixin"
    _description = "Mixin"
'''


@pytest.mark.parametrize("version,expected", [
    ("19.0", "model_demo_gadget,base.group_user,1,1,1,1"),
    ("20.0", "demo.gadget,base.group_user,crud,"),
])
def test_new_model_without_access_is_flagged(hrepo, version, expected):
    out = check(hrepo, "extra-addons/client/demo_mod/models/gadget.py", MODEL, version)
    assert "[model-access] model 'demo.gadget' has no access rights" in out
    assert expected in out
    assert "res.partner" not in out and "demo.mixin" not in out


def test_model_with_access_is_clean(hrepo):
    # demo.thing is covered by the fixture's security CSV
    out = check(hrepo, "extra-addons/client/demo_mod/models/thing.py",
                (hrepo.path / "extra-addons/client/demo_mod/models/thing.py").read_text(), ODOO_VERSION)
    assert "[model-access]" not in out


MIXIN_EXTENSION = '''from odoo import fields, models


class MrpProduction(models.Model):
    _name = "mrp.production"
    _inherit = ["hr.mixin", "mrp.production"]


class PosConfig(models.Model):
    _name = 'pos.config'
    _inherit = (
        'hr.mixin',
        'pos.config',
    )

    note = fields.Char()
'''


@pytest.mark.parametrize("version", ["17.0", "19.0", "20.0"])
def test_name_in_inherit_list_is_an_extension(hrepo, version):
    # Odoo's own way to add a mixin to an existing model (pos_hr, mrp_workorder): no access line
    out = check(hrepo, "extra-addons/client/demo_mod/models/mixed.py", MIXIN_EXTENSION, version)
    assert "[model-access]" not in out
    assert "[model-name-explicit]" not in out


def test_new_model_with_inherit_list_is_flagged(hrepo):
    text = ('from odoo import models\n\n\nclass Gadget(models.Model):\n'
            '    _name = "demo.gadget"\n    _inherit = ["mail.thread", "mail.activity.mixin"]\n')
    out = check(hrepo, "extra-addons/client/demo_mod/models/gadget.py", text, ODOO_VERSION)
    assert "[model-access] model 'demo.gadget' has no access rights" in out


INHERIT_LIST_NO_NAME = '''from odoo import models


class MrpProduction(models.Model):
    _inherit = [{parents}]
'''


@pytest.mark.parametrize("parents,version,flagged", [
    ('"hr.mixin", "mrp.production"', "17.0", True),   # named "MrpProduction" up to 18.0
    ('"hr.mixin", "mrp.production"', "19.0", True),
    ('"mrp.production"', "18.0", False),               # up to 18.0: named after the only parent
    ('"mrp.production"', "19.0", True),                # from 19.0: named after the class
])
def test_inherit_list_without_name(hrepo, parents, version, flagged):
    out = check(hrepo, "extra-addons/client/demo_mod/models/mrp.py",
                INHERIT_LIST_NO_NAME.format(parents=parents), version)
    assert ("[model-name-explicit]" in out) is flagged
    if flagged:
        assert "Add _name = '<the model being extended>'" in out


def test_inherit_string_without_name_is_clean(hrepo):
    text = 'from odoo import models\n\n\nclass P(models.Model):\n    _inherit = "res.partner"\n'
    out = check(hrepo, "extra-addons/client/demo_mod/models/p.py", text, "19.0")
    assert "[model-name-explicit]" not in out
