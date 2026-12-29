"""Only a negative receipt and independent idle state allow one delayed retry."""
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import gpu_worker as gpu


class StartTests(TestCase):
    def setUp(self):
        self.worker = Mock()
        self.worker.config.gpu_retry_rejected_start = True
        self.worker._live.return_value = 50
        self.worker.stop.wait.return_value = False
        self.enterContext(patch.object(gpu, "_locked", return_value=nullcontext()))
        self.foreign = self.enterContext(patch.object(gpu, "_foreign", return_value=False))

    def run_start(self, *responses):
        self.worker._control.side_effect = responses
        gpu.Session._start_once_or_recheck(self.worker)

    def test_verified_rejection_retries_once_with_recheck(self):
        self.run_start(b"rejected_stopped", b"Stopped", b"starting")
        self.worker.stop.wait.assert_called_once_with(5)
        self.assertEqual([c.args[0] for c in self.worker._control.call_args_list], ["start", "state", "start"])

    def test_ambiguous_or_strict_never_replays(self):
        with self.assertRaises(TimeoutError):
            self.run_start(TimeoutError())
        self.worker.config.gpu_retry_rejected_start = False
        with self.assertRaises(gpu.Unavailable):
            self.run_start(b"rejected_stopped")
        self.worker.stop.wait.assert_not_called()
        self.assertEqual(self.worker._control.call_count, 2)

    def test_owner_change_blocks_even_confirmed_no_start(self):
        self.foreign.return_value = True
        with self.assertRaisesRegex(gpu.Unavailable, "foreign_lease"):
            self.run_start(b"rejected_stopped")
        self.worker._control.assert_called_once()

    def test_second_rejection_and_cancellation_do_not_loop(self):
        with self.assertRaises(gpu.Unavailable):
            self.run_start(b"rejected_stopped", b"Stopped", b"rejected_stopped")
        self.worker.stop.wait.return_value = True
        self.worker.reason = "cancel"
        with self.assertRaisesRegex(gpu.Unavailable, "cancel"):
            self.run_start(b"rejected_stopped")
        self.assertEqual(self.worker._control.call_count, 4)
