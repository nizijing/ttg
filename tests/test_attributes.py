# -*- coding: utf-8 -*-
"""属性计算测试：验证 design/001 中的属性公式与属性点加成"""

from django.test import SimpleTestCase

from characters.attributes import TOTAL_POINTS, compute_attributes


class AttributesTest(SimpleTestCase):
    """基础属性"""

    def test_warrior_base(self):
        a = compute_attributes('warrior')
        self.assertEqual(a.max_hp, 3000)
        self.assertEqual(a.phys_atk, 1300)
        self.assertEqual(a.phys_def, 700)
        self.assertEqual(a.mag_def, 540)
        self.assertEqual(a.heal, 0)
        self.assertEqual(a.speed, 500)

    def test_mage_base(self):
        a = compute_attributes('mage')
        self.assertEqual(a.max_hp, 3000)
        self.assertEqual(a.mag_atk, 1000)
        self.assertEqual(a.phys_def, 900)
        self.assertEqual(a.mag_def, 400)
        self.assertEqual(a.speed, 500)

    def test_support_base(self):
        a = compute_attributes('support')
        self.assertEqual(a.max_hp, 3500)
        self.assertEqual(a.heal, 200)
        self.assertEqual(a.phys_def, 700)
        self.assertEqual(a.mag_def, 600)
        self.assertEqual(a.speed, 500)

    def test_initial_hp_equals_max_hp(self):
        a = compute_attributes('warrior')
        self.assertEqual(a.hp, a.max_hp)

    def test_point_effects(self):
        """体10 魔10 力5 耐10 敏5（合计40点）：
        血 = 3000 + 10*80 = 3800
        物攻 = 1300 + 5*10 = 1350
        物防 = 700 + 10*22 = 920
        法防 = 540 + 10*4(体) + 10*10(魔) + 5*6(力) + 10*4(耐) = 750
        速度 = 500 + 10*2(体) + 5*2(力) + 10*2(耐) + 5*15(敏) = 625
        """
        a = compute_attributes('warrior', ti=10, mo=10, li=5, nai=10, minjie=5)
        self.assertEqual(a.max_hp, 3800)
        self.assertEqual(a.phys_atk, 1350)
        self.assertEqual(a.phys_def, 920)
        self.assertEqual(a.mag_def, 750)
        self.assertEqual(a.speed, 625)

    def test_minjie_only_speed(self):
        a = compute_attributes('mage', minjie=10)
        self.assertEqual(a.speed, 650)
        self.assertEqual(a.mag_atk, 1000)

    def test_support_heal_not_boosted(self):
        a = compute_attributes('support', mo=20)
        self.assertEqual(a.heal, 200)

    def test_over_limit_raises(self):
        with self.assertRaises(ValueError):
            compute_attributes('warrior', ti=41)
        with self.assertRaises(ValueError):
            compute_attributes('warrior', ti=30, mo=11)

    def test_negative_raises(self):
        with self.assertRaises(ValueError):
            compute_attributes('warrior', ti=-1)

    def test_unknown_type_raises(self):
        with self.assertRaises(ValueError):
            compute_attributes('unknown')

    def test_total_points_constant(self):
        self.assertEqual(TOTAL_POINTS, 40)

    def test_exactly_40_allowed(self):
        a = compute_attributes('warrior', ti=10, mo=10, li=10, nai=10, minjie=0)
        self.assertEqual(a.max_hp, 3800)
