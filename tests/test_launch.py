import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import reopen_instance


class LaunchTests(unittest.TestCase):
    def test_no_open_does_not_open_default_browser_on_existing_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'instance.json').write_text(json.dumps({'port': 34567, 'token': 'test-token'}))
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'{"app":"FrameDock"}'
            opener = MagicMock()
            opener.open.return_value = response
            with patch('app.urllib.request.build_opener', return_value=opener), patch('app.webbrowser.open') as browser:
                self.assertTrue(reopen_instance(root, open_browser=False))
                browser.assert_not_called()
                self.assertTrue(reopen_instance(root))
                browser.assert_called_once()


if __name__ == '__main__':
    unittest.main()
