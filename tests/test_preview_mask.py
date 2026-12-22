"""Preview-only UID redaction: mosaic + label, raw recognition frames untouched."""
import unittest
import numpy as np

from screen import redact_preview_uid


class PreviewUIDMask(unittest.TestCase):
    def test_uid_strip_is_mosaiced_and_labelled(self):
        pic=np.zeros((360,640,3),np.uint8)
        pic[337:358,8:130]=230
        pic[337:358:2,8:130:2]=120
        before=pic.copy()
        out=redact_preview_uid(pic)
        self.assertIs(out,pic)
        self.assertTrue(np.array_equal(pic[:337],before[:337]))
        self.assertTrue(np.array_equal(pic[:,139:],before[:,139:]))
        strip=pic[337:,:139]
        # The old implementation left a solid black bar; now the strip keeps
        # image content as a mosaic plus a drawn label badge.
        self.assertGreater(float(strip.mean()),20)
        self.assertGreater(len(np.unique(strip.reshape(-1,3),axis=0)),20)

    def test_blank_preview_still_gets_label_without_error(self):
        pic=np.zeros((360,640,3),np.uint8)
        redact_preview_uid(pic)
        strip=pic[337:,:139]
        self.assertGreater(len(np.unique(strip.reshape(-1,3),axis=0)),3)

    def test_wrong_shape_is_returned_untouched(self):
        pic=np.arange(30,dtype=np.uint8).reshape(5,6,1).repeat(3,axis=2)
        before=pic.copy()
        self.assertIs(redact_preview_uid(pic),pic)
        self.assertTrue(np.array_equal(pic,before))


if __name__=='__main__':unittest.main()
