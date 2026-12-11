import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import mobile_download as download, mobile_editor_tools as tools


class DownloadCheckpointTests(unittest.TestCase):
    def test_storage_pressure_does_not_delete_unexpired_downloads(self):
        now = 2 * download.DAY
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", {"KPOS_DOWNLOAD_DIR": root}):
            folder = Path(root) / ("a" * 32)
            folder.mkdir()
            media = folder / "media.mp4"
            media.write_bytes(b"video")
            os.utime(folder, (now - 3600, now - 3600))
            with patch.object(download, "MAX_FOLDERS", 1), patch.object(download, "time", return_value=now):
                with self.assertRaises(download.api.ApiError):
                    download._prune()
                self.assertTrue(media.is_file())

    def test_completed_download_survives_server_restart_for_its_owner(self):
        job_id = "b" * 32
        result = {"file_type": "mp4", "bytes": 5, "title": "原帖标题"}
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", {"KPOS_DOWNLOAD_DIR": root}):
            folder = Path(root) / job_id
            folder.mkdir()
            (folder / "media.mp4").write_bytes(b"video")
            with patch.object(tools, "_JOBS", {job_id: {"owner": "original", "kind": "download", "state": "queued"}}):
                tools._run(job_id, lambda _: result, {})
                self.assertTrue((folder / "download-job.json").is_file())
                tools._JOBS.clear()
                self.assertEqual(tools.job_for("original", "download", job_id)["result"], result)
                with self.assertRaises(tools.api.ApiError):
                    tools.job_for("other", "download", job_id)
                with patch.object(download, "time", return_value=10**12):
                    with self.assertRaises(tools.api.ApiError):
                        tools.job_for("original", "download", job_id)
                (folder / "media.mp4").unlink()
                with self.assertRaises(tools.api.ApiError):
                    tools.job_for("original", "download", job_id)


if __name__ == "__main__":
    unittest.main()
