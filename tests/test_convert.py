import tempfile
import unittest
import subprocess
from pathlib import Path
from adapter.convert import convert


class ConversionTests(unittest.TestCase):
    def test_locations_are_checked_against_head_not_modified_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'a.py').write_text('one\n')
            subprocess.run(['git', 'init', '-q', d], check=True)
            subprocess.run(['git', '-C', d, 'add', 'a.py'], check=True)
            subprocess.run(['git', '-C', d, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                            'commit', '-qm', 'fixture'], check=True)
            head = subprocess.check_output(['git', '-C', d, 'rev-parse', 'HEAD'], text=True).strip()
            (root / 'a.py').write_text('one\ntwo\n')
            (root / 'untracked.py').write_text('one\n')
            issue = dict(relevant_file='a.py', start_line=1, end_line=1, issue_content='bug')
            data = {'review': {'key_issues_to_review': [issue]}}
            self.assertEqual(convert(data, {'head': head}, 'agent', d)['findings'][0]['end_line'], 1)
            issue['start_line'] = issue['end_line'] = 2
            with self.assertRaisesRegex(ValueError, 'at head'):
                convert(data, {'head': head}, 'agent', d)
            issue.update(relevant_file='untracked.py', start_line=1, end_line=1)
            with self.assertRaisesRegex(ValueError, 'at head'):
                convert(data, {'head': head}, 'agent', d)

    def test_conversion_and_rejections(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'a.py').write_text('one\ntwo\n')
            issue = dict(relevant_file='a.py', start_line=1, end_line=2, issue_content='bug', issue_header='Title')
            data = {'review': {'key_issues_to_review': [issue]}}
            result = convert(data, {'pr_number': 1}, 'agent', d)
            self.assertEqual(result['findings'][0]['message'], 'Title: bug')
            for field, bad in [('relevant_file', '../a.py'), ('start_line', 0), ('end_line', 3)]:
                original = issue[field]
                issue[field] = bad
                with self.assertRaises(ValueError):
                    convert(data, {}, 'agent', d)
                issue[field] = original
            self.assertEqual(convert({'review': {'key_issues_to_review': []}}, {}, 'agent', d)['findings'], [])


if __name__ == '__main__':
    unittest.main()
