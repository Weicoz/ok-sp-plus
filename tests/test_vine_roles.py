"""Character-buff policies choose different shop routes and reroll tempo."""
from collections import Counter
from unittest import TestCase

from vine import informant_limit, shop_order
from vine_roles import ROLE_POLICIES,apply_role_weights,role_policy


class RoleShopPolicies(TestCase):
    played=Counter({'同族':2,'双发':2})

    def order(self,hero,owned=()):
        return shop_order('smart',self.played,owned,hero)

    def test_lawren_never_buys_face_dependent_informants(self):
        face=('加冕','上流阶层','首秀','安可')
        for owned in ((),('加冕','上流阶层')):
            order=self.order(3,owned)
            for name in face:
                self.assertNotIn(name,order)
        self.assertEqual(role_policy(3).name,'劳伦')
        self.assertLess(self.order(3).index('双射之冠'),self.order(3).index('同谋'))
        self.assertIn('偶数至上',self.order(3)[:18])

    def test_afu_prefers_multi_informant_and_single_play_payoffs(self):
        order=self.order(2)
        self.assertEqual(role_policy(2).name,'阿芙')
        self.assertLess(order.index('同谋'),order.index('穷途之冠'))
        self.assertLess(order.index('最后一战'),order.index('穷途之冠'))
        self.assertLess(order.index('双子之冠'),order.index('同乐之冠'))

    def test_rouge_gets_more_early_rerolls_from_extra_clues(self):
        policy=role_policy(1)
        self.assertEqual(policy.name,'红蔷薇')
        self.assertEqual((policy.reroll_min,policy.max_rerolls),(18,4))
        self.assertEqual((role_policy(None) or ROLE_POLICIES[3]).max_rerolls,3)

    def test_unknown_role_and_default_keep_original_order(self):
        self.assertIsNone(role_policy(99))
        self.assertEqual(self.order(None),self.order(99))
        self.assertEqual(apply_role_weights({'加冕':13,'双射之冠':16},None),{'加冕':13,'双射之冠':16})

    def test_bianqin_saves_resources_for_end_of_round_clues(self):
        from vine_rules import Choice,Rules,_play_out,plan
        p=role_policy(4)
        self.assertEqual(p.name,'边沁')
        self.assertTrue(p.save_clues)
        order=self.order(4)
        self.assertLess(order.index('节俭'),order.index('二进之冠'))
        self.assertGreater(order.index('最后一战'),order.index('同乐之冠'))
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        action=Choice('弃牌',(5,6,7),0)
        sample=('KR','TR','JR','9B','8B')
        self.assertEqual(len(_play_out(cards,Rules(discards=1),250,2,1,sample,action,full=True)),2)
        self.assertEqual(_play_out(cards,Rules(discards=1),250,2,1,sample,action,full=True,
                                   with_discards=True),(648,1,0))
        # 边沁 must enter the rollout with discard reporting enabled.
        from unittest.mock import patch
        real=_play_out; calls=[]
        def spy(*a,**k):
            calls.append(k); return real(*a,**k)
        with patch('vine_rules._play_out',side_effect=spy):
            move=plan(cards,Rules(discards=3),1000,2,3,strategy='smart',seen=cards,
                      save_clues=True)[1]
        self.assertTrue(move)
        self.assertTrue(any(call.get('with_discards') for call in calls))

    def test_argos_and_gratia_policies(self):
        self.assertEqual(role_policy(5).name,'尔阁')
        self.assertEqual(role_policy(6).name,'库拉蒂')
        o5=self.order(5)
        self.assertEqual(set(o5[:4]),{'同乐之冠','同盟','金月之冠','同谋'})
        for name in ('安可','首秀','二进之冠','偶合之冠','偶数至上','奇数至上'):
            self.assertNotIn(name,o5)
        self.assertEqual(role_policy(5).lagers,('同心拉格','烟熏拉格'))
        self.assertEqual(role_policy(5).reroll_through,14)
        self.assertEqual(role_policy(5).core,('同乐之冠','同盟','金月之冠','同谋'))
        self.assertEqual((role_policy(5).reroll_min,role_policy(5).max_rerolls),(14,4))
        self.assertLess(o5.index('同心拉格'),o5.index('烟熏拉格'))
        o6=self.order(6)
        self.assertNotIn('霜雪之冠',o6)
        self.assertNotIn('血蔷之冠',o6)
        self.assertNotIn('同盟',o6)  # Moon+Feather are in different 同盟 groups
        self.assertLess(o6.index('同乐之冠'),o6.index('偶数至上'))
        self.assertIn('同心拉格',o6[:2])

    def test_informant_cap_is_read_from_hud_not_hardcoded(self):
        class Reader:
            def words(self,*a,**k):return [('知情者',0,0),('4/5桌边',0,0)]
        self.assertEqual(informant_limit(Reader(),None),5)
        class Blank:
            def words(self,*a,**k):return []
        self.assertIsNone(informant_limit(Blank(),None))


if __name__=='__main__':
    import unittest
    unittest.main()
