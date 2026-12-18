import unittest
from unittest.mock import patch

import runner_top as app


class DiscoveryTests(unittest.TestCase):
    @patch('runner_top.api')
    def test_skips_archived_inaccessible_and_inactive(self, api):
        api.side_effect = [
            [{'archived': True}, {'full_name': 'org/private'},
             {'full_name': 'org/idle'}, {'full_name': 'org/build'}],
            RuntimeError('HTTP 403'),
            {'total_count': 1, 'workflows': [{'state': 'disabled_manually'}]},
            {'total_count': 1, 'workflows': [{'state': 'active'}]},
        ]
        self.assertEqual(app.discover_repo(), 'org/build')
        self.assertIn('sort=pushed', api.call_args_list[0].args[0])

    @patch('runner_top.api', return_value=[])
    def test_no_matches(self, api):
        with self.assertRaisesRegex(RuntimeError, 'OWNER/REPO'):
            app.discover_repo()

    @patch('runner_top.api')
    def test_explicit_repo_skips_discovery(self, api):
        with patch('sys.argv', ['runner-top', '-R', 'org/project', '--once']), \
             patch('runner_top.collect', return_value=(([], [], 0), [])), \
             patch('runner_top.Console.print'):
            app.main()
        api.assert_not_called()

    @patch('runner_top.api')
    def test_demo_is_offline(self, api):
        with patch('sys.argv', ['runner-top', '--demo', '--once']), \
             patch('runner_top.Console.print'):
            app.main()
        api.assert_not_called()


if __name__ == '__main__':
    unittest.main()
