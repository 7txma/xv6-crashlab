"""Release-path checks from another working directory with no import search path."""
from html.parser import HTMLParser
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.reuse.archive import ARCHIVE, PIN  # noqa: E402
from crashlab.reuse.report import DEMO, html  # noqa: E402

CLI = ROOT / 'scripts/stage10.py'
LAB = ROOT / 'scripts/stage10_lab.py'


def invoke(directory, entry, *args):
    return subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(entry), *map(str, args)],
                          encoding='utf-8', capture_output=True, cwd=directory, timeout=120)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.append(a['id'])
        for key in ('src', 'href'):
            if key in a and not a[key].startswith('#'):
                self.links.append(a[key])


class Outputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.cwd = Path(temp.name)
        cls.report = cls.cwd / '课堂 报告'
        cls.kit = cls.cwd / '独立 练习'
        cls.run_result = invoke(cls.cwd, CLI, 'run', '--out', cls.report)
        cls.export = invoke(cls.cwd, LAB, cls.kit, '--check')

    def test_independent_report_and_baked_demo(self):
        self.assertEqual(self.run_result.returncode, 0, self.run_result.stderr)
        self.assertEqual({p.name for p in self.report.iterdir()}, {'report.html', 'report.json', 'report.md'})
        doc = json.loads((self.report/'report.json').read_text(encoding='utf-8'))
        self.assertEqual(doc['manifest_sha256'], PIN)
        web = (self.report/'report.html').read_text(encoding='utf-8')
        self.assertEqual(web, html(doc))
        self.assertTrue(web == DEMO.read_text(encoding='utf-8'), 'refresh the teaching snapshot')
        text = (self.report/'report.md').read_text(encoding='utf-8')
        self.assertIn('W64　8072 字节，首次差异 4096', text)
        self.assertIn('W76　10000 字节，首次差异 7168', text)
        self.assertNotIn(str(ROOT), web)
        self.assertEqual(len(doc['trials']), 46)
        self.assertEqual(len(doc['examples']), 2)
        self.assertEqual(len(doc['gates']), 180)
        for t in doc['trials']:
            for item in t['paths'].values():
                pair = item['pair']
                self.assertEqual((pair['interrupted'], pair['after'], pair['outcome']),
                                 (item['input'], item['recovered'], item['boot']))
                self.assertTrue(pair['first'][0].startswith('CL_BUF '))
                self.assertTrue(pair['stock'])

    def test_no_network_dependencies_or_duplicate_ids(self):
        page = Page()
        page.feed(DEMO.read_text(encoding='utf-8'))
        self.assertFalse(page.links)
        self.assertEqual(len(page.ids), len(set(page.ids)))
        self.assertTrue({'snapshot', 'scenario', 'policy', 'tags', 'quiz', 'hex', 'trial',
                         'predict', 'faultLab', 'compose', 'askPath', 'nextCommand'} <= set(page.ids))
        # Content embedded as data must not be able to close its script tag.
        page = html({'sample': '</script><em>not markup &</em>'})
        self.assertNotIn('<em>not markup', page)

    def test_expected_gaps_and_answer_externally(self):
        self.assertEqual(self.export.returncode, 0, self.export.stderr)
        self.assertIn('预设断言失败 6 项', self.export.stdout)
        self.assertIn('通过 15 项', self.export.stdout)
        demo = invoke(self.cwd, self.kit/'answer/lab.py', 'investigate', 'B')
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertEqual(json.loads(demo.stdout)[-1]['first'], 7168)

    def test_no_hidden_solutions_or_cache_in_student(self):
        student, answer = self.kit/'student', self.kit/'answer'
        common = {p.relative_to(student).as_posix() for p in student.rglob('*') if p.is_file()}
        self.assertEqual(common, {
            'README.md', 'WORKSHEET.md', 'sheet.html', 'LICENSE', 'UPSTREAM_COMMIT', 'xv6/LICENSE',
            'data/observations.json', 'data/base.img.gz', 'data/b0-r2-12.json.gz',
            'exercises.py', 'lab.py', 'tests/test_lab.py', 'workloads/clrun.c',
            'crashlab/__init__.py', 'crashlab/fsmodel.py', 'crashlab/trace.py',
            'crashlab/reuse/__init__.py', 'crashlab/reuse/protocol.py',
            'crashlab/reuse/policy.py', 'crashlab/reuse/exhaust.py'})
        for name in common:
            same = (student/name).read_bytes() == (answer/name).read_bytes()
            self.assertEqual(same, name not in ('exercises.py', 'crashlab/reuse/policy.py'))
        doc = json.loads((student/'data/observations.json').read_text(encoding='utf-8'))
        for sample in doc['samples'].values():
            for item in sample['streams']:
                self.assertEqual(set(item), {'id', 'size', 'base64', 'input_sha256',
                                             'file_sha256', 'boot', 'fsck'})

    def test_fixing_only_the_two_handin_files_closes_all_six_gaps(self):
        # This is a standalone student copy. It never receives the teacher tests.
        with TemporaryDirectory() as outside:
            student = copytree(self.kit / 'student', Path(outside) / '独立 作答')
            for rel in ('exercises.py', 'crashlab/reuse/policy.py'):
                copyfile(self.kit / 'answer' / rel, student / rel)
            checked = invoke(self.cwd, student / 'lab.py', 'check')
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn('Ran 10 tests', checked.stderr)
            for case, start, count in [('A', 4096, 1024), ('B', 7168, 1019)]:
                run = invoke(self.cwd, student / 'lab.py', 'investigate', case)
                self.assertEqual(run.returncode, 0, run.stderr)
                samples = json.loads(run.stdout)
                self.assertEqual([r['legal'] for r in samples], [True, True, False])
                self.assertEqual(samples[-1]['first'], start)
                self.assertEqual(sum(samples[-1]['per_block']), count)

    def test_replay_does_not_announce_success_before_last_extra_check(self):
        # First ask to verify a valid capture. An invalid final optional input
        # must still yield one error and no earlier success banner on stdout.
        broken = self.cwd / 'broken-spin.json'
        broken.write_text('{"runs": false}', encoding='utf-8')
        result = invoke(self.cwd, CLI, 'replay', ARCHIVE,
                        '--capture', ARCHIVE / 'capture-v1.json', '--spin', broken)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertIn('broken-spin.json.runs: expected list', result.stderr)
        self.assertEqual(broken.read_bytes(), b'{"runs": false}')

    def test_cli_examples(self):
        output = invoke(self.cwd, CLI, 'trace', '--rule', 'both', '--tags', 1,
                        'submit', 'cancel', 'submit', 'old:0:0')
        self.assertIn('反例成立', output.stdout)
        bad = invoke(self.cwd, CLI, 'trace', 'old:0:0')
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('not enabled', bad.stderr)
        mutant = invoke(self.cwd, CLI, 'faults', '--show', 'reuse_timeout')
        self.assertIn('误收', mutant.stdout)
        self.assertIn('old:0:0', mutant.stdout)

    def test_cli_prefix_and_steady_extension(self):
        result = invoke(self.cwd, CLI, 'plan', '--tags', 2, '--steady', 'submit', 'good', 'submit')
        self.assertEqual(result.returncode, 0, result.stderr)
        ans = json.loads(result.stdout)
        self.assertEqual(ans['shortest_suffix'], ['good', 'submit', 'old:0:0'])
        self.assertEqual(ans['service'], dict(events=['good'], completed=True))
        bad = invoke(self.cwd, CLI, 'plan', 'submit', 'good', 'old:0:1')
        self.assertEqual(bad.returncode, 2)
        self.assertIn('step 3', bad.stderr)
        self.assertEqual(bad.stdout, '')

    def test_never_overwrite(self):
        for script, args, folder in [(CLI, ['run', '--out'], self.report), (CLI, ['gate', '--out'], self.kit),
                                     (CLI, ['capture', '--out'], self.kit),
                                     (CLI, ['powercut', '--out'], self.kit),
                                     (CLI, ['spin', '--out'], self.kit),
                                     (CLI, ['witness', '--clear', '64', '--out'], self.kit),
                                     (LAB, [], self.kit)]:
            result = invoke(self.cwd, script, *args, folder)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('新目录', result.stderr)


if __name__ == '__main__':
    unittest.main()
