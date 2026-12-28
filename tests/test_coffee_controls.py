"""Exercise the Standard coffee controls without starting a game or sending input."""
import unittest
from unittest.mock import patch

import app


class CoffeeControls(unittest.TestCase):
    def test_reward_switch(self):
        qt=app.QApplication.instance() or app.QApplication([])
        with (patch('app.Panel.save_config'),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch('app.Coffee.start') as start):
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                p.setAttribute(app.Qt.WA_DontShowOnScreen)
                p.show()
                p.tasks.select('coffee')
                qt.processEvents()
                quick=p.tasks.quick['coffee']
                settings=(p.cafe_mode,p.cafe_reserve)
                self.assertEqual(p.brew.text(),'开始制作')
                self.assertFalse(p.cafe_claim.isChecked())
                self.assertTrue(p.cafe_mode.isEnabled())
                self.assertEqual(p.cafe_reserve.value(),0)
                self.assertFalse(p.cafe_reserve.isEnabled())
                quick.click()
                self.assertEqual(start.call_args.args[1],app.Plan('daily',1,0))
                self.assertFalse(p.cafe_claim.isEnabled())
                p.coffee_done('结束')
                self.assertTrue(p.cafe_mode.isEnabled())
                self.assertFalse(p.cafe_reserve.isEnabled())

                p.cafe_entry_restore.setChecked(True)
                p.cafe_claim.setChecked(True)
                self.assertTrue(all(i.isEnabled() for i in settings))
                self.assertIn('保留体力',quick.toolTip())
                quick.click()
                self.assertEqual(start.call_count,1)
                p.brew.click()
                self.assertEqual(start.call_args.args[1],app.Plan('daily',None,app.BY_BALANCE,retry_cursor=True))
                self.assertFalse(p.cafe_entry_restore.isEnabled())
                self.assertFalse(p.cafe_claim.isEnabled() or p.tasks.reset['coffee'].isEnabled())
                quick.click()
                self.assertTrue(p.coffee.stop.is_set())
                self.assertEqual(start.call_count,2)
                p.coffee.stop.clear()
                p.coffee_done('停止')

                self.assertTrue(p.cafe_entry_restore.isEnabled())
                p.cafe_entry_restore.setChecked(False)
                p.cafe_quick_finish.setChecked(True)
                self.assertTrue(p.cafe_quick_finish.isEnabled())
                p.brew.click()
                self.assertEqual(start.call_args.args[1],app.Plan('daily',None,app.BY_BALANCE,quick_finish=True))
                self.assertFalse(p.cafe_quick_finish.isEnabled())
                p.coffee_done('结束')
                p.cafe_mode.setCurrentIndex(1)
                self.assertFalse(p.cafe_quick_finish.isEnabled())
                p.cafe_reserve.setValue(350)
                self.assertIn('预计消耗 20 点',p.fee_hint.text())
                p.brew.click()
                self.assertEqual(start.call_args.args[1],app.Plan('peak',None,app.BY_BALANCE,reserve=350))
                p.coffee_done('结束')
                p.cafe_claim.setChecked(False)
                self.assertIn('1 局',p.fee_hint.text())
                self.assertFalse(p.cafe_reserve.isEnabled())
                p.brew.click()
                self.assertEqual(start.call_args.args[1],app.Plan('peak',1,0))
                p.coffee_done('结束')
                p.cafe_claim.setChecked(True)
                p.cafe_entry_restore.setChecked(True)
                p.tasks.reset['coffee'].click()
                self.assertFalse(p.cafe_entry_restore.isChecked())
                self.assertFalse(p.cafe_quick_finish.isChecked())
                self.assertFalse(p.cafe_claim.isChecked() or p.cafe_reserve.isEnabled())
                self.assertEqual((p.cafe_mode.currentData(),p.cafe_reserve.value()),('daily',0))
            finally:
                p.close()
