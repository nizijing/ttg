# -*- coding: utf-8 -*-
"""装备系统测试（design/010）：属性加成、校验、角色配置保存"""

from django.test import TestCase
from django.urls import reverse

from characters.equipment import (BASE_GEM_LEVEL, ENHANCED_GEM_LEVEL, GEMS,
                                  equipment_bonuses, validate_equipment_config)
from characters.models import Character, School


class EquipmentBonusesTest(TestCase):
    """装备属性加成与特效计算"""

    def test_gem_bonus_base_level(self):
        """7 级宝石：太阳石 7*8=56 物攻（战士）"""
        equipment = {'weapon': {'gems': ['sun', 'sun']}}
        bonuses, effects = equipment_bonuses(equipment, 'warrior')
        self.assertEqual(bonuses['phys_atk'], 2 * BASE_GEM_LEVEL * GEMS['sun']['per_level'])
        self.assertEqual(effects['crit'], 0.0)

    def test_attribute_enhance_level_9(self):
        """简易：宝石升 9 级"""
        equipment = {'helmet': {'gems': ['moon', 'moon'], 'enhance': 'attribute'}}
        bonuses, _ = equipment_bonuses(equipment, 'warrior')
        self.assertEqual(bonuses['phys_def'], 2 * ENHANCED_GEM_LEVEL * GEMS['moon']['per_level'])

    def test_gem_class_restriction_skipped(self):
        """门派不符的宝石不生效：法师带太阳石（物理门派专属）无效"""
        equipment = {'weapon': {'gems': ['sun', 'sun']}}
        bonuses, _ = equipment_bonuses(equipment, 'mage')
        self.assertEqual(bonuses['phys_atk'], 0)

    def test_effect_stacking(self):
        """特效线性叠加：3 件暴击 = 3%；衣服不能特效强化（配置层校验）"""
        equipment = {
            'helmet': {'gems': [], 'enhance': 'effect', 'effect': 'crit'},
            'belt': {'gems': [], 'enhance': 'effect', 'effect': 'crit'},
            'shoes': {'gems': [], 'enhance': 'effect', 'effect': 'crit'},
        }
        _, effects = equipment_bonuses(equipment, 'warrior')
        self.assertAlmostEqual(effects['crit'], 0.03)

    def test_combo_only_mage(self):
        """法术连击仅法术门派生效"""
        equipment = {'helmet': {'gems': [], 'enhance': 'effect', 'effect': 'combo'}}
        _, mage_effects = equipment_bonuses(equipment, 'mage')
        _, warrior_effects = equipment_bonuses(equipment, 'warrior')
        self.assertAlmostEqual(mage_effects['combo'], 0.02)
        self.assertEqual(warrior_effects['combo'], 0.0)

    def test_ignore_only_damage_classes(self):
        """防御忽视仅物理/法术门派生效"""
        equipment = {'helmet': {'gems': [], 'enhance': 'effect', 'effect': 'ignore'}}
        _, warrior_effects = equipment_bonuses(equipment, 'warrior')
        _, support_effects = equipment_bonuses(equipment, 'support')
        self.assertAlmostEqual(warrior_effects['ignore'], 0.02)
        self.assertEqual(support_effects['ignore'], 0.0)


class EquipmentValidationTest(TestCase):
    """装备配置校验"""

    def test_valid_config(self):
        self.assertIsNone(validate_equipment_config(
            'helmet', {'gems': ['sun', 'moon'], 'enhance': 'attribute'}, 'warrior'))

    def test_gem_not_allowed_for_slot(self):
        # 头盔不能镶嵌舍利子
        err = validate_equipment_config('helmet', {'gems': ['sarira']}, 'mage')
        self.assertIn('不能镶嵌', err)

    def test_gem_class_mismatch(self):
        # 战士不能镶嵌舍利子（法术门派专属）
        err = validate_equipment_config('weapon', {'gems': ['sarira']}, 'warrior')
        self.assertIn('仅限对应门派', err)

    def test_armor_cannot_effect_enhance(self):
        # 衣服只能简易
        err = validate_equipment_config(
            'armor', {'gems': ['moon'], 'enhance': 'effect', 'effect': 'crit'}, 'warrior')
        self.assertIn('只能选择简易', err)
        err = validate_equipment_config(
            'weapon', {'gems': ['sun'], 'enhance': 'effect', 'effect': 'crit'}, 'warrior')
        self.assertIn('只能选择简易', err)

    def test_combo_not_for_warrior(self):
        err = validate_equipment_config(
            'helmet', {'gems': ['moon'], 'enhance': 'effect', 'effect': 'combo'}, 'warrior')
        self.assertIn('不适用于当前门派', err)

    def test_too_many_gems(self):
        err = validate_equipment_config(
            'helmet', {'gems': ['sun', 'sun', 'moon']}, 'warrior')
        self.assertIn('最多镶嵌', err)


