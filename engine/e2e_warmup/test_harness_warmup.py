"""Warm-up of the harness Odoo before the e2e tests run in parallel browsers (verify.py).

After a restart, the first page builds the asset bundles and the first login writes the user.
When several browsers do it at once, they wait on each other and PostgreSQL refuses some of
their writes (serialization failures), so tests fail that pass alone. One browser does it
first. A failure here fails nothing: the tests then run as they would have.
"""

import os

from playwright.sync_api import Page, expect


def test_warm_up(page: Page):
    page.goto(f"/web/login?db={os.environ.get('ODOO_DB', 'harness_test')}")
    page.fill("input[name=login]", os.environ.get("ODOO_LOGIN", "admin"))
    page.fill("input[name=password]", os.environ.get("ODOO_PASSWORD", "admin"))
    page.press("input[name=password]", "Enter")
    expect(page.locator(".o_main_navbar")).to_be_visible(timeout=120_000)
