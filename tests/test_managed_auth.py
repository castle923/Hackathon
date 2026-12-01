import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import managed_auth


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class ManagedAuthTest(unittest.TestCase):
    def test_only_protected_token_is_stored_and_replacement_is_atomic(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}):
            self.assertIsNone(managed_auth.stored_authtoken())
            token = "fixture_token_for_managed_tunnel"
            managed_auth.save_authtoken(token)
            path = managed_auth.credential_path()
            self.assertNotIn(token.encode(), path.read_bytes())
            self.assertEqual(managed_auth.stored_authtoken(), token)
            with self.assertRaises(ValueError):
                managed_auth.save_authtoken("ngrok config add-authtoken " + token)
            self.assertEqual(managed_auth.stored_authtoken(), token)
            managed_auth.save_authtoken(token + "_new")
            self.assertEqual(managed_auth.stored_authtoken(), token + "_new")
            self.assertEqual(list(Path(folder, "Flowroom").iterdir()), [path])
