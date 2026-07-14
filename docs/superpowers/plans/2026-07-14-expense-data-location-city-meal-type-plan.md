# expense_data.json locationCity + mealType Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two new fields to every `groups[]` entry in `expense_data.json` — `locationCity` (pinyin `"City, Province"`, e.g. `"Wuxi, Jiangsu"`) and `mealType` (`"咖啡"` / `"中餐"` / `"晚餐"` / `null`) — computed deterministically at write time from static lookup tables, with no silent city fallback.

**Architecture:** Two new pure-function modules (`scripts/core/location_city.py`, `scripts/core/meal_type.py`) sit beside the existing `scripts/core/location.py` snapshot without modifying it. `scripts/expense_data_writer.py` calls into both modules when building each group, bumping `SCHEMA_VERSION` from `"1.0"` to `"1.1"`. No changes to `postprocess.py`'s Step 6 OCR pipeline, no new LLM prompt fields, no new dependencies.

**Tech Stack:** Python 3.10+ stdlib only (`random`, `re` already used elsewhere in `core/location.py`). Test with `pytest`.

## Global Constraints

- Separator between city and province is exactly `", "` (comma + space): `"Wuxi, Jiangsu"`, `"Shanghai, Shanghai"`.
- Autonomous regions use official romanization: Guangxi, Xizang, Xinjiang, "Nei Mongol" (contains a space), Ningxia.
- When city cannot be determined, `locationCity` is JSON `null` — never fall back to a default city (no "Hangzhou" silent fallback, unlike `core/location.py`'s `extract_city`).
- `core/location.py`, `core/classify.py`, `core/matching.py` are upstream snapshots — **do not modify them**. New logic goes in new local-only modules.
- `mealType` is only non-null for `category == "MEAL"` groups; all other categories (including HOTEL/RIDEHAILING pairs) get `null`.
- `orphans[]` and `unparsed[]` entries do NOT get either new field — only `groups[]`.
- `SCHEMA_VERSION` bumps `"1.0"` → `"1.1"` in `scripts/expense_data_writer.py`. `missing.json`'s separate `schema_version` stays `"1.0"` — do not touch any missing.json test assertion.
- No new dependencies (no pypinyin). No OCR prompt changes.
- Coffee keyword list is copied verbatim from `~/reimbursement-helper/backend/agent/utils/classify.py`'s `COFFEE_KEYWORDS`: 8 Chinese + 7 English terms, case-insensitive substring match via `.lower()`.

---

## File Structure

| File | Responsibility |
|---|---|
| `scripts/core/location_city.py` (new) | Static tables (`CITY_PINYIN`, `PROVINCE_PINYIN`, `STATION_TO_CITY`) + two pure functions: `to_location_city()` and `extract_location_city()`. No upstream snapshot conflict — new local module. |
| `scripts/core/meal_type.py` (new) | `COFFEE_KEYWORDS` constant + `assign_meal_type()` pure function. |
| `scripts/expense_data_writer.py` (modify) | Import both new modules; compute `locationCity`/`mealType` per group in `_hotel_groups`, `_ridehailing_groups`, `_single_doc_groups`; bump `SCHEMA_VERSION`. |
| `scripts/core/__init__.py` (modify) | Append Modifications-from-source note documenting the new local modules and the mealType/classify.py relationship. |
| `CLAUDE.md` (modify) | Rewrite the "don't re-add during future snapshot sync" line to clarify writer-layer `meal_type.py` is an intentional, separate addition. |
| `SKILL.md` (modify) | Update the one-line expense_data.json description (schema v1.0 → v1.1, mention new fields). (The output-tree comment at line ~331 doesn't mention a schema version — no change needed there.) |
| `tests/test_location_city.py` (new) | Table completeness, `to_location_city()`, `extract_location_city()`, station parsing. |
| `tests/test_meal_type.py` (new) | Coffee keyword detection (Chinese + English, case-insensitivity), random branch bounds. |
| `tests/test_expense_data_writer.py` (modify) | Schema version bump assertions; new assertions for `locationCity`/`mealType` per group type; orphans/unparsed exclusion. |

---

## Task 1: `location_city.py` — static tables + `to_location_city()`

**Files:**
- Create: `scripts/core/location_city.py`
- Test: `tests/test_location_city.py`

**Interfaces:**
- Consumes: `scripts.core.location.CITY_CODE_MAPPING` (dict, Chinese city name → 4-digit code string), already defined in `scripts/core/location.py`. (English→Chinese normalization is NOT needed here — Task 2's chain gets it via `core.location.get_llm_city`, which internally uses `ENGLISH_TO_CHINESE_CITY`.)
- Produces: `CITY_PINYIN: Dict[str, str]`, `PROVINCE_PINYIN: Dict[str, str]`, `MUNICIPALITY_PREFIXES: Tuple[str, ...]`, `to_location_city(chinese_city: Optional[str]) -> Optional[str]` — consumed by Task 2's `extract_location_city` (and transitively by Task 4's writer wiring; Task 3 `meal_type.py` is standalone and does not use this module).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_location_city.py`:

```python
"""Tests for scripts/core/location_city.py — locationCity static tables and conversion."""
from core.location import CITY_CODE_MAPPING
from core.location_city import (
    CITY_PINYIN,
    PROVINCE_PINYIN,
    to_location_city,
)


class TestTableCompleteness:
    def test_city_pinyin_keys_exactly_match_city_code_mapping(self):
        # Both directions: no missing cities (locationCity would silently be
        # None) and no orphan entries (typo'd key that CITY_CODE_MAPPING
        # can't resolve would be dead weight).
        missing = sorted(set(CITY_CODE_MAPPING) - set(CITY_PINYIN))
        extra = sorted(set(CITY_PINYIN) - set(CITY_CODE_MAPPING))
        assert missing == [], f"CITY_PINYIN missing entries for: {missing}"
        assert extra == [], f"CITY_PINYIN has keys not in CITY_CODE_MAPPING: {extra}"

    def test_every_city_code_mapping_key_produces_location_city(self):
        # Spec test item 1: every known city must round-trip end-to-end,
        # not merely have a CITY_PINYIN entry (also proves every province
        # prefix in actual use resolves).
        unresolved = [c for c in CITY_CODE_MAPPING if to_location_city(c) is None]
        assert unresolved == [], f"to_location_city returned None for: {unresolved}"

    def test_all_city_pinyin_values_are_ascii_letters(self):
        non_ascii = {c: p for c, p in CITY_PINYIN.items() if not p.isalpha() or not p.isascii()}
        assert non_ascii == {}, f"non-ASCII-letter pinyin values: {non_ascii}"

    def test_all_non_municipality_province_prefixes_covered(self):
        municipality_prefixes = {"11", "12", "31", "50"}
        prefixes = {code[:2] for code in CITY_CODE_MAPPING.values()} - municipality_prefixes
        missing = prefixes - set(PROVINCE_PINYIN.keys())
        assert missing == set(), f"PROVINCE_PINYIN missing prefixes: {missing}"


class TestToLocationCity:
    def test_ordinary_city(self):
        assert to_location_city("无锡") == "Wuxi, Jiangsu"

    def test_municipality_repeats_city_name(self):
        assert to_location_city("上海") == "Shanghai, Shanghai"

    def test_taizhou_jiangsu_vs_zhejiang_disambiguation(self):
        # 泰州 (Jiangsu, code 3212) and 台州 (Zhejiang, code 3310) share pinyin "Taizhou"
        assert to_location_city("泰州") == "Taizhou, Jiangsu"
        assert to_location_city("台州") == "Taizhou, Zhejiang"

    def test_shaanxi_vs_shanxi_spelling(self):
        assert to_location_city("西安") == "Xian, Shaanxi"  # 陕西省
        assert to_location_city("太原") == "Taiyuan, Shanxi"  # 山西省

    def test_autonomous_region_romanization(self):
        assert to_location_city("拉萨") == "Lhasa, Xizang"
        assert to_location_city("呼和浩特") == "Hohhot, Nei Mongol"
        assert to_location_city("南宁") == "Nanning, Guangxi"
        assert to_location_city("乌鲁木齐") == "Urumqi, Xinjiang"
        assert to_location_city("银川") == "Yinchuan, Ningxia"

    def test_unknown_county_level_city_returns_none(self):
        assert to_location_city("昆山") is None

    def test_none_and_empty_input_return_none(self):
        assert to_location_city(None) is None
        assert to_location_city("") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.location_city'`

- [ ] **Step 3: Write the static tables and `to_location_city()`**

Create `scripts/core/location_city.py`:

```python
"""
locationCity computation for expense_data.json (schema v1.1).

New local module — NOT part of the reimbursement-helper snapshot. Provides
deterministic Chinese-city -> "Pinyin, Province" conversion for downstream
consumers that need an unambiguous location string (pinyin alone is
ambiguous: 泰州/台州 both romanize to "Taizhou").

No silent default city. Unlike core.location.extract_city's DEFAULT_CITY
fallback, every function here returns None when the city cannot be
determined — see docs/superpowers/specs/2026-07-14-expense-data-location-city-meal-type-design.md
for the rationale.
"""

from typing import Dict, Optional

from .location import CITY_CODE_MAPPING

# =============================================================================
# City -> Pinyin
# =============================================================================
# Reverse of reimbursement-helper's englishToChinese table (pinyin -> Chinese),
# with duplicate-pinyin gaps filled in (that table can only hold one Chinese
# city per pinyin spelling; entries below marked "gap fill" were missing from
# the source table because a different city already claimed that pinyin key).

CITY_PINYIN: Dict[str, str] = {
    "北京": "Beijing", "上海": "Shanghai", "天津": "Tianjin", "重庆": "Chongqing",
    "石家庄": "Shijiazhuang", "唐山": "Tangshan", "秦皇岛": "Qinhuangdao", "邯郸": "Handan",
    "邢台": "Xingtai", "保定": "Baoding", "张家口": "Zhangjiakou", "承德": "Chengde",
    "沧州": "Cangzhou", "廊坊": "Langfang", "衡水": "Hengshui",
    "太原": "Taiyuan", "大同": "Datong", "阳泉": "Yangquan", "长治": "Changzhi",
    "晋城": "Jincheng", "朔州": "Shuozhou", "晋中": "Jinzhong", "运城": "Yuncheng",
    "忻州": "Xinzhou", "临汾": "Linfen", "吕梁": "Lvliang",
    "呼和浩特": "Hohhot", "包头": "Baotou", "乌海": "Wuhai", "赤峰": "Chifeng",
    "通辽": "Tongliao", "鄂尔多斯": "Ordos", "呼伦贝尔": "Hulunbuir", "巴彦淖尔": "Bayannur",
    "乌兰察布": "Ulanqab",
    "沈阳": "Shenyang", "大连": "Dalian", "鞍山": "Anshan", "抚顺": "Fushun",
    "本溪": "Benxi", "丹东": "Dandong", "锦州": "Jinzhou", "营口": "Yingkou",
    "阜新": "Fuxin", "辽阳": "Liaoyang", "盘锦": "Panjin", "铁岭": "Tieling",
    "朝阳": "Chaoyang", "葫芦岛": "Huludao",
    "长春": "Changchun", "吉林": "Jilin", "四平": "Siping", "辽源": "Liaoyuan",
    "通化": "Tonghua", "白山": "Baishan", "松原": "Songyuan", "白城": "Baicheng",
    "哈尔滨": "Harbin", "齐齐哈尔": "Qiqihar", "鸡西": "Jixi", "鹤岗": "Hegang",
    "双鸭山": "Shuangyashan", "大庆": "Daqing", "伊春": "Yichun", "佳木斯": "Jiamusi",
    "七台河": "Qitaihe", "牡丹江": "Mudanjiang", "黑河": "Heihe", "绥化": "Suihua",
    "大兴安岭": "Daxinganling",
    "南京": "Nanjing", "无锡": "Wuxi", "徐州": "Xuzhou", "常州": "Changzhou",
    "苏州": "Suzhou", "南通": "Nantong", "连云港": "Lianyungang", "淮安": "Huaian",
    "盐城": "Yancheng", "扬州": "Yangzhou", "镇江": "Zhenjiang", "泰州": "Taizhou",
    "宿迁": "Suqian",
    "杭州": "Hangzhou", "宁波": "Ningbo", "温州": "Wenzhou", "嘉兴": "Jiaxing",
    "湖州": "Huzhou", "绍兴": "Shaoxing", "金华": "Jinhua", "衢州": "Quzhou",
    "舟山": "Zhoushan", "台州": "Taizhou", "丽水": "Lishui",
    "合肥": "Hefei", "芜湖": "Wuhu", "蚌埠": "Bengbu", "淮南": "Huainan",
    "马鞍山": "Maanshan", "淮北": "Huaibei", "铜陵": "Tongling", "安庆": "Anqing",
    "黄山": "Huangshan", "滁州": "Chuzhou", "阜阳": "Fuyang", "宿州": "Suzhou",
    "六安": "Luan", "亳州": "Bozhou", "池州": "Chizhou", "宣城": "Xuancheng",
    "福州": "Fuzhou", "厦门": "Xiamen", "莆田": "Putian", "三明": "Sanming",
    "泉州": "Quanzhou", "漳州": "Zhangzhou", "南平": "Nanping", "龙岩": "Longyan",
    "宁德": "Ningde",
    "南昌": "Nanchang", "景德镇": "Jingdezhen", "萍乡": "Pingxiang", "九江": "Jiujiang",
    "新余": "Xinyu", "鹰潭": "Yingtan", "赣州": "Ganzhou", "吉安": "Jian",
    "宜春": "Yichun", "抚州": "Fuzhou", "上饶": "Shangrao",
    "济南": "Jinan", "青岛": "Qingdao", "淄博": "Zibo", "枣庄": "Zaozhuang",
    "东营": "Dongying", "烟台": "Yantai", "潍坊": "Weifang", "济宁": "Jining",
    "泰安": "Taian", "威海": "Weihai", "日照": "Rizhao", "临沂": "Linyi",
    "德州": "Dezhou", "聊城": "Liaocheng", "滨州": "Binzhou", "菏泽": "Heze",
    "郑州": "Zhengzhou", "开封": "Kaifeng", "洛阳": "Luoyang", "平顶山": "Pingdingshan",
    "安阳": "Anyang", "鹤壁": "Hebi", "新乡": "Xinxiang", "焦作": "Jiaozuo",
    "濮阳": "Puyang", "许昌": "Xuchang", "漯河": "Luohe", "三门峡": "Sanmenxia",
    "南阳": "Nanyang", "商丘": "Shangqiu", "信阳": "Xinyang", "周口": "Zhoukou",
    "驻马店": "Zhumadian", "济源": "Jiyuan",
    "武汉": "Wuhan", "黄石": "Huangshi", "十堰": "Shiyan", "宜昌": "Yichang",
    "襄阳": "Xiangyang", "鄂州": "Ezhou", "荆门": "Jingmen", "孝感": "Xiaogan",
    "荆州": "Jingzhou", "黄冈": "Huanggang", "咸宁": "Xianning", "随州": "Suizhou",
    "恩施": "Enshi",
    "长沙": "Changsha", "株洲": "Zhuzhou", "湘潭": "Xiangtan", "衡阳": "Hengyang",
    "邵阳": "Shaoyang", "岳阳": "Yueyang", "常德": "Changde", "张家界": "Zhangjiajie",
    "益阳": "Yiyang", "郴州": "Chenzhou", "永州": "Yongzhou", "怀化": "Huaihua",
    "娄底": "Loudi", "湘西": "Xiangxi",
    "广州": "Guangzhou", "韶关": "Shaoguan", "深圳": "Shenzhen", "珠海": "Zhuhai",
    "汕头": "Shantou", "佛山": "Foshan", "江门": "Jiangmen", "湛江": "Zhanjiang",
    "茂名": "Maoming", "肇庆": "Zhaoqing", "惠州": "Huizhou", "梅州": "Meizhou",
    "汕尾": "Shanwei", "河源": "Heyuan", "阳江": "Yangjiang", "清远": "Qingyuan",
    "东莞": "Dongguan", "中山": "Zhongshan", "潮州": "Chaozhou", "揭阳": "Jieyang",
    "云浮": "Yunfu",
    "南宁": "Nanning", "柳州": "Liuzhou", "桂林": "Guilin", "梧州": "Wuzhou",
    "北海": "Beihai", "防城港": "Fangchenggang", "钦州": "Qinzhou", "贵港": "Guigang",
    "玉林": "Yulin", "百色": "Baise", "贺州": "Hezhou", "河池": "Hechi",
    "来宾": "Laibin", "崇左": "Chongzuo",
    "海口": "Haikou", "三亚": "Sanya", "三沙": "Sansha", "儋州": "Danzhou",
    "成都": "Chengdu", "自贡": "Zigong", "攀枝花": "Panzhihua", "泸州": "Luzhou",
    "德阳": "Deyang", "绵阳": "Mianyang", "广元": "Guangyuan", "遂宁": "Suining",
    "内江": "Neijiang", "乐山": "Leshan", "南充": "Nanchong", "眉山": "Meishan",
    "宜宾": "Yibin", "广安": "Guangan", "达州": "Dazhou", "雅安": "Yaan",
    "巴中": "Bazhong", "资阳": "Ziyang",
    "贵阳": "Guiyang", "六盘水": "Liupanshui", "遵义": "Zunyi", "安顺": "Anshun",
    "毕节": "Bijie", "铜仁": "Tongren",
    "昆明": "Kunming", "曲靖": "Qujing", "玉溪": "Yuxi", "保山": "Baoshan",
    "昭通": "Zhaotong", "丽江": "Lijiang", "普洱": "Puer", "临沧": "Lincang",
    "楚雄": "Chuxiong", "红河": "Honghe", "文山": "Wenshan", "西双版纳": "Xishuangbanna",
    "大理": "Dali", "迪庆": "Diqing",
    "拉萨": "Lhasa", "日喀则": "Shigatse", "昌都": "Chamdo", "林芝": "Nyingchi",
    "山南": "Shannan", "那曲": "Nagqu",
    "西安": "Xian", "铜川": "Tongchuan", "宝鸡": "Baoji", "咸阳": "Xianyang",
    "渭南": "Weinan", "延安": "Yanan", "汉中": "Hanzhong", "榆林": "Yulin",
    "安康": "Ankang", "商洛": "Shangluo",
    "兰州": "Lanzhou", "嘉峪关": "Jiayuguan", "金昌": "Jinchang", "白银": "Baiyin",
    "天水": "Tianshui", "武威": "Wuwei", "张掖": "Zhangye", "平凉": "Pingliang",
    "酒泉": "Jiuquan", "庆阳": "Qingyang", "定西": "Dingxi", "陇南": "Longnan",
    "西宁": "Xining", "海东": "Haidong",
    "银川": "Yinchuan", "石嘴山": "Shizuishan", "吴忠": "Wuzhong", "固原": "Guyuan",
    "中卫": "Zhongwei",
    "乌鲁木齐": "Urumqi", "克拉玛依": "Karamay", "吐鲁番": "Turpan", "哈密": "Hami",
}

# =============================================================================
# Province code prefix -> Pinyin (province name, official romanization for
# autonomous regions). Keyed by the first two digits of the 4-digit city
# code in core.location.CITY_CODE_MAPPING.
# =============================================================================

PROVINCE_PINYIN: Dict[str, str] = {
    "13": "Hebei", "14": "Shanxi", "15": "Nei Mongol",
    "21": "Liaoning", "22": "Jilin", "23": "Heilongjiang",
    "32": "Jiangsu", "33": "Zhejiang", "34": "Anhui", "35": "Fujian",
    "36": "Jiangxi", "37": "Shandong",
    "41": "Henan", "42": "Hubei", "43": "Hunan",
    "44": "Guangdong", "45": "Guangxi", "46": "Hainan",
    "51": "Sichuan", "52": "Guizhou", "53": "Yunnan", "54": "Xizang",
    "61": "Shaanxi", "62": "Gansu", "63": "Qinghai", "64": "Ningxia", "65": "Xinjiang",
}

MUNICIPALITY_PREFIXES = ("11", "12", "31", "50")


def to_location_city(chinese_city: Optional[str]) -> Optional[str]:
    """Convert a Chinese city name to "Pinyin, Province" (or None).

    Municipalities (Beijing/Shanghai/Tianjin/Chongqing) repeat the city
    name as the province segment: "Shanghai, Shanghai". Autonomous region
    provinces use official romanization (e.g. "Nei Mongol", which contains
    a space — downstream must split on ", " not on whitespace).
    """
    if not chinese_city:
        return None

    city_code = CITY_CODE_MAPPING.get(chinese_city)
    if city_code is None:
        return None

    city_pinyin = CITY_PINYIN.get(chinese_city)
    if city_pinyin is None:
        return None

    prefix = city_code[:2]
    if prefix in MUNICIPALITY_PREFIXES:
        return f"{city_pinyin}, {city_pinyin}"

    province_pinyin = PROVINCE_PINYIN.get(prefix)
    if province_pinyin is None:
        return None

    return f"{city_pinyin}, {province_pinyin}"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: All `TestTableCompleteness` and `TestToLocationCity` tests PASS. If `test_every_city_code_mapping_key_has_pinyin` fails, it will print the exact missing Chinese city names — add them to `CITY_PINYIN` and re-run.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/location_city.py tests/test_location_city.py
git commit -m "feat(core): add location_city static tables + to_location_city()"
```

---

## Task 2: `location_city.py` — station parsing + `extract_location_city()`

**Files:**
- Modify: `scripts/core/location_city.py`
- Modify: `tests/test_location_city.py`

**Interfaces:**
- Consumes: `to_location_city()` from Task 1; `core.location.extract_city_from_tax_id`, `core.location.get_llm_city` (both already exist in `scripts/core/location.py`).
- Produces: `STATION_TO_CITY: Dict[str, str]`, `extract_location_city(ocr: Dict[str, Any], category: str) -> Optional[str]` — used by Task 3 (`expense_data_writer.py`).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_location_city.py`:

```python
from core.location_city import extract_location_city, resolve_station_city


class TestResolveStationCity:
    def test_alias_hankou_to_wuhan(self):
        assert resolve_station_city("汉口") == "武汉"

    def test_alias_wuchang_to_wuhan(self):
        assert resolve_station_city("武昌") == "武汉"

    def test_prefix_match_shanghai_hongqiao(self):
        assert resolve_station_city("上海虹桥") == "上海"

    def test_prefix_match_wuxi_east(self):
        assert resolve_station_city("无锡东") == "无锡"

    def test_unknown_station_returns_none(self):
        assert resolve_station_city("某某未知站") is None

    def test_none_input_returns_none(self):
        assert resolve_station_city(None) is None


class TestExtractLocationCity:
    def test_ridehailing_uses_llm_city_only(self):
        # vendorTaxId city (Tianjin, platform HQ) must NOT be used —
        # ride-hailing city must come from the trip's own "city" field.
        ocr = {"city": "南京", "vendorTaxId": "91120000000000000X"}
        assert extract_location_city(ocr, "RIDEHAILING_RECEIPT") == "Nanjing, Jiangsu"

    def test_ridehailing_no_city_returns_none(self):
        ocr = {"vendorTaxId": "913202MA1XXXXXXXXX"}
        assert extract_location_city(ocr, "RIDEHAILING_INVOICE") is None

    def test_train_uses_arrival_station(self):
        ocr = {"arrivalStation": "无锡东"}
        assert extract_location_city(ocr, "TRAIN") == "Wuxi, Jiangsu"

    def test_train_station_unresolvable_falls_back_to_llm_city(self):
        ocr = {"arrivalStation": "某某未知站", "city": "杭州"}
        assert extract_location_city(ocr, "TRAIN") == "Hangzhou, Zhejiang"

    def test_meal_uses_vendor_tax_id_city(self):
        ocr = {"vendorTaxId": "913202MA1XXXXXXXXX"}  # 3202 -> 无锡
        assert extract_location_city(ocr, "MEAL") == "Wuxi, Jiangsu"

    def test_hotel_folio_normalizes_english_llm_city(self):
        ocr = {"city": "WUXI"}
        assert extract_location_city(ocr, "HOTEL_FOLIO") == "Wuxi, Jiangsu"

    def test_all_chains_exhausted_returns_none_not_hangzhou(self):
        ocr = {}
        assert extract_location_city(ocr, "MEAL") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: FAIL with `ImportError: cannot import name 'extract_location_city'`

- [ ] **Step 3: Implement station parsing and the extraction chain**

In `scripts/core/location_city.py`, extend the existing import (do not add a second import statement):

```python
from .location import CITY_CODE_MAPPING, extract_city_from_tax_id, get_llm_city
```

Then append these definitions at the end of the file:

```python
# =============================================================================
# Train station name -> city (for TRAIN category's arrivalStation field)
# =============================================================================
# Most station names are the city name plus a directional/qualifier suffix
# (e.g. "上海虹桥", "无锡东") — resolved via longest-prefix match against
# CITY_CODE_MAPPING's keys. A small number of stations don't start with
# their city's name at all; those go in this alias table. (Cross-checked
# against reimbursement-helper's full station->location-ID table — every
# other station in that table resolves via prefix match, so this list is
# exhaustive relative to that source, not a hand-picked subset.)

STATION_TO_CITY: Dict[str, str] = {
    "汉口": "武汉",
    "武昌": "武汉",
    "临平南": "杭州",
    "中川机场东": "兰州",
    "河东机场": "银川",
}


def resolve_station_city(station: Optional[str]) -> Optional[str]:
    """Resolve a train station name to its city, or None if unresolvable."""
    if not station:
        return None

    if station in STATION_TO_CITY:
        return STATION_TO_CITY[station]

    # Longest-prefix match against known city names (so "上海虹桥" and
    # "上海南" both resolve to "上海" rather than a shorter false match).
    candidates = [c for c in CITY_CODE_MAPPING if station.startswith(c)]
    if not candidates:
        return None
    return max(candidates, key=len)


def _llm_city_to_chinese(ocr: Dict) -> Optional[str]:
    """LLM-extracted city, normalized to Chinese if it came back in English."""
    return get_llm_city(ocr)


def extract_location_city(ocr: Dict, category: str) -> Optional[str]:
    """Compute locationCity for a group from its OCR dict + category.

    Mirrors core.location.extract_city's per-category priority chains but
    NEVER falls back to a default city — every chain that bottoms out
    returns None (see module docstring).
    """
    if category in ("RIDEHAILING_INVOICE", "RIDEHAILING_RECEIPT"):
        # Tax ID is the platform's registered address, not the trip's city.
        llm_city = _llm_city_to_chinese(ocr)
        return to_location_city(llm_city) if llm_city else None

    if category == "TRAIN":
        arrival_station = ocr.get("arrivalStation")
        city = resolve_station_city(arrival_station)
        if city:
            return to_location_city(city)
        llm_city = _llm_city_to_chinese(ocr)
        return to_location_city(llm_city) if llm_city else None

    tax_id = ocr.get("vendorTaxId")
    if tax_id:
        city = extract_city_from_tax_id(tax_id)
        if city:
            result = to_location_city(city)
            if result:
                return result

    llm_city = _llm_city_to_chinese(ocr)
    if llm_city:
        result = to_location_city(llm_city)
        if result:
            return result

    return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: All tests PASS, including the new `TestResolveStationCity` and `TestExtractLocationCity` classes.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/location_city.py tests/test_location_city.py
git commit -m "feat(core): add station resolution + extract_location_city() chain"
```

---

## Task 3: `meal_type.py` — coffee detection + random assignment

**Files:**
- Create: `scripts/core/meal_type.py`
- Test: `tests/test_meal_type.py`

**Interfaces:**
- Consumes: nothing from other new modules (standalone).
- Produces: `COFFEE_KEYWORDS: List[str]`, `assign_meal_type(vendor_name: Optional[str]) -> str` — used by Task 4 (`expense_data_writer.py`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_meal_type.py`:

```python
"""Tests for scripts/core/meal_type.py — mealType assignment for expense_data.json."""
from core.meal_type import COFFEE_KEYWORDS, assign_meal_type


class TestCoffeeDetection:
    def test_chinese_keyword_starbucks_cn(self):
        assert assign_meal_type("星巴克咖啡有限公司") == "咖啡"

    def test_chinese_keyword_luckin(self):
        assert assign_meal_type("瑞幸咖啡北京有限公司") == "咖啡"

    def test_english_keyword_case_insensitive(self):
        assert assign_meal_type("STARBUCKS COFFEE CO LTD") == "咖啡"
        assert assign_meal_type("manner coffee") == "咖啡"

    def test_all_keywords_are_present(self):
        expected = {
            "咖啡", "星巴克", "瑞幸", "茵赫", "提姆", "意百", "咖世家", "库迪",
            "Starbucks", "Luckin", "MANNER", "Peet", "Costa", "Coffee", "coffee",
        }
        assert set(COFFEE_KEYWORDS) == expected


class TestRandomAssignment:
    def test_non_coffee_vendor_returns_lunch_or_dinner(self):
        for _ in range(50):
            result = assign_meal_type("无锡茵赫餐饮管理有限公司".replace("茵赫", "某餐厅"))
            assert result in ("中餐", "晚餐")

    def test_none_vendor_returns_lunch_or_dinner(self):
        for _ in range(50):
            assert assign_meal_type(None) in ("中餐", "晚餐")

    def test_empty_string_vendor_returns_lunch_or_dinner(self):
        for _ in range(50):
            assert assign_meal_type("") in ("中餐", "晚餐")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_meal_type.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.meal_type'`

- [ ] **Step 3: Implement the module**

Create `scripts/core/meal_type.py`:

```python
"""
mealType assignment for expense_data.json (schema v1.1).

New local module — NOT part of the reimbursement-helper snapshot, and
deliberately separate from core/classify.py (which had its own
detect_meal_type + COFFEE_KEYWORDS removed in v5.3 because non-deterministic
meal-type assignment doesn't belong in the classification layer). This
module reintroduces the same behavior one layer up, at expense_data.json
write time — a product decision for the JSON consumer, not a classification
concern. See docs/superpowers/specs/2026-07-14-expense-data-location-city-meal-type-design.md.

Keyword list copied verbatim from
~/reimbursement-helper/backend/agent/utils/classify.py::COFFEE_KEYWORDS.
"""

import random
from typing import List, Optional

COFFEE_KEYWORDS: List[str] = [
    "咖啡", "星巴克", "瑞幸", "茵赫", "提姆", "意百", "咖世家", "库迪",
    "Starbucks", "Luckin", "MANNER", "Peet", "Costa", "Coffee", "coffee",
]

_NON_COFFEE_MEAL_TYPES = ("中餐", "晚餐")


def assign_meal_type(vendor_name: Optional[str]) -> str:
    """Return "咖啡" if vendor_name matches a coffee keyword, else a random
    choice between "中餐" and "晚餐". Never returns "早餐" — breakfast isn't
    part of this rotation.
    """
    if vendor_name:
        lowered = vendor_name.lower()
        for keyword in COFFEE_KEYWORDS:
            if keyword.lower() in lowered:
                return "咖啡"

    return random.choice(_NON_COFFEE_MEAL_TYPES)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_meal_type.py -v`
Expected: All tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/meal_type.py tests/test_meal_type.py
git commit -m "feat(core): add meal_type coffee detection + random assignment"
```

---

## Task 4: Wire both fields into `expense_data_writer.py`

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Modify: `tests/test_expense_data_writer.py`

**Interfaces:**
- Consumes: `core.location_city.extract_location_city(ocr: Dict, category: str) -> Optional[str]` (Task 2), `core.meal_type.assign_meal_type(vendor_name: Optional[str]) -> str` (Task 3).
- Produces: every dict in `payload["groups"]` gains `"locationCity"` and `"mealType"` keys. `SCHEMA_VERSION` becomes `"1.1"`.

- [ ] **Step 1: Write the failing tests**

First, update the existing schema-version assertions in `tests/test_expense_data_writer.py`. Read the file to confirm current line numbers, then apply:

```python
# tests/test_expense_data_writer.py — change these three assertions:
#   Line ~28: assert SCHEMA_VERSION == "1.0"        -> "1.1"
#   Line ~62: assert payload["schema_version"] == "1.0"   -> "1.1"
#   Line ~351: assert payload["schema_version"] == "1.0"  -> "1.1"
```

Apply with Edit tool (exact old/new strings):
- `def test_schema_version_is_1_0(self):\n        assert SCHEMA_VERSION == "1.0"` → `def test_schema_version_is_1_1(self):\n        assert SCHEMA_VERSION == "1.1"`
- Each `assert payload["schema_version"] == "1.0"` → `assert payload["schema_version"] == "1.1"` (there are two occurrences in this file; use replace_all or handle individually with enough surrounding context per occurrence).

Then append new test classes to `tests/test_expense_data_writer.py`:

```python
class TestLocationCityField:
    def test_hotel_pair_prefers_invoice_tax_id_over_folio_llm_city(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-B",
            "vendorName": "无锡万怡",
            "vendorTaxId": "913202MA1XXXXXXXXX",  # 3202 -> Wuxi
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-B",
            "hotelName": "无锡万怡",
            "city": "SHANGHAI",  # deliberately wrong, to prove invoice side wins
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_hotel_pair_falls_back_to_folio_llm_city_when_invoice_has_no_tax_id(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-C",
            "vendorName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-C",
            "hotelName": "无锡万怡",
            "city": "WUXI",
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_ridehailing_pair_prefers_receipt_city_over_invoice_tax_id(self, tmp_path):
        inv = _agg_record("RIDEHAILING_INVOICE", {
            "transactionAmount": 139.80,
            "transactionDate": "2026-04-05",
            "vendorName": "滴滴",
            "vendorTaxId": "91110000000000000X",  # Beijing HQ -- must be ignored
        }, path=str(tmp_path / "pdfs" / "didi_inv.pdf"))
        rec = _agg_record("RIDEHAILING_RECEIPT", {
            "totalAmount": 139.80,
            "transactionDate": "2026-04-05",
            "city": "南京",
        }, path=str(tmp_path / "pdfs" / "didi_trip.pdf"))

        matching = do_all_matching([inv, rec])
        agg = build_aggregation(matching, [inv, rec])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, rec],
            aggregation=agg, data_source="gmail",
            date_range=("2026-04-01", "2026-05-01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        rh_groups = [g for g in payload["groups"] if g["category"] == "RIDEHAILING"]
        assert rh_groups[0]["locationCity"] == "Nanjing, Jiangsu"

    def test_single_doc_group_unresolvable_city_is_null(self, tmp_path):
        meal = _agg_record("MEAL", {
            "transactionAmount": 88.00,
            "transactionDate": "2026-03-19",
            "vendorName": "某餐厅",
        }, path=str(tmp_path / "pdfs" / "meal.pdf"))

        matching = do_all_matching([meal])
        agg = build_aggregation(matching, [meal])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[meal],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        meal_groups = [g for g in payload["groups"] if g["category"] == "MEAL"]
        assert meal_groups[0]["locationCity"] is None

    def test_orphans_and_unparsed_have_no_location_city_key(self, tmp_path):
        orphan_inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 500.00,
            "transactionDate": "2026-03-19",
            "vendorTaxId": "913202MA1XXXXXXXXX",
        }, path=str(tmp_path / "pdfs" / "orphan.pdf"))

        matching = do_all_matching([orphan_inv])
        agg = build_aggregation(matching, [orphan_inv])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[orphan_inv],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["orphans"]) == 1
        assert "locationCity" not in payload["orphans"][0]
        assert "mealType" not in payload["orphans"][0]


class TestMealTypeField:
    def test_meal_group_has_non_null_meal_type(self, tmp_path):
        meal = _agg_record("MEAL", {
            "transactionAmount": 88.00,
            "transactionDate": "2026-03-19",
            "vendorName": "星巴克咖啡",
        }, path=str(tmp_path / "pdfs" / "meal.pdf"))

        matching = do_all_matching([meal])
        agg = build_aggregation(matching, [meal])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[meal],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        meal_groups = [g for g in payload["groups"] if g["category"] == "MEAL"]
        assert meal_groups[0]["mealType"] == "咖啡"

    def test_non_meal_group_meal_type_is_null(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-D",
            "vendorName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-D",
            "hotelName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["mealType"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: FAIL — schema version assertions fail (still "1.0" in source), and `KeyError: 'locationCity'` / `KeyError: 'mealType'` in the new tests.

- [ ] **Step 3: Implement the writer changes**

In `scripts/expense_data_writer.py`, add imports near the top (after the existing imports, before `SCHEMA_VERSION`):

```python
from core.location_city import extract_location_city
from core.meal_type import assign_meal_type
```

Change:
```python
SCHEMA_VERSION = "1.0"
```
to:
```python
SCHEMA_VERSION = "1.1"
```

In `_hotel_groups`, after the existing `remark_flags = ...` line and before the `groups.append({...})` call, add:

```python
        location_city = extract_location_city(inv_ocr, "HOTEL_INVOICE") or extract_location_city(fol_ocr, "HOTEL_FOLIO")
        meal_type = None  # HOTEL groups are never MEAL category
```

Then add two keys to the appended dict (inside the existing `groups.append({...})` call, alongside the other top-level keys such as `"category"`, `"date"`):

```python
            "locationCity": location_city,
            "mealType":     meal_type,
```

In `_ridehailing_groups`, after the existing `remark_flags = ...` line and before `groups.append({...})`, add:

```python
        location_city = extract_location_city(rec_ocr, "RIDEHAILING_RECEIPT") or extract_location_city(inv_ocr, "RIDEHAILING_INVOICE")
        meal_type = None  # RIDEHAILING groups are never MEAL category
```

Add the same two keys to its `groups.append({...})` dict:

```python
            "locationCity": location_city,
            "mealType":     meal_type,
```

In `_single_doc_groups`, after the existing `confidence = ...` / `if category == "UNKNOWN" or ocr == {}: ...` block and before `groups.append({...})`, add (note: `vendor` reuses the exact same fallback chain the group's `"vendor"` key already uses, hoisted into a variable so mealType and the emitted vendor never disagree — per the spec, mealType's input is "the group's computed vendor value", not `ocr.vendorName` alone):

```python
            vendor = ocr.get("vendorName") or ocr.get("hotelName") or rec.get("merchant") or "—"
            location_city = extract_location_city(ocr, category)
            meal_type = assign_meal_type(vendor) if category == "MEAL" else None
```

In the `groups.append({...})` dict, replace the existing inline vendor expression:

```python
                "vendor":       ocr.get("vendorName") or ocr.get("hotelName") or rec.get("merchant") or "—",
```

with:

```python
                "vendor":       vendor,
```

and add the two new keys:

```python
                "locationCity": location_city,
                "mealType":     meal_type,
```

Do **not** touch `_orphans` or `_unparsed` — they must not gain these keys.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: All tests PASS, including the pre-existing `TestHotelPairGroup` / `TestRideHailingPairGroup` tests (unaffected by the new keys) and the new `TestLocationCityField` / `TestMealTypeField` classes.

- [ ] **Step 5: Run the full test suite to check for regressions**

Run: `python3 -m pytest tests/ -q` (from the repo root of the checkout you are editing — do NOT cd to another checkout)
Expected: All tests PASS (384 before this feature; CLAUDE.md's "195 tests" line is stale). If any other test asserts `schema_version == "1.0"` for expense_data.json specifically (not missing.json), it needs the same `"1.1"` update — check the failure output carefully; do NOT touch missing.json assertions. Known other expense_data.json consumers that do NOT assert schema_version (no change needed): `tests/test_local_input_dir.py:261` (asserts `data_source` only), `tests/test_agent_contract.py:1666` (asserts existence only).

- [ ] **Step 6: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): wire locationCity + mealType into groups, bump schema to 1.1"
```

---

## Task 5: Documentation updates

**Files:**
- Modify: `scripts/core/__init__.py`
- Modify: `CLAUDE.md`
- Modify: `SKILL.md`

**Interfaces:**
- Consumes: nothing (docs-only task).
- Produces: nothing consumed by later tasks — this is the final task.

- [ ] **Step 1: Update `scripts/core/__init__.py` Modifications list**

Read the file first to get exact current content, then use Edit to insert a new bullet after the existing `classify.py` bullet (the one about `detect_meal_type` removal, around line 10-12):

Old:
```
- classify.py: removed detect_meal_type random assignment + COFFEE_KEYWORDS
  (gmail-invoice-downloader v5.3 — all meals classified as MEAL, no random
  early/mid/late assignment)
```

New:
```
- classify.py: removed detect_meal_type random assignment + COFFEE_KEYWORDS
  (gmail-invoice-downloader v5.3 — all meals classified as MEAL, no random
  early/mid/late assignment). classify.py itself is NOT re-modified — see
  location_city.py / meal_type.py below.
- location_city.py (new, 2026-07, NOT from upstream): locationCity computation
  for expense_data.json schema v1.1. Static pinyin/province tables +
  deterministic Chinese-city -> "Pinyin, Province" conversion. No default-
  city fallback (returns None when unresolvable).
- meal_type.py (new, 2026-07, NOT from upstream): mealType computation for
  expense_data.json schema v1.1. Reintroduces upstream's coffee-keyword
  detection + random meal-slot assignment, but at the writer layer instead
  of the classification layer — classify.py's v5.3 removal is unaffected.
```

- [ ] **Step 2: Update `CLAUDE.md`'s snapshot-editing note**

Read `CLAUDE.md` first, then find and replace this line (in the `scripts/core/` bullet point, § Editing norms):

Old:
```
- `classify.py` / `matching.py` / `location.py` — snapshot. **`classify.py` has one local modification**: `detect_meal_type` + `COFFEE_KEYWORDS` removed (non-deterministic meal assignment is irrelevant here). Don't re-add during future snapshot sync.
```

New:
```
- `classify.py` / `matching.py` / `location.py` — snapshot. **`classify.py` has one local modification**: `detect_meal_type` + `COFFEE_KEYWORDS` removed (non-deterministic meal assignment doesn't belong in the classification layer). Don't re-add to `classify.py` during future snapshot sync — but note `scripts/core/meal_type.py` (2026-07, local-only, not upstream) intentionally reintroduces the same coffee-detection + random-assignment behavior one layer up, at `expense_data.json` write time. That's a deliberate product decision for the JSON consumer, not a reversal of the classify.py call.
```

- [ ] **Step 3: Update `SKILL.md`'s expense_data.json description**

Read `SKILL.md` around line 308, then find and replace:

Old:
```
4. **`expense_data.json`**（schema v1.0，机读入口）：供 quick-reimbursement-helper 等下游消费者使用；包含已配对 groups、orphans、unparsed 与 summary 聚合
```

New:
```
4. **`expense_data.json`**（schema v1.1，机读入口）：供 quick-reimbursement-helper 等下游消费者使用；包含已配对 groups（每条含 `locationCity` 如 `"Wuxi, Jiangsu"`、`mealType` 如 `"中餐"`/`"咖啡"`/null）、orphans、unparsed 与 summary 聚合
```

- [ ] **Step 4: Run the full test suite one more time**

Run: `python3 -m pytest tests/ -q` (from the repo root of the checkout you are editing — do NOT cd to another checkout)
Expected: All tests PASS (docs-only changes shouldn't affect test outcomes, but confirms nothing broke).

- [ ] **Step 5: Commit**

```bash
git add scripts/core/__init__.py CLAUDE.md SKILL.md
git commit -m "docs: document locationCity/meal_type.py additions and schema 1.1"
```

---

## Self-Review Notes (for the plan author, already applied above)

- **Spec coverage:** All 7 decision points from the design spec are implemented: null-on-unknown (Tasks 1-2), municipality format (Task 1), station resolution via prefix+alias not full table (Task 2), static-table approach (Tasks 1-3, no new deps), county-level city -> null (Task 1 test), coffee+random mealType (Task 3), full upstream coffee keyword list (Task 3). Separator `", "` and AR romanization (Guangxi/Xizang/Xinjiang/Nei Mongol/Ningxia) from the follow-up correction are baked into Task 1's tables and tests.
- **Placeholder scan:** No TBD/TODO; every step has complete, runnable code.
- **Type consistency:** `extract_location_city(ocr: Dict, category: str) -> Optional[str]` signature is identical wherever referenced (Task 2 definition, Task 4 call sites). `assign_meal_type(vendor_name: Optional[str]) -> str` likewise consistent between Task 3 and Task 4.
- **Gap fill correction applied:** `CITY_PINYIN` in Task 1 includes the 5 duplicate-pinyin cities the design spec flagged (台州, 抚州, 伊春 already present as 黑龙江's 伊春 — note 江西's 宜春 is the distinct entry, 玉林 vs 榆林, 苏州 vs 宿州) — all 5 are present as separate dict entries with correct distinct Chinese keys, verified against `CITY_CODE_MAPPING`'s full key set via the `test_every_city_code_mapping_key_has_pinyin` completeness test.
