import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from test_ai_diagnostics import platform as panel
import files6


class StorageTest(unittest.TestCase):
    def test_tree_allocated_bytes_harness_and_hardlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'home'
            workspace = base / 'Documents/deepseek-harness/default-workspace'
            workspace.mkdir(parents=True)
            data = workspace / 'session.json'
            data.write_bytes(b'x' * 16384)
            os.link(data, workspace / 'alias')
            (workspace / 'external').symlink_to('/etc')
            db = Path(folder) / 'index'
            panel.storage_build(base, db, set(), lambda _: None)
            with patch.object(panel, 'STORAGE_DB', db):
                rows = panel.storage_action({'view':'tree','path':str(workspace)})['rows']
                size = data.stat().st_blocks * 512
                self.assertEqual(sum(r['size'] for r in rows), size)
                self.assertEqual(panel.storage_action({'view':'harness_files'})['rows'][0]['size'], size)
                self.assertEqual(panel.storage_ai_summary()['harness_files_bytes'], size)
                self.assertNotIn('session.json', str(panel.storage_ai_summary()))


class GithubTest(unittest.TestCase):
    def test_clone_commit_push_fast_forward_pull_and_dirty_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base/'home'
            home.mkdir()
            # Production always uses github.com over HTTPS. Substitute only the transport for this test.
            remote = base/'remote.git'
            real = subprocess.run
            def git(*args, cwd=base):
                return real(['git',*args],cwd=cwd,check=True,capture_output=True)
            git('init','--bare','--initial-branch=main',str(remote))
            seed = base/'seed'
            git('clone',str(remote),str(seed))
            def publish(name):
                (seed/name).write_text(name)
                git('add',name,cwd=seed)
                git('-c','user.name=Test','-c','user.email=test@example.org','commit','-m',name,cwd=seed)
                git('push',cwd=seed)
            publish('one')
            def local_transport(args, **options):
                args=[str(remote) if x=='https://github.com/test/demo.git' else x for x in args]
                options['env']={**options['env'],'GIT_ALLOW_PROTOCOL':'file'}
                return real(args, **options)
            from types import SimpleNamespace
            # CI may run as root. Run only fixture transport with the fixture owner's identity.
            owner=SimpleNamespace(pw_uid=os.getuid() or 65534,pw_gid=os.getgid() or 65534)
            if os.geteuid()==0:
                os.chmod(base,0o755)
                for path in [home,remote,*remote.rglob('*')]:
                    os.chown(path,owner.pw_uid,owner.pw_gid)
            with patch.dict(files6.ROOTS,home=home), patch.object(panel,'GITHUB_META',base/'metadata'), \
                 patch('pwd.getpwuid',return_value=owner), patch.object(subprocess,'run',side_effect=local_transport):
                def request(op,**args):
                    return panel.github_action({'repository':'test/demo','op':op,**args})
                self.assertEqual(request('clone')['branch'],'main')
                (home/'GitHub/test/demo/two').write_text('two')
                report=request('status')
                self.assertEqual(report['changes'],['?? two'])
                with self.assertRaises(ValueError):
                    request('pull')
                with self.assertRaises(ValueError):
                    request('push',preview='obsolete',message='two')
                self.assertEqual(request('push',preview=report['preview'],message='two')['count'],0)
                self.assertEqual(git('show','main:two',cwd=remote).stdout,b'two')
                git('pull','--ff-only',cwd=seed)
                publish('three')
                self.assertEqual(request('pull')['count'],0)
                self.assertTrue((home/'GitHub/test/demo/three').exists())
