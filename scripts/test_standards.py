from pathlib import Path
from unittest import TestCase

from check_standards import violations


class Boundaries(TestCase):
    def test_provider_table_is_independent_of_readers_and_adapters(self):
        candidate = Path("backend/app/integrations/features.py")
        sdk = candidate.with_name("sdk.py")
        self.assertTrue(list(violations(sdk, "from .features import declared")))
        for source in (
            "from .sdk import capabilities",
            "from . import unifi",
            "from ..services import fleet_workspace",
            "from ..routers.metrics import fleet_workspace",
            "from sqlalchemy import select",
        ):
            with self.subTest(source=source):
                self.assertTrue(list(violations(candidate, source)))

    def test_sdk_dependencies(self):
        sdk = Path("backend/app/integrations/sdk.py")
        self.assertFalse(
            list(violations(sdk, "from uuid import UUID\nfrom pydantic import Field"))
        )
        for source in (
            "import httpx",
            "from . import unifi",
            "from sqlalchemy import text",
        ):
            self.assertTrue(list(violations(sdk, source)))

    def test_layers(self):
        service = Path("backend/app/services/example.py")
        for source in (
            "from app import routers",
            "from ..routers import events",
            "def read():\n    import app.routers.metrics as m",
        ):
            self.assertTrue(list(violations(service, source)))
        self.assertFalse(list(violations(service, "from app.models import device")))
        for directory in ("models", "schemas"):
            path = Path("backend/app", directory, "example.py")
            self.assertTrue(list(violations(path, "from app.services import device")))

    def test_existing_exception_cannot_grow(self):
        path = Path("backend/app/services/winbox_reconcile.py")
        code = "from app.routers.winbox_remote import REDIS_PREFIX, other"
        self.assertEqual(len(list(violations(path, code))), 1)

    def test_offline_modules_keep_io_at_the_boundary(self):
        for name in ("license.py", "integrations/sdk.py", "integrations/features.py"):
            path = Path("backend/app", name)
            for source in (
                "import socket",
                "from urllib import request",
                "import subprocess",
                "from app.config import settings",
                "import httpx as client",
            ):
                with self.subTest(path=path, source=source):
                    self.assertTrue(list(violations(path, source)))
        offline = Path("backend/app/license.py")
        self.assertFalse(list(violations(offline, "from datetime import date")))
        self.assertTrue(list(violations(offline, "from . import database")))

    def test_vendor_adapters_do_not_depend_on_http_routes(self):
        adapter = Path("backend/app/integrations/example.py")
        self.assertTrue(list(violations(adapter, "from ..routers import settings")))
        self.assertFalse(list(violations(adapter, "from .sdk import Device")))
