import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import files6
import platform_events


class FileWorkspaceTest(unittest.TestCase):
    def test_archive_selection_keeps_empty_directories_and_existing_targets(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(files6.ROOTS, {'test': Path(folder)}):
            root = Path(folder)
            (root / 'readme.txt').write_text('test')
            (root / 'empty').mkdir()
            data = {'root': 'test', 'path': '', 'names': ['readme.txt', 'empty'], 'name': 'selection.zip'}
            files6.dispatch('zip', data)
            with zipfile.ZipFile(root / data['name']) as archive:
                self.assertEqual(set(archive.namelist()), {'readme.txt', 'empty/'})
                self.assertEqual(archive.read('readme.txt'), b'test')
            previous = (root / data['name']).read_bytes()
            with self.assertRaises(ValueError):
                files6.dispatch('zip', data)
            self.assertEqual((root / data['name']).read_bytes(), previous)

    def test_archive_selection_rejects_parent_paths_symlinks_and_special_files(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(files6.ROOTS, {'test': Path(folder)}):
            root = Path(folder)
            (root / 'link').symlink_to('/tmp')
            os.mkfifo(root / 'pipe')
            for invalid in ('../outside', 'link', 'pipe'):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    files6.dispatch('zip', {'root': 'test', 'path': '', 'names': [invalid], 'name': 'selection.zip'})
            self.assertFalse((root / 'selection.zip').exists())

    def test_history_groups_readings_and_excludes_expired_samples(self):
        now = 2_000_000
        with tempfile.TemporaryDirectory() as folder, patch.object(platform_events, 'DB', Path(folder) / 'events.db'):
            for timestamp, cpu in ((now - 900_000, 10), (now, 20), (now + 5, 21), (now + 310, 22)):
                with patch.object(platform_events.time, 'time', return_value=timestamp):
                    platform_events.monitor(cpu, 60, 15, None)
            with patch.object(platform_events.time, 'time', return_value=now + 320):
                report = platform_events.health_history(1)
                self.assertEqual(report['period'], 300)
                self.assertEqual([row['cpu'] for row in report['samples']], [20, 22])
                self.assertEqual(len(platform_events.health_history(168)['samples']), 2)
