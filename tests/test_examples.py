import os
import subprocess
import sys
import unittest


class ExampleClientTests(unittest.TestCase):
    def test_example_clients_help(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for script in ("examples/client.py", "examples/send_card.py"):
            proc = subprocess.run(
                [sys.executable, os.path.join(root, script), "--help"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
