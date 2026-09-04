# -*- coding: utf-8 -*-
"""装备系统（design/010-装备）：宝石、槽位、强化与特效的定义及属性加成计算。

规则摘要：
- 装备 6 种（头盔/项链/武器/衣服/腰带/鞋子），每种最多穿戴一件
- 每件装备可镶嵌 2 颗宝石，宝石等级默认 7 级；"简易"强化后升为 9 级
- 宝石有门派限制：太阳石仅物理门派、昆仑玉仅辅助门派、舍利子仅法术门派
- 强化二选一：简易（宝石升 9 级）或特效强化（衣服/武器只能选择简易）
- 特效线性叠加：暴击每件 1%、法术连击每件 2%、防御忽视每件 2%
"""

# 装备槽位
EQUIPMENT_SLOTS = ['helmet', 'necklace', 'weapon', 'armor', 'belt', 'shoes']

EQUIPMENT_SLOT_NAMES = {
    'helmet': '头盔', 'necklace': '项链', 'weapon': '武器',
    'armor': '衣服', 'belt': '腰带', 'shoes': '鞋子',
}

# 宝石定义：attr 为加成的属性字段，per_level 为每级加成值，class 为门派限制（None 不限）
GEMS = {
    'sun': {'name': '太阳石', 'attr': 'phys_atk', 'per_level': 8, 'class': 'warrior'},
    'kunlun': {'name': '昆仑玉', 'attr': 'heal', 'per_level': 8, 'class': 'support'},
    'sarira': {'name': '舍利子', 'attr': 'mag_atk', 'per_level': 6, 'class': 'mage'},
    'moon': {'name': '月亮石', 'attr': 'phys_def', 'per_level': 12, 'class': None},
    'emerald': {'name': '翡翠石', 'attr': 'mag_def', 'per_level': 8, 'class': None},
    'shine': {'name': '光芒石', 'attr': 'hp', 'per_level': 40, 'class': None},
    'black': {'name': '黑宝石', 'attr': 'speed', 'per_level': 8, 'class': None},
}

# 各装备可镶嵌的宝石（010）
EQUIP_GEMS = {
    'helmet': ['sun', 'moon'],
    'necklace': ['sarira', 'emerald'],
    'weapon': ['sun', 'sarira', 'kunlun'],
    'armor': ['moon', 'emerald', 'shine', 'kunlun'],
    'belt': ['shine', 'black'],
    'shoes': ['black'],
}

# 宝石等级
BASE_GEM_LEVEL = 7
ENHANCED_GEM_LEVEL = 9

# 强化方向
ENHANCE_ATTRIBUTE = 'attribute'   # 简易：宝石升 9 级（展示名称为"简易"，存储值保持 attribute）
ENHANCE_EFFECT = 'effect'         # 特效强化

# 特效：每件贡献值（线性叠加）；衣服/武器不能特效强化
EFFECTS = {
    'crit': {'name': '暴击', 'rate': 0.01, 'classes': ('warrior', 'mage', 'support')},
    'combo': {'name': '法术连击', 'rate': 0.02, 'classes': ('mage',)},
    'ignore': {'name': '防御忽视', 'rate': 0.02, 'classes': ('warrior', 'mage')},
}

# 只能选择"简易"的槽位（010：衣服和武器只能选择简易）
ATTRIBUTE_ONLY_SLOTS = {'armor', 'weapon'}

GEMS_PER_EQUIPMENT = 2

# 强化方向展示名称（010：原"属性强化"改称"简易"）
ENHANCE_DISPLAY = {ENHANCE_ATTRIBUTE: '简易', ENHANCE_EFFECT: '特效强化'}


def gem_level(config):
    """装备的宝石等级：简易强化为 9 级，否则 7 级"""
    if config.get('enhance') == ENHANCE_ATTRIBUTE:
        return ENHANCED_GEM_LEVEL
    return BASE_GEM_LEVEL


def equipment_bonuses(equipment, character_type):
    """计算装备带来的属性加成与特效几率。

    返回 (bonuses, effects)：
    - bonuses：{'phys_atk': x, 'mag_atk': x, 'phys_def': x, 'mag_def': x,
                'hp': x, 'heal': x, 'speed': x}
    - effects：{'crit': 暴击率, 'combo': 连击率, 'ignore': 防御忽视率}
    """
    bonuses = {'phys_atk': 0, 'mag_atk': 0, 'phys_def': 0, 'mag_def': 0,
               'hp': 0, 'heal': 0, 'speed': 0}
    effects = {'crit': 0.0, 'combo': 0.0, 'ignore': 0.0}
    for slot, config in (equipment or {}).items():
        if slot not in EQUIPMENT_SLOTS:
            continue
        level = gem_level(config)
        for gem_key in config.get('gems', []):
            gem = GEMS.get(gem_key)
            if gem is None:
                continue
            # 门派不符的宝石不生效（配置时已校验，这里防御性跳过）
            if gem['class'] is not None and gem['class'] != character_type:
                continue
            bonuses[gem['attr']] += gem['per_level'] * level
        if config.get('enhance') == ENHANCE_EFFECT:
            effect_key = config.get('effect')
            effect = EFFECTS.get(effect_key)
            if effect and character_type in effect['classes']:
                effects[effect_key] += effect['rate']
    return bonuses, effects


def validate_equipment_config(slot, config, character_type):
    """校验单件装备配置，返回错误信息（None 表示合法）"""
    if slot not in EQUIPMENT_SLOTS:
        return f'未知装备槽位：{slot}'
    allowed_gems = EQUIP_GEMS[slot]
    gems = config.get('gems', [])
    if len(gems) > GEMS_PER_EQUIPMENT:
        return f'{EQUIPMENT_SLOT_NAMES[slot]}最多镶嵌 {GEMS_PER_EQUIPMENT} 颗宝石'
    for gem_key in gems:
        gem = GEMS.get(gem_key)
        if gem is None:
            return f'未知宝石：{gem_key}'
        if gem_key not in allowed_gems:
            return f'{EQUIPMENT_SLOT_NAMES[slot]}不能镶嵌{gem["name"]}'
        if gem['class'] is not None and gem['class'] != character_type:
            return f'{gem["name"]}仅限对应门派使用'
    enhance = config.get('enhance')
    if enhance not in (None, ENHANCE_ATTRIBUTE, ENHANCE_EFFECT):
        return '强化方向无效'
    if enhance == ENHANCE_EFFECT:
        if slot in ATTRIBUTE_ONLY_SLOTS:
            return f'{EQUIPMENT_SLOT_NAMES[slot]}只能选择简易'
        effect_key = config.get('effect')
        effect = EFFECTS.get(effect_key)
        if effect is None:
            return '特效类型无效'
        if character_type not in effect['classes']:
            return f'{effect["name"]}不适用于当前门派'
    return None
