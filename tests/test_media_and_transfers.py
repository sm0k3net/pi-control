import hashlib
import lzma
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import files6
import platform_events


class WorkspaceOperations(unittest.TestCase):
    def test_transfer_folder_and_preserve_existing_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src, dst = root / 'src', root / 'dst'
            src.mkdir()
            dst.mkdir()
            (src / 'folder').mkdir()
            (src / 'folder' / 'sample').write_bytes(b'example')
            with patch.dict(files6.ROOTS, source=src, destination=dst):
                data = dict(root='source', path='folder', dest_root='destination', op='copy')
                result = {}
                files6.transfer_worker(data, result)
                self.assertEqual((result['phase'], result['done'], result['total']), ('complete', 7, 7))
                self.assertEqual((dst / 'folder' / 'sample').read_bytes(), b'example')
                self.assertEqual(list(dst.glob('.pi-upload-*')), [])
                files6.transfer_worker({**data, 'op': 'move'}, result)
                self.assertEqual(result['phase'], 'failed')
                self.assertTrue((src / 'folder').is_dir())
                data['path'] = 'untitled'
                (src / 'untitled').touch()
                files6.transfer_worker({**data, 'op': 'move'}, result)
                self.assertEqual(result['phase'], 'complete')
                self.assertTrue((dst / 'untitled').is_file())
                self.assertFalse((src / 'untitled').exists())

    def test_image_validation_precedes_writes_and_verifies_bytes(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(files6, 'media_update'):
            source, target = Path(directory) / 'test.img.xz', Path(directory) / 'drive'
            raw = b'example image contents'
            source.write_bytes(lzma.compress(raw))
            target.write_bytes(b'original storage content')
            with target.open('r+b') as device:
                with self.assertRaises(ValueError):
                    files6.media_image_write(source, device, 3, '')
                with self.assertRaises(ValueError):
                    files6.media_image_write(source, device, 100, '0' * 64)
            self.assertEqual(target.read_bytes(), b'original storage content')
            with target.open('r+b') as device:
                files6.media_image_write(source, device, 100, hashlib.sha256(raw).hexdigest())
            self.assertTrue(target.read_bytes().startswith(raw))

    def test_internal_sd_and_non_usb_paths_are_excluded(self):
        tree = '{"blockdevices":[{"path":"/dev/mmcblk0","type":"disk","tran":"usb"},' \
               '{"path":"/dev/nvme0n1","type":"disk","tran":"nvme"},' \
               '{"path":"/dev/sda","type":"disk","tran":"sata"}]}'
        with patch.object(files6.usb_backup, 'run', return_value=tree):
            self.assertEqual(files6.media_inventory(), {})
            with self.assertRaises(ValueError):
                files6.media_action({'op': 'format', 'disk': '179:0:1', 'confirm': 'mmcblk0'}, files6.resolve)

    def test_clear_and_delete_keep_inbox_settings(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(platform_events, 'DB', Path(directory) / 'db'):
            platform_events.push('backup', 'info', 'First')
            platform_events.push('backup', 'info', 'Second')
            response = platform_events.list_events()
            item = response['items'][0]
            result = platform_events.action({'op': 'delete', 'id': item['id'], 'created': item['created']})
            self.assertEqual(result['unread'], 1)
            result = platform_events.action({'op': 'clear'})
            self.assertEqual(result['items'], [])
            self.assertEqual(result['unread'], 0)
            self.assertEqual(result['settings'], response['settings'])
