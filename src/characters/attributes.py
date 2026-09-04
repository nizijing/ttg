# -*- coding: utf-8 -*-
"""角色属性计算（纯函数，不依赖 Django 模型，便于单元测试）。

依据 design/001-角色设计.md：
- 基础属性按角色类型（战士/法师/辅助）确定
- 属性点（体魔力耐敏）共 40 点，每点加成见 POINT_EFFECTS
"""

from dataclasses import dataclass, asdict

# 角色类型
WARRIOR = 'warrior'  # 战士
MAGE = 'mage'        # 法师
SUPPORT = 'support'  # 辅助

# 各角色类型的基础属性（其余未列出的属性为 0）
BASE_ATTRIBUTES = {
    WARRIOR: {
        'hp': 3000, 'phys_atk': 1300, 'mag_atk': 0,
        'phys_def': 700, 'mag_def': 540, 'heal': 0, 'speed': 500,
    },
    MAGE: {
        'hp': 3000, 'phys_atk': 0, 'mag_atk': 1000,
        'phys_def': 900, 'mag_def': 400, 'heal': 0, 'speed': 500,
    },
    SUPPORT: {
        'hp': 3500, 'phys_atk': 0, 'mag_atk': 0,
        'phys_def': 700, 'mag_def': 600, 'heal': 200, 'speed': 500,
    },
}

# 每点属性点的加成（001 文档）
POINT_EFFECTS = {
    'ti':     {'hp': 80.0, 'mag_def': 4.0, 'speed': 2.0},         # 体
    'mo':     {'mag_atk': 10.0, 'mag_def': 10.0},                 # 魔
    'li':     {'phys_atk': 10.0, 'mag_def': 6.0, 'speed': 2.0},   # 力
    'nai':    {'phys_def': 22.0, 'mag_def': 4.0, 'speed': 2.0},   # 耐
    'minjie': {'speed': 15.0},                                    # 敏
}

# 属性点上限
TOTAL_POINTS = 40

# 全部属性名
ATTRIBUTE_KEYS = ['hp', 'phys_atk', 'mag_atk', 'phys_def', 'mag_def', 'heal', 'speed']


@dataclass
class Attributes:
    """角色最终属性。hp/max_hp 为整数，其余保留数值。
    crit_rate/combo_rate/ignore_rate 为装备特效几率（010）。"""
    hp: int
    max_hp: int
    phys_atk: int
    mag_atk: int
    phys_def: int
    mag_def: int
    heal: int
    speed: int
    crit_rate: float = 0.0
    combo_rate: float = 0.0
    ignore_rate: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def compute_attributes(character_type: str, ti=0, mo=0, li=0, nai=0, minjie=0) -> Attributes:
    """按角色类型与属性点分配计算最终属性。

    参数校验：
    - character_type 必须合法
    - 属性点必须为非负整数，且总和不超过 TOTAL_POINTS
    """
    if character_type not in BASE_ATTRIBUTES:
        raise ValueError(f'未知角色类型: {character_type}')
    points = {'ti': ti, 'mo': mo, 'li': li, 'nai': nai, 'minjie': minjie}
    for name, value in points.items():
        if not isinstance(value, int) or value < 0:
            raise ValueError(f'属性点 {name} 必须为非负整数')
    if sum(points.values()) > TOTAL_POINTS:
        raise ValueError(f'属性点总和不能超过 {TOTAL_POINTS}')

    base = dict(BASE_ATTRIBUTES[character_type])
    for attr_name in ATTRIBUTE_KEYS:
        base.setdefault(attr_name, 0)

    # 累计属性点加成
    for point_name, count in points.items():
        effects = POINT_EFFECTS[point_name]
        for attr_name, value in effects.items():
            base[attr_name] += value * count

    max_hp = round(base['hp'])
    return Attributes(
        hp=max_hp,
        max_hp=max_hp,
        phys_atk=round(base['phys_atk']),
        mag_atk=round(base['mag_atk']),
        phys_def=round(base['phys_def']),
        mag_def=round(base['mag_def']),
        heal=round(base['heal']),
        speed=round(base['speed']),
    )
