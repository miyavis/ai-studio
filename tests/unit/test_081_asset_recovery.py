"""No real ComfyUI connection: pin read-only HTTP method and receipt protocol."""
import unittest
from unittest.mock import patch
from ai_studio.core.asset_tasks.ledger import submission
from ai_studio.core.asset_tasks.recovery import LocalHistoryClient
from ai_studio.core.production import routing


class SubmissionProtocolTests(unittest.TestCase):
    def test_lookup_is_single_matching_history_key_without_fallback_or_poll(self):
        # Bypass constructor's local disk probe. The production constructor verifies loopback.
        client=object.__new__(LocalHistoryClient)
        c=routing.comfy_client
        with patch.object(c,'_get_json',return_value={}) as read:
            self.assertIsNone(client.lookup('known-job'))
            read.assert_called_once_with(c.COMFY_URL+'/history/known-job',timeout=10,
                                         operation='Recover asset ComfyUI history',retries=0)
            read.return_value={'else':{}}
            with self.assertRaisesRegex(ValueError,'history'):
                client.lookup('known-job')
        with patch.object(c,'_get_json') as read:
            for val in (None,' ../unknown','x/y','',123):
                with self.assertRaises(ValueError): client.lookup(val)
            read.assert_not_called()

    def test_only_declared_comfy_counter_output_in_root(self):
        p='production_'+'c'*32
        for name,folder in [(p+'_00001_.png',''),(p+'_00010.webp','')]:
            submission.entry_matches({'filename':name,'subfolder':folder},p)
        for name,folder in [(p+'_00001_.png','tmp'),(p.upper()+'_00001_.png',''),
                            (p+'_evil.png',''),(p+'_1_.png.jpg',''),('other_0001_.png','')]:
            with self.assertRaisesRegex(ValueError,'prefix'):
                submission.entry_matches({'filename':name,'subfolder':folder},p)
