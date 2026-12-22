"""Training-list OCR fallbacks for the new Agenda layout."""
from unittest import TestCase
from unittest.mock import Mock, patch

import daily_vision as dv


class TrainingOCR(TestCase):
    def test_category_accepts_one_visible_group_in_shifted_sidebar(self):
        reader=Mock()
        reader.words.side_effect=[
            [],
            [('培养目标',250,200),('日常筹备',245,320),('潜质探索',245,390)],
        ]
        with patch('daily_vision.scene',return_value='training'):
            self.assertEqual(dv.category(reader,None,'日常筹备'),(245,320))

    def test_category_accepts_single_group_when_only_one_is_readable(self):
        reader=Mock()
        reader.words.return_value=[('日常筹备',152,256)]
        with patch('daily_vision.scene',return_value='training'):
            self.assertEqual(dv.category(reader,None,'日常筹备'),(152,256))

    def test_category_ignores_same_text_in_right_panel(self):
        reader=Mock()
        reader.words.return_value=[('日常筹备',700,300)]
        with patch('daily_vision.scene',return_value='training'):
            self.assertIsNone(dv.category(reader,None,'日常筹备'))

    def test_energy_accepts_trailing_plus_and_fullwidth_slash(self):
        for text,expected in (('240/240+',240),('60／240＋',60),(' 60 / 240 ',60)):
            reader=Mock()
            reader.words.return_value=[(text,1582,52)]
            self.assertEqual(dv.energy(reader,None,'training'),expected)

    def test_energy_retries_wide_top_right_box(self):
        reader=Mock()
        reader.words.side_effect=[[],[('60/240',1582,52)]]
        self.assertEqual(dv.energy(reader,None,'training'),60)

    def test_energy_rejects_out_of_range_value(self):
        reader=Mock()
        reader.words.return_value=[('999/240',1582,52)]
        self.assertIsNone(dv.energy(reader,None,'training'))

    def test_training_diagnostics_reports_scene_stamina_and_groups(self):
        reader=Mock()
        reader.words.side_effect=[[('240/240',1582,52)],
                                  [('日常筹备',245,320),('潜质探索',245,390)]]
        with patch('daily_vision.scene',return_value='training'):
            text=dv.training_diagnostics(reader,None)
        self.assertIn('场景=\'training\'',text)
        self.assertIn('体力=240/240',text)
        self.assertIn('日常筹备',text)

    def test_training_choice_uses_category_when_readable(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=(245,320)), \
             patch('daily_vision.destination') as destination:
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),
                             ((245,320),240))
        destination.assert_not_called()

    def test_training_choice_can_bypass_category_when_target_is_already_visible(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=None), \
             patch('daily_vision.destination',return_value=(582,298)):
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),
                             ((),240))

    def test_training_choice_requires_category_or_visible_target(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=None), \
             patch('daily_vision.destination',return_value=None):
            self.assertIsNone(dv.training_choice(None,None,'日常筹备','实战锻炼',30))

    def test_training_choice_returns_low_balance_without_category_lookup(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=29), \
             patch('daily_vision.category') as category:
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),((),29))
        category.assert_not_called()