class EquipmentViewTest(TestCase):
    """角色详情页保存装备配置"""

    def setUp(self):
        self.client.post(reverse('accounts:register'), {
            'username': 'alice', 'password1': 'pass12345', 'password2': 'pass12345'})
        school = School.objects.get(name='花果')
        self.client.post(reverse('characters:character_create'), {
            'name': '战士甲', 'school': school.pk,
            'ti': 10, 'mo': 0, 'li': 10, 'nai': 10, 'minjie': 10})
        self.char = Character.objects.get(name='战士甲')

    def _post_equipment(self, extra=None):
        data = {
            'action': 'save_equipment',
            'gem_helmet_1': '', 'gem_helmet_2': '', 'enhance_helmet': '', 'effect_helmet': '',
            'gem_necklace_1': '', 'gem_necklace_2': '', 'enhance_necklace': '', 'effect_necklace': '',
            'gem_weapon_1': '', 'gem_weapon_2': '', 'enhance_weapon': '', 'effect_weapon': '',
            'gem_armor_1': '', 'gem_armor_2': '', 'enhance_armor': '', 'effect_armor': '',
            'gem_belt_1': '', 'gem_belt_2': '', 'enhance_belt': '', 'effect_belt': '',
            'gem_shoes_1': '', 'gem_shoes_2': '', 'enhance_shoes': '', 'effect_shoes': '',
        }
        if extra:
            data.update(extra)
        return self.client.post(reverse('characters:character_detail', args=[self.char.pk]),
                                data, follow=True)

    def test_save_equipment_and_attribute_bonus(self):
        """战士头盔双太阳石：物攻 +2*7*8=112"""
        base_phys = self.char.attributes().phys_atk
        resp = self._post_equipment({
            'gem_helmet_1': 'sun', 'gem_helmet_2': 'sun', 'enhance_helmet': 'attribute'})
        self.assertContains(resp, '装备配置已保存')
        self.char.refresh_from_db()
        self.assertEqual(self.char.equipment['helmet']['gems'], ['sun', 'sun'])
        # 简易后 9 级：+2*9*8=144
        self.assertEqual(self.char.attributes().phys_atk, base_phys + 2 * 9 * 8)

    def test_reject_invalid_gem_for_slot(self):
        """头盔镶嵌舍利子被拒绝"""
        resp = self._post_equipment({'gem_helmet_1': 'sarira'})
        self.assertContains(resp, '装备配置无效')
        self.char.refresh_from_db()
        self.assertEqual(self.char.equipment, {})

    def test_reject_effect_enhance_on_armor(self):
        """衣服特效强化被拒绝（只能简易）"""
        resp = self._post_equipment({
            'gem_armor_1': 'moon', 'enhance_armor': 'effect', 'effect_armor': 'crit'})
        self.assertContains(resp, '只能选择简易')
        self.char.refresh_from_db()
        self.assertEqual(self.char.equipment, {})

    def test_effect_rate_shown_in_attributes(self):
        """头盔+腰带特效强化暴击：暴击率 2%"""
        self._post_equipment({
            'enhance_helmet': 'effect', 'effect_helmet': 'crit',
            'enhance_belt': 'effect', 'effect_belt': 'crit'})
        self.char.refresh_from_db()
        self.assertAlmostEqual(self.char.attributes().crit_rate, 0.02)
